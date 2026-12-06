"""Bind tempo changes to native transport, sourced motion, inspection and packaging."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile

from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/motion_retiming'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve existing checkpoints'

    def read(path):
        return json.loads(path.read_text(encoding='utf-8'))

    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def write(path, data):
        assert not path.exists(), f'Preserve existing evidence: {path}'
        path.write_text(json.dumps(data, indent=2), encoding='utf-8')

    protocol = read(out / 'protocol_r3/report.json')
    previous = read(out / 'protocol_r2/report.json')
    rendered = read(out / 'render_r1/report.json')
    selected_render = read(out / 'selected_render_r1/report.json')
    surfaces = read(out / 'surfaces_r1/report.json')
    selected_fit = read(out / 'selected_fit_r2/report.json')
    package = read(out / 'package_final/report.json')
    previous_package = read(out / 'package/report.json')
    assert protocol['status'] == 'passed'
    assert protocol['implementation_hash'] == IMPLEMENTATION_HASH
    older_hash = previous['implementation_hash']
    for record in (previous, rendered, selected_render, selected_fit):
        assert record['status'] == 'passed'
        assert record['implementation_hash'] == older_hash
    assert surfaces['status'] == 'measured' and surfaces['implementation_hash'] == older_hash
    assert package['status'] == 'passed' and package['tool_count'] == 73
    assert package['source_files_compared'] == 74
    for record in (package, previous_package):
        assert sha(Path(record['wheel'])) == record['sha256']
    test_log = (out / 'full_suite_r3.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 142 tests', test_log) and test_log.strip().endswith('OK')
    assert sha(Path(protocol['source_asset']['path'])) == protocol['source_asset']['sha256']

    equivalence = []
    for label in ('steady', 'velocity', 'braked'):
        for filename in ('rig.json', 'plan.json', 'program.json', 'bake.json'):
            a = out / 'protocol_r2' / label / filename
            b = out / 'protocol_r3' / label / filename
            assert a.read_bytes() == b.read_bytes(), (label, filename)
            equivalence.append(dict(previous=str(a.relative_to(root)), current=str(b.relative_to(root)),
                                    sha256=sha(b), exact_bytes=True))
    with zipfile.ZipFile(previous_package['wheel']) as a, zipfile.ZipFile(package['wheel']) as b:
        assert set(a.namelist()) == set(b.namelist())
        changed = [name for name in a.namelist() if a.read(name) != b.read(name)]
        assert set(changed) == {'animation_mcp/motion_retiming.py', 'animation_mcp-0.3.0.dist-info/RECORD'}
    source_equivalence = dict(
        current_implementation_hash=IMPLEMENTATION_HASH,
        render_and_fit_implementation_hash=older_hash,
        wheel_changed_members=changed, exact_source_files=equivalence,
        reason='Final time-curve fixes normalize endpoint roundoff and reject huge durations before frame conversion.',
        scope='The saved valid inputs produce identical rig, Plan, Program and Bake bytes. Original render/fit receipts retain their original hashes; their solver and renderer modules are unchanged.')

    native = {}
    for row in protocol['cases']:
        assert row['invalid_edit_preserved'] and row['restart_restored'] and row['velocity_blend']
        receipt = read(Path(row['native_receipt']))
        assert receipt['status'] == 'complete' and receipt['native_ended']
        assert receipt['source_binding'] == 'built_from_current_revision'
        assert not receipt['missing_markers']
        assert abs(receipt['loaded_length'] - 2.8) < 1e-6
        pulses = [m for m in receipt['markers'] if m['value'] == 'pulse']
        assert len(pulses) == 2 and all(abs(m['animation_time'] - 1) < .04 for m in pulses)
        comparison = protocol['native_comparison'][row['label']]
        assert comparison['max_joint_error'] < .000070
        assert comparison['max_landmark_error'] < .000050
        native[row['label']] = dict(comparison=comparison, receipt=row['native_receipt'],
            duplicate_pulse_count=len(pulses), missing_markers=[], seconds=2.8,
            evidence='Native Heartbeat telemetry and cue callbacks; no captured native video or artistic acceptance')

    fit = selected_fit['fit']
    assert fit['frames'] == 357 and fit['samples'] == 713 and fit['mesh_vertices'] == 8546
    assert .004999 < fit['minimum_clearance'] <= .005001 and fit['max_lift'] < .086063
    assert selected_fit['pose_error_deg'] < 1e-5 and selected_fit['xz_error'] < 1e-9
    assert selected_fit['unchanged_cues'] and selected_fit['gameplay_error'] < 1e-10
    metrics = read(out / 'transition_metrics.json')
    assert metrics['cases']['steady']['metrics']['gameplay']['reverse_distance'] > .076
    assert metrics['cases']['velocity']['metrics']['gameplay']['reverse_distance'] == 0

    comparative_sheets = read(out / 'self_inspection_r1/sheets.json')
    selected_sheets = read(out / 'selected_self_inspection/sheets.json')
    assert len(comparative_sheets['sheets']) == 3 and len(selected_sheets['sheets']) == 4
    inspection = dict(
        kind='primary_agent_selected_consecutive_frame_self_inspection',
        independent_critic_round=False, independent_rounds_already_used=3, aaa_accepted=False,
        view='three_quarter', comparative_frame_instances=180,
        comparative_windows=dict(steady=[144, 203], velocity=[144, 203], braked=[174, 233]),
        selected_frame_instances=137, selected_windows=[[130, 209], [300, 356]],
        full_selected_video_frames=357,
        observations=[
            'Velocity blending removes the measured gameplay reversal at the walking-to-stationary join.',
            'The braked timing study holds a raised foot through many samples and reads as a slowed mid-step; it was not selected as an improved performance.',
            'The selected source sequence still lacks a deliberate braking step and convincing transfer of body weight.',
            'The selected charge and release are nearly static through much of the inspected interval, with weak visible force.',
            'The low three-quarter view obscures some hand motion; floor clearance is established by the recorded skin measurements, not inferred from these pictures.'],
        limitations=[
            'Only the listed consecutive offline windows were inspected; video integrity checks do not establish full real-time observation.',
            'The braked comparison is offset by 30 frames to align the join endpoint and does not show the same source phase before the join.',
            'No new independent score, final gameplay camera, effects, audio, continuous clearance or balance acceptance.'])
    write(out / 'self_inspection_receipt.json', inspection)

    videos = []
    render_cases = [(label, case) for label, case in rendered['cases'].items()]
    render_cases += [('selected_' + label, case) for label, case in selected_render['cases'].items()]
    for label, case in render_cases:
        result = case['result']
        assert result['max_world_error'] < .000018 and result['source_meshes'] == ['Mannequin']
        frames = result['rendered_frames']
        assert all(b - a == 1 for a, b in zip(frames, frames[1:]))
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
            videos.append(dict(label=label, path=str(path), sha256=sha(path), stream=stream,
                complete_decode=True, first_animation_frame=frames[0], last_animation_frame=frames[-1]))
    write(out / 'video_integrity.json', dict(videos=videos,
        scope='Frame count, sample rate, dimensions, hashes and complete decode only; not visual acceptance'))
    write(out / 'source_equivalence.json', source_equivalence)

    snapshots = out / 'checkpoint_snapshots'
    snapshots.mkdir(exist_ok=False)
    for source in (root / 'docs/QUALITY_UPGRADE_REPORT.md', root / 'assets/docs/motion_authoring.md'):
        (snapshots / source.name).write_bytes(source.read_bytes())
    artifacts = [out / name for name in (
        'full_suite_r3.txt', 'targeted_tests_r2.txt', 'protocol_r2/report.json', 'protocol_r3/report.json',
        'transition_metrics.json', 'render_r1/report.json', 'selected_render_r1/report.json',
        'surfaces_r1/report.json', 'selected_fit_r2/report.json', 'package/report.json', 'package_final/report.json',
        'self_inspection_r1/sheets.json', 'selected_self_inspection/sheets.json', 'self_inspection_receipt.json',
        'source_equivalence.json', 'video_integrity.json', 'checkpoint_snapshots/QUALITY_UPGRADE_REPORT.md',
        'checkpoint_snapshots/motion_authoring.md')]
    for row in equivalence:
        artifacts.extend((root / row['previous'], root / row['current']))
    artifacts.extend(out / 'selected_fit_r2/velocity' / name for name in ('rig.json', 'plan.json', 'program.json', 'bake.json'))
    artifacts.extend(Path(row['measurement_file']) for row in surfaces['cases'].values())
    artifacts.extend(Path(case['blend']) for _, case in render_cases)
    artifacts.extend(Path(path) for path in comparative_sheets['sheets'])
    artifacts.extend(Path(row['path']) for row in selected_sheets['sheets'])
    artifacts.extend(Path(row['path']) for row in videos)
    for row in protocol['cases']:
        artifacts.extend((Path(row['native_receipt']), Path(row['export']['files']['anim_json']),
                          Path(row['export']['files']['cues_json'])))
    artifacts.extend((Path(package['wheel']), Path(previous_package['wheel'])))
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH, python_tests=142, tool_count=73, packaged_source_files=74,
        package=package, public_mcp=dict(cases=2, restart_restored=True, invalid_edit_isolation=True),
        source_asset=protocol['source_asset'], source_equivalence=source_equivalence,
        transition_metrics=metrics, native=native, selected_candidate=selected_fit,
        blender_parity={label: case['result']['max_world_error'] for label, case in render_cases},
        studio_cleanup=dict(studio_id='8628ee46-f98d-43dc-8f24-93ec91b58894', place_id=126793210818305,
            state='Edit', remaining_preview_clones=0,
            verification='Studio MCP Server readback after both native tests counted zero owned preview clones; stopping Play was followed by an Edit-state readback.'),
        visual=inspection,
        artifacts=[dict(path=str(path.relative_to(root)), sha256=sha(path), size=path.stat().st_size) for path in artifacts])
    write(destination, record)
    assert all(sha(root / row['path']) == row['sha256'] for row in record['artifacts'])
    print(json.dumps(dict(status=record['status'], implementation_hash=IMPLEMENTATION_HASH,
        tests=142, artifacts=len(artifacts), package_hash=package['sha256'],
        video_frames={row['label']:row['stream']['nb_read_frames'] for row in videos})), flush=True)


if __name__ == '__main__':
    main()
