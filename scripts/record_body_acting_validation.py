"""Bind editable body acting and its scoped technical and visual evidence."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import subprocess

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from record_surface_support_validation import read, sha, preserve, json_bytes, check_regions


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/body_acting'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH == 'a1676f3ef2bbd0e7121cda4799e968e0b1abe2226aad105721c34f35df7d65e5'
    names = ('protocol_r1', 'render_r1', 'draft_r1', 'blender_r1', 'reload_r1', 'native_r2')
    reports = {name: read(out / name / 'report.json') for name in names}
    for name, report in reports.items():
        assert report['implementation_hash'] == IMPLEMENTATION_HASH
        assert report['status'] == ('authored_fitted' if name == 'protocol_r1' else 'passed')
    protocol, rendered, draft, blender, reloaded, native = (reports[name] for name in names)
    package = read(out / 'package/report.json')
    wheel = Path(package['wheel'])
    assert package['status'] == 'passed' and package['tool_count'] == 78 and package['source_files_compared'] == 79
    assert sha(wheel) == package['sha256'] == '19cbfbde696e9cd175e7f31035468e78295be1c3a7718bbd2049c9f1584166d5'
    assert wheel.stat().st_size == package['size_bytes'] == 297651
    suite = (out / 'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 202 tests', suite) and suite.strip().endswith('OK')
    test_source = (root / 'scripts/test_contact_pose_layers.py').read_text(encoding='utf-8')
    new_tests = re.findall(r'def (test_\w+)\(', test_source)
    assert len(new_tests) == 8 and all(name in suite for name in new_tests)
    artifacts = [p for p in out.iterdir() if p.suffix in ('.txt', '.log') and not p.name.startswith('validation_')]
    artifacts.extend(out / name / 'report.json' for name in names)
    artifacts.extend(out / name for name in ('package/report.json', 'selection.json', 'motion_changes.json',
                                            'live_connection.json', 'native_cleanup.json'))
    artifacts.append(wheel)
    snapshots = {}

    def snapshot(path, relative):
        snapshots[out / 'checkpoint_snapshots' / relative] = path.read_bytes()

    source_asset = protocol['source_asset']
    assert sha(Path(source_asset['path'])) == source_asset['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    source_plan = Path(protocol['source_plan_file'])
    assert sha(source_plan) == protocol['source_plan_sha256']
    folder = out / 'protocol_r1'
    cases = {label: {name: read(folder / label / (name + '.json')) for name in ('rig', 'plan', 'program', 'bake')}
             for label in ('baseline', 'guided', 'authored', 'fitted')}
    baseline, guided, authored, fitted = (cases[label] for label in cases)
    original = read(source_plan)
    for key, value in original.items():
        if key != 'metadata':
            assert baseline['plan'][key] == value, key
    assert baseline['bake'] == read(source_plan.with_name('bake.json'))
    assert all(case['rig'] == baseline['rig'] for case in cases.values())
    layers = read(folder / 'layers.json')
    assert [layer['id'] for layer in layers['layers']] == ['landing_compression', 'cast_impulse', 'cast_gaze']
    assert [len(layer['keys']) for layer in layers['layers']] == [8, 9, 9]
    assert authored['plan']['pose_layers'] == fitted['plan']['pose_layers'] == layers['layers']
    assert baseline['plan']['beats'] == guided['plan']['beats'] == authored['plan']['beats'] == fitted['plan']['beats']
    assert guided['plan']['constraints'] == authored['plan']['constraints'] == fitted['plan']['constraints']
    assert len(fitted['plan']['constraints']) == 4
    assert fitted['bake']['root_pos'] == authored['bake']['root_pos']
    for case in cases.values():
        assert case['program']['gameplay_root'] == baseline['program']['gameplay_root']
        assert case['program']['markers'] == baseline['program']['markers']
        assert case['bake']['fps'] == 120 and case['bake']['frames'] == 751
    assert len(fitted['program']['pose_layers']) == 3
    fit = fitted['plan']['metadata']['surface_support_fit']
    assert fit['supports'] == protocol['supports']
    assert fit['iterations'] == 1 and fit['max_adjustment'] == .15 and fit['tolerance'] == .001 and fit['subsamples'] == 2
    maximum = 0.0
    for name, obj in fitted['plan']['objects'].items():
        original_keys = authored['plan']['objects'][name]['keys']
        assert len(obj['keys']) == len(original_keys) == 751
        for a, b in zip(original_keys, obj['keys']):
            assert a['time'] == b['time'] and b['ease'] == 'linear'
            assert K.q_angle_deg(a['quaternion'], b['quaternion']) < .000005
            maximum = max(maximum, math.dist(a['position'], b['position']))
    assert abs(maximum - fit['maximum_applied_adjustment']) < 1e-12 and .02008 < maximum < .02010
    check_regions(fit['after'])
    for measurement in protocol['measurements'].values():
        check_regions(measurement)
    region_metrics = {}
    for name, spec in fit['resolved'].items():
        cast = name.endswith('_cast')
        start, end, active_start, active_end = (558, 708, 540, 726) if cast else (320, 428, 308, 440)
        assert (spec['start_frame'], spec['end_frame'], spec['active_start'], spec['active_end']) == (start, end, active_start, active_end)
        region = fit['after']['regions'][name]
        assert region['sample_count'] == (end - start) * 2 + 1
        assert region['eligible_vertices'] == 105
        assert [sample['frame'] for sample in region['samples']] == [start + k / 2 for k in range(region['sample_count'])]
        public_region = protocol['measurements']['cast' if cast else 'landing']['regions'][name]
        assert region == public_region
        metrics = protocol['fit']['regions'][name]
        assert metrics['max_error'] < .001
        if spec['mode'] == 'contact':
            expected_vertex = {'l': 251, 'l_cast': 308, 'r_cast': 2048}[name]
            assert spec['track_vertex'] == dict(mesh='Mannequin', vertex=expected_vertex)
            anchor = spec['anchor_position']
            tangent = max(math.hypot(s['tracked_point'][0] - anchor[0], s['tracked_point'][2] - anchor[2]) for s in region['samples'])
            plane = max(abs(s['minimum_distance'] - .005) for s in region['samples'])
            assert abs(tangent - metrics['max_tangent_error']) < 1e-12
            assert abs(plane - metrics['max_plane_error']) < 1e-12
            assert tangent < (.00003 if cast else .000425) and plane < .000314
        else:
            assert region['minimum_distance'] > .004999
        region_metrics[name] = metrics
    for diagnostic in fit['diagnostics']:
        cast = diagnostic['id'].endswith('_cast')
        assert diagnostic['status'] == 'passed'
        assert diagnostic['full_strength_frames'] == (151 if cast else 109)
        assert diagnostic['transition_frames'] == (36 if cast else 24)
        assert not diagnostic['failed_frames'] and not diagnostic['unreachable_frames']
    ground = fit['ground_after']
    assert ground['vertex_count'] == 8546 and len(ground['samples']) == 1501
    assert [sample['frame'] for sample in ground['samples']] == [k / 2 for k in range(1501)]
    clearance = min(s['minimum_y'] - ground['ground_y'] for s in ground['samples'])
    assert clearance == protocol['fit']['minimum_ground_clearance'] and .002713 < clearance < .002714
    motion = read(out / 'motion_changes.json')
    assert motion['status'] == 'measured' and motion['implementation_hash'] == IMPLEMENTATION_HASH
    guide_difference = max(math.dist(a, b) for joint in baseline['bake']['joints']
                           for a, b in zip(baseline['bake']['world_pos'][joint], guided['bake']['world_pos'][joint]))
    assert guide_difference == motion['source_only_guides_max_joint_difference'] and guide_difference < 1e-12
    for window in motion['unchanged_windows']:
        first, last = window['first_frame'], window['last_frame']
        for joint in baseline['bake']['joints']:
            assert baseline['bake']['world_pos'][joint][first:last+1] == fitted['bake']['world_pos'][joint][first:last+1]
        assert window['max_joint_position_difference'] == 0 and window['max_local_quaternion_component_difference'] < 1e-16
    assert math.dist(motion['landing']['root_offset'], [-.03, -.115, .012]) < 1e-12
    assert 44 < motion['landing']['knee_bend_deg']['fitted']['l'] < 46
    assert 40 < motion['landing']['knee_bend_deg']['fitted']['r'] < 42
    assert .88 < motion['cast']['hand_advance_toward_direction']['fitted'] < .90
    assert motion['cast']['maximum_hand_projection_frame'] == 649
    invalid = read(folder / 'invalid_edit.json')
    assert invalid['is_error'] and invalid['source_unchanged']
    assert all(protocol[key] for key in ('source_bake_exactly_reproduced', 'sparse_layers_retained',
                                         'markers_and_gameplay_root_retained', 'invalid_edit_preserved', 'restart_restored'))
    state_path = folder / 'state' / (protocol['session_id'] + '.json')
    state = read(state_path)
    assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == protocol['revision'] == 7
    assert state['source_hash'] == protocol['fit']['source_hash'] == protocol['export']['source_hash']
    assert state['plan'] == fitted['plan'] and state['bake'] == fitted['bake']
    snapshot(state_path, 'fitted_state.json')
    cues = read(Path(protocol['export']['files']['cues_json']))
    assert cues['source_hash'] == state['source_hash'] and cues['duration'] == 6.25
    cue_events = [(c['frame'], c['name'], c['value']) for c in cues['cues']]
    assert cue_events == [(m['frame'], m['name'], m['value']) for m in baseline['program']['markers']]
    assert cue_events.count((650, 'VFX', 'release')) == 2
    artifacts.extend(Path(p) for p in protocol['export']['files'].values() if Path(p).is_file())
    artifacts.extend([folder / 'invalid_edit.json', folder / 'layers.json', source_plan])
    for label in cases:
        artifacts.extend((folder / label).glob('*.json'))

    direct = blender['result']
    assert direct['source_asset'] == source_asset and direct['source_meshes'] == ['Mannequin']
    assert direct['layers'] == [layer['id'] for layer in layers['layers']] and direct['constraints'] == 4
    assert direct['frames'] == 751 and direct['fps'] == 120
    assert direct['max_world_error'] < .000016 and direct['max_local_rotation_error_deg'] < .0005
    assert direct['repeat_world_error'] == 0
    reload_result = reloaded['result']
    assert reload_result['source_fps'] == 120 and reload_result['source_frames'] == 751
    assert reload_result['minimum_witnesses'] == 1036 and reload_result['tracked_points'] == 819
    assert reload_result['max_world_error'] == 0
    assert sha(Path(reload_result['source_blend'])) == reloaded['source_blend_sha256']
    reference = read(out / 'render_r1/baseline_reference.json')
    assert reference == rendered['baseline_reference'] == draft['baseline_reference']
    assert reference['exact_bake_equality'] and sha(Path(reference['report'])) == reference['sha256']
    assert sha(Path(reference['source_bake'])) == reference['source_bake_sha256']
    assert rendered['cases']['baseline'] == read(Path(reference['report']))['cases']['fitted']
    artifacts.extend([out / 'render_r1/baseline_reference.json', out / 'draft_r1/baseline_reference.json'])
    jobs = {blender['job_id'], reloaded['job_id']}
    for report in (rendered, draft):
        jobs.update(case['job_id'] for case in report['cases'].values())
    for job in sorted(jobs):
        job_folder = root / 'exports/.jobs' / job
        terminal = read(job_folder / 'job.json')
        assert terminal['status'] == 'complete' and terminal['exit_code'] == 0
        for artifact in terminal['artifacts']:
            assert sha(Path(artifact['path'])) == artifact['sha256']
            artifacts.append(Path(artifact['path']))
        artifacts.extend([job_folder / 'job.json', job_folder / 'blender.log'])
    for report in (blender, reloaded):
        assert report['result'] == read(root / 'exports/.jobs' / report['job_id'] / 'result.json')
    videos = []
    for label, case in rendered['cases'].items():
        result = case['result']
        assert result['source_asset'] == source_asset and result['source_meshes'] == ['Mannequin']
        assert result['frames'] == 751 and result['source_fps'] == 120
        assert result['video_frame_indices'] == list(range(376)) and result['video_fps'] == 60
        assert result['rendered_frames'] == list(range(0, 751, 2))
        assert result['max_world_error'] < .000016 and result['preview_world_error'] < .000016
        assert read(Path(case['blend']).with_suffix('.json')) == result
        for video in result['render']['videos']:
            path = Path(video)
            probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                                    'stream=nb_read_frames,r_frame_rate,width,height,duration', '-of', 'json', str(path)],
                                   capture_output=True, text=True, check=True, timeout=60)
            stream = json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames']) == 376 and stream['r_frame_rate'] == '60/1'
            assert stream['width'] == stream['height'] == 640
            decoded = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                                     capture_output=True, text=True, check=True, timeout=60)
            assert not decoded.stderr.strip(), decoded.stderr
            videos.append(dict(label=label, path=str(path), sha256=sha(path), stream=stream, complete_decode=True))
            artifacts.append(path)
    assert len(videos) == 6
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos, scope='Complete file decode and timing integrity only.'))

    assert native['studio_id'] == '8628ee46-f98d-43dc-8f24-93ec91b58894'
    assert {case['label'] for case in native['cases']} == {'R6', 'R15'}
    for case in native['cases']:
        label = case['label']
        comparison = native['comparison'][label]
        assert comparison['samples'] == (204 if label == 'R6' else 510) and comparison['landmark_samples'] == 68
        assert comparison['max_joint_error'] < .00011 and comparison['max_landmark_error'] < .000131
        assert not case['missing_markers'] and len(case['diagnostics']) == 1
        diagnostic = case['diagnostics'][0]
        assert diagnostic['status'] == 'passed' and not diagnostic['failed_frames'] and not diagnostic['unreachable_frames']
        assert diagnostic['full_strength_frames'] == 85 and diagnostic['transition_frames'] == 24
        assert case['layer']['stage'] == 'before_contacts' and case['layer']['layers'] == 1
        receipt = read(Path(case['receipt']))
        assert receipt['source_hash'] == case['export']['source_hash'] == case['layer']['source_hash']
        assert receipt['status'] == 'complete' and receipt['native_ended'] and not receipt['missing_markers']
        assert receipt['markers'] == case['markers'] and not receipt['video'] and receipt['visual_review'] == 'not_reviewed'
        end_events = [(m['name'], m['value']) for m in receipt['markers'] if abs(m['animation_time'] - 1.8) < 1e-6]
        assert end_events.count(('VFX', 'dust')) == 2 and ('Footstep', 'left') in end_events
        artifacts.append(Path(case['receipt']))
        artifacts.extend(Path(p) for p in case['export']['files'].values() if Path(p).is_file())
        artifacts.extend((out / 'native_r2' / label).glob('*.json'))
        native_state = out / 'native_r2/state' / (case['session_id'] + '.json')
        saved_native = read(native_state)
        assert saved_native['implementation_hash'] == IMPLEMENTATION_HASH
        assert saved_native['source_hash'] == receipt['source_hash']
        assert saved_native['plan'] == read(out / 'native_r2' / label / 'plan.json')
        snapshot(native_state, label + '_state.json')
    artifacts.append(out / 'native_r2/payload.json')
    cleanup = read(out / 'native_cleanup.json')
    assert cleanup['studio_id'] == native['studio_id'] and cleanup['state'] == 'Edit'
    cleanup_result = json.loads(cleanup['result']['content'][0]['text'])
    assert cleanup_result['previewClones'] == 0 and cleanup_result['labPresent']
    connection = read(out / 'live_connection.json')
    assert connection['status'] == 'reconnect_required' and connection['current_implementation_hash'] == IMPLEMENTATION_HASH
    assert connection['connected_implementation_hash'] != IMPLEMENTATION_HASH and connection['probe_engine_released']
    assert not connection['connected_tool_schema_has_stage']
    snapshot(root / 'exports/.sessions' / (connection['probe_session_id'] + '.json'), 'connected_probe_state.json')

    visual = read(out / 'self_inspection/receipt.json')
    selection = read(out / 'selection.json')
    assert selection['preferred_variant'] == 'protocol_r1/fitted' and not selection['aaa_accepted'] and not selection['release_accepted']
    assert not visual['aaa_accepted'] and not visual['release_accepted'] and not visual['independent_critic_round']
    assert visual['independent_rounds_already_used'] == 3
    assert visual['sheets_inspected'] == 27 and visual['frame_instances'] == 864 and visual['draft_frame_instances'] == 138
    for name, count, instances, receipt_key in (('self_inspection', 27, 864, 'inspected_sheets'),
                                                ('draft_inspection_r1', 6, 138, 'draft_sheets_inspected')):
        index = out / name / 'sheets.json'
        sheets = read(index)
        assert len(sheets['sheets']) == count and sheets['frame_instances'] == instances
        assert sum(len(w['frames']) for s in sheets['sheets'] for w in s['windows']) == instances
        assert visual[receipt_key] == [dict(path=s['path'], sha256=s['sha256']) for s in sheets['sheets']]
        for sheet in sheets['sheets']:
            assert sha(Path(sheet['path'])) == sheet['sha256']
            artifacts.append(Path(sheet['path']))
            if name == 'self_inspection':
                for window in sheet['windows']:
                    assert window['consecutive'] and window['frames'] == list(range(window['frames'][0], window['frames'][-1] + 1))
        artifacts.append(index)
    artifacts.append(out / 'self_inspection/receipt.json')

    mutable_sources = ('docs/QUALITY_UPGRADE_REPORT.md', 'assets/docs/motion_authoring.md', 'README.md',
                       'scripts/verify_wheel.py', 'scripts/test_contact_pose_layers.py', 'scripts/build_body_acting.py',
                       'scripts/render_acting_study.py', 'scripts/assemble_acting_inspection.py',
                       'scripts/verify_contact_layers_blender.py', 'scripts/verify_contact_layers_native.py',
                       'scripts/measure_acting_changes.py', 'scripts/record_body_acting_validation.py')
    for relative in mutable_sources:
        snapshot(root / relative, relative)
    artifacts.append(root / 'scripts/verify_saved_skin_supports.py')
    prior = []
    for name, count in (('skin_anchors', 105), ('surface_support', 207), ('stopping_step', 163), ('blended_transitions', 66),
                        ('phase_selection', 43), ('motion_retiming', 72), ('sequence_alignment', 40)):
        path = root / 'exports/quality_upgrade' / name / 'validation.json'
        previous = read(path)
        assert len(previous['artifacts']) == count
        for artifact in previous['artifacts']:
            assert sha(root / artifact['path']) == artifact['sha256'], (name, artifact['path'])
        prior.append(dict(checkpoint=name, artifact_hashes_verified=count, manifest_sha256=sha(path)))
    for path, data in snapshots.items():
        preserve(path, data)
        artifacts.append(path)
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    for path in artifacts:
        assert path.is_file() and path.is_relative_to(root), path
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
                  implementation_hash=IMPLEMENTATION_HASH, python_tests=202, new_regression_tests=new_tests,
                  tool_count=78, packaged_source_files=79, package=package, source_asset=source_asset,
                  public_mcp=dict(fresh_process=True, persisted_editable_layers=3, sparse_keys=26,
                                  invalid_edit_preserved=True, restart_restored=True, source_cues_and_gameplay_root_retained=True),
                  source_study=dict(frames=751, fps=120, duration=6.25, motion_changes=motion,
                                    maximum_guide_adjustment=maximum, fit_regions=region_metrics,
                                    minimum_whole_skin_clearance=clearance, whole_skin_samples=1501, skin_vertices=8546,
                                    diagnostics=fit['diagnostics'], cues=cue_events),
                  direct_blender=direct, reloaded_blend={k: v for k, v in reload_result.items() if k != 'observations'},
                  native_transport=native['comparison'], native_studio=native['studio_id'], native_cleanup=cleanup_result,
                  live_connection=connection, selection=selection, visual=visual, video_count=6, prior_checkpoints=prior,
                  aaa_accepted=False, release_accepted=False,
                  next_quality_constraint='Cast recoil remains elastic and the stopping step soft; broad motion quality and gameplay acceptance are unproven. Reconnect the existing Codex MCP connection to load the current server schema.',
                  artifacts=[dict(path=str(p.relative_to(root)), sha256=sha(p), size=p.stat().st_size) for p in artifacts])
    preserve(destination, json_bytes(record))
    loaded = read(destination)
    assert loaded == json.loads(json_bytes(record))
    assert all(sha(root / a['path']) == a['sha256'] for a in loaded['artifacts'])
    print(json.dumps(dict(status=record['status'], tests=202, implementation_hash=IMPLEMENTATION_HASH,
                          artifacts=len(artifacts), videos=len(videos), native_rigs=list(native['comparison']),
                          current_connection=connection['status'], prior_checkpoints=prior)), flush=True)


if __name__ == '__main__':
    main()
