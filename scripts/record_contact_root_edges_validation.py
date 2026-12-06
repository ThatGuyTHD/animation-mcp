"""Record boundary smoothing, durable-save repair and qualified native evidence."""
from datetime import datetime,timezone
from pathlib import Path
import json
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from verify_sequence_objects_protocol import read,write,binding


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/contact_root_edges'
    previous=root/'exports/quality_upgrade/contact_fades/validation.json';prior=read(previous)
    assert len(prior['artifacts'])==359
    for item in prior['artifacts']:
        path=root/item['path'];assert path.stat().st_size==item['size_bytes']
        assert binding(path)['sha256']==item['sha256'],path
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    assert not (out/'validation.json').exists()
    protocol=read(out/'protocol_r2/report.json');native=read(out/'native_r1/report.json');package=read(out/'package/report.json')
    assert protocol['status']==native['status']==package['status']=='passed'
    assert protocol['implementation_hash']==native['implementation_hash']==IMPLEMENTATION_HASH
    assert protocol['tools']==package['tool_count']==78 and package['source_files_compared']==84
    assert len(protocol['cases'])==16 and protocol['restart_restored']
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    suite=(out/'full_suite_final.txt').read_text(encoding='utf-8')
    assert 'Ran 336 tests' in suite and suite.rstrip().endswith('OK')
    assert 'WinError 32' in (out/'full_suite.txt').read_text(encoding='utf-8')
    cases={c['label']:c for c in protocol['cases']}
    wide=[c for c in protocol['cases'] if not c['contact_case']]
    assert len(wide)==6 and all(c['comparison']['authored_root_rotations_and_events_exact'] for c in wide)
    assert cases['r15_native_boss_cast']['comparison']['duration']==48
    assert cases['r15_native_boss_cast']['comparison']['markers']==14
    for c in protocol['cases']:
        folder=out/'protocol_r2'/c['label']
        before=read(folder/'before_bake.json');after=read(folder/'after_bake.json')
        assert before['root_pos'][0]==after['root_pos'][0] and before['root_pos'][-1]==after['root_pos'][-1]
        if c['label'].startswith(('grounded_fade','raw_fade')):
            assert c['comparison']['after']['motion']['peak_acceleration']<c['comparison']['before']['motion']['peak_acceleration']
        if c['contact_case']:
            assert all(p['baked_error']<1e-7 for p in c['comparison']['after']['plants'])
        else:
            assert before['local_quats']==after['local_quats'] and before['root_pos']==after['root_pos']
    chosen=cases['grounded_fade_60_0.1_0.08']['comparison']
    assert chosen['after']['motion']['peak_acceleration']<270
    assert cases['grounded_fade_120_0.1_0.08']['comparison']['after']['motion']['peak_acceleration']<490
    comparison=compare(read(out/'native_r1/payload.json'),read(out/'native_r1/receipts.json'))
    assert len(native['cases'])==2
    for c in native['cases']:
        assert c['comparison']==comparison[c['label']]
        assert max(c['comparison']['max_joint_error'],c['comparison']['max_landmark_error'])<.003
        assert not c['missing_markers'] and c['capture']['full_decode_passed']
        assert binding(Path(c['capture']['path']))['sha256']==c['capture']['sha256']
        receipt=read(out/'native_r1'/c['label']/'receipt.json')
        assert receipt['native_ended'] and receipt['source_hash']==c['source_hash'] and receipt['revision']==c['revision']
        assert abs(receipt['loaded_length']-16.2)<1e-5
        for plant in c['native_planted_points'].values():
            assert plant['maximum_error']<.003 and plant['within_tolerance'] and len(plant['sample_windows'])==12
    before_native=next(c for c in native['cases'] if c['label']=='R6_before_root_edges')
    after_native=next(c for c in native['cases'] if c['label']=='R6_after_root_edges')
    direct=[]
    replay=read(out/'direct_after_preview.json');replay_final=read(out/'direct_after_receipt.json')
    assert replay['source_hash']==replay_final['source_hash']==after_native['source_hash']
    assert replay_final['status']=='complete' and not replay_final['missing_markers']
    assert replay_final['max_animation_time']>=16.2 and replay_final['native_ended'] is False
    for number,job in [(1,before_native['preview']['job_id']),(2,replay['job_id'])]:
        runtime=read(out/f'direct_capture_{number}_runtime.json')
        assert runtime['running'] and len(runtime['previews'])==1
        preview=runtime['previews'][0]
        assert preview['name']=='AnimMCPPreview_'+job
        assert preview['tracks'] and preview['tracks'][0]['is_playing']
        direct.append(dict(file=binding(out/f'direct_capture_{number}.jpg'),runtime=binding(out/f'direct_capture_{number}_runtime.json'),
            job_id=job,scope='Studio direct Client viewport capture during confirmed playback; exact pixel time is not asserted'))
    cleanup=read(out/'cleanup.json');old=read(previous.parent/'cleanup.json')
    assert cleanup['mode']=='Edit' and cleanup['place_id']==126793210818305
    assert cleanup['runtime_preview_clones_remaining']==cleanup['server_preview_clones_before_stopping_play']==0
    assert cleanup['joint_classes']==old['joint_classes']
    for name,rig in cleanup['rigs'].items():
        assert (rig['parts'],rig['motors'])==(old['rigs'][name]['parts'],old['rigs'][name]['motors'])
        assert max(abs(a-b) for a,b in zip(rig['pivot'],old['rigs'][name]['pivot']))<1e-12
    write(out/'author_inspection.json',dict(implementation_hash=IMPLEMENTATION_HASH,direct_captures=direct,
        sampled_live_poses=2,inspected_window_video_samples=[binding(out/'recording_after_9s.png')],
        observations=[
            'The direct captures show the actual black R6 preview clone close to the camera, in a raised guard and an across-body strike.',
            'The actor remains assembled with both rigid legs visible near the floor; the two samples show no obvious detached part or replacement model.',
            'The images come from different animation phases and different preview jobs. They cannot establish an improvement in continuous timing, contact precision or perceived weight.',
            'The after recording sample still shows stale/tiled pixels and distant white original rigs. Window recordings remain unusable for visual acceptance.',
            'The extra after-preview replay reached the exported final time with all markers but native_ended=false. The two measured comparison runs separately confirm natural endings.'],
        window_recordings_visual_content_verified=False,continuous_playback_visually_reviewed=False,
        new_independent_critic_rounds=0,previous_independent_rounds_exhausted=3,
        independent_visual_acceptance=False,aaa_accepted=False))
    selected_labels=['grounded_fade_30_0.1_0.08','grounded_fade_60_0.1_0.08','grounded_fade_120_0.1_0.08',
        'grounded_fade_60_0.2_0.08','grounded_fade_60_0.3_0.08']
    matched=[dict(label=label,comparison=cases[label]['comparison']) for label in selected_labels]
    write(out/'diagnosis.json',dict(status='verified_boundary_and_save_repairs',implementation_hash=IMPLEMENTATION_HASH,
        comparisons=matched,authored_upper_body_cues_gameplay_and_clip_endpoints_preserved=True,
        full_strength_plants_remain_exact_at_baked_frames=True,wide_sequence_cases=wide,
        methods=[
            'Include zero-strength root samples and one adjacent unchanged sample as fixed fade boundaries, without extending the root edit interval.',
            'Eliminate fixed variables from the banded temporal solve and retain the same bounded nonlinear projections and best-iterate selection.',
            'Retry only Windows sharing/lock errors 32 and 33 during atomic JSON replacement, up to seven attempts and 0.63 seconds of backoff. Preserve the old document on terminal failure.'],
        experiments_rejected=[
            'Scaling the root cap by fade strength raised speed or acceleration in several matched cases; the authored cap semantics remain unchanged.',
            'Raising the temporal iteration budget from 256 to 1024 did not materially improve the chosen high-rate trajectory; the production bound remains 256.'],
        limitations=[
            'Default short-fade acceleration remains about 268 studs/s^2 at 60 FPS and 485 at 120 FPS, above the 240-stud/s^2 warning gate.',
            'The 30-FPS full-plant error remains about 0.00729 studs between frames. Baked contact accuracy does not imply interpolated accuracy.',
            'The default 60-FPS ground-fitted case retains about 0.000255 studs of fractional floor intrusion; native samples retain small intrusion too.',
            'The raw source still penetrates outside its support, and unchanged R15 fades retain existing floor intrusion.',
            'Larger smoothing durations are not a monotonic peak-acceleration bound on nonlinear constraints: 0.16 seconds produced a higher current peak than 0.08 on the selected short fade.',
            'Direct Studio poses are visible, but window video capture still shows stale content. No continuous or independent artistic acceptance occurred.',
            'No new model geometry was authored. Broad AAA choreography, weight, reactions and VFX quality remain unproven.']))
    table='\n'.join(f"| {label.split('_')[2]} | {label.split('_')[3]} | {cases[label]['comparison']['before']['motion']['peak_acceleration']:.2f} | {cases[label]['comparison']['after']['motion']['peak_acceleration']:.2f} |" for label in selected_labels)
    plant=next(iter(after_native['native_planted_points'].values()))
    report.write_text(f'''# Animation MCP quality upgrade

R6 contact fades now join the unchanged body motion using the correct fixed boundary samples. In the matched ground-fitted strike, the default 60-FPS peak added root acceleration falls from **507.14 to 268.05 studs/s²**. The 120-FPS case falls from **1087.44 to 484.76 studs/s²**. A separate Windows save race is also fixed. **Consistent AAA animation across the requested fields is not achieved; the goal remains active.** The [previous contact-blend repair](../exports/quality_upgrade/contact_fades/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) and earlier checkpoints are preserved.

The root smoother previously froze the first and last nonzero correction in a faded interval while omitting the adjacent zero-motion samples. This left sharp acquisition/release steps. It now includes each zero-strength endpoint and one adjacent unchanged sample as fixed boundary conditions. Root edits stay inside the declared contact span. The temporal linear solve also eliminates fixed values directly, allowing its bounded nonlinear iterations to focus on the actual free variables. The root cap, full-strength support constraints, authored torso/head/arm rotations, cue timing, gameplay travel and clip endpoints remain intact. The existing `root_smooth_seconds` control remains editable; see the [authoring guide](../assets/docs/motion_authoring.md).

These comparisons keep each source performance, support placement, root cap and frame rate fixed. Different fade lengths capture support anchors at different phases, so rows with different fade lengths are separate comparisons:

| FPS | Fade in/out (seconds) | Previous peak added acceleration (studs/s²) | Updated peak added acceleration (studs/s²) |
| --- | ---: | ---: | ---: |
{table}

All baked full-strength plants remain accurate to numerical precision. Fractional checks still expose limitations: the 30-FPS case has about 0.00729 studs of full-plant error between frames, and the default 60-FPS case has about 0.000255 studs of floor intrusion. The two short-fade high-rate cases retain their acceleration warnings. Increasing smoothing to 0.16 seconds is not automatically better: the selected 60-FPS short fade reaches about 312.41 studs/s² versus 268.05 at 0.08. Compare actual outputs and choose support phases with suitable source poses and enough acquisition time.

The complete test run also reproduced a Windows `WinError 32` failure while one process read a session file and another atomically replaced it. Saves now retry only sharing/locking errors 32 and 33, with seven attempts and at most 0.63 seconds of backoff. The previous complete JSON stays in place until replacement succeeds. Real access denials and persistent locks still raise errors; temporary files are cleaned up. This fixes an intermittent failure that could surface after an otherwise completed AI edit.

**336 tests pass.** Seven new tests cover fixed open and periodic temporal solutions, short fades at 60/120 FPS, disjoint and disabled support spans, a faded loop, transient Windows read locks, bounded terminal lock failure and real permission denial. **16 public MCP cases** pass, including exact cold restoration of Plan, Program, Bake, revision and source hash. Six broader authored sequences retain identical motion and events: R6/R15 walking, R6 melee and lie-down, R15 sitting, and a 48-second R15 boss cast with 14 markers. Those checks establish preservation of these workflows, not AAA acceptance of their acting.

Native verification uses the existing R6 in **Animation MCP Testing Place**, place ID `126793210818305`. Both 16.2-second, twelve-repeat comparison tracks finish naturally, deliver all expected cues and pass the 0.003-stud curve and full-plant checks. The updated maximum measured plant error is **{plant['maximum_error']:.8f} studs**; its maximum landmark/curve difference is {after_native['comparison']['max_landmark_error']:.8f} studs. The independent Heartbeat sample times differ between runs, so the matched table above supplies the root-acceleration comparison.

Direct Studio capture now provides fresh images of the actual native actor during playback. The author inspected a guard pose and a strike pose; the rig stays assembled, but two snapshots cannot establish continuous timing or convincing weight. The window recording still shows stale/tiled content and remains rejected for visual acceptance. The extra visual replay reached the final exported time with all markers but did not report a natural-end event; it is separate from the two measured runs that did. No new independent critic round occurred; the three-round cap remains exhausted. Studio returned to Edit mode with no preview clones and the original R6/R15 geometry, joint classes and placement preserved.

Current production hash: `{IMPLEMENTATION_HASH}`. The [isolated wheel](../exports/quality_upgrade/dist/contact_root_edges/animation_mcp-0.3.0-py3-none-any.whl) verifies **78 tools and 84 packaged source/resource files**, including the exact Studio plugin and a packaged short-fade regression. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Verification used fresh server processes; already connected processes may retain older code.

Next work remains the actual requested quality goal: reduce remaining nonlinear contact and fractional-time artifacts, obtain reliable continuous native visual capture, and improve convincing choreography, reactions and visible VFX across varied performances. The current isolated strike and technical checks do not establish that broader result.

[Fresh native strike pose](../exports/quality_upgrade/contact_root_edges/direct_capture_2.jpg), [matched diagnosis](../exports/quality_upgrade/contact_root_edges/diagnosis.json), [public protocol](../exports/quality_upgrade/contact_root_edges/protocol_r2/report.json), [native measurements](../exports/quality_upgrade/contact_root_edges/native_r1/report.json), [visual inspection scope](../exports/quality_upgrade/contact_root_edges/author_inspection.json), [package verification](../exports/quality_upgrade/contact_root_edges/package/report.json), and [checkpoint](../exports/quality_upgrade/contact_root_edges/validation.json).
''',encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/foot_contacts.py','server/animation_mcp/rigid_support.py',
        'server/animation_mcp/trajectory_fairing.py','server/animation_mcp/sessions.py','server/animation_mcp/server.py',
        'assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md','scripts/test_contact_root_edges.py',
        'scripts/test_atomic_state.py','scripts/probe_contact_root_edges.py','scripts/verify_contact_root_edges_protocol.py',
        'scripts/verify_native_study_playback.py','scripts/verify_wheel.py','scripts/compare_native_payload.py',
        'scripts/probe_melee_support.py','scripts/verify_sequence_objects_protocol.py','scripts/record_contact_root_edges_validation.py']
    for name in names:
        target=snapshots/name;target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        target=snapshots/'states'/path.relative_to(out);target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write(path.read_bytes())
    files=[p for p in out.rglob('*') if p.is_file() and (p.is_relative_to(snapshots) or 'state' not in p.relative_to(out).parts)
        and p.name not in ('checkpoint_console.txt','validation.json')]
    files += [previous,Path(package['wheel']),root/'exports/quality_upgrade/contact_root_edges_probe_r1.txt']
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(files))]
    validation=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,previous_checkpoint=binding(previous),verified_previous_artifacts=359,
        previous_turn='progress',tests=336,new_tests=7,tools=78,packaged_files=84,
        fixes=['zero_strength_root_boundary_context','exact_fixed_temporal_conditions','bounded_windows_atomic_save_retry'],
        public_protocol_cases=16,wide_preserved_sequences=6,native_comparison_runs=2,native_visual_replay_runs=1,
        native_curve_comparisons_passed=True,native_full_plant_checks_passed=True,
        direct_live_pose_captures=2,usable_continuous_visual_recordings=0,new_independent_critic_rounds=0,
        aaa_accepted=False,independent_visual_acceptance=False,goal_complete=False,
        wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(json.dumps(dict(status=validation['status'],artifacts=len(artifacts),tests=336,
        peak_added_root_acceleration=chosen['after']['motion']['peak_acceleration'],
        native_plant_error=plant['maximum_error'],direct_pose_captures=2,aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
