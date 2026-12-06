"""Bind world-directed layer evidence without granting artistic acceptance."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from measure_world_follow_through import measure
from record_surface_support_validation import read, sha, preserve, json_bytes, check_regions


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/world_layers'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH == '31e701d2f313eb8dcf0b052b5e9d6216710421ff7af9bb9c94bea823899d55a3'
    reports = {n: read(out / n / 'report.json') for n in ('protocol_r1', 'native_r2', 'render_r1')}
    assert all(r['status'] == 'passed' and r['implementation_hash'] == IMPLEMENTATION_HASH for r in reports.values())
    artifacts = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts]
    snapshots = {}

    def snapshot(path, relative):
        snapshots[out / 'checkpoint_snapshots' / relative] = path.read_bytes()

    previous_path = root / 'exports/quality_upgrade/body_axes/validation.json'
    previous = read(previous_path)
    assert len(previous['artifacts']) == 560
    for artifact in previous['artifacts']:
        assert sha(root / artifact['path']) == artifact['sha256'], artifact['path']
    artifacts.append(previous_path)
    package = read(out / 'package/report.json'); wheel = Path(package['wheel'])
    assert package['status'] == 'passed' and package['tool_count'] == 78 and package['source_files_compared'] == 80
    assert sha(wheel) == package['sha256'] == 'e370c2553d06e397034c6e08d787fe14a984fc6a3cf8b46194382f2086d3bb9a'
    assert wheel.stat().st_size == package['size_bytes'] == 306408
    artifacts.append(wheel)
    suite = (out / 'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 233 tests', suite) and suite.strip().endswith('OK')
    new_tests = re.findall(r'def (test_\w+)\(', (root / 'scripts/test_world_layers.py').read_text(encoding='utf-8'))
    assert len(new_tests) == 8 and all(name in suite for name in new_tests)

    protocol = reports['protocol_r1']
    for key in ('restart_restored', 'source_bake_exactly_reproduced', 'space_preserved',
                'invalid_edit_preserved', 'markers_and_gameplay_root_retained', 'visual_root_retained'):
        assert protocol[key], key
    source_plan = Path(protocol['source']['plan'])
    assert sha(source_plan) == protocol['source']['sha256']
    source_asset = protocol['source_asset']
    assert sha(Path(source_asset['path'])) == source_asset['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    variants = {v: {k: read(out / 'protocol_r1/cast' / v / (k + '.json')) for k in ('rig', 'plan', 'program', 'bake')}
                for v in ('baseline', 'authored', 'fitted')}
    baseline, fitted = variants['baseline'], variants['fitted']
    assert baseline['bake'] == read(source_plan.parent / 'bake.json')
    controls = read(out / 'protocol_r1/controls.json')
    assert len(controls['layers']) == len(protocol['editable_layers']) == 5
    for layer, summary in zip(controls['layers'], protocol['editable_layers']):
        assert layer['rotation_space'] == summary['rotation_space'] == 'world'
        assert layer['mode'] == summary['mode'] == 'additive'
        assert layer['layer_id'] == summary['layer_id']
    measured = read(out / 'measurements.json')
    assert measured == measure(out / 'protocol_r1')
    for name, data in variants.items():
        assert data['rig'] == baseline['rig'] and data['plan']['constraints'] == baseline['plan']['constraints']
        layers = data['plan']['pose_layers']
        if name == 'baseline':
            assert len(layers) == 3
        else:
            assert len(layers) == 8 and layers[:3] == baseline['plan']['pose_layers']
            for layer, control in zip(layers[3:], controls['layers']):
                assert layer == {('id' if k == 'layer_id' else k): v for k, v in control.items()}
        for channel in ('markers', 'gameplay_root'):
            assert data['program'][channel] == baseline['program'][channel]
        assert data['bake']['root_pos'] == baseline['bake']['root_pos']
        metric = measured['variants'][name]
        assert metric['max_root_change'] == max(metric['foot_position_change'].values()) == 0
        assert all(w['max_joint_position_change'] == 0 for w in metric['unchanged_windows'])
    chest = measured['variants']['fitted']['joints']['spine_03']
    assert 6 < chest['peak_added_forward_turn'] < 6.1 and chest['peak_added_forward_frame'] == 665
    assert measured['variants']['fitted'] == measured['variants']['authored']
    assert len(fitted['bake']['diagnostics']) == 6 and all(d['status'] == 'passed' for d in fitted['bake']['diagnostics'])
    fit = fitted['plan']['metadata']['surface_support_fit']
    assert fit['iterations'] == protocol['fit']['iterations'] == 0
    assert fit['maximum_applied_adjustment'] == protocol['fit']['maximum_applied_adjustment'] == 0
    assert fit['tolerance'] == .001 and fit['history'][-1]['regions'] == protocol['fit']['regions']
    assert set(protocol['fit']['regions']) == {'l', 'r', 'l_cast', 'r_cast'}
    check_regions(fit['after'])
    for name, region in fit['after']['regions'].items():
        metric = protocol['fit']['regions'][name]
        assert len(region['samples']) == metric['samples'] and metric['max_error'] < .001
        distances = [s['minimum_distance'] for s in region['samples']]
        assert min(distances) == metric['minimum_distance'] and max(distances) == metric['maximum_distance']
    state_path = out / 'protocol_r1/state' / (protocol['session_id'] + '.json')
    state = read(state_path)
    assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == protocol['revision'] == 8
    assert state['source_hash'] == protocol['export']['source_hash'] == protocol['fit']['source_hash']
    assert state['plan'] == fitted['plan'] and state['bake'] == fitted['bake']
    snapshot(state_path, 'cast_state.json')
    cues = read(Path(protocol['export']['files']['cues_json']))
    assert cues['source_hash'] == state['source_hash'] and cues['duration'] == 6.25
    assert [(c['frame'], c['name'], c['value']) for c in cues['cues']] == [
        (c['frame'], c['name'], c['value']) for c in baseline['program']['markers']]

    native = reports['native_r2']; receipts = {}
    assert native['studio_id'] == '8628ee46-f98d-43dc-8f24-93ec91b58894'
    assert {c['label'] for c in native['cases']} == {'R6', 'R15'}
    for case in native['cases']:
        label = case['label']; comparison = native['comparison'][label]
        assert comparison['samples'] == (198 if label == 'R6' else 495)
        assert comparison['landmark_samples'] == 66
        assert comparison['max_joint_error'] < .000126 and comparison['max_landmark_error'] < .000127
        assert case['visual_root_retained'] and case['gameplay_root_retained'] and not case['missing_markers']
        receipt = read(Path(case['receipt'])); receipts[label] = receipt
        assert receipt['status'] == 'complete' and receipt['native_ended'] and not receipt['missing_markers']
        assert receipt['markers'] == case['markers']
        assert receipt['source_hash'] == case['export']['source_hash'] == case['edit']['source_hash']
        assert receipt['visual_review'] == 'not_reviewed' and not receipt['video']
        final_events = [(m['name'], m['value']) for m in receipt['markers'] if abs(m['animation_time'] - 1.8) < 1e-6]
        assert final_events.count(('VFX', 'dust')) == 2 and ('Footstep', 'left') in final_events
        state_path = out / 'native_r2/state' / (case['session_id'] + '.json')
        state = read(state_path)
        assert state['source_hash'] == receipt['source_hash'] and state['implementation_hash'] == IMPLEMENTATION_HASH
        saved = read(out / 'native_r2' / label / 'layered/bake.json')
        original = read(out / 'native_r2' / label / 'baseline/bake.json')
        assert saved == state['bake'] and saved['root_pos'] == original['root_pos']
        assert state['plan'] == read(out / 'native_r2' / label / 'layered/plan.json')
        assert all(l['rotation_space'] == 'world' for l in state['plan']['pose_layers'])
        base_program = read(out / 'native_r2' / label / 'baseline/program.json')
        assert all(state['program'][c] == base_program[c] for c in ('markers', 'gameplay_root'))
        snapshot(state_path, label + '_state.json'); artifacts.append(Path(case['receipt']))
    assert compare(read(out / 'native_r2/payload.json'), receipts) == native['comparison']
    cleanup = read(out / 'native_cleanup.json')
    assert cleanup['studio_id'] == native['studio_id'] and cleanup['state'] == 'Edit'
    assert cleanup['previewClones'] == 0 and cleanup['labPresent'] and cleanup['placeId'] == 126793210818305

    render_comparison = read(out / 'render_comparison.json')
    assert render_comparison['implementation_hash'] == IMPLEMENTATION_HASH
    cases = render_comparison['cases']; videos = []
    assert {c['variant'] for c in cases} == {'baseline', 'fitted'} and len(cases) == 2
    assert reports['render_r1']['cases'] == [c for c in cases if c['variant'] == 'fitted']
    for case in cases:
        result = read(Path(case['result_file']))
        assert case['result'] == {k: v for k, v in result.items() if k != 'ground'}
        if case['variant'] == 'baseline':
            assert case['source_bake_exact_match'] and case['job_id'] == '2c9da4afd0614c5aa97a5fb730cc13a0'
            assert read(Path(result['source']) / 'bake.json') == baseline['bake']
        else:
            assert case['job_id'] == 'ed542f37357047cdafbcd06e6424947e'
        assert result['status'] == 'passed' and result['repeat_exact']
        assert result['max_world_error'] < .000016 and result['preview_world_error'] < .000016
        assert result['max_rotation_error_deg'] < .0005 and result['source_asset'] == source_asset
        assert result['source_meshes'] == ['Mannequin'] and result['source_fps'] == 120 and result['source_frames'] == 751
        ground = result['ground']
        assert ground['vertex_count'] == 8546 and [s['frame'] for s in ground['samples']] == [k / 2 for k in range(1501)]
        clearance = min(s['minimum_y'] - ground['ground_y'] for s in ground['samples'])
        assert clearance == result['minimum_skin_clearance'] == protocol['fit']['minimum_ground_clearance']
        job_folder = Path(case['blend']).parent; job = read(job_folder / 'job.json')
        assert job['status'] == 'complete' and job['exit_code'] == 0
        for artifact in job['artifacts']:
            assert sha(Path(artifact['path'])) == artifact['sha256']; artifacts.append(Path(artifact['path']))
        artifacts.extend([job_folder / 'job.json', job_folder / 'blender.log'])
        assert result['video_fps'] == 60 and result['video_frames'] == 376 and len(result['render']['videos']) == 3
        for video in result['render']['videos']:
            path = Path(video)
            probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                                    'stream=nb_read_frames,r_frame_rate,width,height,duration', '-of', 'json', str(path)],
                                   capture_output=True, text=True, check=True, timeout=60)
            stream = json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames']) == 376 and stream['r_frame_rate'] == '60/1'
            assert stream['width'] == stream['height'] == 512
            decode = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                                    capture_output=True, text=True, check=True, timeout=60)
            assert not decode.stderr.strip(), decode.stderr
            videos.append(dict(variant=case['variant'], path=str(path), sha256=sha(path), stream=stream, complete_decode=True))
            artifacts.append(path)
    assert len(videos) == 6
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos, scope='Complete video decode/timing integrity only.'))

    visual = read(out / 'self_inspection/receipt.json'); selection = read(out / 'selection.json')
    for receipt in (visual, selection):
        assert receipt['implementation_hash'] == IMPLEMENTATION_HASH and not receipt['aaa_accepted'] and not receipt['release_accepted']
        assert not receipt['independent_critic_round'] and receipt['independent_rounds_already_used'] == 3
    assert visual['sheets_inspected'] == len(visual['inspected_sheets']) == 24 and visual['frame_instances'] == 368
    index = read(out / 'self_inspection/sheets.json'); sheets = {s['path']: s for s in index['sheets']}
    assert index['frame_instances'] == 368 and len(sheets) == 24 and index['frame_range'] == [284, 375]
    assert index['views'] == visual['views'] == ['left', 'three_quarter'] and index['fps'] == visual['preview_fps'] == 60
    for entry in visual['inspected_sheets']:
        original = sheets[entry['path']]
        assert sha(Path(entry['path'])) == entry['sha256'] == original['sha256']
        assert entry['frames'] == original['frames'] and entry['frame_instances'] == len(original['entries'])
        artifacts.extend(Path(frame['source']) for frame in original['entries'])
    for view in visual['views']:
        assert sorted(f for s in sheets.values() if s['view'] == view for f in s['frames']) == list(range(284, 376))
    assert selection['selected'] == {'cast': 'protocol_r1/cast/fitted'}
    assert selection['selected_render_job'] == 'ed542f37357047cdafbcd06e6424947e'
    for relative in ('docs/QUALITY_UPGRADE_REPORT.md', 'assets/docs/motion_authoring.md',
                     'scripts/verify_wheel.py', 'scripts/test_world_layers.py', 'scripts/build_world_follow_through.py',
                     'scripts/verify_world_layers_native.py', 'scripts/render_blended_layers.py',
                     'scripts/measure_world_follow_through.py', 'scripts/assemble_blend_inspection.py',
                     'scripts/record_world_layers_validation.py'):
        snapshot(root / relative, relative)
    for path, data in snapshots.items():
        preserve(path, data); artifacts.append(path)
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    assert all(p.is_file() and p.is_relative_to(root) for p in artifacts)
    metrics = {v: {**m, 'joints': {j: {k: n for k, n in a.items() if k != 'samples'} for j, a in m['joints'].items()}}
               for v, m in measured['variants'].items()}
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
                  implementation_hash=IMPLEMENTATION_HASH, python_tests=233, new_regression_tests=new_tests,
                  tool_count=78, packaged_source_files=80, package=package, source_asset=source_asset,
                  public_mcp=dict(fresh_process=True, editable_world_layers=5, space_preserved=True,
                                  invalid_edit_preserved=True, restart_restored=True, source_bake_exactly_reproduced=True),
                  follow_through_measurements=metrics, skin_supports=protocol['fit']['regions'],
                  whole_skin_clearance=protocol['fit']['minimum_ground_clearance'],
                  native_transport=native['comparison'], native_studio=native['studio_id'], native_cleanup=cleanup,
                  new_render_jobs=1, reused_render_jobs=1, complete_videos=6, selection=selection, visual=visual,
                  prior_checkpoints=[dict(checkpoint='body_axes', artifact_hashes_verified=560, manifest_sha256=sha(previous_path))],
                  aaa_accepted=False, release_accepted=False, next_quality_work=selection['next_quality_work'],
                  artifacts=[dict(path=str(p.relative_to(root)), sha256=sha(p), size=p.stat().st_size) for p in artifacts])
    preserve(destination, json_bytes(record))
    assert read(destination) == json.loads(json_bytes(record))
    assert all(sha(root / a['path']) == a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'], tests=233, artifacts=len(artifacts), complete_videos=6,
                          native_rigs=list(native['comparison']), previous_artifacts_verified=560, aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
