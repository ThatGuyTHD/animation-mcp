"""Preserve native bug reproductions, fixes and remaining artistic limitations."""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write,binding


async def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/native_studies';protocol=out/'protocol_r6'
    previous=root/'exports/quality_upgrade/recovery_contacts/validation.json';prior=read(previous)
    assert len(prior['artifacts'])==208
    for row in prior['artifacts']:assert binding(root/row['path'])['sha256']==row['sha256'],row['path']
    write(out/'previous_checkpoint.json',dict(previous_turn='progress',checkpoint=binding(previous),verified_artifacts=208,
        scope='Previous contact workflow, selected skin performance and package remain preserved; current native work makes separate fixes'))
    report=read(protocol/'report.json');package=read(out/'package/report.json');media=read(out/'media/report.json')
    assert report['status']==package['status']=='passed' and len(report['cases'])==6
    assert report['implementation_hash']==IMPLEMENTATION_HASH
    assert 'Ran 297 tests' in (out/'full_suite_final.txt').read_text(encoding='utf-8')
    assert (out/'full_suite_final.txt').read_text(encoding='utf-8').rstrip().endswith('OK')
    assert package['tool_count']==78 and package['source_files_compared']==83
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    assert read(out/'native_curve_refinement.json')['implementation_hash']==IMPLEMENTATION_HASH
    payload=read(protocol/'payload.json');receipts=read(protocol/'receipts.json')
    current_comparison=compare(payload,receipts)
    for row in report['cases']:
        assert current_comparison[row['label']]==row['comparison']
        assert row['comparison']['max_joint_error']<.003 and row['comparison']['max_landmark_error']<.003
        assert row['status']=='passed' and not row['missing_markers']
        assert row['capture']['full_decode_passed'] and binding(Path(row['capture']['path']))['sha256']==row['capture']['sha256']
        receipt=read(protocol/row['label']/'receipt.json')
        assert receipt==receipts[row['label']] and receipt['native_ended']
        assert receipt['revision']==row['revision'] and receipt['source_hash']==row['source_hash']
        assert receipt['job_id']==row['preview']['job_id']

    # Cold public-MCP restoration must keep this exact authored take and export.
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(protocol/'state'),'ANIMMCP_EXPORT_DIR':str(protocol/'exports')})
    restored=[]
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            for row in report['cases']:
                sid=row['session_id'];before=read(protocol/'state'/(sid+'.json'))
                unpack(await client.call_tool('get_plan',dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
                after=read(protocol/'state'/(sid+'.json'))
                assert after['implementation_hash']==IMPLEMENTATION_HASH
                for key in ('revision','source_hash','plan','program','bake','rigs'):assert before[key]==after[key],(sid,key)
                restored.append(dict(label=row['label'],session_id=sid,revision=row['revision'],source_hash=row['source_hash']))
                unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    write(out/'restart.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=restored))

    floating=out/'protocol_r2/R6_weight_shift';fixed=protocol/'R6_weight_shift'
    old_bake=read(floating/'bake.json');new_bake=read(fixed/'bake.json')
    assert read(floating/'rig.json')['joints']==read(fixed/'rig.json')['joints']
    assert read(floating/'rig.json')['parts']==read(fixed/'rig.json')['parts']
    rotation=max(K.q_angle_deg(a,b) for j in old_bake['joints'] for a,b in zip(old_bake['local_quats'][j],new_bake['local_quats'][j]))
    root_error=max(K.vdist(K.vsub(a,b),(0,3,0)) for a,b in zip(old_bake['root_pos'],new_bake['root_pos']))
    assert rotation<.00001 and root_error<1e-8
    old_anim=read(next((out/'protocol_r3/exports').rglob('R6_melee.anim.json')))
    new_anim=read(next((protocol/'exports').rglob('R6_melee.anim.json')))
    compared=('keys','markers','length','fps','loop','priority','hierarchy','joints','pose_container','cue_end_marker')
    assert all(old_anim[k]==new_anim[k] for k in compared)
    before_rotation=read(out/'rotation_diagnosis.json')['outcomes']['direct_export_slerp']['max_landmark_error']
    after_rotation=current_comparison['R6_melee']['max_landmark_error']
    diagnosis=dict(status='verified_fixes',floating_reproduction=dict(old_ground_y_missing=True,
        old_world_plant_height=3,corrected_world_floor_y=0,geometry_unchanged=True,
        maximum_root_difference_from_exact_three_stud_correction=root_error,maximum_local_rotation_change_deg=rotation),
        native_interpolation=dict(before_observed_maximum_error=before_rotation,after_observed_maximum_error=after_rotation,
            same_exported_fields=list(compared),capture_samples_are_not_time_identical=True,
            native_rotation_step_limit_deg=8,confirmation_run_error=read(out/'protocol_r5/report.json')['cases'][0]['comparison']['max_landmark_error']),
        remaining_quality_findings=[dict(case=row['label'],native_floor=row['native_floor']) for row in report['cases']
            if row['native_floor']['minimum_foot_clearance']<-.01],
        limitations=['A rest-foot reference is not a scene measurement; the R15 runtime test explicitly overrides it with the measured Baseplate height.',
            'Native point comparisons cover three study types on two existing rigs; they are not a universal interpolation error guarantee.',
            'The R6 melee draft still crosses the floor between its authored poses. Foot weight, sliding and long choreography require further work.'])
    assert before_rotation>.004 and after_rotation<.0002
    assert diagnosis['remaining_quality_findings'][0]['case']=='R6_melee'
    write(out/'diagnosis.json',diagnosis)

    evidence=out/'inspected_frames';evidence.mkdir()
    captures={
        'initial_live_window.png':Path(tempfile.gettempdir(),'codex-shot-2026-09-13_18-42-22.png'),
        'floating_r6_recording_4s.png':Path(tempfile.gettempdir(),'native-r6-weight-shift-4s.png'),
        'fixed_r6_recording_4s.png':Path(tempfile.gettempdir(),'native-r6-weight-shift-fixed-4s.png')}
    for name,path in captures.items():
        with (evidence/name).open('xb') as stream:stream.write(path.read_bytes())
    write(out/'author_inspection.json',dict(implementation_hash=IMPLEMENTATION_HASH,
        viewed_sheets=[row['sheet']['path'] for row in media['cases']],additional_viewed_images=[str(evidence/n) for n in captures],
        comments=['The before capture visibly floats and crops the top of R6; the corrected capture places its feet on the visible floor.',
            'All six captured Client sheets show the correct existing R6 or R15 moving through distinct poses.',
            'Weight shifts are subtle braced poses. Walks remain in-place studies without game movement-speed integration.',
            'Combat sheets show guard and across-body arm poses; four sampled images do not establish the complete strike timing or impact quality.',
            'VFX marker delivery was recorded, but these studies do not attach visible effects, an opponent or gameplay hit resolution.'],
        continuous_playback_visually_reviewed=False,aaa_accepted=False,independent_visual_acceptance=False,
        new_independent_rounds=0,previous_independent_rounds_exhausted=3))
    cleanup=read(out/'cleanup.json');assert cleanup['mode']=='Edit' and cleanup['runtime_preview_clones_remaining']==0
    assert cleanup['joint_classes']=={'R6':{'Motor6D':6},'R15':{'AnimationConstraint':15}}

    main_report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    previous_report=root/'exports/quality_upgrade/recovery_contacts/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md'
    assert main_report.read_bytes()==previous_report.read_bytes()
    table='\n'.join(f"| {r['label']} | {r['comparison']['max_joint_error']:.8f} | {r['comparison']['max_landmark_error']:.8f} | {r['native_floor']['minimum_foot_clearance']:.8f} |" for r in report['cases'])
    main_report.write_text(f'''# Animation MCP quality upgrade

Native R6/R15 support and the existing editable source-motion, contact, sequence and VFX workflows remain implemented. **Consistent AAA animation across the requested fields is not achieved; the goal remains active.** This checkpoint fixes a measured-rig floor-origin bug and reduces native fast-rotation interpolation error. The [previous recovery-contact take and report](../exports/quality_upgrade/recovery_contacts/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) are preserved.

The first live R6 capture exposed a three-stud float above the actual Studio floor even though the native joint/contact comparison passed. Studio measures rest poses relative to the model pivot. With no `ground_y` in that profile, the study treated pivot height zero as its floor. Measured native profiles with both feet now infer a clearly labeled support reference from the lowest rest foot bound. Explicit finite surface heights are preserved. All nine study types retain the same relative root curves after an origin translation in the new R6/R15 regression checks.

The default is a rest standing reference, not a scene raycast. The placed R15 rig demonstrates the distinction: its reconstructed rest bounds differ from the actual floor by about 0.1864 studs. The native workflow measures the existing horizontal Baseplate and supplies that height in model-pivot coordinates. The [authoring guide](../assets/docs/motion_authoring.md) explains this editable choice.

A fast R6 combat action also showed an observed maximum native hand/curve error of **{before_rotation:.8f} studs**. Direct native CFrame interpolation of the generated union keys did not explain the discrepancy. Adding native samples across exported rotations greater than eight degrees reduced the observed maximum to **{after_rotation:.8f} studs** in the final run (a separate confirmation run measured 0.00014186). The exported keys, cue times, duration and hierarchy are identical across that comparison; the native sampling changed. Captures use independent Heartbeat timestamps, so their maxima are not measurements at identical times. Native checks verify that the added poses follow the same curve, duplicate cues survive, and static/antipodal holds retain only two keys.

Current production hash: `{IMPLEMENTATION_HASH}`. **297 tests pass**, including five new regression tests. Fresh public MCP exposes 78 tools, restores all six saved native sessions without changing their authored data, and exports/replays the current revision. The isolated wheel verifies all 83 packaged source/resource files and the rebuilt Studio plugin.

| Actual native case | Max joint/curve error (studs) | Max landmark/curve error (studs) | Lowest sampled foot corner above floor (studs) |
| --- | ---: | ---: | ---: |
{table}

All six native curve comparisons pass the unchanged 0.003-stud threshold. In the planted weight-shift studies, fixed-point drift stays below 0.000153 studs on R6 and 0.001834 studs on R15. These contact errors include the solver/export error as well as native interpolation. **The R6 melee draft still penetrates the floor by about 0.04227 studs between poses**, and its lowest foot also lifts by up to 0.06801 studs. Passing curve transport does not establish good contact choreography. That issue is retained as an explicit next quality finding.

Testing used only the existing rigs in **Animation MCP Testing Place**, place ID `126793210818305`. No character geometry was created or replaced. Preview clones were cleaned up and Studio was returned to Edit mode. The edit-time lab still contains its R6 Motor6Ds and R15 AnimationConstraints; Play mode supplies the runtime R15 joints.

Six complete 60-FPS Client-window recordings were decoded and four viewport poses per recording were inspected. These are captures of actual native playback, not Blender renders. The author viewed sampled frames; continuous visual acceptance, gameplay interactions, VFX appearance, weight and AAA quality remain unverified. No new independent critic round occurred; the three-round cap remains exhausted.

[R6 combat recording](../exports/quality_upgrade/native_studies/protocol_r6/R6_melee/native.mp4), [R15 combat recording](../exports/quality_upgrade/native_studies/protocol_r6/R15_melee/native.mp4), [R6 planted-motion recording](../exports/quality_upgrade/native_studies/protocol_r6/R6_weight_shift/native.mp4), [all native results](../exports/quality_upgrade/native_studies/protocol_r6/report.json), [before/after diagnosis](../exports/quality_upgrade/native_studies/diagnosis.json), [media and sampled frames](../exports/quality_upgrade/native_studies/media/report.json), [author inspection scope](../exports/quality_upgrade/native_studies/author_inspection.json), [package check](../exports/quality_upgrade/native_studies/package/report.json), and [verified checkpoint](../exports/quality_upgrade/native_studies/validation.json).

The [updated wheel](../exports/quality_upgrade/dist/native_studies/animation_mcp-0.3.0-py3-none-any.whl) is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Native playback used a fresh server from this checkout; these results do not imply that a long-running app connection has refreshed its cached tool catalog.
''',encoding='utf-8')

    snapshots=out/'checkpoint_snapshots'
    source_files=['server/animation_mcp/rigging.py','server/animation_mcp/studio_adapter.py','roblox/AnimationIO.luau','roblox/AnimMCPImporter.rbxmx',
        'scripts/test_measured_ground.py','scripts/verify_native_study_playback.py','scripts/diagnose_native_rotation.py',
        'scripts/verify_native_curve_refinement.py','scripts/inspect_native_studies_media.py','scripts/record_native_studies_validation.py',
        'scripts/verify_wheel.py','scripts/compare_native_payload.py','scripts/verify_joint_motion_protocol.py',
        'scripts/verify_sequence_objects_protocol.py','assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md']
    for name in source_files:
        path=snapshots/name;path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in out.rglob('state/*.json'):
        target=snapshots/'states'/path.relative_to(out);target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write(path.read_bytes())
    files=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
        and p.name!='checkpoint_console.txt']
    # State snapshots intentionally keep their original directory structure.
    files += [p for p in (snapshots/'states').rglob('*.json')]
    files += [previous,Path(package['wheel'])]
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(files))]
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),implementation_hash=IMPLEMENTATION_HASH,
        previous_checkpoint=binding(previous),verified_previous_artifacts=208,tests=297,new_core_tests=5,tools=78,packaged_files=83,
        fixes=['pivot_relative_measured_ground_reference','native_large_rotation_curve_refinement'],
        native_cases=6,native_curve_comparisons_passed=True,native_client_recordings=6,sampled_client_frames=24,
        new_independent_critic_rounds=0,aaa_accepted=False,independent_visual_acceptance=False,goal_complete=False,
        remaining_quality_findings=diagnosis['remaining_quality_findings'],wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',record)
    print(json.dumps(dict(status=record['status'],artifacts=len(artifacts),implementation_hash=IMPLEMENTATION_HASH,tests=297,aaa_accepted=False)),flush=True)


if __name__=='__main__':asyncio.run(main())
