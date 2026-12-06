"""Bind body/limb skin fitting evidence without granting artistic acceptance."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.surface_support import root_fit_movement
from measure_body_skin import measure
from record_surface_support_validation import read, sha, preserve, json_bytes, check_regions


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/body_skin'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH == 'a319d2cae8f711b1cd0b1ddef2240cbc21e231ded714956fd4bcf356c5bf24da'
    protocol = read(out / 'protocol_r2/report.json')
    rendered = read(out / 'render_r1/report.json')
    for report in (protocol, rendered):
        assert report['status'] == 'passed' and report['implementation_hash'] == IMPLEMENTATION_HASH
    artifacts = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts]
    snapshots = {}

    def snapshot(path, relative):
        snapshots[out / 'checkpoint_snapshots' / relative] = path.read_bytes()

    previous_path = root / 'exports/quality_upgrade/world_layers/validation.json'
    previous = read(previous_path)
    assert len(previous['artifacts']) == 522
    for artifact in previous['artifacts']:
        assert sha(root / artifact['path']) == artifact['sha256'], artifact['path']
    artifacts.append(previous_path)
    package = read(out / 'package_r2/report.json'); wheel = Path(package['wheel'])
    assert package['status'] == 'passed' and package['tool_count'] == 78 and package['source_files_compared'] == 80
    assert sha(wheel) == package['sha256'] == 'acbd9b66cbf7fb61e665c858777edc5796f18994727c579d01cea2920bfc2ce1'
    assert wheel.stat().st_size == package['size_bytes'] == 308015
    artifacts.append(wheel)
    first_package = read(out / 'package/report.json'); first_wheel = Path(first_package['wheel'])
    assert sha(first_wheel) == first_package['sha256']; artifacts.append(first_wheel)
    suite = (out / 'full_suite_r2.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 241 tests', suite) and suite.strip().endswith('OK')
    new_tests = re.findall(r'def (test_\w+)\(', (root / 'scripts/test_body_skin_support.py').read_text(encoding='utf-8'))
    assert len(new_tests) == 8 and all(name in suite for name in new_tests)

    for key in ('source_bake_exact', 'invalid_edit_preserved', 'authored_poses_retained',
                'markers_and_gameplay_root_retained', 'restart_restored'):
        assert protocol[key], key
    source_plan = Path(protocol['source']['plan'])
    assert sha(source_plan) == protocol['source']['sha256']
    source_asset = protocol['source_asset']
    assert sha(Path(source_asset['path'])) == source_asset['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    variants = {v: {k: read(out / 'protocol_r2/lying' / v / (k + '.json')) for k in ('rig', 'plan', 'program', 'bake')}
                for v in ('baseline', 'guided', 'fitted')}
    baseline, guided, fitted = (variants[v] for v in ('baseline', 'guided', 'fitted'))
    for key in ('rig', 'bake'):
        path = source_plan.parent / (key + '.json')
        assert baseline[key] == read(path); artifacts.append(path)
    assert baseline['plan'] == read(source_plan); artifacts.append(source_plan)
    controls = read(out / 'protocol_r2/controls.json')
    assert controls == protocol['controls'] and read(out / 'protocol_r2/supports.json') == protocol['supports']
    assert controls['body_start'] == 4 and controls['body_fade'] == .5
    assert controls['hand_start'] == 3.8 and controls['hand_fade'] == .2
    measured = read(out / 'measurements.json')
    assert measured == measure(out / 'protocol_r2')
    assert measured['frames'] == 180 and measured['fps'] == 30
    assert measured['horizontal_root_exact'] and measured['root_exact_before_body']
    assert measured['positions_exact_before_hand'] == 0
    assert .0322607 < measured['source_root_max_change'] == measured['guided_root_max_change'] < .0322608
    for data in variants.values():
        assert data['rig'] == baseline['rig']
        for channel in ('beats', 'root_motion', 'gameplay_root_keys', 'markers', 'pose_layers'):
            assert data['plan'][channel] == baseline['plan'][channel], channel
        for channel in ('markers', 'gameplay_root'):
            assert data['program'][channel] == baseline['program'][channel]
    assert fitted['plan']['constraints'] == guided['plan']['constraints']
    assert fitted['plan']['constraints'][:len(baseline['plan']['constraints'])] == baseline['plan']['constraints']
    assert fitted['plan']['metadata']['surface_support_source'] == guided['plan']
    assert len(fitted['bake']['diagnostics']) == 4 and all(d['status'] == 'passed' for d in fitted['bake']['diagnostics'])
    fit = fitted['plan']['metadata']['surface_support_fit']
    assert fit['supports'] == protocol['supports'] and fit['iterations'] == protocol['fit']['iterations'] == 6
    assert fit['tolerance'] == .002 and fit['max_adjustment'] == .1 and fit['subsamples'] == 2
    assert fit['root_movement'] == protocol['fit']['root_movement']
    assert fit['root_movement']['measurement_tolerance'] == 2e-5
    assert .03225 < fit['root_movement']['maximum_displacement'] < .03227
    canonical_root = root_fit_movement(fit['resolved'], guided['bake']['root_pos'], fitted['bake']['root_pos'], .1)
    assert canonical_root['maximum_displacement'] == measured['guided_root_max_change']
    guide_names = {s['target_object'] for s in fit['resolved'].values()}
    for name, obj in fitted['plan']['objects'].items():
        if name not in guide_names:
            assert obj == guided['plan']['objects'][name]
    max_guide = max(K.vdist(a['position'], b['position'])
                    for name in guide_names
                    for a, b in zip(guided['plan']['objects'][name]['keys'], fitted['plan']['objects'][name]['keys']))
    assert abs(max_guide - fit['maximum_applied_adjustment']) < 1e-12
    assert .04364 < max_guide < .04365
    assert fit['history'][-1]['regions'] == protocol['fit']['regions']
    assert set(fit['resolved']) == {'back', 'left_arm', 'right_arm'}
    check_regions(fit['after'])
    for name, spec in fit['resolved'].items():
        start, active_start, vertices = (135, 120, 247) if name == 'back' else (120, 114, 210)
        assert (spec['start_frame'], spec['end_frame'], spec['active_start'], spec['active_end']) == (start, 179, active_start, 179)
        region = fit['after']['regions'][name]; metric = protocol['fit']['regions'][name]
        assert region['eligible_vertices'] == metric['eligible_vertices'] == vertices
        assert [s['frame'] for s in region['samples']] == [start + k / 2 for k in range((179-start)*2+1)]
        assert region['sample_count'] == metric['samples'] and metric['max_error'] < .002
        distances = [s['minimum_distance'] for s in region['samples']]
        assert min(distances) == metric['minimum_distance'] and max(distances) == metric['maximum_distance']
    assert fit['resolved']['back']['constraint_kind'] == 'root_position' and fit['resolved']['back']['position_axes'] == ['y']
    assert all(d['status'] == 'passed' for d in fit['diagnostics'])
    state_path = out / 'protocol_r2/state' / (protocol['session_id'] + '.json')
    state = read(state_path)
    assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == protocol['revision'] == 3
    assert state['source_hash'] == protocol['export']['source_hash'] == protocol['fit']['source_hash']
    assert all(state[k] == fitted[k] for k in ('plan', 'program', 'bake'))
    snapshot(state_path, 'fitted_state.json')
    cues = read(Path(protocol['export']['files']['cues_json']))
    assert cues['source_hash'] == state['source_hash'] and abs(cues['duration'] - 179/30) < 1e-6
    assert [(c['frame'], c['name'], c['value']) for c in cues['cues']] == [
        (c['frame'], c['name'], c['value']) for c in baseline['program']['markers']]

    probe = read(out / 'probe_r1/report.json')
    assert probe['source_bake_exact'] and probe['source_asset'] == source_asset
    assert probe['implementation_hash'] == previous['implementation_hash']
    check_regions(probe['measurement'])
    failed = read(out / 'protocol_r1/failure.json')
    rounding = read(out / 'diagnosis_r1/root_deltas.json')
    assert failed['plan_preserved'] and failed['implementation_hash'] == rounding['implementation_hash'] != IMPLEMENTATION_HASH
    assert len(rounding['violations']) == 1 and rounding['violations'][0]['frame'] == 130
    violation = rounding['violations'][0]
    assert violation['allowed_axes'] == ['y'] and abs(violation['delta'][2] - 1e-5) < 1e-12
    assert root_fit_movement(rounding['specs'], rounding['before'], rounding['after'], .1,
                             measurement_tolerance=2e-5)['maximum_displacement'] < .1
    for attempt in ('probe_r1', 'protocol_r1', 'diagnosis_r1'):
        for path in (out / attempt / 'state').glob('*.json'):
            if attempt == 'protocol_r1':
                assert read(path)['plan'] == read(out / attempt / 'lying/guided/plan.json')
            snapshot(path, attempt + '_' + path.name)

    videos = []
    assert len(rendered['cases']) == 2 and {c['variant'] for c in rendered['cases']} == {'baseline', 'fitted'}
    for case in rendered['cases']:
        result = read(Path(case['result_file']))
        assert case['result'] == {k: v for k, v in result.items() if k != 'ground'}
        assert Path(result['source']).resolve() == (out / 'protocol_r2/lying' / case['variant']).resolve()
        assert result['status'] == 'passed' and result['repeat_exact']
        assert result['max_world_error'] < .00002053 and result['preview_world_error'] < .00002053
        assert result['max_rotation_error_deg'] < .000179 and result['source_asset'] == source_asset
        assert result['source_meshes'] == ['Mannequin'] and result['source_fps'] == 30 and result['source_frames'] == 180
        ground = result['ground']
        assert ground['vertex_count'] == 8546 and [s['frame'] for s in ground['samples']] == [k/2 for k in range(359)]
        clearance = min(s['minimum_y'] - ground['ground_y'] for s in ground['samples'])
        assert clearance == result['minimum_skin_clearance'] and clearance > .0085
        if case['variant'] == 'fitted':
            assert clearance == protocol['fit']['minimum_ground_clearance']
            assert ground == fit['ground_after']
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
            probe_video = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                                          'stream=nb_read_frames,r_frame_rate,width,height,duration', '-of', 'json', str(path)],
                                         capture_output=True, text=True, check=True, timeout=60)
            stream = json.loads(probe_video.stdout)['streams'][0]
            assert int(stream['nb_read_frames']) == 359 and stream['r_frame_rate'] == '60/1'
            assert stream['width'] == stream['height'] == 512
            decode = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                                    capture_output=True, text=True, check=True, timeout=60)
            assert not decode.stderr.strip(), decode.stderr
            videos.append(dict(variant=case['variant'], path=str(path), sha256=sha(path), stream=stream, complete_decode=True))
            artifacts.append(path)
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos, scope='Complete video decode/timing integrity only.'))

    visual = read(out / 'self_inspection/receipt.json'); selection = read(out / 'selection.json')
    for receipt in (visual, selection):
        assert receipt['implementation_hash'] == IMPLEMENTATION_HASH and not receipt['aaa_accepted'] and not receipt['release_accepted']
        assert not receipt['independent_critic_round'] and receipt['independent_rounds_already_used'] == 3
    index = read(out / 'self_inspection/sheets.json'); sheets = {s['path']: s for s in index['sheets']}
    assert visual['sheets_inspected'] == len(visual['inspected_sheets']) == len(sheets) == 34
    assert index['frame_instances'] == visual['frame_instances'] == 524
    assert index['frame_range'] == visual['frame_range'] == [228, 358]
    assert index['views'] == visual['views'] == ['right', 'three_quarter'] and index['fps'] == visual['preview_fps'] == 60
    for entry in visual['inspected_sheets']:
        original = sheets[entry['path']]
        assert sha(Path(entry['path'])) == entry['sha256'] == original['sha256']
        assert entry['frames'] == original['frames'] and entry['frame_instances'] == len(original['entries'])
        artifacts.extend(Path(frame['source']) for frame in original['entries'])
    for view in visual['views']:
        assert sorted(f for s in sheets.values() if s['view'] == view for f in s['frames']) == list(range(228, 359))
    assert selection['selected'] == {'lying': 'protocol_r2/lying/fitted'}
    assert selection['selected_render_job'] == 'd3421ed711f349d3b4b6ff5c3df4fec8'
    live = read(out / 'live_connection.json')
    assert live['status'] == 'reconnect_required' and live['current_implementation_hash'] == IMPLEMENTATION_HASH
    assert live['available_animation_tools'] == 71 and not live['connected_catalog_has_fit_model_supports']
    assert not live['connected_pose_schema_has_stage'] and live['connected_state_implementation_hash'] != IMPLEMENTATION_HASH
    for relative in ('docs/QUALITY_UPGRADE_REPORT.md', 'assets/docs/motion_authoring.md', 'server/animation_mcp/surface_support.py',
                     'scripts/verify_wheel.py', 'scripts/test_body_skin_support.py', 'scripts/probe_body_skin_support.py',
                     'scripts/fit_lying_body_skin.py', 'scripts/diagnose_body_skin_fit.py', 'scripts/render_body_skin.py',
                     'scripts/render_aim_workflows.py', 'scripts/measure_body_skin.py', 'scripts/assemble_blend_inspection.py',
                     'scripts/record_body_skin_validation.py', 'scripts/verify_joint_motion_protocol.py'):
        snapshot(root / relative, relative)
    for path, data in snapshots.items():
        preserve(path, data); artifacts.append(path)
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    assert all(p.is_file() and p.is_relative_to(root) for p in artifacts)
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
                  implementation_hash=IMPLEMENTATION_HASH, python_tests=241, new_regression_tests=new_tests,
                  tool_count=78, packaged_source_files=80, package=package, source_asset=source_asset,
                  public_mcp=dict(fresh_process=True, actual_skin_fitting=True, body_and_limbs=True,
                                  invalid_edit_preserved=True, restart_restored=True, source_bake_exact=True),
                  canonical_measurements=measured, root_readback=fit['root_movement'], skin_supports=protocol['fit']['regions'],
                  whole_skin_clearance=protocol['fit']['minimum_ground_clearance'],
                  native_scope='No new Studio playback. R6/R15 body specifications and bounds verified in tests/wheel; part-only rigs have no mesh_source.',
                  failed_precision_attempt=dict(implementation_hash=rounding['implementation_hash'], preserved_plan=True, violation=violation),
                  new_render_jobs=2, complete_videos=4, selection=selection, visual=visual, codex_connection=live,
                  prior_checkpoints=[dict(checkpoint='world_layers', artifact_hashes_verified=522, manifest_sha256=sha(previous_path))],
                  aaa_accepted=False, release_accepted=False, next_quality_work=selection['next_quality_work'],
                  artifacts=[dict(path=str(p.relative_to(root)), sha256=sha(p), size=p.stat().st_size) for p in artifacts])
    preserve(destination, json_bytes(record))
    assert read(destination) == json.loads(json_bytes(record))
    assert all(sha(root / a['path']) == a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'], tests=241, artifacts=len(artifacts), complete_videos=4,
                          previous_artifacts_verified=522, codex_connection=live['status'], aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
