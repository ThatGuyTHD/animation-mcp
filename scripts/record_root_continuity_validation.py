"""Preserve the root discontinuity fixes, failed candidates and native limits."""
from datetime import datetime,timezone
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.foot_contacts import correction_motion
from animation_mcp.geometry import measure_part_ground,world_transforms
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan,BakeResult
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from probe_melee_support import solve
from verify_sequence_objects_protocol import read,write,binding


def point_metrics(rig,bake,contact,subsamples=8):
    rows=[];eff=rig.chains[contact['chain']]['effector']
    for n in range((bake.frames-1)*subsamples+1):
        frame=n/subsamples;a=int(frame);b=min(a+1,bake.frames-1);u=frame-a
        local={j:K.qslerp(q[a],q[b],u) for j,q in bake.local_quats.items()}
        p,q=world_transforms(rig,local,K.vlerp(bake.root_pos[a],bake.root_pos[b],u))
        error=K.vdist(K.vadd(p[eff],K.qrot(q[eff],contact['effector_offset'])),contact['offset'])
        rows.append(dict(frame=frame,error=error))
    return dict(maximum=max(r['error'] for r in rows),samples=rows)


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/root_continuity'
    previous=root/'exports/quality_upgrade/melee_support/validation.json';prior=read(previous)
    assert len(prior['artifacts'])==504
    for row in prior['artifacts']:assert binding(root/row['path'])['sha256']==row['sha256'],row['path']
    protocol=read(out/'protocol_r3/report.json');native=read(out/'native_r3/report.json');package=read(out/'package_r3/report.json')
    assert protocol['status']==native['status']==package['status']=='passed'
    assert protocol['implementation_hash']==native['implementation_hash']==IMPLEMENTATION_HASH
    assert len(protocol['cases'])==5 and protocol['restart_restored'] and len(native['cases'])==2
    assert package['tool_count']==78 and package['source_files_compared']==83
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    suite=(out/'full_suite_r3.txt').read_text(encoding='utf-8')
    assert 'Ran 315 tests' in suite and suite.rstrip().endswith('OK')
    comparisons=compare(read(out/'native_r3/payload.json'),read(out/'native_r3/receipts.json'))
    for case in native['cases']:
        assert case['comparison']==comparisons[case['label']]
        assert case['comparison']['max_landmark_error']<.003 and case['comparison']['max_joint_error']<.003
        assert case['capture']['full_decode_passed'] and not case['missing_markers']
        assert binding(Path(case['capture']['path']))['sha256']==case['capture']['sha256']
        receipt=read(out/'native_r3'/case['label']/'receipt.json')
        assert receipt['native_ended'] and receipt['source_hash']==case['source_hash'] and receipt['revision']==case['revision']
    source=out/'baseline';selected=out/'protocol_r3/R6_melee_0.08'
    rig=RigProfile.load(read(source/'rig.json'));lib=Library();lib._rigs[rig.name]=rig
    before=BakeResult.from_dict(read(source/'bake.json'));after=BakeResult.from_dict(read(selected/'bake.json'))
    original_plan=Plan.from_dict(read(source/'plan.json'));original_plan.foot_locks=[]
    _,original=solve(original_plan,rig,lib)
    before_contact=next(d['resolved_contact'] for d in before.diagnostics if d.get('source')=='foot_lock')
    after_contact=next(d['resolved_contact'] for d in after.diagnostics if d.get('source')=='foot_lock')
    for field in ('offset','effector_offset','start','end'):assert before_contact[field]==after_contact[field]
    rows=[]
    for name,bake,contact in [('before',before,before_contact),('after',after,after_contact)]:
        floor=measure_part_ground(rig,bake,8);point=point_metrics(rig,bake,contact)
        write(out/(name+'_fractional_floor.json'),floor);write(out/(name+'_fractional_contact.json'),point)
        rows.append(dict(stage=name,maximum_root_step=max(K.vdist(a,b) for a,b in zip(bake.root_pos,bake.root_pos[1:])),
            correction_motion=correction_motion(original.root_pos,bake.root_pos,bake.fps,0,bake.frames-1),
            minimum_bound_clearance=min(s['minimum_y']-floor['ground_y'] for s in floor['samples']),
            maximum_fractional_plant_error=point['maximum']))
    assert rows[0]['maximum_root_step']>.44 and rows[1]['maximum_root_step']<.14
    assert rows[1]['maximum_fractional_plant_error']<rows[0]['maximum_fractional_plant_error']
    frame_floor=measure_part_ground(rig,after,1)
    assert min(s['minimum_y']-frame_floor['ground_y'] for s in frame_floor['samples'])>=-1.1e-8
    assert read(source/'program.json')['markers']==read(selected/'program.json')['markers']
    assert read(source/'program.json')['gameplay_root']==read(selected/'program.json')['gameplay_root']
    for j in ('Torso','Head','Left Arm','Right Arm'):assert before.local_quats[j]==after.local_quats[j]
    # Smoothing must retain the independently fitted open-span endpoints.
    independent=read(out/'protocol_r3/R6_melee_0/bake.json')
    assert list(after.root_pos[0])==independent['root_pos'][0] and list(after.root_pos[-1])==independent['root_pos'][-1]
    right_failure=read(out/'final_probe/right_pose/review.json')
    assert right_failure['mechanical_status']=='failed'
    assert any(0 in d.get('fixed_pose_failed_frames',[]) for d in read(out/'final_probe/right_pose/bake.json')['diagnostics'])
    diagnosis=dict(status='verified_improvement_with_remaining_limits',implementation_hash=IMPLEMENTATION_HASH,
        matched_eighth_frame_comparison=rows,source_controls_preserved=True,upper_body_rotations_preserved=True,cues_preserved=True,
        frame_floor_passed=True,native_cases=[dict(label=c['label'],floor=c['native_floor'],plants=c['native_planted_points']) for c in native['cases']],
        intermediate_rejection=dict(report=binding(out/'native_r1/report.json'),reason='Smoothing changed open-span endpoints; relative sequence repeats accumulated planted-point drift. Boundary fitting is now retained.'),
        fixed_pose_failure=binding(out/'final_probe/right_pose/review.json'),
        limitations=['The final full-strike plant still triggers the correction-acceleration warning.',
            'Matched offline subframes show improved contact, but the final native plant exceeds the 0.003-stud check.',
            'Native Heartbeat captures use different sample times; their maxima cannot establish a matched-time plant improvement.',
            'Small fractional ground intrusion remains even though all baked-frame part bounds clear.',
            'Root/part metrics and transport fidelity do not prove acting, balance or AAA quality.'])
    write(out/'diagnosis.json',diagnosis)
    media=read(out/'media_final/report.json')
    write(out/'author_inspection.json',dict(implementation_hash=IMPLEMENTATION_HASH,
        viewed_sheets=[c['sheet']['path'] for c in media['cases']],sampled_frames=8,
        observations=['Both final sheets show the same existing R6 in guard, torso turn and across-body strike poses.',
            'No obvious geometry replacement or break appears in these sampled poses. Thin foot gaps cannot be resolved at this sheet scale.',
            'The snapshots are recording timestamps rather than matched animation times. They do not establish the temporal improvement or full strike timing.',
            'The performance is still a basic repeated combat study without an opponent, visible VFX or gameplay reactions.'],
        continuous_playback_visually_reviewed=False,independent_visual_acceptance=False,aaa_accepted=False,
        new_independent_rounds=0,previous_independent_rounds_exhausted=3))
    cleanup=read(out/'cleanup.json');old_cleanup=read(previous.parent/'cleanup.json')
    assert cleanup['mode']=='Edit' and cleanup['runtime_preview_clones_remaining']==cleanup['server_preview_clones_before_stopping_play']==0
    assert cleanup['joint_classes']==old_cleanup['joint_classes']
    for name in ('R6','R15'):
        assert cleanup['rigs'][name]['parts']==old_cleanup['rigs'][name]['parts']
        assert max(abs(a-b) for a,b in zip(cleanup['rigs'][name]['pivot'],old_cleanup['rigs'][name]['pivot']))<1e-12
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    table='\n'.join(f"| {r['stage']} | {r['maximum_root_step']:.6f} | {r['correction_motion']['peak_acceleration']:.2f} | {r['maximum_fractional_plant_error']:.6f} | {r['minimum_bound_clearance']:.6f} |" for r in rows)
    final_native=native['cases'][-1]
    report.write_text(f'''# Animation MCP quality upgrade

R6 pose-aware foot support now handles root limits continuously, smooths added body corrections with editable controls, preserves clip boundary placement, and tests free-leg clearance against the actual floor. **Consistent AAA animation across the requested fields is not achieved; the goal remains active.** The [previous native ground-fitting checkpoint](../exports/quality_upgrade/melee_support/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) and earlier source-animation work are preserved.

The reproduced defect occurred when a preferred clearance position crossed `max_root_adjustment`. The fitter rejected that point without considering other feasible positions at the cap, then jumped across the support sphere. The replacement solves planted reach, the cap and height together. If the requested free-leg height is impossible, it retains reach and the cap at the highest feasible root, leaving leg clearance and residuals to their own checks.

`lock_feet` now exposes `root_smooth_seconds` for `root_adjustment='pose'`: default 0.08 seconds, adjustable from 0 to 0.5. It smooths the added support correction while reprojecting onto feasible support/cap constraints. Zero disables smoothing. Matching loops use periodic smoothing; open support spans keep their independent first/last fitted poses, so smoothing preserves root displacement during sequence assembly. The other root-fitting modes remain governed by their existing controls. See the [authoring guide](../assets/docs/motion_authoring.md).

Native testing caught an intermediate regression: moving the open-span endpoints made repeated planted strikes accumulate about 0.128 studs of apparent plant travel. The boundary fix is retained and that failed candidate is preserved. The ordinary contact constraints and original named poses remain editable; torso, head and arm rotations, cue timing and gameplay travel are unchanged in the reproduced strike.

The clearance checker also used to lower its target when the original free leg already penetrated the floor. It now uses the actual floor plus the requested margin on adjustable frames. Fixed free-foot poses retain their controls but report floor penetration through `fixed_pose_failed_frames`. A right-foot variant that previously passed now correctly fails for its 0.00969-stud fixed-pose intrusion. Full-strength planted feet keep their separate contact checks.

| Matched solver comparison at eighth-frame spacing | Largest root step (studs at 60 FPS) | Peak correction acceleration (studs/s²) | Maximum planted-point error (studs) | Lowest part clearance (studs) |
| --- | ---: | ---: | ---: | ---: |
{table}

The final full-strike plant still reaches about {rows[1]['correction_motion']['peak_acceleration']:.1f} studs/s² in added body correction. `critique_motion` now reports correction speed, acceleration and offending frames, with warnings above 8 studs/s or 240 studs/s² by default. These configurable inspection heuristics measure the correction relative to the authored action; they do not constrain deliberately fast travel or certify natural weight. This difficult probe remains a warning and is not an accepted finished performance.

The two final native curve comparisons pass the existing 0.003-stud threshold. Native foot-bound penetration in the selected capture is about {abs(final_native['native_floor']['minimum_foot_clearance']):.8f} studs, compared with 0.01350880 in the original capture. The final planted-point maximum is {next(iter(final_native['native_planted_points'].values()))['maximum_error']:.8f} studs and **still exceeds the 0.003-stud plant check**. Independent Heartbeat captures use different sample times, so their maxima are not a matched-time contact comparison. All baked-frame part bounds clear after the free-leg fix; small between-frame intrusion remains.

Current production hash: `{IMPLEMENTATION_HASH}`. **315 tests pass**, including ten new tests for the cap boundary, simultaneous support, impossible height, smoothing, loops, endpoint preservation, physical-time correction metrics, source-floor intrusion and fixed-pose failures. Five fresh public MCP cases cover three R6 combat smoothing settings, an R6 support loop and R15 vertical support; invalid edits preserve the plan and all five sessions restore their exact current data after a cold restart. The isolated wheel verifies 78 tools and 83 source/resource files, including the matching Studio plugin and current support behavior.

Testing used only existing rigs in **Animation MCP Testing Place**, place ID `126793210818305`. Preview clones were removed and Studio returned to Edit mode; original part counts, joint types and placement are intact. Two final 60-FPS Client recordings decoded successfully, and the author inspected four sampled poses from each. Continuous visual acceptance, convincing body weight, gameplay reactions, VFX appearance, longer choreography and broad AAA consistency remain unverified. No additional independent critic round occurred; the three-round cap remains exhausted.

[Before recording](../exports/quality_upgrade/root_continuity/native_r3/R6_before_discontinuity/native.mp4), [updated recording](../exports/quality_upgrade/root_continuity/native_r3/R6_after_default/native.mp4), [native results](../exports/quality_upgrade/root_continuity/native_r3/report.json), [matched diagnosis](../exports/quality_upgrade/root_continuity/diagnosis.json), [public protocol](../exports/quality_upgrade/root_continuity/protocol_r3/report.json), [author inspection scope](../exports/quality_upgrade/root_continuity/author_inspection.json), [package check](../exports/quality_upgrade/root_continuity/package_r3/report.json), and [verified checkpoint](../exports/quality_upgrade/root_continuity/validation.json).

The [updated wheel](../exports/quality_upgrade/dist/root_continuity_r3/animation_mcp-0.3.0-py3-none-any.whl) is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Live validation used a fresh server from this checkout; existing app connections may retain an earlier catalog. Next work should improve fractional-time contact and support transitions without freezing the acting, then continue broader choreography and visual gameplay/VFX validation.
''',encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/rigid_support.py','server/animation_mcp/rigid_swing.py','server/animation_mcp/foot_contacts.py',
        'server/animation_mcp/schemas.py','server/animation_mcp/engine_fallback.py','server/animation_mcp/mechanical_review.py','server/animation_mcp/server.py',
        'assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md','scripts/test_root_continuity.py',
        'scripts/diagnose_rigid_root_boundary.py','scripts/probe_melee_support.py','scripts/verify_root_continuity_protocol.py',
        'scripts/verify_native_study_playback.py','scripts/inspect_native_studies_media.py','scripts/verify_wheel.py',
        'scripts/record_root_continuity_validation.py','scripts/compare_native_payload.py','scripts/verify_sequence_objects_protocol.py']
    for name in names:
        target=snapshots/name;target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        target=snapshots/'states'/path.relative_to(out);target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write(path.read_bytes())
    files=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts and p.name not in ('checkpoint_console.txt','validation.json')]
    files+=list((snapshots/'states').rglob('*.json'))
    files+=[previous,Path(package['wheel']),Path(read(out/'package_final/report.json')['wheel']),Path(read(out/'package/report.json/report.json')['wheel'])]
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(files))]
    validation=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),implementation_hash=IMPLEMENTATION_HASH,
        previous_checkpoint=binding(previous),verified_previous_artifacts=504,previous_turn='progress',tests=315,new_core_tests=10,tools=78,packaged_files=83,
        fixes=['joint_support_cap_projection','bounded_root_correction_smoothing','open_span_endpoint_preservation','root_correction_motion_diagnostics','actual_free_leg_floor_reference','fixed_free_pose_failure_reporting'],
        public_protocol_cases=5,native_cases=2,native_curve_comparisons_passed=True,native_plant_check_passed=False,
        native_client_recordings=2,sampled_client_frames=8,new_independent_critic_rounds=0,aaa_accepted=False,independent_visual_acceptance=False,goal_complete=False,
        wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(json.dumps(dict(status=validation['status'],artifacts=len(artifacts),implementation_hash=IMPLEMENTATION_HASH,tests=315,
        comparison=rows,aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
