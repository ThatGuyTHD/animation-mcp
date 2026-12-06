"""Bind support smoothing improvements to source, public protocol and native evidence."""
from datetime import datetime, timezone
from pathlib import Path
import json

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from verify_sequence_objects_protocol import read, write, binding


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/support_acceleration'
    previous=root/'exports/quality_upgrade/contact_export/validation.json';prior=read(previous)
    assert len(prior['artifacts'])==200
    for item in prior['artifacts']:
        path=root/item['path']
        assert binding(path)['sha256']==item['sha256'],path
        assert path.stat().st_size==item['size_bytes'],path
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    protocol=read(out/'protocol_r1/report.json');native=read(out/'native_r1/report.json');package=read(out/'package/report.json')
    assert protocol['status']==native['status']==package['status']=='passed'
    assert protocol['implementation_hash']==native['implementation_hash']==IMPLEMENTATION_HASH
    assert len(protocol['cases'])==7 and protocol['restart_restored']
    assert protocol['tools']==package['tool_count']==78 and package['source_files_compared']==84
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    suite=(out/'full_suite.txt').read_text(encoding='utf-8')
    assert 'Ran 326 tests' in suite and suite.rstrip().endswith('OK')
    comparisons=compare(read(out/'native_r1/payload.json'),read(out/'native_r1/receipts.json'))
    assert len(native['cases'])==2
    for case in native['cases']:
        assert case['comparison']==comparisons[case['label']]
        assert max(case['comparison']['max_joint_error'],case['comparison']['max_landmark_error'])<.003
        assert case['capture']['full_decode_passed'] and not case['missing_markers']
        assert binding(Path(case['capture']['path']))['sha256']==case['capture']['sha256']
        receipt=read(out/'native_r1'/case['label']/'receipt.json')
        assert receipt['native_ended'] and receipt['source_hash']==case['source_hash'] and receipt['revision']==case['revision']
        assert all(p['within_tolerance'] and p['maximum_error']<.003 for p in case['native_planted_points'].values())
    old=root/'exports/quality_upgrade/root_continuity/protocol_r3/R6_melee_0.08'
    selected=out/'protocol_r1/R6_melee_0.08'
    for field in ('rig','plan','program'):
        assert read(old/(field+'.json'))==read(selected/(field+'.json'))
    before_bake=read(old/'bake.json');after_bake=read(selected/'bake.json')
    assert before_bake==read(out/'probe_r1/before/bake.json')
    assert after_bake==read(out/'final_probe/60/bake.json')
    assert before_bake['frames']==after_bake['frames']==82
    for joint in ('Torso','Head','Left Arm','Right Arm'):
        assert before_bake['local_quats'][joint]==after_bake['local_quats'][joint]
    assert before_bake['root_pos'][0]==after_bake['root_pos'][0]
    assert before_bake['root_pos'][-1]==after_bake['root_pos'][-1]
    old_contact=next(d['resolved_contact'] for d in before_bake['diagnostics'] if d.get('source')=='foot_lock')
    new_contact=next(d['resolved_contact'] for d in after_bake['diagnostics'] if d.get('source')=='foot_lock')
    assert old_contact==new_contact
    after_rows=read(out/'final_probe/report.json')
    matched=[]
    for fps,folder in [(30,'probe_30'),(60,'probe_r1'),(120,'probe_120')]:
        before=read(out/folder/'report.json')['before'];after=after_rows[str(fps)]
        assert after['motion']['peak_acceleration']<before['correction_motion']['peak_acceleration']
        assert after['fractional_plant']<before['maximum_fractional_plant']
        assert after['minimum_clearance']>before['minimum_clearance']
        matched.append(dict(fps=fps,before=before,after=after))
    assert after_rows['60']['motion']['peak_acceleration']<150
    assert after_rows['120']['motion']['peak_acceleration']>240
    faded=next(c for c in protocol['cases'] if c['label']=='R6_faded_support')
    assert faded['supports'][0]['root_correction_motion']['peak_acceleration']>240
    for row in protocol['cases']:
        assert row['invalid_changes_preserved'] and all(d['max_error']<1e-8 for d in row['supports'])
    # The public long/sequence workflow still gets identical boundary placement.
    for folder in ('R6_melee_0','R6_melee_0.16'):
        assert read(out/'protocol_r1'/folder/'bake.json')['root_pos'][0]==after_bake['root_pos'][0]
        assert read(out/'protocol_r1'/folder/'bake.json')['root_pos'][-1]==after_bake['root_pos'][-1]
    cleanup=read(out/'cleanup.json');old_cleanup=read(previous.parent/'cleanup.json')
    assert cleanup['mode']=='Edit' and cleanup['runtime_preview_clones_remaining']==cleanup['server_preview_clones_before_stopping_play']==0
    assert cleanup['rigs']==old_cleanup['rigs'] and cleanup['joint_classes']==old_cleanup['joint_classes']
    media=read(out/'media_final/report.json')
    assert len(media['cases'])==2 and all(c['full_decode_passed'] for c in media['cases'])
    for case in media['cases']:
        for item in [case['sheet'],*[s['file'] for s in case['samples']]]:
            assert binding(Path(item['path']))['sha256']==item['sha256']
    write(out/'author_inspection.json',dict(implementation_hash=IMPLEMENTATION_HASH,
        viewed_sheets=[c['sheet']['path'] for c in media['cases']],sampled_frames=8,
        observations=[
            'Both sheets show the same existing R6 character retaining its raised guard, torso turn and across-body strike.',
            'The selected four poses show no obvious detached part, replacement geometry or loss of the arm action.',
            'The timing of a body pop and submillimeter foot contact cannot be judged from these recording-time snapshots.',
            'This remains a repeated isolated strike without an opponent, visible VFX or a gameplay reaction.'],
        scope='Four recording timestamps per native capture, not matched AnimationTrack times or continuous visual playback.',
        continuous_playback_visually_reviewed=False,new_independent_rounds=0,previous_independent_rounds_exhausted=3,
        aaa_accepted=False,independent_visual_acceptance=False))
    write(out/'diagnosis.json',dict(status='verified_support_acceleration_improvement',implementation_hash=IMPLEMENTATION_HASH,
        matched_comparisons=matched,rig_plan_program_unchanged=True,upper_body_rotations_cues_gameplay_preserved=True,
        open_span_root_endpoints_preserved=True,native_cases=[dict(label=c['label'],plants=c['native_planted_points'],floor=c['native_floor']) for c in native['cases']],
        method='Regularize added displacement, velocity and acceleration in physical seconds; global banded updates with caller-owned support projections and best-iterate retention.',
        prototype_rejections=[
            'Frame-wise coordinate acceleration smoothing converged slowly at higher frame rates.',
            'A fixed global penalty underconverged on the analytic periodic fixture.',
            'Residual balancing without retaining the best feasible candidate could oscillate across nonlinear support constraints; an observed 120-FPS acceleration reached 14399.18 studs/s^2. Best-iterate retention and a nonconvex regression fixture now guard that failure.'],
        limitations=[
            'The 120-FPS strike and short faded-contact variant still trigger added-acceleration warnings.',
            'The 30-FPS version retains about 0.00494 studs of fractional planted-point error despite exact baked-frame contact.',
            'Small fractional foot-bound intrusion remains.',
            'The bounded nonlinear solve does not guarantee a global optimum or physical balance.',
            'Separate native captures sample different Heartbeat times; only the offline comparisons are matched in time.',
            'No continuous or independent artistic acceptance occurred; AAA consistency and broad choreography remain unproven.']))
    table='\n'.join(f"| {r['fps']} | {r['before']['correction_motion']['peak_acceleration']:.2f} | {r['after']['motion']['peak_acceleration']:.2f} | {r['before']['maximum_fractional_plant']:.6f} | {r['after']['fractional_plant']:.6f} |" for r in matched)
    chosen=next(c for c in native['cases'] if c['label']=='R6_after_default')
    plant=next(iter(chosen['native_planted_points'].values()))
    report.write_text(f'''# Animation MCP quality upgrade

R6 pose-aware support now smooths added body acceleration across the entire contact span. In the matched 60-FPS strike, peak added acceleration falls from **426.10 to 129.90 studs/s²**, while torso, head and arm rotations, cue timing, gameplay motion and clip endpoints remain unchanged. **Consistent AAA animation across the requested fields is not achieved; the goal remains active.** The [previous export repair](../exports/quality_upgrade/contact_export/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) and all earlier checkpoints remain preserved.

The previous smoother penalized correction velocity with a small number of frame-wise updates. It could soften a large root step while leaving a sharp change in speed. The replacement penalizes added displacement, velocity and acceleration in physical seconds. It solves the temporal path together, then projects every editable frame onto the existing support, floor and root-cap rules. The editable `root_smooth_seconds` setting remains 0.08 by default, with 0 disabling smoothing and a maximum of 0.5. Fixed open-span endpoints, inactive frames and other fitting modes retain their existing behavior. Matching loops receive periodic smoothing. See the [authoring guide](../assets/docs/motion_authoring.md).

The temporal solver is separate from rig geometry, uses linear storage for paths and loops, and retains the best accepted trajectory if nonlinear projections oscillate. It keeps incompatible input support failures visible through the ordinary contact diagnostics. It has a bounded iteration count and does not certify a global optimum or mass balance.

The following comparisons use the same editable source at each frame rate. Planted-point measurements sample eighth-frame positions; the input poses, support target, root cap and smoothing duration are unchanged:

| FPS | Previous peak added acceleration (studs/s²) | Updated peak added acceleration (studs/s²) | Previous fractional plant error (studs) | Updated fractional plant error (studs) |
| --- | ---: | ---: | ---: | ---: |
{table}

At 60 FPS, the largest total root step also falls from 0.133167 to 0.100840 studs. The minimum sampled body-bound clearance improves from -0.000586 to -0.000162 studs. All baked-frame planted points remain within numerical precision, and the original maximum root adjustment stays 0.65 studs. The 120-FPS variant still reaches about 326 studs/s²; the short contact-fade variant reaches about 495 studs/s². Both retain their warnings. The 30-FPS version still has about 0.00494 studs of fractional contact error, so exact frame checks do not imply exact between-frame contact.

Fresh native comparisons used the existing R6 in **Animation MCP Testing Place**, place ID `126793210818305`. Both three-repeat clips pass the 0.003-stud curve and planted-point checks, finish naturally and deliver all expected cues. The updated capture's maximum planted-point error is **{plant['maximum_error']:.8f} studs**, and native landmark/curve disagreement is at most {chosen['comparison']['max_landmark_error']:.8f} studs. Separate captures use different Heartbeat sample times; the table above provides the matched comparison. Both full Client recordings decoded at 60 FPS. Studio returned to Edit mode without preview clones; original R6/R15 part counts, joint classes and placements are unchanged.

**326 tests pass.** Seven new tests cover analytic periodic response at 30/60/120 FPS, fixed linear paths, independent contact spans, rejected projections, nonlinear oscillation, the remaining high-rate warning and contact-fade boundaries. The existing 60-FPS regression now requires acceleration below 150 while retaining strict contact and source-preservation checks. Seven public MCP cases cover smoothing strengths, 120 FPS, contact fades, periodic R6 support and R15 vertical support. Invalid edits preserve the plan, and every case restores exact current state after a cold restart.

Current production hash: `{IMPLEMENTATION_HASH}`. The isolated [wheel](../exports/quality_upgrade/dist/support_acceleration/animation_mcp-0.3.0-py3-none-any.whl) verifies **78 tools and 84 packaged source/resource files**, including the exact Studio plugin. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Fresh server processes were used for verification; existing app connections may retain an earlier catalog.

The author inspected four sampled poses from each recording. Those snapshots preserve the recognizable strike but cannot establish continuous timing, convincing weight or AAA acceptance. No new independent critic round occurred; the three-round cap remains exhausted. Next work should address contact acquisition/release and fractional-time constraints, then continue actual choreography, reactions and visible VFX across the wider requested fields.

[Updated native recording](../exports/quality_upgrade/support_acceleration/native_r1/R6_after_default/native.mp4), [before recording](../exports/quality_upgrade/support_acceleration/native_r1/R6_before_acceleration/native.mp4), [native measurements](../exports/quality_upgrade/support_acceleration/native_r1/report.json), [matched diagnosis](../exports/quality_upgrade/support_acceleration/diagnosis.json), [public protocol](../exports/quality_upgrade/support_acceleration/protocol_r1/report.json), [inspection scope](../exports/quality_upgrade/support_acceleration/author_inspection.json), [package verification](../exports/quality_upgrade/support_acceleration/package/report.json), and [checkpoint](../exports/quality_upgrade/support_acceleration/validation.json).
''',encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/trajectory_fairing.py','server/animation_mcp/rigid_support.py','server/animation_mcp/server.py',
        'assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md','scripts/test_trajectory_fairing.py','scripts/test_root_continuity.py',
        'scripts/probe_support_acceleration.py','scripts/probe_melee_support.py','scripts/verify_support_acceleration_protocol.py',
        'scripts/verify_native_study_playback.py','scripts/inspect_native_studies_media.py','scripts/compare_native_payload.py',
        'scripts/record_root_continuity_validation.py','scripts/verify_sequence_objects_protocol.py','scripts/verify_wheel.py',
        'scripts/record_support_acceleration_validation.py']
    for name in names:
        path=snapshots/name;path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        target=snapshots/'states'/path.relative_to(out);target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write(path.read_bytes())
    files=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts and p.name not in ('checkpoint_console.txt','validation.json')]
    files+=list((snapshots/'states').rglob('*.json'))
    files+=[previous,Path(package['wheel'])]
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(files))]
    validation=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),implementation_hash=IMPLEMENTATION_HASH,
        previous_checkpoint=binding(previous),verified_previous_artifacts=200,previous_turn='progress',tests=326,new_core_tests=7,
        tools=78,packaged_files=84,fixes=['global_support_acceleration_smoothing','best_projected_iterate_retention'],
        public_protocol_cases=7,native_cases=2,native_curve_comparisons_passed=True,native_plant_checks_passed=True,
        native_client_recordings=2,sampled_client_frames=8,new_independent_critic_rounds=0,
        aaa_accepted=False,independent_visual_acceptance=False,goal_complete=False,wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(json.dumps(dict(status=validation['status'],artifacts=len(artifacts),implementation_hash=IMPLEMENTATION_HASH,
        tests=326,peak_added_acceleration=after_rows['60']['motion']['peak_acceleration'],native_plant_error=plant['maximum_error'],aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
