"""Bind root-travel fixes, source preservation and limited visual evidence."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH, digest
from author_roll_travel import controls, export_error
from record_surface_support_validation import read, sha, preserve, json_bytes
from render_aim_workflows import CODE


FINAL_CORE = '5ee623aaaa4edc31bdd9d60fa14d8a56217ba8b46c5b2267d13a3094a5bdaf67'
SECOND_CORE = '7dfd2c28c5b01aea932030d74e1c83cf3c1022776bd6b7fa75d75cc6f7741d2d'
FIRST_CORE = '19915773d3a628a61f8430cad23a7ad7a5b685a313f2361f1673ef73233d6c08'
FINAL_WHEEL = 'e308d5a5b6a133959672de8204effa74a6a27fc21e6893f46949c056692835cd'
SOURCE_SHA = '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/roll_travel'
    target = out / 'validation.json'
    assert not target.exists(), 'Preserve completed checkpoints'
    assert IMPLEMENTATION_HASH == FINAL_CORE
    previous_path = root / 'exports/quality_upgrade/combat_phrase/validation.json'
    previous = read(previous_path)
    assert len(previous['artifacts']) == 364
    for row in previous['artifacts']:
        assert sha(root / row['path']) == row['sha256'], row['path']
    before = read(out / 'reproduction_before.json')
    assert before['previous_turn'] == 'progress' and before['verified_previous_artifacts'] == 364
    assert before['previous_checkpoint_sha256'] == sha(previous_path)
    assert before['implementation_hash'] == previous['implementation_hash']
    assert {c['rig'] for c in before['cases']} == {'r6_classic', 'r15_native'}
    for case in before['cases']:
        assert case['pause'] == [30, 36] and case['frames'] == 67
        assert abs(case['visual_pause_travel'] + 6 / 11) < 1e-12
        assert case['gameplay_pause_travel'] == case['visual_pause_travel']
    export_before = read(out / 'export_reproduction_before.json')
    assert export_before['pause'] == [[31, 33]]
    assert export_before['sample_count'] == 22 and export_before['compiled_count'] == 63
    assert abs(export_before['position_error'] - 1 / 15) < 1e-12
    smoothing = read(out / 'smoothing_reproduction_before.json')
    assert smoothing['implementation_hash'] == SECOND_CORE
    for case in smoothing['cases']:
        assert abs(case['visual_pause_travel'] + .05) < 1e-12 and case['gameplay_pause_travel'] == 0
    for name, count in [('full_suite.txt', 290), ('full_suite_r2.txt', 291), ('full_suite_r3.txt', 292),
                        ('focused.txt', 7), ('focused_r2.txt', 8), ('focused_r3.txt', 9)]:
        log = (out / name).read_text(encoding='utf-8')
        assert f'Ran {count} tests' in log and log.strip().endswith('OK'), name
    tests = (root / 'scripts/test_root_travel_clock.py').read_text(encoding='utf-8')
    assert len(re.findall(r'^    def test_', tests, re.M)) == 9
    artifacts = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
                 and p.name != 'validation_console.txt'] + [previous_path]
    packages = {}
    for label in ('package', 'package_r2', 'package_r3'):
        package = read(out / label / 'report.json')
        assert package['status'] == 'passed' and package['tool_count'] == 78
        assert package['source_files_compared'] == 83
        wheel = Path(package['wheel'])
        assert sha(wheel) == package['sha256'] and wheel.stat().st_size == package['size_bytes']
        artifacts.append(wheel)
        packages[label] = package
    package = packages['package_r3']
    assert package['sha256'] == FINAL_WHEEL and package['size_bytes'] == 324421
    wheel = Path(package['wheel'])
    first_comparison = read(out / 'package_reproduction/report.json')
    assert first_comparison['status'] == 'passed'
    assert first_comparison['cases']['before']['sha256'] == previous['wheel']['sha256']
    assert first_comparison['cases']['after']['sha256'] == packages['package_r2']['sha256']
    comparison = read(out / 'package_reproduction_r2/report.json')
    assert comparison['status'] == 'passed'
    for label in ('before', 'after'):
        case = comparison['cases'][label]
        assert sha(Path(case['wheel'])) == case['sha256']
        assert case['results'] == read(out / 'package_reproduction_r2' / (label + '.json'))
    assert comparison['cases']['before']['sha256'] == previous['wheel']['sha256']
    assert comparison['cases']['after']['sha256'] == FINAL_WHEEL
    for a, b in zip(comparison['cases']['before']['results'], comparison['cases']['after']['results']):
        assert a['rig'] == b['rig'] and a['frames'] == b['frames'] == 67
        assert abs(a['visual_pause_travel']) > .5 and abs(a['gameplay_pause_travel']) > .5
        assert b['visual_pause_travel'] == b['gameplay_pause_travel'] == 0
        assert a['keyed_export_error'] > .06 and b['keyed_export_error'] < 1e-6
        assert a['keyed_export_samples'] == 22 and b['keyed_export_samples'] == b['compiled_samples'] == 63
        assert a['unchanged_without_holds'] == b['unchanged_without_holds']
        assert a['unchanged_gameplay'] == b['unchanged_gameplay']
        assert abs(a['smoothed_pause_travel']) > .5 and b['smoothed_pause_travel'] == 0
        assert a['unchanged_smoothed_without_holds'] == b['unchanged_smoothed_without_holds']
    source = root / 'exports/quality_upgrade/combat_phrase/protocol_r2/combat/selected'
    source_rig = read(source / 'rig.json')
    source_bake = read(source / 'bake.json')
    asset = source_rig['mesh_source']
    assert sha(Path(asset['path'])) == asset['sha256'] == SOURCE_SHA
    expected_controls = controls(source_rig, source_bake)
    expected_vector = expected_controls['travel']['vector']
    assert abs(K.vlen(expected_vector) - 5.75) < 1e-12
    original_fit = read(source / 'plan.json')['metadata']['surface_ground_fit']['after']
    assert next(s['minimum_y'] for s in original_fit['samples'] if s['frame'] == 470) > .08
    assert next(s['minimum_y'] for s in original_fit['samples'] if s['frame'] == 554) < .025
    for run, core in [('protocol_r1', FIRST_CORE), ('protocol_r2', SECOND_CORE), ('protocol_r3', FINAL_CORE)]:
        protocol = read(out / run / 'report.json')
        assert protocol['status'] == 'passed' and protocol['implementation_hash'] == core
        assert protocol['tool_count'] == 78 and len(protocol['cases']) == 3
        assert {c['label'] for c in protocol['cases']} == {'r6_classic', 'r15_native', 'combat'}
        assert read(out / run / 'controls.json') == expected_controls
        for case in protocol['cases']:
            label = case['label']
            state = read(out / run / 'state' / (case['session_id'] + '.json'))
            selected = 'authored' if label == 'combat' else 'selected'
            assert state['implementation_hash'] == core and state['revision'] == case['revision']
            assert case['restart_restored']
            for key in ('plan', 'program', 'bake'):
                assert state[key] == read(out / run / label / selected / (key + '.json'))
            bake = state['bake']
            program = state['program']
            assert bake['frames'] == case['frames'] and bake['fps'] == case['fps']
            exported = case['export']
            assert exported['source_hash'] == state['source_hash']
            assert exported['session_id'] == state['session_id'] and exported['revision'] == state['revision']
            assert exported['visual_review']['status'] == exported['runtime_review']['status'] == 'not_reviewed'
            assert export_error(exported, program) == case['export_precision']
            for value in exported['files'].values():
                path = Path(value)
                if path.is_file():
                    artifacts.append(path)
            cues = read(Path(exported['files']['cues_json']))
            assert cues['source_hash'] == state['source_hash'] and cues['revision'] == state['revision']
            assert [(c['frame'], c['name'], c['value']) for c in cues['cues']] == [
                (c['frame'], c['name'], c['value']) for c in program['markers']]
            if label != 'combat':
                assert case['invalid_edit_preserved'] and case['visual_and_gameplay_pause_travel'] == 0
                positions = bake['root_pos']
                gameplay = dict(program['gameplay_root'])
                assert positions[31] == positions[32] == positions[33]
                assert gameplay[31] == gameplay[32] == gameplay[33]
                assert positions[-1] == gameplay[62] == [0, 0, -6]
                assert bake['frames'] == 63 and len(cues['cues']) == 2
                continue
            baseline = read(out / run / 'combat/baseline/bake.json')
            baseline_plan = read(out / run / 'combat/baseline/plan.json')
            baseline_program = read(out / run / 'combat/baseline/program.json')
            assert baseline == source_bake and case['source_bake_exact']
            assert case['source']['sha256'] == sha(source / 'plan.json')
            assert state['plan']['metadata']['source'] == case['source']
            assert state['plan']['beats'] == baseline_plan['beats']
            assert bake['local_quats'] == baseline['local_quats']
            assert all(a[1] == b[1] for a, b in zip(bake['root_pos'], baseline['root_pos']))
            assert program['markers'] == baseline_program['markers'] and len(cues['cues']) == 18
            assert case['root_heights_exact'] and case['joint_rotations_exact'] and case['cues_exact']
            assert case['travel_distance'] == 5.75 and bake['frames'] == 961 and bake['fps'] == 120
            assert all(bake['root_pos'][f] == baseline['root_pos'][f] for f in range(471))
            maximum = max(K.vdist(K.vsub(bake['root_pos'][f], baseline['root_pos'][f]), delta)
                          for f, delta in program['gameplay_root'])
            assert maximum == case['maximum_visual_gameplay_difference'] and maximum < 1e-10
            after = max(K.vdist(K.vsub(bake['world_pos'][j][f], baseline['world_pos'][j][f]), expected_vector)
                        for j in bake['world_pos'] for f in range(552, 961))
            assert after == case['maximum_after_landing_translation_error'] and after < 1e-10
    for key in ('rig', 'plan', 'program', 'bake'):
        assert read(out / 'protocol_r1/combat/authored' / (key + '.json')) == read(
            out / 'protocol_r2/combat/authored' / (key + '.json'))
        assert read(out / 'protocol_r1/combat/authored' / (key + '.json')) == read(
            out / 'protocol_r3/combat/authored' / (key + '.json'))
    jobs = []
    rendered = {}
    code = CODE.replace('SOURCE', repr(str(out / 'protocol_r1/combat/authored')))
    code = code.replace("forward_axis='positive_y'", "forward_axis='negative_y'")
    code = code.replace("framing='follow'", "framing='static'").replace('size=512', 'size=640')
    for run, core in [('render_r1', FIRST_CORE), ('render_r2', SECOND_CORE)]:
        report = read(out / run / 'report.json')
        assert report['status'] == 'passed' and report['implementation_hash'] == core
        folder = root / 'exports/.jobs' / report['job_id']
        job = read(folder / 'job.json')
        assert job['status'] == 'complete' and job['exit_code'] == 0
        assert job['code_hash'] == digest(code) == digest((folder / 'author.py').read_text(encoding='utf-8'))
        for row in job['artifacts']:
            path = Path(row['path'])
            assert sha(path) == row['sha256'], str(path)
            artifacts.append(path)
        artifacts.extend([folder / 'job.json', folder / 'blender.log'])
        actual = read(folder / 'result.json')
        assert {k: v for k, v in actual.items() if k != 'ground'} == report['result']
        assert actual['source_asset'] == asset and actual['source_meshes'] == ['Mannequin']
        assert Path(actual['source']) == out / 'protocol_r1/combat/authored'
        assert actual['repeat_exact'] and actual['max_world_error'] < .000022
        assert actual['max_rotation_error_deg'] < .0003 and actual['preview_world_error'] < .000022
        assert actual['source_frames'] == 961 and actual['source_fps'] == 120
        assert actual['video_frames'] == 481 and actual['video_fps'] == 60
        assert actual['render']['framing'] == 'static' and actual['render']['forward_axis'] == 'negative_y'
        ground = actual['ground']
        assert len(ground['samples']) == 1921 and ground['subsamples'] == 2 and ground['vertex_count'] == 8546
        clearance = min(s['minimum_y'] for s in ground['samples']) - ground['ground_y']
        assert abs(clearance - actual['minimum_skin_clearance']) < 1e-12 and clearance >= .0049
        rendered[run] = actual
        jobs.append(dict(job_id=report['job_id'], role=run, implementation_hash=core))
    media = read(out / 'media/report.json')
    assert media['status'] == 'verified_media'
    assert media['render_report']['sha256'] == sha(out / 'render_r2/report.json')
    assert set(media['videos']) == {'right', 'three_quarter'} and len(media['frames']) == 20
    final_render = rendered['render_r2']
    for view, video in media['videos'].items():
        assert video['full_decode_passed'] and sha(Path(video['file']['path'])) == video['file']['sha256']
        assert video['file']['path'] in final_render['render']['videos']
        probe = video['probe']
        assert probe['nb_read_frames'] == '481' and probe['avg_frame_rate'] == '60/1'
        assert probe['width'] == probe['height'] == 640 and abs(float(probe['duration']) - 481 / 60) < 1e-6
        artifacts.extend(Path(final_render['render']['views'][view][f]) for f in media['frames'])
    for sheet in media['sheets']:
        assert sha(Path(sheet['file']['path'])) == sheet['file']['sha256']
    author = read(out / 'author_inspection.json')
    assert author['implementation_hash'] == SECOND_CORE
    assert author['sampled_times'] == 20 and author['views_per_time'] == 2
    assert author['new_independent_rounds'] == 0 and author['previous_independent_rounds_exhausted'] == 3
    assert not any(author[k] for k in ('aaa_accepted', 'continuous_playback_visually_reviewed',
                                      'native_runtime_acceptance', 'independent_visual_acceptance'))
    assert set(author['viewed_sheets']) == {
        Path(s['file']['path']).relative_to(out).as_posix() for s in media['sheets']}
    artifacts.extend(root / path for path in author['additional_viewed_images'])
    snapshots = {}
    for run in ('protocol_r1', 'protocol_r2', 'protocol_r3'):
        for path in (out / run / 'state').glob('*.json'):
            snapshots[out / 'checkpoint_snapshots' / run / path.name] = path.read_bytes()
    for relative in (
        'server/animation_mcp/compiler.py', 'server/animation_mcp/server.py', 'server/animation_mcp/schemas.py',
        'server/animation_mcp/roblox_export.py', 'assets/docs/motion_authoring.md', 'assets/docs/roblox_export_rules.md',
        'docs/QUALITY_UPGRADE_REPORT.md', 'scripts/test_root_travel_clock.py', 'scripts/author_roll_travel.py',
        'scripts/render_roll_travel.py', 'scripts/inspect_roll_travel_media.py', 'scripts/verify_root_travel_packages.py',
        'scripts/write_roll_travel_report.py', 'scripts/record_roll_travel_validation.py', 'scripts/verify_wheel.py',
        'scripts/render_aim_workflows.py', 'scripts/verify_sequence_objects_protocol.py',
        'scripts/verify_joint_motion_protocol.py', 'scripts/record_surface_support_validation.py',
    ):
        snapshots[out / 'checkpoint_snapshots' / relative] = (root / relative).read_bytes()
    for path, data in snapshots.items():
        preserve(path, data)
        artifacts.append(path)
    bound = [dict(path=p.relative_to(root).as_posix(), sha256=sha(p), size_bytes=p.stat().st_size)
             for p in sorted(set(p.resolve() for p in artifacts))]
    record = dict(
        status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=FINAL_CORE,
        previous_checkpoint=dict(path=previous_path.relative_to(root).as_posix(), sha256=sha(previous_path), verified_artifacts=364),
        tests=292, new_tests=9, tools=78, packaged_files=83,
        wheel=dict(path=wheel.relative_to(root).as_posix(), sha256=sha(wheel), size_bytes=wheel.stat().st_size),
        source_asset=asset, jobs=jobs, seconds=8, cues=18, source_frames=961, source_fps=120,
        root_stop_travel_before=abs(before['cases'][0]['visual_pause_travel']), root_stop_travel_after=0,
        keyed_export_error_before=comparison['cases']['before']['results'][0]['keyed_export_error'],
        keyed_export_error_after=comparison['cases']['after']['results'][0]['keyed_export_error'],
        smoothed_root_stop_travel_before=abs(smoothing['cases'][0]['visual_pause_travel']),
        smoothed_root_stop_travel_after=comparison['cases']['after']['results'][0]['smoothed_pause_travel'],
        travel=expected_controls, minimum_sampled_skin_clearance=final_render['minimum_skin_clearance'],
        rendered_inputs_exact_final_public=True, final_videos_fully_decoded=2,
        selected_variant='forward_travel_working_variant', previous_combat_cast_and_rest_preserved=True,
        new_independent_critic_rounds=0, aaa_accepted=False, independent_visual_acceptance=False,
        native_runtime_acceptance=False, continuous_visual_playback_acceptance=False,
        goal_complete=False, artifacts=bound,
    )
    preserve(target, json_bytes(record))
    print(json.dumps(dict(status=record['status'], artifacts=len(bound), tests=292, aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
