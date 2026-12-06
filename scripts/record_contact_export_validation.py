"""Freeze the composed-contact export repair and its measured/native evidence."""
from datetime import datetime, timezone
import json
from pathlib import Path

from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from verify_sequence_objects_protocol import read, write, binding


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/contact_export'
    previous = root / 'exports/quality_upgrade/root_continuity/validation.json'
    prior = read(previous)
    assert len(prior['artifacts']) == 622
    for row in prior['artifacts']:
        path = root / row['path']
        assert binding(path)['sha256'] == row['sha256'], row['path']
        assert path.stat().st_size == row['size_bytes'], row['path']
    report = root / 'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes() == (previous.parent / 'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    protocol = read(out / 'protocol_r1/report.json')
    native = read(out / 'native_r1/report.json')
    package = read(out / 'package/report.json')
    assert protocol['status'] == native['status'] == package['status'] == 'passed'
    assert protocol['implementation_hash'] == native['implementation_hash'] == IMPLEMENTATION_HASH
    assert len(protocol['cases']) == 6 and protocol['restart_restored']
    assert protocol['tools'] == package['tool_count'] == 78
    assert package['source_files_compared'] == 83
    assert binding(Path(package['wheel']))['sha256'] == package['sha256']
    suite = (out / 'full_suite.txt').read_text(encoding='utf-8')
    assert 'Ran 319 tests' in suite and suite.rstrip().endswith('OK')
    for case in protocol['cases']:
        assert case['half_frame_corner_error'] <= .002001
        assert case['finer_corner_error'] <= .002001
        assert case['export_stats']['position_tolerance'] == .002
        assert case['part_corners'] == (48 if case['label'].startswith('r6_') else 120)
    comparisons = compare(read(out / 'native_r1/payload.json'), read(out / 'native_r1/receipts.json'))
    assert len(native['cases']) == 1
    case = native['cases'][0]
    assert case['comparison'] == comparisons[case['label']]
    assert case['comparison']['max_landmark_error'] < .003
    assert case['comparison']['max_joint_error'] < .003
    assert case['capture']['full_decode_passed'] and not case['missing_markers']
    assert binding(Path(case['capture']['path']))['sha256'] == case['capture']['sha256']
    receipt = read(out / 'native_r1' / case['label'] / 'receipt.json')
    assert receipt['native_ended'] and receipt['source_hash'] == case['source_hash']
    assert receipt['revision'] == case['revision']
    plants = case['native_planted_points']
    assert len(plants) == 1 and all(p['within_tolerance'] and p['maximum_error'] < .003 for p in plants.values())
    plant = next(iter(plants.values()))
    source = previous.parent / 'native_r3/R6_after_default'
    selected = out / 'native_r1/R6_after_default'
    for field in ('rig', 'plan', 'program', 'bake'):
        assert read(source / (field + '.json')) == read(selected / (field + '.json'))
    matched = read(out / 'matched_final/report.json')
    assert matched['rig_plan_program_bake_identical'] and matched['subsamples'] == 8
    assert matched['frames'] == 244 and matched['fps'] == 60
    before = matched['results']['previous_export']
    after = matched['results']['current_export']
    assert before['maximum_contact_reduction'] > .0045
    assert after['maximum_contact_reduction'] < .000001
    assert before['maximum_corner_reduction'] > .0078
    assert after['maximum_corner_reduction'] < .002
    assert before['maximum_source_contact'] == after['maximum_source_contact']
    assert before['total_keys'] == 1430 and after['total_keys'] == 1455
    diagnosis = read(out / 'diagnosis_r1/report.json')
    assert diagnosis['contact_missing_from_composed_measurement'] and diagnosis['previous_point_count'] == 11
    for stage, candidate in [('previous_export', before), ('part_bounds_0.002', after)]:
        assert diagnosis['results'][stage] == candidate
    cleanup = read(out / 'cleanup.json')
    old_cleanup = read(previous.parent / 'cleanup.json')
    assert cleanup['mode'] == 'Edit'
    assert cleanup['runtime_preview_clones_remaining'] == cleanup['server_preview_clones_before_stopping_play'] == 0
    assert cleanup['rigs'] == old_cleanup['rigs'] and cleanup['joint_classes'] == old_cleanup['joint_classes']
    media = read(out / 'media_final/report.json')
    assert len(media['cases']) == 1 and media['cases'][0]['full_decode_passed']
    for item in [media['cases'][0]['sheet'], *[s['file'] for s in media['cases'][0]['samples']]]:
        assert binding(Path(item['path']))['sha256'] == item['sha256']
    write(out / 'author_inspection.json', dict(
        implementation_hash=IMPLEMENTATION_HASH,
        viewed_sheets=[media['cases'][0]['sheet']['path']], sampled_frames=4,
        observations=[
            'The four sampled Client poses show the existing R6 in guard and across-body strike positions.',
            'The torso turn and raised arm remain visible, with no obvious detached body part or geometry replacement.',
            'Foot contact at submillimeter scale cannot be judged from the sheet. The measured contact result comes from native telemetry.',
            'This remains a repeated strike study without an opponent, visible VFX or gameplay reaction.'],
        scope='Four recording timestamps; these are not matched AnimationTrack times or continuous playback inspection.',
        continuous_playback_visually_reviewed=False, independent_visual_acceptance=False, aaa_accepted=False,
        new_independent_rounds=0, previous_independent_rounds_exhausted=3))
    write(out / 'diagnosis.json', dict(
        status='verified_export_and_native_contact_improvement', implementation_hash=IMPLEMENTATION_HASH,
        reproduced_defect='Composed poses lose active contact diagnostics, allowing corner motion to escape the export position budget.',
        repair='Always include the existing measured part-bound corners in world-space export refinement.',
        matched_eighth_frame_comparison=matched['results'], matched_frames=244, fps=60,
        rig_plan_program_bake_identical=True, default_position_tolerance_unchanged=.002,
        current_native_plant=plant, current_native_floor=case['native_floor'],
        previous_native_plant=read(source / 'report.json')['native_planted_points'],
        limitations=[
            'Separate native captures sample different Heartbeat times; the matched export comparison establishes the reduction-error change.',
            'The source support motion is unchanged and still has the previously reported correction-acceleration warning.',
            'Small fractional ground intrusion remains in the source interpolation.',
            'Measured part bounds do not cover arbitrary unlisted mesh or skin vertices, and sampled bounds are not continuous collision guarantees.',
            'The six broader fixtures validate transport after composition, retiming and layering; they do not establish artistic or native acceptance of those fields.',
            'Body weight, timing, choreography, reactions, visible VFX and consistent AAA animation remain unaccepted.']))
    table = '\n'.join(
        f"| {label} | {r['maximum_contact_reduction']:.9f} | {r['maximum_corner_reduction']:.9f} | {r['maximum_export_contact']:.9f} | {r['total_keys']} |"
        for label, r in [('Previous export', before), ('Updated export', after)])
    report.write_text(f'''# Animation MCP quality upgrade

R6/R15 exports now preserve measured body surfaces after animation clips are composed, retimed or layered. The repeated R6 strike now passes its native planted-point check in **Animation MCP Testing Place**. **Consistent AAA animation across the requested fields is not achieved; the goal remains active.** The [previous support-motion checkpoint](../exports/quality_upgrade/root_continuity/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) and earlier source-animation work are preserved.

The reproduced bug was in key reduction. Sequence assembly baked foot support into the poses and removed the live contact diagnostics. Export then measured joint pivots and default tips, losing the chosen support corner. A small local rotation could move the corner beyond the requested position tolerance while the measured points stayed within it.

Export now measures all existing part-bound corners using the part's measured rest orientation and offset from its joint pivot. This requires no additional AI authoring step. It applies to both R6 and R15, keeps the default 0.002-stud sampled export budget, and reports the number of checked corners. Rigs without measured bounds retain their existing points. See the [authoring guide](../assets/docs/motion_authoring.md) and [export rules](../assets/docs/roblox_export_rules.md).

The matched comparison uses exactly the same rig, editable plan, compiled program and 244-frame bake at 60 FPS. Poses, visual/gameplay root motion and cue timing are identical. It checks the final serialized exports at eighth-frame spacing:

| Export of the same repeated strike | Added planted-point error (studs) | Largest body-corner reduction error (studs) | Total planted-point error (studs) | Keys |
| --- | ---: | ---: | ---: | ---: |
{table}

The updated native Client replay records a planted-point maximum of **{plant['maximum_error']:.8f} studs**, passing the unchanged 0.003-stud check over {plant['samples']} in-clip Heartbeat samples. Native landmark/curve disagreement is at most {case['comparison']['max_landmark_error']:.8f} studs. All expected cues fired and the native track ended. The recording decoded completely at 60 FPS. The previous native capture exceeded the plant limit; because captures use different Heartbeat sample times, the matched serialized-export comparison above establishes the reduction-error improvement.

**319 tests pass**, including four new tests for off-axis body bounds, support after sequence assembly, rotated asymmetric part frames, and rigs without measured bounds. Six fresh public MCP fixtures cover R6 walking, R15 walking, R6 melee, R15 sitting, R6 lying down and an R15 boss cast. Each repeats twice, slows to 0.8 speed, turns 25 degrees and receives an editable head-motion layer. All remain within the sampled body-corner export limit and restore exact plan/program/bake/revision data after a cold restart. The boss fixture spans 48 seconds. These are transport checks; they do not demonstrate finished choreography or native/artistic acceptance of those six actions.

Current production hash: `{IMPLEMENTATION_HASH}`. The isolated wheel verifies **78 tools and 83 packaged source/resource files**, including the exact current Studio plugin. The [wheel](../exports/quality_upgrade/dist/contact_export/animation_mcp-0.3.0-py3-none-any.whl) is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Validation used a fresh server from this checkout; existing app connections may retain an earlier catalog.

Only the existing rigs in **Animation MCP Testing Place**, place ID `126793210818305`, were used for the live test. Studio is back in Edit mode with no preview clones, and original rig part counts, joint classes and placement are unchanged. The author inspected four sampled Client poses; no additional independent critic round occurred, and the three-round cap remains exhausted.

The authored support correction still carries the previous 426.1-stud/s² acceleration warning. Source interpolation retains small between-frame ground intrusion; the latest native sampled foot minimum is {case['native_floor']['minimum_foot_clearance']:.8f} studs. This export repair preserves the performance and does not resolve those source-motion issues. Measured bounds also do not represent arbitrary unlisted mesh/skin vertices or guarantee continuous collision. Convincing weight, timing, reactions, longer choreography, visible VFX and consistent AAA quality still need work.

[Native recording](../exports/quality_upgrade/contact_export/native_r1/R6_after_default/native.mp4), [native measurements](../exports/quality_upgrade/contact_export/native_r1/report.json), [matched diagnosis](../exports/quality_upgrade/contact_export/diagnosis.json), [public protocol](../exports/quality_upgrade/contact_export/protocol_r1/report.json), [inspection scope](../exports/quality_upgrade/contact_export/author_inspection.json), [package verification](../exports/quality_upgrade/contact_export/package/report.json), and [checkpoint](../exports/quality_upgrade/contact_export/validation.json).
''', encoding='utf-8')
    snapshots = out / 'checkpoint_snapshots'
    names = [
        'server/animation_mcp/export_sampling.py', 'server/animation_mcp/server.py',
        'assets/docs/roblox_export_rules.md', 'assets/docs/motion_authoring.md', 'docs/QUALITY_UPGRADE_REPORT.md',
        'scripts/test_part_export.py', 'scripts/diagnose_contact_export.py', 'scripts/verify_part_export_protocol.py',
        'scripts/verify_native_study_playback.py', 'scripts/inspect_native_studies_media.py', 'scripts/verify_wheel.py',
        'scripts/record_contact_export_validation.py', 'scripts/compare_native_payload.py',
        'scripts/verify_sequence_objects_protocol.py']
    for name in names:
        target = snapshots / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write((root / name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        target = snapshots / 'states' / path.relative_to(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(path.read_bytes())
    files = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
             and p.name not in ('checkpoint_console.txt', 'validation.json')]
    files += list((snapshots / 'states').rglob('*.json'))
    files += [previous, Path(package['wheel'])]
    artifacts = [dict(path=p.relative_to(root).as_posix(), sha256=binding(p)['sha256'], size_bytes=p.stat().st_size)
                 for p in sorted(set(files))]
    validation = dict(
        status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH, previous_checkpoint=binding(previous), verified_previous_artifacts=622,
        previous_turn='progress', tests=319, new_core_tests=4, tools=78, packaged_files=83,
        fixes=['measured_part_bound_export_refinement', 'composed_contact_corner_preservation'],
        default_position_tolerance_unchanged=.002, source_animation_unchanged=True,
        public_protocol_cases=6, native_cases=1, native_curve_comparisons_passed=True, native_plant_check_passed=True,
        native_client_recordings=1, sampled_client_frames=4, new_independent_critic_rounds=0,
        aaa_accepted=False, independent_visual_acceptance=False, goal_complete=False,
        wheel=binding(Path(package['wheel'])), artifacts=artifacts)
    write(out / 'validation.json', validation)
    print(json.dumps(dict(status=validation['status'], artifacts=len(artifacts), implementation_hash=IMPLEMENTATION_HASH,
                          tests=319, native_plant_error=plant['maximum_error'], aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
