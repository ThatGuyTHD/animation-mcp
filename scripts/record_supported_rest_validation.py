"""Bind supported-rest edits and the floor guard fix without artistic acceptance."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.surface_support import check_ground_fit, root_fit_movement
from measure_supported_rest import measure
from record_surface_support_validation import read, sha, preserve, json_bytes, check_regions


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/supported_rest'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH == '1b7fcc3cd2f324acf7ef291e0b8833fa4adeb2ad7840a4b351ae6002c0056f6c'
    previous_path = root / 'exports/quality_upgrade/body_skin/validation.json'
    previous = read(previous_path)
    assert len(previous['artifacts']) == 659
    for artifact in previous['artifacts']:
        assert sha(root / artifact['path']) == artifact['sha256'], artifact['path']
    old_hash = previous['implementation_hash']
    artifacts = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
                 and p.name != 'validation_console.txt'] + [previous_path]
    snapshots = {}

    def snapshot(path, relative):
        snapshots[out / 'checkpoint_snapshots' / relative] = path.read_bytes()

    protocol = read(out / 'protocol_r4/report.json')
    rendered = read(out / 'render_r1/report.json')
    comparison = read(out / 'render_comparison.json')
    for report in (protocol, rendered, comparison):
        assert report['status'] == 'passed' and report['implementation_hash'] == IMPLEMENTATION_HASH
    package = read(out / 'package/report.json'); wheel = Path(package['wheel'])
    assert package['status'] == 'passed' and package['tool_count'] == 78 and package['source_files_compared'] == 80
    assert sha(wheel) == package['sha256'] == '3afb588f1fa03e21c1fa3aadea02de9c44266921c770fdcb3f0d4537d3faff6f'
    assert wheel.stat().st_size == package['size_bytes'] == 309369
    artifacts.append(wheel)
    suite = (out / 'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 247 tests', suite) and suite.strip().endswith('OK')
    new_tests = re.findall(r'def (test_\w+)\(', (root / 'scripts/test_surface_ground_guard.py').read_text(encoding='utf-8'))
    assert len(new_tests) == 6 and all(name in suite for name in new_tests)
    for key in ('source_bake_exact', 'authored_poses_retained', 'markers_and_gameplay_root_retained', 'restart_restored'):
        assert protocol[key], key
    source_plan = Path(protocol['source']['plan'])
    assert sha(source_plan) == protocol['source']['sha256']
    source_asset = protocol['source_asset']
    assert sha(Path(source_asset['path'])) == source_asset['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    folder = out / 'protocol_r4'
    variants = {v: {k: read(folder / 'lying' / v / (k + '.json')) for k in ('rig', 'plan', 'program', 'bake')}
                for v in ('baseline', 'posture', 'authored', 'fitted')}
    baseline, posture, authored, fitted = (variants[v] for v in variants)
    for key in ('rig', 'bake'):
        path = source_plan.parent / (key + '.json')
        assert baseline[key] == read(path); artifacts.append(path)
    source = read(source_plan); artifacts.append(source_plan)
    assert {k: v for k, v in source.items() if k != 'metadata'} == {
        k: v for k, v in baseline['plan'].items() if k != 'metadata'}
    assert baseline['plan']['metadata']['source'] == protocol['source']
    assert baseline['plan']['metadata']['provenance'] == source['metadata']['provenance']
    controls = read(folder / 'controls.json')
    assert controls == protocol['controls'] == read(out / 'controls_r4.json')
    assert controls['head_drop'] == .18 and controls['remove_constraints'] == ['attention']
    assert controls['foot_start'] == 4.25 and controls['foot_full'] == 5
    assert controls['feet']['left']['toe_direction'] == [-.35, 1, 0]
    assert controls['feet']['right']['toe_direction'] == [.35, 1, 0]
    for data in variants.values():
        assert data['rig'] == baseline['rig']
        for channel in ('beats', 'root_motion', 'gameplay_root_keys', 'markers'):
            assert data['plan'][channel] == baseline['plan'][channel], channel
        for channel in ('markers', 'gameplay_root'):
            assert data['program'][channel] == baseline['program'][channel], channel
    assert posture['plan']['constraints'] == [c for c in baseline['plan']['constraints'] if c['id'] != 'attention']
    assert fitted['plan']['constraints'] == authored['plan']['constraints']
    assert fitted['plan']['constraints'][:3] == posture['plan']['constraints']
    assert fitted['plan']['pose_layers'] == authored['plan']['pose_layers'] == posture['plan']['pose_layers']
    assert [p['id'] for p in fitted['plan']['pose_layers']] == ['supported_neck_rest', 'supported_foot_rest']
    assert fitted['plan']['metadata']['surface_support_source'] == authored['plan']
    assert len(fitted['bake']['diagnostics']) == 5 and all(d['status'] == 'passed' for d in fitted['bake']['diagnostics'])
    measured = read(out / 'measurements.json')
    assert measured == json.loads(json_bytes(measure(folder)))
    assert measured['frames'] == 180 and measured['fps'] == 30 and measured['horizontal_root_exact']
    assert measured['first_changed_root_frame'] == measured['first_changed_world_position_frame'] == 121
    assert measured['maximum_position_change_through_frame_120'] == 0
    assert .0197973 < measured['maximum_root_change'] < .0197974
    for key, vertex in (('head', 374), ('left_heel', 242), ('right_heel', 1982)):
        assert measured['skin_regions'][key]['witness_vertices'] == [['Mannequin', vertex]]
    assert .0377119 < measured['skin_regions']['head']['fitted_final'] < .0377121
    for key in ('left_heel', 'right_heel'):
        assert .009999 < measured['skin_regions'][key]['fitted_final'] < .010001
        assert .027 < measured['skin_regions'][key]['same_vertex_drift_after_frame_150'] < .030
    for name in ('baseline_regions.json', 'posture_regions.json', 'fitted_regions.json'):
        check_regions(read(folder / name))
    fit = fitted['plan']['metadata']['surface_support_fit']
    assert fit['supports'] == protocol['supports'] and fit['iterations'] == protocol['fit']['iterations'] == 4
    assert fit['max_adjustment'] == .15 and fit['tolerance'] == .002 and fit['subsamples'] == 2
    assert fit['root_movement'] == protocol['fit']['root_movement']
    canonical_root = root_fit_movement(fit['resolved'], authored['bake']['root_pos'], fitted['bake']['root_pos'], .15)
    assert canonical_root['maximum_displacement'] == measured['maximum_root_change']
    guide_names = {s['target_object'] for s in fit['resolved'].values()}
    for name, obj in fitted['plan']['objects'].items():
        if name not in guide_names:
            assert obj == authored['plan']['objects'][name]
    max_guide = max(K.vdist(a['position'], b['position']) for name in guide_names
                    for a, b in zip(authored['plan']['objects'][name]['keys'], fitted['plan']['objects'][name]['keys']))
    assert abs(max_guide - fit['maximum_applied_adjustment']) < 1e-12 and .0212815 < max_guide < .0212816
    assert fit['history'][-1]['regions'] == protocol['fit']['regions']
    check_regions(fit['after'])
    windows = {'back': (135, 120, 247), 'left_arm': (120, 114, 210), 'right_arm': (120, 114, 210),
               'left_heel': (150, 128, 105), 'right_heel': (150, 128, 105)}
    assert set(fit['resolved']) == set(windows)
    for name, (start, active, vertices) in windows.items():
        spec = fit['resolved'][name]; region = fit['after']['regions'][name]; metric = protocol['fit']['regions'][name]
        assert (spec['start_frame'], spec['end_frame'], spec['active_start'], spec['active_end']) == (start, 179, active, 179)
        assert region['eligible_vertices'] == metric['eligible_vertices'] == vertices
        assert [s['frame'] for s in region['samples']] == [start + k / 2 for k in range((179-start)*2+1)]
        assert region['sample_count'] == metric['samples'] and metric['max_error'] < .002
        assert region['minimum_distance'] == metric['minimum_distance'] and region['maximum_distance'] == metric['maximum_distance']
    assert all(d['status'] == 'passed' for d in fit['diagnostics'])
    check_ground_fit(fit['ground_before'], fit['ground_after'], 180, 30, 2, .002)
    state_path = folder / 'state' / (protocol['session_id'] + '.json'); state = read(state_path)
    assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == protocol['revision'] == 6
    assert state['source_hash'] == protocol['export']['source_hash'] == protocol['fit']['source_hash'] == '7042b0d3e62ca3e4e19562c65fe11f161a771673ddff52e6c7587f9413e0eb2a'
    assert all(state[k] == fitted[k] for k in ('plan', 'program', 'bake'))
    snapshot(state_path, 'fitted_state.json')
    cues = read(Path(protocol['export']['files']['cues_json']))
    assert cues['source_hash'] == state['source_hash'] and abs(cues['duration'] - 179/30) < 1e-6
    assert [(c['frame'], c['name'], c['value']) for c in cues['cues']] == [
        (c['frame'], c['name'], c['value']) for c in baseline['program']['markers']]
    artifacts.extend(Path(p) for p in protocol['export']['files'].values() if Path(p).is_file())

    first = read(out / 'protocol_r1/report.json')
    assert first['status'] == 'passed' and first['implementation_hash'] == old_hash
    assert first['controls']['head_drop'] == .12
    for run in ('protocol_r1', 'protocol_r2', 'protocol_r3'):
        states = list((out / run / 'state').glob('*.json')); assert len(states) == 1
        saved = read(states[0]); assert saved['implementation_hash'] == old_hash
        if run != 'protocol_r1':
            failed = read(out / run / 'failure.json')
            assert failed['implementation_hash'] == old_hash and failed['fitter_preserved_plan']
            assert 'additional floor penetration' in failed['error']
            assert saved['plan'] == read(out / run / 'lying/authored/plan.json')
        else:
            assert saved['plan'] == read(out / run / 'lying/fitted/plan.json')
        snapshot(states[0], run + '_state.json')
    assert (out / 'helper_revisions/build_supported_rest_r1.py').is_file()
    diagnosis = read(out / 'diagnosis_r1/report.json')
    assert diagnosis['implementation_hash'] == IMPLEMENTATION_HASH and diagnosis['is_error'] and diagnosis['plan_preserved']
    assert all(term in diagnosis['error'][0] for term in ('frame 153', '5.100000s', 'vertex 374', '0.005308', '0.002000'))
    diagnosis_state = out / 'diagnosis_r1/state' / (diagnosis['session_id'] + '.json')
    assert read(diagnosis_state)['plan'] == read(out / 'protocol_r3/lying/authored/plan.json')
    snapshot(diagnosis_state, 'diagnosis_state.json')

    assert len(rendered['cases']) == 1 and rendered['cases'][0]['variant'] == 'fitted'
    assert len(comparison['cases']) == 2 and [c['variant'] for c in comparison['cases']] == ['baseline', 'fitted']
    assert comparison['cases'][1] == rendered['cases'][0]
    reused = comparison['cases'][0]
    assert reused['reused'] and reused['reused_source_bake_exact'] and reused['source_implementation_hash'] == old_hash
    videos = []
    for case in comparison['cases']:
        result = read(Path(case['result_file']))
        assert case['result'] == {k: v for k, v in result.items() if k != 'ground'}
        render_source = Path(result['source'])
        assert read(render_source / 'bake.json') == variants[case['variant']]['bake']
        assert result['status'] == 'passed' and result['repeat_exact']
        assert result['max_world_error'] < .00002053 and result['preview_world_error'] < .00002053
        assert result['max_rotation_error_deg'] < .000243061 and result['source_asset'] == source_asset
        assert result['source_meshes'] == ['Mannequin'] and result['source_fps'] == 30 and result['source_frames'] == 180
        ground = result['ground']
        assert ground['vertex_count'] == 8546 and [s['frame'] for s in ground['samples']] == [k/2 for k in range(359)]
        clearance = min(s['minimum_y'] - ground['ground_y'] for s in ground['samples'])
        assert clearance == result['minimum_skin_clearance'] and clearance > .0075
        if case['variant'] == 'fitted':
            assert ground == fit['ground_after'] and clearance == protocol['fit']['minimum_ground_clearance']
        job_folder = Path(case['blend']).parent; job = read(job_folder / 'job.json')
        assert job['status'] == 'complete' and job['exit_code'] == 0
        for artifact in job['artifacts']:
            assert sha(Path(artifact['path'])) == artifact['sha256']; artifacts.append(Path(artifact['path']))
        artifacts.extend([job_folder / 'job.json', job_folder / 'blender.log'])
        assert result['video_fps'] == 60 and result['video_frames'] == 359
        assert result['render']['frames'] == list(range(359)) and set(result['render']['views']) == {'right', 'three_quarter'}
        assert len(result['render']['videos']) == 2
        for video in result['render']['videos']:
            path = Path(video)
            probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                                    'stream=nb_read_frames,r_frame_rate,width,height,duration', '-of', 'json', str(path)],
                                   capture_output=True, text=True, check=True, timeout=60)
            stream = json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames']) == 359 and stream['r_frame_rate'] == '60/1'
            assert stream['width'] == stream['height'] == 512
            decode = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                                    capture_output=True, text=True, check=True, timeout=60)
            assert not decode.stderr.strip(), decode.stderr
            videos.append(dict(variant=case['variant'], reused=bool(case.get('reused')), path=str(path),
                               sha256=sha(path), stream=stream, complete_decode=True))
            artifacts.append(path)
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos, scope='Complete video decode/timing integrity only.'))
    visual = read(out / 'self_inspection/receipt.json'); selection = read(out / 'selection.json')
    for receipt in (visual, selection):
        assert receipt['implementation_hash'] == IMPLEMENTATION_HASH and not receipt['aaa_accepted'] and not receipt['release_accepted']
        assert not receipt['independent_critic_round'] and receipt['independent_rounds_already_used'] == 3
    index = read(out / 'self_inspection/sheets.json'); sheets = {s['path']: s for s in index['sheets']}
    assert visual['sheets_inspected'] == len(visual['inspected_sheets']) == len(sheets) == 30
    assert index['frame_instances'] == visual['frame_instances'] == 476
    assert index['frame_range'] == visual['frame_range'] == [240, 358]
    assert index['views'] == visual['views'] == ['right', 'three_quarter'] and index['fps'] == visual['preview_fps'] == 60
    for entry in visual['inspected_sheets']:
        original = sheets[entry['path']]
        assert sha(Path(entry['path'])) == entry['sha256'] == original['sha256']
        assert entry['frames'] == original['frames'] and entry['frame_instances'] == len(original['entries'])
        artifacts.extend(Path(frame['source']) for frame in original['entries'])
    for view in visual['views']:
        assert sorted(f for s in sheets.values() if s['view'] == view for f in s['frames']) == list(range(240, 359))
    assert selection['selected'] == {'lying': 'protocol_r4/lying/fitted'}
    assert selection['selected_render_job'] == '8b4c3ce7cb64453d8911b88064d2a8d6'
    for relative in ('docs/QUALITY_UPGRADE_REPORT.md', 'assets/docs/motion_authoring.md', 'server/animation_mcp/surface_support.py',
                     'scripts/verify_wheel.py', 'scripts/test_surface_ground_guard.py', 'scripts/build_supported_rest.py',
                     'scripts/diagnose_saved_supports.py', 'scripts/measure_supported_rest.py', 'scripts/render_body_skin.py',
                     'scripts/render_aim_workflows.py', 'scripts/assemble_blend_inspection.py',
                     'scripts/record_supported_rest_validation.py', 'scripts/verify_joint_motion_protocol.py'):
        snapshot(root / relative, relative)
    for path, data in snapshots.items():
        preserve(path, data); artifacts.append(path)
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    assert all(p.is_file() and p.is_relative_to(root) for p in artifacts)
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
                  implementation_hash=IMPLEMENTATION_HASH, python_tests=247, new_regression_tests=new_tests,
                  tool_count=78, packaged_source_files=80, package=package, source_asset=source_asset,
                  public_mcp=dict(fresh_process=True, actual_skin_fitting=True, body_and_limbs=True,
                                  invalid_edit_preserved=True, restart_restored=True, source_bake_exact=True),
                  canonical_measurements=measured, root_readback=fit['root_movement'], skin_supports=protocol['fit']['regions'],
                  whole_skin_clearance=protocol['fit']['minimum_ground_clearance'], failed_edit_diagnostic=diagnosis,
                  helper_versions=dict(protocol_r1='helper_revisions/build_supported_rest_r1.py',
                                       protocol_r2='helper_revisions/build_supported_rest_r1.py',
                                       protocol_r3='checkpoint_snapshots/scripts/build_supported_rest.py',
                                       protocol_r4='checkpoint_snapshots/scripts/build_supported_rest.py'),
                  native_scope='No new Studio playback. Existing R6/R15 support remains covered by tests and the isolated wheel. This skin helper requires the imported measured articulated chains.',
                  new_render_jobs=1, new_videos=2, reused_videos=2, complete_videos=4, selection=selection, visual=visual,
                  codex_connection='Not re-probed here; previous body_skin probe reported an older connection requiring reconnect.',
                  prior_checkpoints=[dict(checkpoint='body_skin', artifact_hashes_verified=659, manifest_sha256=sha(previous_path))],
                  aaa_accepted=False, release_accepted=False, next_quality_work=selection['next_quality_work'],
                  artifacts=[dict(path=str(p.relative_to(root)), sha256=sha(p), size=p.stat().st_size) for p in artifacts])
    preserve(destination, json_bytes(record))
    assert read(destination) == json.loads(json_bytes(record))
    assert all(sha(root / a['path']) == a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'], tests=247, artifacts=len(artifacts), new_videos=2, reused_videos=2,
                          previous_artifacts_verified=659, aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
