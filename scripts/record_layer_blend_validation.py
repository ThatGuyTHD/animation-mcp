"""Bind editable weighted-layer evidence without granting artistic acceptance."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from record_surface_support_validation import read, sha, preserve, json_bytes


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/layer_blending'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH == 'cb0dd8d292e40adc1965a6c868fe55e04c7442c54a3605b57f78e7fc6a0fee16'
    reports = {name: read(out / name / 'report.json') for name in ('protocol_r1', 'native_r1', 'render_r1')}
    for report in reports.values():
        assert report['status'] == 'passed' and report['implementation_hash'] == IMPLEMENTATION_HASH
    artifacts = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts]
    snapshots = {}

    def snapshot(path, relative):
        snapshots[out / 'checkpoint_snapshots' / relative] = path.read_bytes()

    package = read(out / 'package/report.json')
    wheel = Path(package['wheel'])
    assert package['status'] == 'passed' and package['tool_count'] == 78 and package['source_files_compared'] == 80
    assert sha(wheel) == package['sha256'] == 'cdb8f8c8faa7fc3ad8b64402bd55b9a05b80e09835497880d55c4f89d9edb055'
    assert wheel.stat().st_size == package['size_bytes'] == 303264
    artifacts.append(wheel)
    suite = (out / 'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 218 tests', suite) and suite.strip().endswith('OK')
    test_source = (root / 'scripts/test_layer_blending.py').read_text(encoding='utf-8')
    new_tests = re.findall(r'def (test_\w+)\(', test_source)
    assert len(new_tests) == 8 and all(name in suite for name in new_tests)

    protocol = reports['protocol_r1']
    for key in ('restart_restored', 'source_bake_exactly_reproduced', 'settings_preserved',
                'invalid_edit_preserved', 'markers_and_gameplay_root_retained'):
        assert protocol[key]
    source_plan = Path(protocol['source']['plan'])
    assert sha(source_plan) == protocol['source']['sha256']
    source_asset = protocol['source_asset']
    assert sha(Path(source_asset['path'])) == source_asset['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    variants = {v: {k: read(out / 'protocol_r1/cast' / v / (k + '.json'))
                    for k in ('rig', 'plan', 'program', 'bake')} for v in ('baseline', 'authored', 'fitted')}
    baseline, fitted = variants['baseline'], variants['fitted']
    assert baseline['bake'] == read(source_plan.parent / 'bake.json')
    controls = read(out / 'protocol_r1/controls.json')
    layer = fitted['plan']['pose_layers'][-1]
    assert layer == {('id' if k == 'layer_id' else k): protocol['editable_layer'][k]
                     for k in ('layer_id', 'keys', 'mode', 'weight', 'weight_keys')}
    assert layer['mode'] == controls['mode'] == 'override' and layer['weight'] == controls['weight'] == 1
    assert layer['keys'] == controls['keys'] and len(layer['keys']) == 6
    assert layer['weight_keys'] == controls['weight_keys'] and len(layer['weight_keys']) == 6
    measured = read(out / 'measurements.json')
    assert measured['status'] == 'measured' and measured['implementation_hash'] == IMPLEMENTATION_HASH
    for name, data in variants.items():
        assert data['rig'] == baseline['rig']
        for k in ('markers', 'gameplay_root'):
            assert data['program'][k] == baseline['program'][k]
        channels = {'visual_root': data['bake']['root_pos'],
                    **{j: data['bake']['world_pos'][j] for j in ('pelvis', 'spine_03', 'hand_l')}}
        for joint, positions in channels.items():
            values = [K.vdot(p, measured['direction']) for p in positions]
            metric = measured['variants'][name][joint]
            assert metric['at_release'] == values[650] and metric['at_666'] == values[666]
            assert metric['backward_distance_by_680'] == values[650] - min(values[650:681])
            assert metric['maximum_forward_frame'] == max(range(636, 681), key=lambda f: values[f])
            assert metric['samples'] == [dict(frame=f, time=f / 120, projection=values[f]) for f in range(636, 731)]
        if name != 'baseline':
            for window in measured['unchanged_windows'][name]:
                first, last = window['first'], window['last']
                assert (first, last) in ((0, 650), (730, 750))
                assert window['max_joint_position_difference'] == window['max_root_difference'] == 0
                assert data['bake']['root_pos'][first:last+1] == baseline['bake']['root_pos'][first:last+1]
                for j in data['bake']['joints']:
                    assert data['bake']['world_pos'][j][first:last+1] == baseline['bake']['world_pos'][j][first:last+1]
    fit = fitted['plan']['metadata']['surface_support_fit']
    assert fit['iterations'] == protocol['fit']['iterations'] == 0
    assert fit['maximum_applied_adjustment'] == protocol['fit']['maximum_applied_adjustment'] == 0
    assert fit['tolerance'] == .001 and fit['history'][-1]['regions'] == protocol['fit']['regions']
    assert set(protocol['fit']['regions']) == {'l', 'r', 'l_cast', 'r_cast'}
    for name, region in fit['after']['regions'].items():
        metric = protocol['fit']['regions'][name]
        assert len(region['samples']) == metric['samples'] and metric['max_error'] < .001
        distances = [s['minimum_distance'] for s in region['samples']]
        assert min(distances) == metric['minimum_distance'] and max(distances) == metric['maximum_distance']
        for sample in region['samples']:
            witness = sample['witness']
            assert sum(witness['weights'].get(j, 0) for j in region['joints']) >= region['min_weight']
            signed = K.vdot(K.vsub(witness['position'], region['plane_point']), region['plane_normal'])
            assert abs(signed - sample['minimum_distance']) < .000002
    state_path = out / 'protocol_r1/state' / (protocol['session_id'] + '.json')
    state = read(state_path)
    assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == protocol['revision'] == 4
    assert state['source_hash'] == protocol['export']['source_hash'] == protocol['fit']['source_hash']
    assert state['plan'] == fitted['plan'] and state['bake'] == fitted['bake']
    snapshot(state_path, 'cast_state.json')
    cues = read(Path(protocol['export']['files']['cues_json']))
    assert cues['source_hash'] == state['source_hash'] and cues['duration'] == 6.25
    assert [(c['frame'], c['name'], c['value']) for c in cues['cues']] == [
        (c['frame'], c['name'], c['value']) for c in baseline['program']['markers']]

    native = reports['native_r1']
    assert native['studio_id'] == '8628ee46-f98d-43dc-8f24-93ec91b58894'
    assert {c['label'] for c in native['cases']} == {'R6', 'R15'}
    for case in native['cases']:
        label = case['label']; comparison = native['comparison'][label]
        assert comparison['samples'] == (204 if label == 'R6' else 510) and comparison['landmark_samples'] == 68
        assert comparison['max_joint_error'] < .000084 and comparison['max_landmark_error'] < .000129
        assert len(case['diagnostics']) == 1 and not case['missing_markers']
        diagnostic = case['diagnostics'][0]
        assert diagnostic['status'] == 'passed' and not diagnostic['failed_frames'] and not diagnostic['unreachable_frames']
        assert diagnostic['full_strength_frames'] == 85 and diagnostic['transition_frames'] == 24
        receipt = read(Path(case['receipt']))
        assert receipt['status'] == 'complete' and receipt['native_ended'] and not receipt['missing_markers']
        assert receipt['markers'] == case['markers']
        assert receipt['source_hash'] == case['export']['source_hash'] == case['layer']['source_hash']
        assert receipt['visual_review'] == 'not_reviewed' and not receipt['video']
        final_events = [(m['name'], m['value']) for m in receipt['markers'] if abs(m['animation_time'] - 1.8) < 1e-6]
        assert final_events.count(('VFX', 'dust')) == 2 and ('Footstep', 'left') in final_events
        state_path = out / 'native_r1/state' / (case['session_id'] + '.json')
        state = read(state_path)
        assert state['source_hash'] == receipt['source_hash'] and state['implementation_hash'] == IMPLEMENTATION_HASH
        assert state['plan'] == read(out / 'native_r1' / label / 'plan.json')
        assert state['plan']['pose_layers'][0]['mode'] == 'override'
        assert state['plan']['pose_layers'][0]['weight'] == .8
        snapshot(state_path, label + '_state.json')
        artifacts.append(Path(case['receipt']))
        artifacts.extend(Path(p) for p in case['export']['files'].values() if Path(p).is_file())
    cleanup = read(out / 'native_cleanup.json')
    assert cleanup['studio_id'] == native['studio_id'] and cleanup['state'] == 'Edit'
    assert cleanup['previewClones'] == 0 and cleanup['labPresent'] and cleanup['placeId'] == 126793210818305

    videos = []; clearances = []
    cases = reports['render_r1']['cases']
    assert len(cases) == 2 and {c['variant'] for c in cases} == {'baseline', 'fitted'}
    for case in cases:
        result = read(Path(case['result_file']))
        assert case['result'] == {k: v for k, v in result.items() if k != 'ground'}
        assert result['status'] == 'passed' and result['repeat_exact']
        assert result['max_world_error'] < .000016 and result['preview_world_error'] < .000016
        assert result['max_rotation_error_deg'] < .0005 and result['source_asset'] == source_asset
        assert result['source_meshes'] == ['Mannequin'] and result['source_fps'] == 120 and result['source_frames'] == 751
        ground = result['ground']
        assert ground['vertex_count'] == 8546 and [s['frame'] for s in ground['samples']] == [k / 2 for k in range(1501)]
        clearance = min(s['minimum_y'] - ground['ground_y'] for s in ground['samples'])
        assert clearance == result['minimum_skin_clearance'] == protocol['fit']['minimum_ground_clearance']
        clearances.append(clearance)
        job_folder = Path(case['blend']).parent
        job = read(job_folder / 'job.json')
        assert job['status'] == 'complete' and job['exit_code'] == 0
        for artifact in job['artifacts']:
            assert sha(Path(artifact['path'])) == artifact['sha256']
            artifacts.append(Path(artifact['path']))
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
    assert len(videos) == 6 and len(set(clearances)) == 1
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos, scope='Complete video decode/timing integrity only.'))

    visual = read(out / 'self_inspection/receipt.json'); selection = read(out / 'selection.json')
    for receipt in (visual, selection):
        assert receipt['implementation_hash'] == IMPLEMENTATION_HASH and not receipt['aaa_accepted'] and not receipt['release_accepted']
    assert not visual['independent_critic_round'] and visual['independent_rounds_already_used'] == 3
    assert visual['sheets_inspected'] == len(visual['inspected_sheets']) == 27 and visual['frame_instances'] == 420
    index = read(out / 'self_inspection/sheets.json')
    sheets = {s['path']: s for s in index['sheets']}
    assert index['frame_instances'] == 420 and len(sheets) == 27
    for entry in visual['inspected_sheets']:
        original = sheets[entry['path']]
        assert sha(Path(entry['path'])) == entry['sha256'] == original['sha256']
        assert entry['frames'] == original['frames'] and entry['frame_instances'] == len(original['entries'])
        assert entry['frames'] == list(range(entry['frames'][0], entry['frames'][-1] + 1))
        artifacts.extend(Path(frame['source']) for frame in original['entries'])
    for view in visual['views']:
        assert sorted(f for s in sheets.values() if s['view'] == view for f in s['frames']) == list(range(306, 376))
    assert selection['selected'] == {'cast': 'protocol_r1/cast/fitted'}
    assert selection['selected_render_job'] == next(c['job_id'] for c in cases if c['variant'] == 'fitted')
    prior_path = root / 'exports/quality_upgrade/aiming/validation.json'
    previous = read(prior_path)
    assert len(previous['artifacts']) == 1344
    for artifact in previous['artifacts']:
        assert sha(root / artifact['path']) == artifact['sha256'], artifact['path']
    artifacts.append(prior_path)
    for relative in ('docs/QUALITY_UPGRADE_REPORT.md', 'assets/docs/motion_authoring.md',
                     'scripts/verify_wheel.py', 'scripts/test_layer_blending.py',
                     'scripts/build_weighted_follow_through.py', 'scripts/verify_layer_blends_native.py',
                     'scripts/render_blended_layers.py', 'scripts/measure_layer_blends.py',
                     'scripts/assemble_blend_inspection.py', 'scripts/record_layer_blend_validation.py'):
        snapshot(root / relative, relative)
    for path, data in snapshots.items():
        preserve(path, data)
        artifacts.append(path)
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    for path in artifacts:
        assert path.is_file() and path.is_relative_to(root), path
    summary = {v: {j: {k: n for k, n in m.items() if k != 'samples'} for j, m in data.items()}
               for v, data in measured['variants'].items()}
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
                  implementation_hash=IMPLEMENTATION_HASH, python_tests=218, new_regression_tests=new_tests,
                  tool_count=78, packaged_source_files=80, package=package, source_asset=source_asset,
                  public_mcp=dict(fresh_process=True, editable_replacement=True, settings_preserved=True,
                                  invalid_edit_preserved=True, restart_restored=True, source_bake_exactly_reproduced=True),
                  follow_through_measurements=summary, unchanged_windows=measured['unchanged_windows'],
                  skin_supports=protocol['fit']['regions'], whole_skin_clearance=clearances[0],
                  native_transport=native['comparison'], native_studio=native['studio_id'], native_cleanup=cleanup,
                  render_jobs=2, complete_videos=6, selection=selection, visual=visual,
                  prior_checkpoints=[dict(checkpoint='aiming', artifact_hashes_verified=1344, manifest_sha256=sha(prior_path))],
                  aaa_accepted=False, release_accepted=False,
                  next_quality_work=selection['next_quality_work'],
                  artifacts=[dict(path=str(p.relative_to(root)), sha256=sha(p), size=p.stat().st_size) for p in artifacts])
    preserve(destination, json_bytes(record))
    loaded = read(destination)
    assert loaded == json.loads(json_bytes(record))
    assert all(sha(root / a['path']) == a['sha256'] for a in loaded['artifacts'])
    print(json.dumps(dict(status=record['status'], tests=218, artifacts=len(artifacts), complete_videos=6,
                          native_rigs=list(native['comparison']), previous_artifacts_verified=1344,
                          aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
