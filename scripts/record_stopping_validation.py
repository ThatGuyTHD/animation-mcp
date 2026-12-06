"""Bind smooth-target checks and the limited original-skin stopping study."""
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def json_bytes(value):
    return (json.dumps(value, indent=2) + '\n').encode('utf-8')


def preserve(path, data):
    """Allow an identical staged file after interruption, never overwrite evidence."""
    if path.exists():
        assert path.read_bytes() == data, f'Preserve existing evidence: {path}'
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(data)


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/stopping_step'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    source = read(out / 'source_r3/report.json')
    rejected = read(out / 'source_r2/report.json')
    protocol = read(out / 'protocol_r2/report.json')
    rendered = read(out / 'render_r1/report.json')
    skin = read(out / 'skin_r1/report.json')
    package = read(out / 'package/report.json')
    selection = read(out / 'selection.json')
    inspection = read(out / 'self_inspection/receipt.json')
    sheets = read(out / 'self_inspection/sheets.json')
    for report, status in ((source, 'authored_and_measured'), (rejected, 'authored_and_measured'),
                           (protocol, 'passed'), (rendered, 'passed'), (skin, 'measured')):
        assert report['status'] == status and report['implementation_hash'] == IMPLEMENTATION_HASH
    assert package['status'] == 'passed' and package['tool_count'] == 76
    assert package['source_files_compared'] == 77
    assert sha(Path(package['wheel'])) == package['sha256']
    assert Path(package['wheel']).stat().st_size == package['size_bytes']
    log = (out / 'full_suite_r2.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 172 tests', log) and log.strip().endswith('OK')
    targeted = (out / 'targeted_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 10 tests', targeted) and targeted.strip().endswith('OK')
    asset = source['source_asset']
    assert sha(Path(asset['path'])) == asset['sha256']

    artifacts = [out / name for name in (
        'full_suite_r1.txt', 'full_suite_r2.txt', 'targeted_r1.txt', 'build.txt',
        'package_console.txt', 'package/report.json', 'source_r1_console.txt',
        'source_r2_console.txt', 'source_r3_console.txt', 'source_r2/report.json',
        'source_r3/report.json', 'source_r3/heel_job.json', 'source_r3/heel_measurement.json',
        'source_r2/heel_job.json', 'source_r2/heel_measurement.json',
        'protocol_r1_console.txt', 'protocol_r2_console.txt', 'protocol_r2/report.json',
        'skin_r1/job.json', 'skin_r1/report.json', 'skin_r1_console.txt',
        'render_r1/report.json', 'render_r1_console.txt', 'selection.json',
        'self_inspection/sheets.json', 'self_inspection/receipt.json')]
    snapshots = {}
    for path in (root / 'docs/QUALITY_UPGRADE_REPORT.md', root / 'assets/docs/motion_authoring.md',
                 root / 'scripts/verify_wheel.py'):
        snapshots[out / 'checkpoint_snapshots' / path.name] = path.read_bytes()

    assert len(protocol['cases']) == 2
    for case in protocol['cases']:
        assert case['invalid_edit_preserved'] and case['restart_restored']
        receipt_path = Path(case['native_receipt'])
        receipt = read(receipt_path)
        assert receipt['status'] == 'complete' and receipt['native_ended'] and not receipt['missing_markers']
        assert receipt['source_binding'] == 'built_from_current_revision'
        assert receipt['studio_id'] == '8628ee46-f98d-43dc-8f24-93ec91b58894'
        assert receipt['revision'] == case['revision'] == 4
        assert receipt['source_hash'] == case['export']['source_hash']
        assert abs(receipt['loaded_length'] - 1.8) < 1e-6
        pulses = [m for m in receipt['markers'] if m['name'] == 'VFX' and m['value'] == 'pulse']
        assert len(pulses) == 2 and all(abs(m['animation_time'] - 1) < .04 for m in pulses)
        assert len([m for m in receipt['markers'] if m['name'] == 'VFX' and m['value'] == 'finish']) == 1
        comparison = protocol['native_comparison'][case['label']]
        assert comparison['landmark_samples'] == 34
        assert comparison['max_joint_error'] < .0001 and comparison['max_landmark_error'] < .00011
        assert case['hold_measurement']['aggregate']['peak_speed'] == 0
        saved = out / 'protocol_r2/state' / (case['session_id'] + '.json')
        state = read(saved)
        assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == 4
        assert state['source_hash'] == receipt['source_hash'] and state['bake']['frames'] == 109
        original_keys = state['plan']['metadata']['retime_source']['objects']['guide']['keys']
        assert len(original_keys) == 4 and all(k['ease'] == 'spline' for k in original_keys)
        assert len(state['plan']['objects']['guide']['keys']) == 109
        cues = read(Path(case['export']['files']['cues_json']))
        assert cues['source_hash'] == receipt['source_hash'] and cues['duration'] == 1.8
        assert [(c['name'], c['value'], c['frame']) for c in cues['cues']] == [
            ('VFX', 'pulse', 60), ('VFX', 'pulse', 60), ('VFX', 'finish', 108)]
        snapshots[out / 'checkpoint_snapshots' / (case['label'] + '_state.json')] = saved.read_bytes()
        artifacts.append(receipt_path)
        artifacts.extend(Path(v) for v in case['export']['files'].values() if Path(v).is_file())
    assert sum(r['samples'] for r in protocol['native_comparison'].values()) == 714

    for attempt in ('source_r2', 'source_r3'):
        for label in ('walk', 'bridge_authored', 'stopped_unfitted', 'stopped', 'baseline'):
            artifacts.extend(out / attempt / label / name for name in ('rig.json', 'plan.json', 'program.json', 'bake.json'))
    previous = root / 'exports/quality_upgrade/blended_transitions/protocol_r1/medium'
    for name in ('rig.json', 'plan.json', 'program.json', 'bake.json'):
        assert read(previous / name) == read(out / 'source_r3/baseline' / name)
    assert Path(source['walk_fit']['reused_from']).resolve() == (out / 'source_r2/walk').resolve()
    for name in ('rig.json', 'plan.json', 'program.json', 'bake.json'):
        assert read(out / 'source_r2/walk' / name) == read(out / 'source_r3/walk' / name)
    assert sha(out / 'source_r2/walk/plan.json') == source['walk_fit']['plan_sha256']
    heel = source['heel']
    assert heel == read(out / 'source_r3/heel_measurement.json')
    assert heel['eligible_vertices'] == 105 and len(heel['vertices']) == 1
    vertex = heel['vertices'][0]
    assert vertex['mesh'] == 'Mannequin' and vertex['vertex'] == 251
    assert set(vertex['weights']) == {'foot_l', 'calf_l'}
    assert abs(sum(vertex['weights'].values()) - 1) < 1e-6
    assert .67 < vertex['weights']['foot_l'] < .69 and .31 < vertex['weights']['calf_l'] < .33
    for diagnostic in source['bridge_diagnostics']:
        assert diagnostic['status'] == 'passed' and diagnostic['full_strength_frames'] == 46
        assert not diagnostic['failed_frames'] and not diagnostic['unreachable_frames']
        assert diagnostic['max_error'] < 1e-10
    rejected_right = next(d for d in rejected['bridge_diagnostics'] if d['id'] == 'right_step')
    assert rejected_right['status'] == 'failed' and rejected_right['unreachable_frames_count'] == 8
    assert rejected['heel']['vertices'][0]['vertex'] == 312
    walk = read(out / 'source_r3/walk/bake.json')
    bridge = read(out / 'source_r3/bridge_authored/bake.json')
    entry_delta = dict(
        max_joint_position=max(K.vlen(K.vsub(bridge['world_pos'][j][0], walk['world_pos'][j][-1])) for j in bridge['joints']),
        max_joint_rotation_deg=max(K.q_angle_deg(bridge['local_quats'][j][0], walk['local_quats'][j][-1]) for j in bridge['joints']),
        scope='Outgoing fitted walk endpoint versus solved bridge entry before complete-sequence ground fitting; not a velocity-continuity claim.')
    assert entry_delta['max_joint_position'] < .002 and entry_delta['max_joint_rotation_deg'] < .17
    fit = source['fit']
    assert source['sequence']['frames'] == 376 and source['sequence']['seconds'] == 6.25
    assert fit['frames'] == 376 and fit['samples'] == 751 and fit['mesh_vertices'] == 8546
    assert .004999 < fit['minimum_clearance'] < .005001
    cues = read(Path(source['export']['files']['cues_json']))
    assert cues['duration'] == 6.25 and cues['source_hash'] == fit['source_hash']
    assert [dict(frame=c['frame'], name=c['name'], value=c['value']) for c in cues['cues']] == source['markers']
    assert [(c['frame'], c['value']) for c in source['markers'] if c['name'] == 'Footstep'] == [
        (0, 'left'), (40, 'right'), (80, 'left'), (120, 'right'), (160, 'left'), (196, 'right')]
    assert [(c['frame'], c['value']) for c in source['markers'] if c['name'] == 'VFX'] == [
        (160, 'charge_start'), (325, 'release'), (325, 'release'), (375, 'charge_stop')]
    artifacts.extend(Path(v) for v in source['export']['files'].values() if Path(v).is_file())

    measured = skin['result']
    assert measured['source_asset'] == asset and measured['vertex_count'] == 8546
    assert measured['tracked_vertices'] == heel['vertices']
    assert [s['frame'] for s in measured['samples']] == [160 + k / 2 for k in range(91)]
    anchor = measured['samples'][0]['heel_vertex']
    drift = max(math.hypot(s['heel_vertex'][0] - anchor[0], s['heel_vertex'][2] - anchor[2]) for s in measured['samples'])
    assert abs(drift - measured['metrics']['heel_horizontal_drift']) < 1e-12
    early_gap = max(s['foot_region_clearance']['l'] for s in measured['samples'] if s['frame'] < 172)
    assert .0517 < early_gap < .0518  # Preserve the observed support flaw, not just the later successful window.
    assert measured['metrics']['left_contact_window'] == [172, 196]
    assert .004999 < measured['metrics']['left_contact_clearance_range'][0] < .005001
    assert measured['metrics']['left_contact_clearance_range'][1] < .00522

    job_ids = [read(out / 'source_r3/heel_job.json')['job_id'], skin['job_id']]
    job_ids.extend(case['job_id'] for case in rendered['cases'].values())
    for job_id in job_ids:
        folder = root / 'exports/.jobs' / job_id
        terminal = read(folder / 'job.json')
        assert terminal['status'] == 'complete' and terminal['exit_code'] == 0
        for a in terminal['artifacts']:
            assert sha(Path(a['path'])) == a['sha256']
            artifacts.append(Path(a['path']))
        artifacts.extend((folder / 'job.json', folder / 'blender.log'))
    assert read(root / 'exports/.jobs' / job_ids[0] / 'result.json') == heel
    assert read(root / 'exports/.jobs' / skin['job_id'] / 'result.json') == measured

    assert selection['preferred_variant'] == 'stopped' and not selection['aaa_accepted']
    assert not inspection['independent_critic_round'] and inspection['independent_rounds_already_used'] == 3
    assert not inspection['aaa_accepted'] and inspection['frame_instances'] == sheets['frame_instances'] == 496
    assert inspection['sheets_inspected'] == len(sheets['sheets']) == 16
    assert sum(w['frames'] for s in sheets['sheets'] for w in s['windows']) == 496
    for sheet in sheets['sheets']:
        assert sha(Path(sheet['path'])) == sheet['sha256']
        artifacts.append(Path(sheet['path']))
    videos = []
    for label, case in rendered['cases'].items():
        result = case['result']
        assert result['source_asset'] == asset and result['source_meshes'] == ['Mannequin']
        assert result['max_world_error'] < .0001
        assert read(Path(case['blend']).with_suffix('.json')) == result
        frames = result['rendered_frames']
        assert frames == (list(range(138, 238)) if label == 'baseline' else list(range(376)))
        assert len(result['render']['videos']) == 3
        for video in result['render']['videos']:
            path = Path(video)
            probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames',
                '-show_entries', 'stream=nb_read_frames,r_frame_rate,width,height,duration', '-of', 'json', str(path)],
                capture_output=True, text=True, check=True, timeout=60)
            stream = json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames']) == len(frames) and stream['r_frame_rate'] == '60/1'
            decoded = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                capture_output=True, text=True, check=True, timeout=60)
            assert not decoded.stderr.strip(), decoded.stderr
            videos.append(dict(label=label, path=str(path), sha256=sha(path), stream=stream, complete_decode=True,
                first_animation_frame=frames[0], last_animation_frame=frames[-1]))
            artifacts.append(path)
    assert len(videos) == 6
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos,
        scope='Complete decode, frame counts, frame rate, dimensions and hashes only; not artistic or real-time observation.'))
    artifacts.append(Path(package['wheel']))
    artifacts.extend(previous / name for name in ('plan.json', 'bake.json'))
    artifacts.extend(root / 'scripts' / name for name in ('build_stopping_step.py', 'measure_stopping_skin.py',
        'verify_object_tracks_protocol.py', 'test_object_tracks.py', 'assemble_stopping_inspection.py',
        'record_stopping_validation.py'))
    prior = []
    for name in ('blended_transitions', 'phase_selection', 'motion_retiming', 'sequence_alignment'):
        path = root / 'exports/quality_upgrade' / name / 'validation.json'
        old = read(path)
        assert all(sha(root / a['path']) == a['sha256'] for a in old['artifacts']), name
        prior.append(dict(checkpoint=name, artifact_hashes_verified=len(old['artifacts']), manifest_sha256=sha(path)))
    # Resolve every existing input before writing staged immutable snapshots.
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    for path in artifacts:
        assert path.is_file() and path.is_relative_to(root), path
    for path, data in snapshots.items():
        preserve(path, data)
        artifacts.append(path)
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH, python_tests=172, tool_count=76, packaged_source_files=77,
        package=package, public_mcp=dict(cases=2, smooth_targets=True, invalid_edit_preserved=True,
            retime_original_easing_retained=True, exact_hold=True, duplicate_cues=True, restart_restored=True),
        native=protocol['native_comparison'], native_scope=protocol['scope'], source_asset=asset,
        source_study=dict(sequence=source['sequence'], settings=source['settings'], fit=fit,
            fit_scope='Additional lift after reuse of an already fitted walk; not total lift compared with an unfitted baseline.',
            bridge_before_fit_diagnostics=source['bridge_diagnostics'], entry_pose_delta=entry_delta,
            source_walk_reuse=source['walk_fit'], cues=source['markers'],
            rejected_source_r2=dict(heel=rejected['heel'], right_guide=rejected_right,
                reason='Strict single-bone filter chose an elevated point and the trailing ankle target exceeded reach; preserved, not selected.')),
        actual_skin=dict(metrics=measured['metrics'], initial_roll_maximum_left_region_clearance=early_gap,
            vertex=vertex, samples=91, scope=measured['scope']),
        proxy_measurement=source['planted_window'], selection=selection, visual=inspection,
        blender_parity={label:case['result']['max_world_error'] for label,case in rendered['cases'].items()},
        studio_cleanup=dict(studio_id='8628ee46-f98d-43dc-8f24-93ec91b58894', place_id=126793210818305,
            state='Edit', remaining_preview_clones=0,
            verification='Studio MCP Server readback counted zero preview clones after both native tests; stopping Play was followed by an Edit-state readback.'),
        prior_checkpoints=prior,
        next_quality_constraint='Reduce the early support gap and improve landing compression, body weight transfer and cast release acting. Preserve editable source controls; a source-specific stopping study is not consistent AAA motion generation.',
        artifacts=[dict(path=str(p.relative_to(root)), sha256=sha(p), size=p.stat().st_size) for p in artifacts])
    preserve(destination, json_bytes(record))
    assert all(sha(root / a['path']) == a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'], implementation_hash=IMPLEMENTATION_HASH, tests=172,
        artifacts=len(artifacts), preferred=selection['preferred_variant'], package_hash=package['sha256'],
        videos=len(videos), actual_heel_drift=drift, early_support_gap=early_gap, prior_checkpoints=prior)), flush=True)


if __name__ == '__main__':
    main()
