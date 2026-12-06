"""Freeze the measured-skin support checkpoint without granting artistic approval."""
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH


EXPECTED_IMPLEMENTATION = '7775b8473eb65c14fef8dc579c1f3005b668ca9af6b5044db61524c24f76919c'
EXPECTED_WHEEL = '62f8e285eed0dc4560d2c6d0d9279a7e78026bd2ead0db4a3ae22422190dd27a'


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def json_bytes(value):
    return (json.dumps(value, indent=2, allow_nan=False) + '\n').encode('utf-8')


def preserve(path, data):
    if path.exists():
        assert path.read_bytes() == data, f'Preserve existing evidence: {path}'
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data)


def check_regions(measurement):
    for region in measurement['regions'].values():
        samples = region['samples']
        assert len(samples) == region['sample_count']
        assert region['minimum_distance'] == min(s['minimum_distance'] for s in samples)
        assert region['maximum_distance'] == max(s['minimum_distance'] for s in samples)
        for sample in samples:
            witness = sample['witness']
            assert sum(witness['weights'].get(j, 0) for j in region['joints']) >= region['min_weight']
            signed = sum((p-o)*n for p,o,n in zip(witness['position'], region['plane_point'], region['plane_normal']))
            assert abs(signed - sample['minimum_distance']) < .000002


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/surface_support'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH == EXPECTED_IMPLEMENTATION
    names = ('protocol_r6', 'native_r2', 'regions_r2', 'render_r2', 'drift_r1', 'reload_check')
    reports = {name: read(out / name / 'report.json') for name in names}
    for name, report in reports.items():
        assert report['implementation_hash'] == IMPLEMENTATION_HASH, name
        assert report['status'] == ('measured' if name == 'drift_r1' else 'passed'), name
    protocol, native, regions, rendered, drift, reloaded = (reports[name] for name in names)
    package = read(out / 'package_final/report.json')
    assert package['status'] == 'passed' and package['tool_count'] == 78
    assert package['source_files_compared'] == 79 and package['sha256'] == EXPECTED_WHEEL
    wheel = Path(package['wheel'])
    assert sha(wheel) == EXPECTED_WHEEL and wheel.stat().st_size == package['size_bytes'] == 292763
    for name, count in (('full_suite_r2.txt', 187), ('targeted_r3.txt', 11), ('rig_identity_tests.txt', 4)):
        log = (out / name).read_text(encoding='utf-8')
        assert re.search(rf'Ran {count} tests', log) and log.strip().endswith('OK'), name

    artifacts = [p for p in out.glob('*.txt') if p.name != 'validation_console.txt']
    artifacts.extend(out / name / 'report.json' for name in names)
    artifacts.extend([out / 'package_final/report.json', wheel, out / 'selection.json',
                      out / 'self_inspection/receipt.json', out / 'self_inspection/sheets.json', out / 'studio_cleanup.json'])
    snapshots = {}
    for path in (root / 'docs/QUALITY_UPGRADE_REPORT.md', root / 'assets/docs/motion_authoring.md',
                 root / 'scripts/verify_wheel.py'):
        snapshots[out / 'checkpoint_snapshots' / path.name] = path.read_bytes()

    source = protocol['source_asset']
    assert sha(Path(source['path'])) == source['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    folder = out / 'protocol_r6'
    old_folder = root / 'exports/quality_upgrade/stopping_step/source_r3/stopped'
    for name in ('rig', 'plan', 'program', 'bake'):
        assert sha(folder / 'baseline' / (name+'.json')) == sha(old_folder / (name+'.json'))
    before = {name: read(folder / 'guided_before' / (name+'.json')) for name in ('plan', 'program', 'bake')}
    fitted = {name: read(folder / 'fitted' / (name+'.json')) for name in ('plan', 'program', 'bake')}
    baseline_plan = read(folder / 'baseline/plan.json')
    plan = fitted['plan']; metadata = plan['metadata']; fit = metadata['surface_support_fit']
    assert metadata['surface_support_source'] == before['plan']
    assert sha(Path(metadata['source_plan_file'])) == metadata['source_plan_sha256']
    assert Path(metadata['source_plan_file']).resolve() == (old_folder / 'plan.json').resolve()
    for name in ('beats', 'root_motion', 'gameplay_root_keys', 'markers', 'constraints'):
        assert plan[name] == before['plan'][name], name
    assert fitted['bake']['root_pos'] == before['bake']['root_pos']
    assert fitted['program']['gameplay_root'] == before['program']['gameplay_root']
    assert fitted['program']['markers'] == before['program']['markers']
    assert plan['gameplay_root_keys'] == baseline_plan['gameplay_root_keys']
    settle = metadata['body_settle']
    assert settle == protocol['body_settle'] and settle['maximum_lowering'] == .01
    assert settle['full_frames'] == [160, 206] and settle['start_frame'] == 154 and settle['end_frame'] == 212
    maximum_lowering = 0
    for original, edited in zip(baseline_plan['beats'], before['plan']['beats']):
        assert original['id'] == edited['id'] and original['t'] == edited['t']
        assert original['joint_quaternions'] == edited['joint_quaternions']
        if original.get('root_offset') is not None:
            a, b = original['root_offset'], edited['root_offset']
            assert a[0] == b[0] and a[2] == b[2]
            lowering = a[1]-b[1]
            assert -1e-12 <= lowering <= .010000000001
            maximum_lowering = max(maximum_lowering, lowering)
    assert abs(maximum_lowering-.01) < 1e-12
    assert plan['fps'] == fitted['bake']['fps'] == protocol['fitted_fps'] == 120
    assert fitted['bake']['frames'] == protocol['frames'] == 751
    max_guide_shift = 0
    for name, obj in plan['objects'].items():
        original_keys = before['plan']['objects'][name]['keys']
        assert len(obj['keys']) == len(original_keys) == 751
        for a, b in zip(original_keys, obj['keys']):
            assert a['time'] == b['time'] and b['ease'] == 'linear'
            assert a['position'][0] == b['position'][0] and a['position'][2] == b['position'][2]
            assert K.q_angle_deg(a['quaternion'], b['quaternion']) < .000005
            max_guide_shift = max(max_guide_shift, abs(a['position'][1]-b['position'][1]))
    assert abs(max_guide_shift-fit['maximum_applied_adjustment']) < 1e-12
    assert .03496 < max_guide_shift < .03498 and fit['max_adjustment'] == .12
    assert fit['iterations'] == protocol['fit']['iterations'] == 2 and fit['tolerance'] == .002
    assert protocol['support_release_source_frame'] == 220
    for spec in fit['resolved'].values():
        assert (spec['start_frame'], spec['end_frame'], spec['active_start'], spec['active_end']) == (320, 428, 308, 440)
    check_regions(fit['after'])
    for side in ('l', 'r'):
        region = fit['after']['regions'][side]
        assert region['eligible_vertices'] == 105 and region['sample_count'] == 217
        assert [s['frame'] for s in region['samples']] == [320+k/2 for k in range(217)]
    left = fit['after']['regions']['l']; right = fit['after']['regions']['r']
    assert .004999 < left['minimum_distance'] and left['maximum_distance'] < .005541
    assert .004999 < right['minimum_distance'] and right['maximum_distance'] > .8
    for diagnostic in fit['diagnostics']:
        assert diagnostic['status'] == 'passed' and diagnostic['full_strength_frames'] == 109
        assert diagnostic['transition_frames'] == 24 and not diagnostic['failed_frames'] and not diagnostic['unreachable_frames']
    ground = fit['ground_after']
    assert ground['vertex_count'] == 8546 and len(ground['samples']) == 1501
    assert [s['frame'] for s in ground['samples']] == [k/2 for k in range(1501)]
    clearance = min(s['minimum_y'] - ground['ground_y'] for s in ground['samples'])
    assert abs(clearance - protocol['fit']['minimum_ground_clearance']) < 1e-12
    assert .00483 < clearance < .00484
    invalid = read(folder / 'invalid_edit.json')
    assert invalid['is_error'] and invalid['plan_preserved']
    assert invalid['source_hash_before'] == invalid['source_hash_after']
    assert all(protocol[key] for key in ('invalid_edit_preserved', 'read_only_inspection', 'restart_restored'))
    state_path = folder / 'state' / (protocol['session_id'] + '.json')
    state = read(state_path)
    assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == protocol['revision'] == 3
    assert state['source_hash'] == protocol['export']['source_hash'] == protocol['fit']['source_hash']
    assert state['plan'] == plan and state['program'] == fitted['program'] and state['bake'] == fitted['bake']
    snapshots[out / 'checkpoint_snapshots/fitted_state.json'] = state_path.read_bytes()
    cues = read(Path(protocol['export']['files']['cues_json']))
    assert cues['duration'] == 6.25 and cues['source_hash'] == state['source_hash']
    cue_events = [(c['frame'], c['name'], c['value']) for c in cues['cues']]
    assert [(f,v) for f,n,v in cue_events if n == 'Footstep'] == [(0,'left'),(80,'right'),(160,'left'),(240,'right'),(320,'left'),(392,'right')]
    assert [(f,v) for f,n,v in cue_events if n == 'VFX'] == [(320,'charge_start'),(650,'release'),(650,'release'),(750,'charge_stop')]
    baseline_cues = [(m['frame']/60,m['name'],m['value']) for m in read(folder / 'baseline/program.json')['markers']]
    assert [(f/120,n,v) for f,n,v in cue_events] == baseline_cues
    artifacts.extend(Path(p) for p in protocol['export']['files'].values() if Path(p).is_file())
    artifacts.extend([Path(metadata['source_plan_file']), folder / 'invalid_edit.json', folder / 'baseline_measurement.json'])
    for attempt in ('protocol_r2','protocol_r3','protocol_r4','protocol_r5','protocol_r6'):
        attempt_folder = out / attempt
        artifacts.extend(attempt_folder.glob('*.json'))
        for label in ('baseline','guided_before','fitted'):
            artifacts.extend((attempt_folder / label).glob('*.json'))
        if attempt in ('protocol_r2','protocol_r3','protocol_r4'):
            # Failed runs retain the exact pre-fit plan and source hash.
            saved = list((attempt_folder / 'state').glob('*.json'))
            assert len(saved) == 1
            failed_state = read(saved[0])
            assert failed_state['plan'] == read(attempt_folder / 'guided_before/plan.json')
            assert failed_state['source_hash'] == read(attempt_folder / 'invalid_edit.json')['source_hash_after']
            snapshots[out / 'checkpoint_snapshots' / (attempt+'_state.json')] = saved[0].read_bytes()
    artifacts.extend((out / 'reach_probe').glob('*.*'))
    reached = read(out / 'reach_probe/diagnostics_2.json')
    failed_left = next(d for d in reached if d['id'] == 'l_surface')
    assert failed_left['unreachable_frames'] == [320] and .00510 < failed_left['max_error'] < .00511
    older_fit = read(out / 'protocol_r5/report.json')
    assert older_fit['fit']['minimum_ground_clearance'] < .0002

    assert len(regions['result']['checks']) == 4
    check_regions(regions['result']['measurement'])
    assert regions['result']['measurement']['regions']['strict']['eligible_vertices'] == 10
    assert regions['result']['measurement']['regions']['sole']['eligible_vertices'] == 105
    drift_metrics = {}
    for label, case in drift['result']['cases'].items():
        assert case['vertex']['mesh'] == 'Mannequin' and case['vertex']['vertex'] == 251
        assert len(case['samples']) == 305 and case['anchor_time'] == 160/60
        assert [round(s['time']*240) for s in case['samples']] == list(range(616,921))
        anchor = next(s['heel'] for s in case['samples'] if s['time'] == 160/60)
        assert anchor == case['anchor']
        for end in (205,214):
            measured_drift = max(math.hypot(s['heel'][0]-anchor[0],s['heel'][2]-anchor[2])
                for s in case['samples'] if 160/60 <= s['time'] <= end/60)
            assert abs(measured_drift-case[f'horizontal_drift_160_{end}']) < 1e-12
        drift_metrics[label] = case['horizontal_drift_160_214']
    assert 0 < drift_metrics['fitted']-drift_metrics['baseline'] < .00065
    assert reloaded['result']['source_fps'] == 120 and reloaded['result']['source_frame_end'] == 750
    assert reloaded['result']['witness_observations'] == 434 and reloaded['result']['max_world_error'] == 0

    assert len(native['cases']) == 2
    for case in native['cases']:
        receipt_path = Path(case['native_receipt']); receipt = read(receipt_path)
        assert case['invalid_edit_preserved'] and case['restart_restored']
        assert receipt['status'] == 'complete' and receipt['native_ended'] and not receipt['missing_markers']
        assert receipt['source_binding'] == 'built_from_current_revision'
        assert receipt['studio_id'] == '8628ee46-f98d-43dc-8f24-93ec91b58894'
        assert receipt['revision'] == case['revision'] == 4
        assert receipt['source_hash'] == case['export']['source_hash']
        assert abs(receipt['loaded_length']-1.8) < 1e-6
        pulses = [m for m in receipt['markers'] if m['name']=='VFX' and m['value']=='pulse']
        assert len(pulses)==2 and all(abs(m['animation_time']-1)<.04 for m in pulses)
        assert len([m for m in receipt['markers'] if m['name']=='VFX' and m['value']=='finish'])==1
        comparison = native['native_comparison'][case['label']]
        assert comparison['landmark_samples']==34 and comparison['max_joint_error'] < .0001
        assert comparison['max_landmark_error'] < .00011
        assert case['hold_measurement']['aggregate']['peak_speed'] == 0
        path = out / 'native_r2/state' / (case['session_id']+'.json')
        saved = read(path)
        assert saved['implementation_hash'] == IMPLEMENTATION_HASH and saved['revision'] == 4
        assert saved['source_hash'] == receipt['source_hash'] and saved['bake']['frames'] == 109
        snapshots[out / 'checkpoint_snapshots' / (case['label']+'_state.json')] = path.read_bytes()
        artifacts.append(receipt_path)
        artifacts.extend(Path(p) for p in case['export']['files'].values() if Path(p).is_file())
    assert sum(c['samples'] for c in native['native_comparison'].values()) == 714
    cleanup = read(out / 'studio_cleanup.json')
    cleanup_state = json.loads(cleanup['tool_result']['content'][0]['text'])
    assert cleanup_state == dict(state='Edit',place_id=126793210818305,remaining_preview_clones=0)

    job_ids = [regions['job_id'], drift['job_id'], reloaded['job_id']]
    job_ids.extend(case['job_id'] for case in rendered['cases'].values())
    for job_id in job_ids:
        job_folder = root / 'exports/.jobs' / job_id
        terminal = read(job_folder / 'job.json')
        assert terminal['status']=='complete' and terminal['exit_code']==0
        for artifact in terminal['artifacts']:
            assert sha(Path(artifact['path'])) == artifact['sha256']
            artifacts.append(Path(artifact['path']))
        artifacts.extend((job_folder / 'job.json',job_folder / 'blender.log'))
    for report in (regions, drift, reloaded):
        assert report['result'] == read(root / 'exports/.jobs' / report['job_id'] / 'result.json')
    # Preserve the earlier preview sampling failure as a failure, not a video.
    failed_render = root / 'exports/.jobs/8910eb144a214740a3ccb8eb3ccf75c6'
    artifacts.extend(p for p in failed_render.iterdir() if p.is_file())
    artifacts.extend((out / 'render_r1').glob('*.json'))

    selection = read(out / 'selection.json'); inspection = read(out / 'self_inspection/receipt.json')
    sheets = read(out / 'self_inspection/sheets.json')
    assert selection['preferred_variant']=='protocol_r6/fitted' and not selection['aaa_accepted']
    assert not inspection['independent_critic_round'] and inspection['independent_rounds_already_used']==3
    assert not inspection['aaa_accepted'] and inspection['frame_instances']==sheets['frame_instances']==432
    assert inspection['sheets_inspected']==len(sheets['sheets'])==15
    assert sum(w['frames'] for s in sheets['sheets'] for w in s['windows'])==432
    assert inspection['inspected_sheets'] == [dict(path=s['path'],sha256=s['sha256']) for s in sheets['sheets']]
    for sheet in sheets['sheets']:
        assert sha(Path(sheet['path']))==sheet['sha256']
        artifacts.append(Path(sheet['path']))
    videos = []
    for label, case in rendered['cases'].items():
        result = case['result']
        assert result['source_asset']==source and result['source_meshes']==['Mannequin']
        assert result['max_world_error'] < .000016 and read(Path(case['blend']).with_suffix('.json'))==result
        indices = list(range(148,216)) if label=='baseline' else list(range(376))
        assert result['video_frame_indices']==indices and result['video_fps']==60
        assert result['rendered_times']==[i/60 for i in indices]
        fps = 60 if label=='baseline' else 120
        assert result['source_fps']==fps and result['rendered_frames']==[round(i/60*fps) for i in indices]
        if label=='fitted': assert result['preview_world_error'] < .000016
        assert len(result['render']['videos'])==3
        for path_string in result['render']['videos']:
            path = Path(path_string)
            probe = subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-count_frames',
                '-show_entries','stream=nb_read_frames,r_frame_rate,width,height,duration','-of','json',str(path)],
                capture_output=True,text=True,check=True,timeout=60)
            stream = json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames'])==len(indices) and stream['r_frame_rate']=='60/1'
            assert stream['width']==stream['height']==640
            decoded = subprocess.run(['ffmpeg','-v','error','-i',str(path),'-f','null','-'],
                capture_output=True,text=True,check=True,timeout=60)
            assert not decoded.stderr.strip(), decoded.stderr
            videos.append(dict(label=label,path=str(path),sha256=sha(path),stream=stream,complete_decode=True,
                first_preview_frame=indices[0],last_preview_frame=indices[-1],source_fps=fps))
            artifacts.append(path)
    assert len(videos)==6
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos,
        scope='Complete decode, frame count, rate, dimensions and hashes; no artistic or real-time viewing claim.'))
    artifacts.extend(root / 'scripts' / name for name in (
        'verify_surface_support_protocol.py','verify_surface_regions_blender.py','render_surface_support.py',
        'measure_surface_support_drift.py','assemble_surface_support_inspection.py','verify_surface_support_blend.py',
        'test_surface_support.py','test_rig_identity.py','record_surface_support_validation.py'))
    prior = []
    for name, count in (('stopping_step',163),('blended_transitions',66),('phase_selection',43),
                        ('motion_retiming',72),('sequence_alignment',40)):
        path = root / 'exports/quality_upgrade' / name / 'validation.json'
        previous = read(path)
        assert len(previous['artifacts'])==count
        assert all(sha(root / a['path'])==a['sha256'] for a in previous['artifacts']), name
        prior.append(dict(checkpoint=name,artifact_hashes_verified=count,manifest_sha256=sha(path)))
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    for path in artifacts:
        assert path.is_file() and path.is_relative_to(root), path
    for path, data in snapshots.items():
        preserve(path,data); artifacts.append(path)
    record = dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,python_tests=187,tool_count=78,packaged_source_files=79,package=package,
        public_mcp=dict(actual_skin_support_fit=True,read_only_inspection=True,invalid_edit_preserved=True,
            stable_rig_identity=True,original_plan_retained=True,root_and_gameplay_retained_relative_to_guided_before=True,
            unchanged_cue_times=True,duplicate_cues=True,restart_restored=True),
        source_asset=source,source_study=dict(frames=751,fps=120,seconds=6.25,body_settle=settle,
            support_release_source_frame=220,resolved_supports=fit['resolved'],fitting_iterations=2,
            maximum_guide_adjustment=max_guide_shift,regions=protocol['fit']['regions'],
            ground_samples=1501,mesh_vertices=8546,minimum_ground_clearance=clearance,
            diagnostics=fit['diagnostics'],cues=cue_events,
            baseline_measurement_scope='Protocol baseline measurement already includes the authored body settle; baseline source files and rendered baseline preserve the original stopping candidate.'),
        actual_heel_drift=drift_metrics,heel_drift_increase=drift_metrics['fitted']-drift_metrics['baseline'],
        failed_attempts=dict(sixty_fps_residual=.002229,unsettled_120_fps_unreachable=failed_left,
            earlier_release_minimum_clearance=older_fit['fit']['minimum_ground_clearance']),
        native=native['native_comparison'],native_scope=native['scope'],studio_cleanup=cleanup_state,
        reloaded_blend={k:v for k,v in reloaded['result'].items() if k!='observations'},
        selection=selection,visual=inspection,video_count=6,prior_checkpoints=prior,
        next_quality_constraint='Improve horizontal foot stability, landing compression, weight transfer and cast acting while retaining editable source controls. Consistent AAA remains unachieved.',
        artifacts=[dict(path=str(p.relative_to(root)),sha256=sha(p),size=p.stat().st_size) for p in artifacts])
    preserve(destination,json_bytes(record))
    assert all(sha(root / a['path'])==a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'],implementation_hash=IMPLEMENTATION_HASH,tests=187,
        artifacts=len(artifacts),tools=78,package_hash=package['sha256'],videos=len(videos),
        left_contact_range=[left['minimum_distance'],left['maximum_distance']],minimum_ground_clearance=clearance,
        heel_drift=drift_metrics,prior_checkpoints=prior)),flush=True)


if __name__ == '__main__':
    main()
