"""Bind shared-scene transition evidence while keeping artistic acceptance separate."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_metrics import inspect_landmarks
from animation_mcp.schemas import BakeResult
from animation_mcp.sessions import IMPLEMENTATION_HASH
from record_surface_support_validation import read, sha, preserve, json_bytes


def main():
    root = Path(__file__).resolve().parents[1]; out = root/'exports/quality_upgrade/scene_transitions'
    destination = out/'validation.json'; assert not destination.exists(), 'Preserve completed checkpoints'
    assert IMPLEMENTATION_HASH == 'e188d30fa8be6e845b6ee632cf28a47197db50b3e558bddfdeb818d2e7101668'
    previous_path = root/'exports/quality_upgrade/scene_sequence/validation.json'; previous = read(previous_path)
    assert len(previous['artifacts']) == 156
    for a in previous['artifacts']:
        assert sha(root/a['path']) == a['sha256'], a['path']
    reproduced = read(out/'reproduction_before.json')
    assert reproduced['previous_checkpoint_sha256'] == sha(previous_path)
    assert reproduced['implementation_hash'] == previous['implementation_hash']
    artifacts = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
                 and p.name != 'validation_console.txt'] + [previous_path]
    snapshots = {}

    def snapshot(path, relative):
        snapshots[out/'checkpoint_snapshots'/relative] = path.read_bytes()

    package = read(out/'package/report.json'); wheel = Path(package['wheel']); artifacts.append(wheel)
    assert package['status'] == 'passed' and package['tool_count'] == 78 and package['source_files_compared'] == 82
    assert sha(wheel) == package['sha256'] == '60df5b4b7233eee3a9e420838789c8cc1a3070bce748b9d0daf2517e8f823e16'
    assert wheel.stat().st_size == package['size_bytes'] == 315837
    suite = (out/'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 264 tests', suite) and suite.strip().endswith('OK')
    tests = re.findall(r'def (test_\w+)\(', (root/'scripts/test_scene_transitions.py').read_text(encoding='utf-8'))
    assert len(tests) == 9 and all(t in suite for t in tests)
    protocol = read(out/'protocol_r2/report.json')
    assert protocol['status'] == 'passed' and protocol['tool_count'] == 78 and protocol['implementation_hash'] == IMPLEMENTATION_HASH
    cases = {c['label']: c for c in protocol['cases']}; assert set(cases) == {'r6_classic', 'r15_native', 'cast'}
    for label, c in cases.items():
        base = out/'protocol_r2'/label; folder = base/'selected'
        state_path = out/'protocol_r2/state'/(c['session_id']+'.json'); state = read(state_path)
        assert state['implementation_hash'] == IMPLEMENTATION_HASH and state['revision'] == c['revision'] == 2
        assert c['read_only_preserved'] and c['restart_restored']
        snapshot(state_path, label+'_state.json')
        values = {k: read(folder/(k+'.json')) for k in ('rig', 'plan', 'program', 'bake')}
        assert all(state[k] == values[k] for k in ('plan', 'program', 'bake'))
        assert values['bake']['frames'] == c['frames'] == (727 if label == 'cast' else 35)
        assert values['bake']['fps'] == c['fps'] == (120 if label == 'cast' else 30)
        assert values['plan']['objects'] == values['program']['objects']
        assert values['plan']['metadata']['object_assembly']['mode'] == 'match'
        assert not values['program']['constraints']
        metrics = read(base/'selected_metrics.json'); assert metrics == c['metrics']
        lib = Library(); lib._rigs[values['rig']['name']] = RigProfile.load(values['rig'])
        points = {n: r['landmark'] for n, r in metrics['landmarks'].items()}
        contacts = {n: r['contact'] for n, r in metrics['scene_contacts'].items()}
        measured = inspect_landmarks(lib.rig(values['plan']['rig']), BakeResult.from_dict(values['bake']), points,
            objects=values['program']['objects'], contacts=contacts, start_time=metrics['start_time'],
            end_time=metrics['end_time'], subsamples=2)
        assert json.loads(json_bytes(measured)) == {k: metrics[k] for k in measured}
        assert metrics['revision'] == state['revision'] and metrics['source_hash'] == state['source_hash']
        assert all(r['within_tolerance'] for r in metrics['scene_contacts'].values())
        exported = c['export']; assert exported['source_hash'] == state['source_hash']
        for path in exported['files'].values():
            if Path(path).is_file(): artifacts.append(Path(path))
        cues = read(Path(exported['files']['cues_json']))
        assert cues['source_hash'] == state['source_hash']
        assert [(m['frame'], m['name'], m['value']) for m in cues['cues']] == [
            (m['frame'], m['name'], m['value']) for m in values['program']['markers']]
        evaluation = read(base/'evaluation.json'); assert evaluation['all_evaluated']
        if label != 'cast':
            assert c['invalid_preserved'] and len(cues['cues']) == 2
            assert [r['cost'] for r in read(base/'search.json')['candidates']] == [0, 0]
            assert not evaluation['candidates'][0]['metrics']['scene_contacts']['grip']['within_tolerance']
            assert evaluation['candidates'][1]['metrics']['scene_contacts']['grip']['within_tolerance']
            continue
        original_path = Path(c['source']['path']); assert sha(original_path) == c['source']['sha256']
        artifacts.extend(original_path.parent/(k+'.json') for k in ('rig', 'plan', 'program', 'bake'))
        assert c['source_bake_exact'] and read(base/'baseline/bake.json') == read(original_path.parent/'bake.json')
        assert len(cues['cues']) == 10 and values['program']['markers'] == c['expected_cues']
        assert [m['frame'] for m in cues['cues'] if m['value'] == 'release'] == [626, 626]
        assert len(values['program']['objects']) == 6 and c['selected'] == 'blend_0.3'
        assert len(evaluation['candidates']) == 5 and all(r['seconds'] == 6.05 for r in evaluation['candidates'])
        assert c['source_asset'] == values['rig']['mesh_source']
        assert sha(Path(c['source_asset']['path'])) == c['source_asset']['sha256'] == '69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    failed_states = list((out/'protocol_r1/state').glob('*.json')); assert len(failed_states) == 1
    snapshot(failed_states[0], 'failed_helper_state.json')
    assert read(out/'protocol_r1/harness_failure.json')['status'] == 'harness_assertion_failed'
    assert (out/'helper_revisions/verify_scene_transitions_protocol_r1.py').is_file()
    comparison = read(out/'comparison/report.json'); assert comparison['implementation_hash'] == IMPLEMENTATION_HASH
    assert comparison['window'] == [4.65, 5.15] and comparison['fps'] == 120 and comparison['subsamples'] == 2
    assert all(r['maximum_world_difference'] == 0 for r in comparison['unaffected_intervals'])
    short, chosen = (comparison['measurements'][n] for n in ('short', 'selected'))
    for metrics in (short, chosen):
        assert metrics['start_time'] == 4.65 and metrics['end_time'] == 5.15 and metrics['sample_count'] == 121
    assert max(r['peak_position_error'] for r in chosen['scene_contacts'].values()) == .0012629430935494823
    assert comparison['contact_error_reduction_percent'] == 100*(1-comparison['worst_contact_error']['selected']/comparison['worst_contact_error']['short'])
    assert 60.53 < comparison['contact_error_reduction_percent'] < 60.54
    assert chosen['aggregate']['peak_acceleration'] < short['aggregate']['peak_acceleration']

    rendered = read(out/'render_r1/report.json'); media = read(out/'media/report.json')
    assert rendered['status'] == 'passed' and rendered['implementation_hash'] == IMPLEMENTATION_HASH
    assert len(rendered['cases']) == 2 and media['status'] == 'verified_media'
    jobs = []
    for row in rendered['cases']:
        directory = root/'exports/.jobs'/row['job_id']; job = read(directory/'job.json')
        assert job['status'] == 'complete' and job['exit_code'] == 0
        for a in job['artifacts']:
            path = Path(a['path']); assert sha(path) == a['sha256']; artifacts.append(path)
        artifacts.extend([directory/'job.json', directory/'blender.log'])
        result = read(Path(row['result_file'])); assert {k:v for k,v in result.items() if k != 'ground'} == row['result']
        assert result['source_meshes'] == ['Mannequin'] and result['source_asset'] == cases['cast']['source_asset']
        assert result['max_world_error'] < .000015935 and result['max_rotation_error_deg'] < .000496167
        assert result['preview_world_error'] < .000015935 and result['repeat_exact']
        assert result['minimum_skin_clearance'] == min(s['minimum_y']-result['ground']['ground_y'] for s in result['ground']['samples']) == .002713426831178367
        assert len(result['ground']['samples']) == (result['source_frames']-1)*2+1
        assert result['source_frames'] == (751 if row['variant'] == 'baseline' else 727)
        assert result['video_frames'] == (376 if row['variant'] == 'baseline' else 364)
        assert result['render']['frames'] == list(range(result['video_frames']))
        for view, v in media['cases'][row['variant']]['videos'].items():
            path = Path(v['file']['path']); assert sha(path) == v['file']['sha256']
            assert str(path) in result['render']['videos'] and v['full_decode_passed']
            probe = v['probe']; assert probe['avg_frame_rate'] == '60/1' and int(probe['nb_read_frames']) == result['video_frames']
            assert abs(float(probe['duration'])-result['video_frames']/60) < 1e-6
            assert len(result['render']['views'][view]) == result['video_frames']
        jobs.append(dict(job_id=row['job_id'], variant=row['variant'], artifacts=len(job['artifacts'])))
    author = read(out/'author_inspection.json')
    assert author['implementation_hash'] == IMPLEMENTATION_HASH and author['new_independent_rounds'] == 0
    assert not author['aaa_accepted'] and not author['independent_visual_acceptance'] and not author['continuous_playback_visually_reviewed']
    assert len(author['viewed_sheets']) == 2 and author['sampled_poses_per_view'] == 16
    for sheet in media['sheets']:
        assert sha(Path(sheet['file']['path'])) == sheet['file']['sha256'] and len(sheet['frames']) == 16
    catalog = read(out/'catalog_visibility.json'); assert catalog['catalogOnly'] and catalog['tool_count'] == 71
    assert not catalog['has_find_motion_transition'] and not catalog['has_inspect_motion_landmarks']
    for relative in ('server/animation_mcp/motion_matching.py', 'server/animation_mcp/motion_metrics.py',
        'server/animation_mcp/scene_contact_metrics.py', 'server/animation_mcp/sequence_objects.py',
        'server/animation_mcp/sequence_authoring.py', 'server/animation_mcp/object_tracks.py',
        'assets/docs/motion_authoring.md', 'docs/QUALITY_UPGRADE_REPORT.md',
        'scripts/test_scene_transitions.py', 'scripts/verify_scene_transitions_protocol.py',
        'scripts/measure_scene_transition_windows.py', 'scripts/render_scene_transitions.py',
        'scripts/inspect_scene_transition_media.py', 'scripts/verify_wheel.py',
        'scripts/verify_sequence_objects_protocol.py', 'scripts/verify_joint_motion_protocol.py',
        'scripts/render_aim_workflows.py', 'scripts/record_scene_transition_validation.py'):
        snapshot(root/relative, relative)
    for path, data in snapshots.items():
        preserve(path, data); artifacts.append(path)
    bound = [dict(path=p.relative_to(root).as_posix(), sha256=sha(p), size_bytes=p.stat().st_size)
             for p in sorted(set(p.resolve() for p in artifacts))]
    record = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH, test_count=264, new_test_count=9, tools=78, packaged_files=82,
        previous_checkpoint=dict(path=previous_path.relative_to(root).as_posix(), sha256=sha(previous_path), verified_artifacts=156),
        wheel=dict(path=wheel.relative_to(root).as_posix(), sha256=sha(wheel), size_bytes=wheel.stat().st_size),
        sessions=[dict(label=c['label'], session_id=c['session_id'], revision=c['revision'], frames=c['frames'], restart_restored=True) for c in cases.values()],
        jobs=jobs, selected_variant='cast_shorter_anticipation_technical_candidate_only',
        contact_error_reduction_percent=comparison['contact_error_reduction_percent'],
        aaa_accepted=False, independent_visual_acceptance=False, native_runtime_acceptance=False,
        continuous_visual_playback_acceptance=False, goal_complete=False, new_independent_critic_rounds=0,
        preserved_previous_rest_selection=True, artifacts=bound)
    preserve(destination, json_bytes(record))
    print(json.dumps(dict(status=record['status'], implementation_hash=IMPLEMENTATION_HASH,
        artifacts=len(bound), tests=264, previous_artifacts_verified=156, aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    main()
