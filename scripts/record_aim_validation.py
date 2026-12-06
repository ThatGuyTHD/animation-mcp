"""Bind the aim checkpoint, preserving prior evidence and its exact review scope."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from animation_mcp.sessions import IMPLEMENTATION_HASH
from record_surface_support_validation import read, sha, preserve, json_bytes


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/aiming'
    destination = out / 'validation.json'
    assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH == '2d46ea695d788ada3a61c07d5670bfdffd0257a92329ce62732a9640add980ad'
    names = ('protocol_r2', 'protocol_r3', 'native_r1', 'render_r2', 'render_r3')
    reports = {name: read(out / name / 'report.json') for name in names}
    for report in reports.values():
        assert report['implementation_hash'] == IMPLEMENTATION_HASH and report['status'] == 'passed'
    artifacts = [p for p in out.iterdir() if p.suffix in ('.txt', '.log', '.json') and not p.name.startswith('validation_')]
    artifacts.extend(out / name / 'report.json' for name in names)
    snapshots = {}

    def snapshot(path, relative):
        snapshots[out / 'checkpoint_snapshots' / relative] = path.read_bytes()

    package = read(out / 'package/report.json')
    wheel = Path(package['wheel'])
    assert package['status'] == 'passed' and package['tool_count'] == 78 and package['source_files_compared'] == 79
    assert sha(wheel) == package['sha256'] == '414f63309d68f62877894c232f145569d2b0ec632e09829618f84d47bda0f13e'
    assert wheel.stat().st_size == package['size_bytes'] == 300542
    artifacts.extend([out / 'package/report.json', wheel])
    suite = (out / 'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 210 tests', suite) and suite.strip().endswith('OK')
    test_source = (root / 'scripts/test_aim_constraints.py').read_text(encoding='utf-8')
    new_tests = re.findall(r'def (test_\w+)\(', test_source)
    assert len(new_tests) == 8 and all(name in suite for name in new_tests)

    for name in ('protocol_r2', 'protocol_r3'):
        report = reports[name]
        assert report['restart_restored']
        for case in report['cases']:
            folder = out / name / case['label']
            variants = {v: {key: read(folder / v / (key + '.json')) for key in ('rig', 'plan', 'program', 'bake')}
                        for v in ('baseline', 'aimed')}
            baseline, aimed = variants['baseline'], variants['aimed']
            assert baseline['rig'] == aimed['rig']
            assert baseline['bake']['root_pos'] == aimed['bake']['root_pos']
            for key in ('markers', 'gameplay_root'):
                assert baseline['program'][key] == aimed['program'][key]
            changed = [j for j in baseline['bake']['local_quats']
                       if baseline['bake']['local_quats'][j] != aimed['bake']['local_quats'][j]]
            assert changed == case['changed_joints'] and set(changed).issubset({'Head', 'neck_01'})
            assert case['invalid_edit_preserved'] and case['source_body_roots_cues_retained']
            diag = case['diagnostic']
            assert diag['status'] == 'passed' and diag['kind'] == 'aim'
            assert not diag['failed_frames'] and not diag['unreachable_frames']
            assert diag in aimed['bake']['diagnostics']
            control = read(folder / 'controls.json')
            assert control['constraint'] in aimed['plan']['constraints']
            assert control['objects']['attention_target'] == aimed['plan']['objects']['attention_target']
            if case['source'].get('plan_file'):
                source_plan = Path(case['source']['plan_file'])
                assert sha(source_plan) == case['source']['sha256']
                artifacts.append(source_plan)
            else:
                import_folder = root / 'exports/.jobs' / case['source']['import_job']
                artifacts.extend([import_folder / 'job.json', import_folder / 'result.json'])
            state_path = out / name / 'state' / (case['session_id'] + '.json')
            state = read(state_path)
            assert state['implementation_hash'] == IMPLEMENTATION_HASH
            assert state['revision'] == case['revision'] == case['export']['revision']
            assert state['source_hash'] == case['source_hash'] == case['export']['source_hash']
            assert state['plan'] == aimed['plan'] and state['bake'] == aimed['bake']
            snapshot(state_path, f'{name}_{case["label"]}_state.json')
            cues = read(Path(case['export']['files']['cues_json']))
            assert cues['source_hash'] == case['source_hash'] and cues['duration'] == case['duration']
            assert [(c['frame'], c['name'], c['value']) for c in cues['cues']] == [
                (c['frame'], c['name'], c['value']) for c in baseline['program']['markers']]
            artifacts.extend(Path(p) for p in case['export']['files'].values() if Path(p).is_file())
            artifacts.extend(folder.rglob('*.json'))

    measured = {name: read(out / name) for name in ('measurements.json', 'measurements_later_glance.json')}
    for name, report in measured.items():
        assert report['status'] == 'passed' and report['implementation_hash'] == IMPLEMENTATION_HASH
        for case in report['sources']:
            for variant, values in case['variants'].items():
                samples = values['samples']
                assert len(samples) == values['count']
                assert max(s['error_deg'] for s in samples) == values['max_error_deg']
                assert abs(sum(s['error_deg'] for s in samples) / len(samples) - values['mean_error_deg']) < 1e-12
                assert all(abs(b['frame'] - a['frame'] - .5) < 1e-9 for a, b in zip(samples, samples[1:]))
                if variant == 'aimed':
                    assert values['max_error_deg'] < .005
        for case in report['native']:
            assert case['count'] == len(case['samples']) == 27 and case['max_error_deg'] < .032
            assert max(s['error_deg'] for s in case['samples']) == case['max_error_deg']
    assert measured['measurements.json']['native'] == measured['measurements_later_glance.json']['native']

    native = reports['native_r1']
    assert native['studio_id'] == '8628ee46-f98d-43dc-8f24-93ec91b58894'
    assert {c['label'] for c in native['cases']} == {'R6', 'R15'}
    for case in native['cases']:
        label = case['label']; comparison = native['comparison'][label]
        assert comparison['samples'] == (204 if label == 'R6' else 510) and comparison['landmark_samples'] == 68
        assert comparison['max_joint_error'] < .000118 and comparison['max_landmark_error'] < .000118
        assert len(case['diagnostics']) == 2 and not case['missing_markers']
        for diagnostic in case['diagnostics']:
            assert diagnostic['status'] == 'passed' and not diagnostic['failed_frames'] and not diagnostic['unreachable_frames']
            assert diagnostic['full_strength_frames'] == 85 and diagnostic['transition_frames'] == 24
        receipt = read(Path(case['receipt']))
        assert receipt['status'] == 'complete' and receipt['native_ended']
        assert receipt['markers'] == case['markers'] and not receipt['missing_markers']
        assert receipt['source_hash'] == case['export']['source_hash'] == case['layer']['source_hash']
        assert receipt['visual_review'] == 'not_reviewed' and not receipt['video']
        final_events = [(m['name'], m['value']) for m in receipt['markers'] if abs(m['animation_time'] - 1.8) < 1e-6]
        assert final_events.count(('VFX', 'dust')) == 2 and ('Footstep', 'left') in final_events
        state_path = out / 'native_r1/state' / (case['session_id'] + '.json')
        state = read(state_path)
        assert state['source_hash'] == receipt['source_hash'] and state['implementation_hash'] == IMPLEMENTATION_HASH
        assert state['plan'] == read(out / 'native_r1' / label / 'plan.json')
        snapshot(state_path, label + '_state.json')
        artifacts.append(Path(case['receipt']))
        artifacts.extend(Path(p) for p in case['export']['files'].values() if Path(p).is_file())
        artifacts.extend((out / 'native_r1' / label).glob('*.json'))
    artifacts.append(out / 'native_r1/payload.json')
    cleanup = read(out / 'native_cleanup.json')
    assert cleanup['studio_id'] == native['studio_id'] and cleanup['state'] == 'Edit'
    cleanup_result = json.loads(cleanup['result']['content'][0]['text'])
    assert cleanup_result['previewClones'] == 0 and cleanup_result['labPresent']

    selected = read(out / 'render_selected.json')
    assert selected['implementation_hash'] == IMPLEMENTATION_HASH and selected['status'] == 'passed'
    assert len(selected['cases']) == 4
    for source in selected['sources']:
        assert sha(Path(source['path'])) == source['sha256']
    reuse = selected['reused_lying_baseline']
    assert reuse['exact_bake_equality'] and read(Path(reuse['first'])) == read(Path(reuse['second']))
    assert {c['job_id'] for c in selected['cases']} == {
        '6c8c70601a1541b6af1941bcd6a3daee', '25c6dcbb3af74037b4e57442f8e58060',
        'e97aae156f924b758817a667a47ea4ef', '66aea7e30f0949d5b1413238dba4cbe9'}
    all_cases = reports['render_r2']['cases'] + reports['render_r3']['cases']
    clearances = {}
    for case in all_cases:
        result = read(Path(case['result_file']))
        assert case['result'] == {k: v for k, v in result.items() if k != 'ground'}
        assert result['status'] == 'passed' and result['repeat_exact']
        assert result['max_world_error'] < .000021 and result['preview_world_error'] < .000021
        assert result['max_rotation_error_deg'] < .0005
        source_asset = result['source_asset']
        assert sha(Path(source_asset['path'])) == source_asset['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
        assert result['source_meshes'] == ['Mannequin']
        ground = result['ground']; count = 359 if case['label'] == 'lying' else 1501
        assert ground['vertex_count'] == 8546 and len(ground['samples']) == count
        assert [s['frame'] for s in ground['samples']] == [k / 2 for k in range(count)]
        clearance = min(s['minimum_y'] - ground['ground_y'] for s in ground['samples'])
        assert clearance == result['minimum_skin_clearance']
        clearances.setdefault(case['label'], []).append(clearance)
        job_folder = Path(case['blend']).parent
        job = read(job_folder / 'job.json')
        assert job['status'] == 'complete' and job['exit_code'] == 0
        for artifact in job['artifacts']:
            assert sha(Path(artifact['path'])) == artifact['sha256']
            artifacts.append(Path(artifact['path']))
        artifacts.extend([job_folder / 'job.json', job_folder / 'blender.log'])
        artifacts.extend(Path(p) for p in result['render']['videos'])
    assert all(len(set(values)) == 1 for values in clearances.values())
    videos = []
    for case in selected['cases']:
        result = case['result']; expected_frames = 359 if case['label'] == 'lying' else 376
        assert result['video_fps'] == 60 and result['video_frames'] == expected_frames
        for video in result['render']['videos']:
            path = Path(video)
            probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames', '-show_entries',
                                    'stream=nb_read_frames,r_frame_rate,width,height,duration', '-of', 'json', str(path)],
                                   capture_output=True, text=True, check=True, timeout=60)
            stream = json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames']) == expected_frames and stream['r_frame_rate'] == '60/1'
            assert stream['width'] == stream['height'] == 512
            decode = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'null', '-'],
                                    capture_output=True, text=True, check=True, timeout=60)
            assert not decode.stderr.strip(), decode.stderr
            videos.append(dict(label=case['label'], variant=case['variant'], path=str(path), sha256=sha(path),
                               stream=stream, complete_decode=True))
    assert len(videos) == 8
    snapshots[out / 'video_integrity.json'] = json_bytes(dict(videos=videos, scope='Selected complete video file decode/timing integrity only.'))

    visual = read(out / 'self_inspection/receipt.json')
    selection = read(out / 'selection.json')
    for receipt in (visual, selection):
        assert not receipt['aaa_accepted'] and not receipt['release_accepted']
    assert not visual['independent_critic_round'] and visual['independent_rounds_already_used'] == 3
    assert visual['sheets_inspected'] == len(visual['inspected_sheets']) == 22
    assert visual['frame_instances'] == sum(s['frame_instances'] for s in visual['inspected_sheets']) == 1076
    indices = [out / 'self_inspection/sheets.json', out / 'self_inspection_later_glance/sheets.json']
    sheets = {s['path']: s for p in indices for s in read(p)['sheets']}
    for entry in visual['inspected_sheets'] + visual['rejected_earlier_lying']['inspected_sheets']:
        original = sheets[entry['path']]
        assert sha(Path(entry['path'])) == entry['sha256'] == original['sha256']
        assert entry['frames'] == original['frames'] and entry['frame_instances'] == len(original['entries'])
        if entry['kind'] == 'consecutive_head_crops':
            assert entry['frames'] == list(range(entry['frames'][0], entry['frames'][-1] + 1))
        artifacts.append(Path(entry['path']))
        artifacts.extend(Path(frame['source']) for frame in original['entries'])
    artifacts.extend(indices + [out / 'self_inspection/receipt.json', Path(visual['rejected_earlier_lying']['additional_frame'])])
    assert selection['selected'] == dict(cast='protocol_r2/cast/aimed', lying='protocol_r3/lying/aimed', seated='protocol_r2/seated/aimed')
    assert not visual['rejected_earlier_lying']['all_assembled_sheets_reviewed']

    prior_path = root / 'exports/quality_upgrade/body_acting/validation.json'
    previous = read(prior_path)
    assert len(previous['artifacts']) == 180
    for artifact in previous['artifacts']:
        assert sha(root / artifact['path']) == artifact['sha256'], artifact['path']
    artifacts.append(prior_path)
    for relative in ('docs/QUALITY_UPGRADE_REPORT.md', 'assets/docs/motion_authoring.md',
                     'scripts/verify_wheel.py', 'scripts/test_aim_constraints.py',
                     'scripts/verify_aim_workflows.py', 'scripts/verify_aim_native.py',
                     'scripts/render_aim_workflows.py', 'scripts/measure_aim_results.py',
                     'scripts/assemble_aim_inspection.py', 'scripts/record_aim_validation.py'):
        snapshot(root / relative, relative)
    for path, data in snapshots.items():
        preserve(path, data)
        artifacts.append(path)
    artifacts = list(dict.fromkeys(p.resolve() for p in artifacts))
    for path in artifacts:
        assert path.is_file() and path.is_relative_to(root), path
    summary_measurements = [{**case, 'variants': {variant: {k: v for k, v in values.items() if k != 'samples'}
                             for variant, values in case['variants'].items()}}
                            for case in measured['measurements.json']['sources'] if case['label'] != 'lying']
    summary_measurements.extend({**case, 'variants': {variant: {k: v for k, v in values.items() if k != 'samples'}
                                for variant, values in case['variants'].items()}}
                               for case in measured['measurements_later_glance.json']['sources'])
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
                  implementation_hash=IMPLEMENTATION_HASH, python_tests=210, new_regression_tests=new_tests,
                  tool_count=78, packaged_source_files=79, package=package, source_asset=source_asset,
                  public_mcp=dict(fresh_process=True, editable_constraints=True, invalid_edit_preserved=True,
                                  restart_restored=True, source_body_roots_cues_retained=True),
                  source_direction_measurements=summary_measurements,
                  native_direction_measurements=[{k: v for k, v in c.items() if k != 'samples'}
                                                 for c in measured['measurements.json']['native']],
                  native_transport=native['comparison'], native_studio=native['studio_id'], native_cleanup=cleanup_result,
                  render_jobs=5, selected_video_count=8, whole_skin_clearance=clearances,
                  selection=selection, visual=visual,
                  prior_checkpoints=[dict(checkpoint='body_acting', artifact_hashes_verified=180, manifest_sha256=sha(prior_path))],
                  aaa_accepted=False, release_accepted=False,
                  next_quality_constraint='Body weight transfer, elastic recoil and broader scene-aware performance still need improvement. Last saved Codex MCP probe requires reconnecting the older running server.',
                  artifacts=[dict(path=str(p.relative_to(root)), sha256=sha(p), size=p.stat().st_size) for p in artifacts])
    preserve(destination, json_bytes(record))
    loaded = read(destination)
    assert loaded == json.loads(json_bytes(record))
    assert all(sha(root / a['path']) == a['sha256'] for a in loaded['artifacts'])
    print(json.dumps(dict(status=record['status'], tests=210, artifacts=len(artifacts), selected_videos=8,
                          native_rigs=list(native['comparison']), previous_artifacts_verified=180,
                          aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
