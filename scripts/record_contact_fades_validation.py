"""Bind the contact-blend repair to matched source and qualified native evidence."""
from datetime import datetime, timezone
from pathlib import Path
import json

from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_contact_blends import compare_blends
from compare_native_payload import compare
from verify_sequence_objects_protocol import read, write, binding


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/contact_fades'
    previous = root / 'exports/quality_upgrade/support_acceleration/validation.json'
    prior = read(previous)
    assert len(prior['artifacts']) == 385
    for item in prior['artifacts']:
        path = root / item['path']
        assert binding(path)['sha256'] == item['sha256'], path
        assert path.stat().st_size == item['size_bytes'], path
    report = root / 'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes() == (previous.parent / 'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    assert not (out / 'validation.json').exists()

    protocol_path = out / 'protocol_r3'
    native_path = out / 'native_r1'
    protocol = read(protocol_path / 'report.json')
    native = read(native_path / 'report.json')
    package = read(out / 'package/report.json')
    assert protocol['status'] == native['status'] == package['status'] == 'passed'
    assert protocol['implementation_hash'] == native['implementation_hash'] == IMPLEMENTATION_HASH
    assert protocol['tools'] == package['tool_count'] == 78
    assert package['source_files_compared'] == 84
    assert len(protocol['cases']) == 4 and protocol['restart_restored']
    assert binding(Path(package['wheel']))['sha256'] == package['sha256']
    assert Path(package['wheel']).stat().st_size == package['size_bytes']
    suite = (out / 'full_suite.txt').read_text(encoding='utf-8')
    assert 'Ran 329 tests' in suite and suite.rstrip().endswith('OK')

    matched = {}
    for row in protocol['cases']:
        label = row['label']
        case = protocol_path / label
        before = read(case / 'before/bake.json')
        after = read(case / 'after/bake.json')
        requested = read(case / 'after/requested_blend.json')
        assert requested == read(case / 'before/requested_blend.json')
        assert before['root_pos'] == after['root_pos'] == requested['root']
        # The source, compiled event timing and both root tracks are shared.
        # Clearance is the only historical component used by this experiment.
        for joint in before['local_quats']:
            if joint not in ('Left Leg', 'Right Leg'):
                assert before['local_quats'][joint] == after['local_quats'][joint]
        before_contacts = [d for d in before['diagnostics'] if d.get('source') == 'foot_lock']
        after_contacts = [d for d in after['diagnostics'] if d.get('source') == 'foot_lock']
        assert len(before_contacts) == len(after_contacts)
        # These two fields measure the final, repaired foot poses. The support
        # solution, targets, root diagnostics and remaining fields stay exact.
        changed_metrics = {'max_transition_target_distance', 'max_pose_adjustment_deg'}
        for old_contact, new_contact in zip(before_contacts, after_contacts):
            assert {k:v for k,v in old_contact.items() if k not in changed_metrics} == {
                k:v for k,v in new_contact.items() if k not in changed_metrics}
            for key in changed_metrics:
                assert new_contact[key] <= old_contact[key] + 1e-8
        measured = read(case / 'after/blend_metrics.json')
        if label != 'r15_fade':
            for values in measured.values():
                assert values['max_clear_blend_angle'] < 1e-4
                assert all(s['final_clearance'] >= -1.1e-8 for s in values['samples'])
        else:
            assert before['local_quats'] == after['local_quats']
        if label == 'flat_fade':
            for values in measured.values():
                assert values['max_blend_angle'] == values['max_blend_point'] == 0
            assert all(v['max_blend_point'] > .2 for v in read(case / 'before/blend_metrics.json').values())
        if label == 'grounded_fade':
            values = next(iter(measured.values()))
            assert values['intruding_reference_frames'] == [49]
            assert values['max_blend_angle'] < .006 and values['max_transition_step'] < 4.8
        matched[label] = dict(comparison=row['comparison'],
            peak_added_root_acceleration=max(d['root_correction_motion']['peak_acceleration'] for d in after_contacts))
    assert matched['raw_fade']['peak_added_root_acceleration'] > 495
    assert matched['grounded_fade']['peak_added_root_acceleration'] > 507

    comparisons = compare(read(native_path / 'payload.json'), read(native_path / 'receipts.json'))
    blends = compare_blends(protocol_path, native_path)
    assert json.loads(json.dumps(blends)) == read(out / 'native_blend_comparison.json')
    assert len(native['cases']) == 2
    for case in native['cases']:
        assert case['comparison'] == comparisons[case['label']]
        assert max(case['comparison']['max_joint_error'], case['comparison']['max_landmark_error']) < .003
        assert case['capture']['full_decode_passed'] and not case['missing_markers']
        assert binding(Path(case['capture']['path']))['sha256'] == case['capture']['sha256']
        receipt = read(native_path / case['label'] / 'receipt.json')
        assert receipt['native_ended'] and receipt['source_hash'] == case['source_hash']
        assert receipt['revision'] == case['revision']
        for plant in case['native_planted_points'].values():
            assert plant['sample_windows'] == [[24, 48], [105, 129], [186, 210]]
            assert plant['within_tolerance'] and plant['maximum_error'] < .003
    before_native = next(iter(blends['results']['R6_before_fade_blend'].values()))
    after_native = next(iter(blends['results']['R6_after_fade_blend'].values()))
    assert before_native['maximum_error'] > .38 and after_native['maximum_error'] < .00014

    cleanup = read(out / 'cleanup.json')
    old_cleanup = read(previous.parent / 'cleanup.json')
    assert cleanup['mode'] == 'Edit'
    assert cleanup['place_id'] == 126793210818305
    assert cleanup['runtime_preview_clones_remaining'] == cleanup['server_preview_clones_before_stopping_play'] == 0
    assert cleanup['joint_classes'] == old_cleanup['joint_classes']
    for name, rig in cleanup['rigs'].items():
        old = old_cleanup['rigs'][name]
        assert (rig['parts'], rig['motors']) == (old['parts'], old['motors'])
        # Studio JSON encoders may format the last floating point digit differently.
        assert max(abs(a-b) for a,b in zip(rig['pivot'],old['pivot'])) < 1e-12

    media = read(out / 'media_final/report.json')
    assert len(media['cases']) == 2
    for case in media['cases']:
        for item in [case['sheet'], *[s['file'] for s in case['samples']]]:
            assert binding(Path(item['path']))['sha256'] == item['sha256']
    write(out / 'capture_review.json', dict(
        status='rejected_visual_capture', implementation_hash=IMPLEMENTATION_HASH,
        supersedes_visual_scope_of=[binding(native_path / 'report.json'), binding(out / 'media_final/report.json')],
        inspected_sheets=[c['sheet']['path'] for c in media['cases']], sampled_frames=8,
        recording_timestamps=[.6, 1.1, 2., 2.4], visual_capture_usable=False, native_telemetry_valid=True,
        observations=[
            'The sampled videos show a static distant view of the original rigs, not the animated preview clone or the requested Client camera.',
            'Computer Use inspection also showed stale and tiled viewport pixels in the testing place window.',
            'A fresh Play session reported Client focus, the requested Scriptable camera, and 212 PreRender and Heartbeat callbacks during a one-second probe; its captured pixels still showed the old view.',
            'Client/Server view changes, viewport focus and window resizing did not establish a usable fresh view. The underlying capture/display cause remains unresolved.',
            'The original videos and reports are preserved. Their successful decoding and Server telemetry do not establish that their pixels show live Client animation.'],
        scope='Author inspection of recording samples and Studio window state; no continuous animation or independent artistic review.',
        continuous_playback_visually_reviewed=False, new_independent_rounds=0,
        previous_independent_rounds_exhausted=3, aaa_accepted=False, independent_visual_acceptance=False))
    write(out / 'diagnosis.json', dict(status='verified_contact_blend_repair', implementation_hash=IMPLEMENTATION_HASH,
        matched_comparisons=matched, requested_contact_solution_unchanged=True,
        root_corrections_cues_gameplay_and_upper_body_preserved=True,
        native_blend_telemetry=dict(before={k:v for k,v in before_native.items() if k!='samples'},
            after={k:v for k,v in after_native.items() if k!='samples'}),
        method='Use the post-contact rotation as the clearance reference during acquisition/release. Keep already clear blends fixed and allow them to touch the actual floor. Only free swings receive the positive clearance margin.',
        harness_revisions=[
            'protocol_r1 demanded zero change even at the grounded strike blend that slightly intruded at frame 49; this assertion was too strict.',
            'protocol_r2 expected the old flat-foot angle to exceed 20 degrees, while its measured value was 5.73 degrees. The final test checks the observed displacement over 0.2 studs.',
            'protocol_r3 passes and preserves both earlier incomplete runs.'],
        limitations=[
            'Raw and ground-fitted short fades still have peak added root acceleration about 495.49 and 507.14 studs/s^2. This repair does not change the root solve.',
            'The raw source still penetrates about 0.04274 studs outside the active support. Ground fitting must be requested or retained from create_motion_study.',
            'The ground-fitted strike still has about 0.000247 studs of sampled fractional floor intrusion.',
            'R15 output remains unchanged, including existing fading-contact floor intrusion about 0.00462 studs.',
            'Native before/after captures sample different Heartbeat times; the offline source comparison is matched.',
            'The current window recordings are unusable for visual review. There is no new continuous or independent acceptance.',
            'Broad convincing choreography, weight, reactions and visible VFX remain unproven. Consistent AAA quality is not achieved.']))

    ground = matched['grounded_fade']['comparison']
    old = next(iter(ground['before']['contacts'].values()))
    new = next(iter(ground['after']['contacts'].values()))
    table = '\n'.join(
        f"| {label} | {next(iter(row['comparison']['before']['contacts'].values()))['max_blend_point']:.6f} | {next(iter(row['comparison']['after']['contacts'].values()))['max_blend_point']:.6f} |"
        for label,row in matched.items() if label != 'r15_fade')
    report.write_text(f'''# Animation MCP quality upgrade

R6 contact acquisition and release now retain the blended foot pose requested by the contact solver. The later floor-clearance pass previously pulled the foot back toward its original rotation and could kick a flat, fading foot sideways. The repair removes that unwanted change when the blend already clears the floor, while still correcting actual floor intrusion. **Consistent AAA animation across the requested fields is not achieved; the goal remains active.** The [previous support-smoothing checkpoint](../exports/quality_upgrade/support_acceleration/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) and earlier work remain preserved.

The clearance pass now uses the solved acquiring/releasing rotation as its reference. A blended foot may touch the actual floor; the positive `swing_clearance` margin applies to free swings. Clear contact blends remain fixed during path smoothing. Intruding transitions still receive a correction, and incompatible full-strength plants retain their failures. The new `max_contact_blend_adjustment_deg` diagnostic distinguishes extra clearance rotation from the originally requested contact blend. The source poses, support root solution, torso/head/arm rotations, cues and gameplay motion remain unchanged. See the [editable authoring guide](../assets/docs/motion_authoring.md).

Matched public-MCP cases compare the old and new clearance code on the same authored inputs and root trajectory. These are maximum changes in the selected foot point relative to the requested post-contact blend, not errors from the planted anchor:

| Case | Previous unwanted point change (studs) | Updated point change (studs) |
| --- | ---: | ---: |
{table}

The ground-fitted strike's maximum transition rotation step falls from **{old['max_transition_step']:.2f}° to {new['max_transition_step']:.2f}°**. Its previously clear blends now receive zero extra rotation. One slightly intruding blend at frame 49 still receives a legitimate {new['max_blend_angle']:.6f}° floor correction. Both fading flat feet remain flat, eliminating the previous 5.73° rotation and 0.20609-stud point change. R15 output remains unchanged.

Native Server playback on the existing R6 in **Animation MCP Testing Place**, place ID `126793210818305`, confirms that the exported motion runs and follows the repaired curves. Both three-repeat tracks finish naturally, deliver every expected cue and pass 0.003-stud curve and full-plant tolerances. Faded contact points differ from the requested blend by at most **{after_native['maximum_error']:.8f} studs** in the updated native samples, compared with {before_native['maximum_error']:.6f} studs in the earlier-code samples. Those captures use different Heartbeat times; the offline comparison above supplies the matched evidence. Full-plant measurements use only the three full-strength intervals, excluding acquisition and release.

**The current window recordings are rejected for visual review.** Their sampled frames show a static distant view rather than the animated clone and requested Client camera. A fresh Play session reports a live render loop and correct camera data, but window inspection still shows stale/tiled pixels. The display/capture cause is unresolved. Video decoding, curve agreement and cue delivery therefore provide technical evidence only. The [capture review](../exports/quality_upgrade/contact_fades/capture_review.json) explicitly qualifies the earlier video reports without overwriting them. Future helper reports now default to unverified visual content. Studio returned to Edit mode with no preview clones; original R6/R15 counts, joint classes and placements are preserved within floating point precision.

**329 tests pass.** Three new regression tests cover preserved melee blends, flat fading feet and necessary floor correction with unreachable full plants. Four public protocol cases cover raw and ground-fitted strikes, flat double support and R15 fades, including exact Plan/Program/Bake restoration after a cold restart. The first two incomplete protocol runs are retained with their corrected harness assumptions documented; the final run passes.

Current production hash: `{IMPLEMENTATION_HASH}`. The isolated [wheel](../exports/quality_upgrade/dist/contact_fades/animation_mcp-0.3.0-py3-none-any.whl) verifies **78 tools and 84 packaged source/resource files**, including the exact Studio plugin and the packaged flat-contact regression. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Fresh server processes verified the package; already connected processes may retain older code.

Remaining limits are material: short fades still produce roughly 495–507 studs/s² of added root acceleration. The raw source still penetrates the floor outside the active support; the ground-fitted source retains about 0.000247 studs of fractional intrusion. The unchanged R15 fade retains about 0.00462 studs of intrusion. This fix neither supplies physical balance nor establishes convincing weight, choreography, reactions or VFX. No continuous or independent artistic acceptance occurred, and the three independent critic rounds remain exhausted. Further work should address root acquisition/release continuity and fractional constraints, restore reliable native visual capture, and validate broader performances against appropriate references.

[Matched diagnosis](../exports/quality_upgrade/contact_fades/diagnosis.json), [public protocol](../exports/quality_upgrade/contact_fades/protocol_r3/report.json), [native telemetry](../exports/quality_upgrade/contact_fades/native_r1/report.json), [native blend comparison](../exports/quality_upgrade/contact_fades/native_blend_comparison.json), [capture limitation](../exports/quality_upgrade/contact_fades/capture_review.json), [package verification](../exports/quality_upgrade/contact_fades/package/report.json), and [checkpoint](../exports/quality_upgrade/contact_fades/validation.json).
''', encoding='utf-8')

    snapshots = out / 'checkpoint_snapshots'
    names = ['server/animation_mcp/rigid_swing.py', 'server/animation_mcp/server.py',
        'assets/docs/motion_authoring.md', 'docs/QUALITY_UPGRADE_REPORT.md',
        'scripts/test_contact_fade_clearance.py', 'scripts/verify_contact_fades_protocol.py',
        'scripts/verify_native_study_playback.py', 'scripts/inspect_native_studies_media.py',
        'scripts/compare_native_contact_blends.py', 'scripts/compare_native_payload.py',
        'scripts/verify_wheel.py', 'scripts/probe_melee_support.py',
        'scripts/verify_sequence_objects_protocol.py', 'scripts/record_contact_fades_validation.py']
    for name in names:
        path = snapshots / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write((root / name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        target = snapshots / 'states' / path.relative_to(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(path.read_bytes())
    files = [p for p in out.rglob('*') if p.is_file()
        and (p.is_relative_to(snapshots) or 'state' not in p.relative_to(out).parts)
        and p.name not in ('checkpoint_console.txt', 'validation.json')]
    files += [previous, Path(package['wheel'])]
    artifacts = [dict(path=p.relative_to(root).as_posix(), sha256=binding(p)['sha256'], size_bytes=p.stat().st_size)
        for p in sorted(set(files))]
    validation = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH, previous_checkpoint=binding(previous),
        verified_previous_artifacts=385, previous_turn='progress', tests=329, new_core_tests=3,
        tools=78, packaged_files=84, fixes=['preserve_solved_contact_fades', 'floor_only_margin_for_contact_transitions'],
        public_protocol_cases=4, native_cases=2, native_curve_comparisons_passed=True,
        native_plant_checks_passed=True, native_blend_telemetry_passed=True,
        native_window_recordings=2, usable_visual_recordings=0, sampled_recording_frames=8,
        visual_capture_status='rejected_static_or_stale_content', new_independent_critic_rounds=0,
        aaa_accepted=False, independent_visual_acceptance=False, goal_complete=False,
        wheel=binding(Path(package['wheel'])), artifacts=artifacts)
    write(out / 'validation.json', validation)
    print(json.dumps(dict(status=validation['status'], artifacts=len(artifacts), implementation_hash=IMPLEMENTATION_HASH,
        tests=329, native_blend_error=after_native['maximum_error'], usable_visual_recordings=0,
        aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
