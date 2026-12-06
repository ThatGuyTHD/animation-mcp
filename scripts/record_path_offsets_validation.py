"""Preserve path-shaping evidence, the fixed input bug and exact source-pose boundaries."""
from datetime import datetime,timezone
import json
from pathlib import Path
import re

from animation_mcp.sessions import IMPLEMENTATION_HASH,digest
from record_surface_support_validation import read,sha,preserve,json_bytes


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/path_offsets'
    target=out/'validation.json';assert not target.exists()
    assert IMPLEMENTATION_HASH=='6f16520d066370d9cb28fc30d13aebaa9041907d70ed433ff4fed8a553bd139e'
    previous_path=root/'exports/quality_upgrade/charge_gesture/validation.json';previous=read(previous_path)
    assert len(previous['artifacts'])==308
    for row in previous['artifacts']:assert sha(root/row['path'])==row['sha256'],row['path']
    reproduction=read(out/'reproduction_before.json')
    assert reproduction['previous_checkpoint_sha256']==sha(previous_path) and reproduction['previous_turn']=='progress'
    artifacts=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
        and p.name!='validation_console.txt']+[previous_path];snapshots={};jobs=[]
    def snapshot(path,relative):snapshots[out/'checkpoint_snapshots'/relative]=path.read_bytes()
    def add_job(identifier,role):
        folder=root/'exports/.jobs'/identifier;job=read(folder/'job.json')
        assert job['status']=='complete' and job['exit_code']==0
        assert job['code_hash']==digest((folder/'author.py').read_text(encoding='utf-8'))
        for row in job['artifacts']:
            path=Path(row['path']);assert sha(path)==row['sha256'];artifacts.append(path)
        artifacts.extend([folder/'job.json',folder/'blender.log'])
        jobs.append(dict(job_id=identifier,role=role))
        return read(folder/'result.json')
    suite=(out/'full_suite_r2.txt').read_text(encoding='utf-8')
    assert 'Ran 277 tests' in suite and suite.strip().endswith('OK')
    tests=re.findall(r'def (test_\w+)\(',(root/'scripts/test_path_offsets.py').read_text(encoding='utf-8'))
    assert len(tests)==9 and all(name in suite for name in tests)
    for label in ('package','package_r2','package_r3'):
        package=read(out/label/'report.json');wheel=Path(package['wheel'])
        assert package['status']=='passed' and package['tool_count']==78 and package['source_files_compared']==83
        assert sha(wheel)==package['sha256'] and wheel.stat().st_size==package['size_bytes'];artifacts.append(wheel)
    assert sha(wheel)=='04ea70878f4e102c5cb2d883bf26eb3f38ac6c1e96d7d728c4ce9c87d6f58b82' and wheel.stat().st_size==321634
    bend=read(out/'bend_flag_r2/report.json');assert bend['status']=='passed'
    before,after=(bend['cases'][key]['result'] for key in ('before','after'))
    assert before['string_matches_true'] and before['bool_pose_difference_degrees']>97
    assert after['false_string']['status']=='rejected' and before['false_bool']==after['false_bool'] and before['true_bool']==after['true_bool']
    assert bend['cases']['after']['sha256']==sha(wheel)
    first=read(out/'measurements_r2/report.json');measured=read(out/'measurements_r3/report.json')
    assert first['status']=='flagged' and not first['checks']['outside_window'] and not first['checks']['release_pose']
    assert measured['status']=='measured' and all(measured['checks'].values()) and measured['implementation_hash']==IMPLEMENTATION_HASH
    assert measured['maximum_outside_offset_window_world_error']==measured['release_world_error']==0
    assert measured['maximum_expected_hand_displacement_error']<1e-10 and measured['default_controls_match']
    for row in (measured['source'],measured['final'],measured['controls']):assert sha(Path(row['path']))==row['sha256']
    protocol=read(out/'protocol_r3/report.json');assert protocol['status']=='passed' and protocol['implementation_hash']==IMPLEMENTATION_HASH
    assert protocol['tool_count']==78 and len(protocol['cases'])==3
    source_asset=None
    for case in protocol['cases']:
        label=case['label'];base=out/'protocol_r3'/label
        state_path=out/'protocol_r3/state'/(case['session_id']+'.json');state=read(state_path)
        assert state['implementation_hash']==IMPLEMENTATION_HASH and state['revision']==case['revision']
        assert case['restart_restored'] and case['invalid_edit_preserved']
        snapshot(state_path,label+'_state.json')
        for key in ('plan','program','bake'):assert state[key]==read(base/'selected'/(key+'.json'))
        assert state['bake']['frames']==case['frames'] and state['bake']['fps']==case['fps']
        assert case['metrics']==read(base/'selected_metrics.json')
        assert all(row['within_tolerance'] for row in case['metrics']['scene_contacts'].values())
        assert case['metrics']['revision']==case['revision'] and case['metrics']['source_hash']==state['source_hash']
        exported=case['export'];assert exported['source_hash']==state['source_hash']
        for path in exported['files'].values():
            if Path(path).is_file():artifacts.append(Path(path))
        cues=read(Path(exported['files']['cues_json']));assert cues['source_hash']==state['source_hash']
        assert [(r['frame'],r['name'],r['value']) for r in cues['cues']]==[(r['frame'],r['name'],r['value']) for r in state['program']['markers']]
        if label!='cast':
            assert case['revision']==4 and case['frames']==115 and len(cues['cues'])==4
            assert case['retime_offset_applied_once'] and case['sequence_offsets_applied_once']
            assert all('position_offsets' not in obj for obj in state['plan']['objects'].values())
            retimed=read(base/'retimed/plan.json');shaped=read(base/'shaped/plan.json')
            assert retimed['metadata']['retime_source']['objects']==shaped['objects']
            continue
        assert case['revision']==2 and case['frames']==727 and len(cues['cues'])==10
        assert case['baseline_bake_exact'] and case['prototype_bake_exact'] and case['read_only_preserved']
        baseline=read(base/'baseline/bake.json');final=state['bake'];plan=state['plan'];program=state['program']
        assert final==read(out/'prototype_r2/authored/bake.json') and baseline==read(out/'prototype_r2/baseline/bake.json')
        assert final['root_pos']==baseline['root_pos']
        assert all(final['world_pos'][j]==baseline['world_pos'][j] for j in ('foot_l','foot_r'))
        assert {j for j,qs in final['local_quats'].items() if qs!=baseline['local_quats'][j]}=={'upperarm_l','lowerarm_l','hand_l'}
        assert len(plan['pose_layers'])==4 and len(plan['objects'])==8 and len(program['constraints'])==2
        assert len(plan['objects']['cast_path_guide']['position_offsets'])==9 and len(plan['objects']['cast_path_guide']['keys'])==727
        assert all(final['local_quats'][j][f]==baseline['local_quats'][j][f] for j in final['local_quats'] for f in list(range(403))+list(range(618,727)))
        assert [c['frame'] for c in cues['cues'] if c['value']=='release']==[626,626]
        source=Path(case['source']['path']);assert sha(source)==case['source']['sha256']
        artifacts.extend(source.parent/(key+'.json') for key in ('rig','plan','program','bake'))
        source_asset=case['source_asset'];assert sha(Path(source_asset['path']))==source_asset['sha256']=='69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    for folder in ('protocol_r1','protocol_r2'):
        for path in (out/folder/'state').glob('*.json'):snapshot(path,folder+'/'+path.name)
    assert read(out/'protocol_r1/harness_failure.json')['status']=='harness_argument_name_conflict'
    for label in ('inspection_r1','inspection_r2'):
        report=read(out/label/'report.json');actual=add_job(report['job_id'],'selected' if label=='inspection_r2' else 'superseded_contact_window')
        assert actual['source_asset']==source_asset and actual['source_meshes']==['Mannequin']
        assert actual['contacts']['frames']==[360+i/2 for i in range(709)] and len(actual['contacts']['pairs'])==5
        assert all(not pair['intersection_frames'] for pair in actual['contacts']['pairs'])
        assert actual['minimum_skin_clearance']==.002713426831178367 and len(actual['ground']['samples'])==1453
        assert actual['max_world_error']<.000015935
        if label=='inspection_r2':assert report['implementation_hash']==IMPLEMENTATION_HASH
        for frames in actual['render']['views'].values():artifacts.extend(Path(p) for p in frames)
    for label,media_label in (('render_r1','media'),('render_r2','media_r2')):
        render=read(out/label/'report.json');media=read(out/media_label/'report.json')
        assert render['status']=='passed' and media['status']=='verified_media'
        if label=='render_r2':assert render['implementation_hash']==IMPLEMENTATION_HASH
        for row in render['cases']:
            actual=add_job(row['job_id'],'selected_'+row['variant'] if label=='render_r2' else 'superseded_'+row['variant'])
            assert {k:v for k,v in actual.items() if k!='ground'}==row['result']
            assert actual['source_frames']==727 and actual['source_fps']==120 and actual['video_frames']==364
            assert actual['source_asset']==source_asset and actual['source_meshes']==['Mannequin']
            assert actual['max_world_error']<.000015935 and actual['max_rotation_error_deg']<.000496167 and actual['repeat_exact']
            assert actual['preview_world_error']<.000015935 and actual['minimum_skin_clearance']==.002713426831178367
            for view,video in media['cases'][row['variant']]['videos'].items():
                assert video['full_decode_passed'] and sha(Path(video['file']['path']))==video['file']['sha256']
                assert video['file']['path'] in actual['render']['videos']
                assert video['probe']['nb_read_frames']=='364' and video['probe']['avg_frame_rate']=='60/1'
                for frame in media['sheets'][0]['frames']:artifacts.append(Path(actual['render']['views'][view][frame]))
    author=read(out/'author_inspection.json');assert author['implementation_hash']==IMPLEMENTATION_HASH and author['new_independent_rounds']==0
    assert not any(author[key] for key in ('aaa_accepted','continuous_playback_visually_reviewed','native_runtime_acceptance','independent_visual_acceptance'))
    artifacts.extend(root/path for path in author['additional_viewed_images'])
    for relative in ('server/animation_mcp/object_tracks.py','server/animation_mcp/schemas.py','server/animation_mcp/workbench.py',
        'server/animation_mcp/motion_retiming.py','server/animation_mcp/sequence_objects.py','server/animation_mcp/surface_support.py',
        'assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md','scripts/test_path_offsets.py','scripts/verify_bend_flag.py',
        'scripts/build_charge_path.py','scripts/inspect_charge_path.py','scripts/measure_charge_path.py','scripts/verify_path_offsets_protocol.py',
        'scripts/verify_wheel.py','scripts/render_charge_gesture.py','scripts/render_aim_workflows.py','scripts/inspect_charge_gesture.py',
        'scripts/inspect_charge_gesture_media.py','scripts/verify_sequence_objects_protocol.py','scripts/verify_joint_motion_protocol.py',
        'scripts/test_surface_support.py','scripts/write_path_offsets_report.py','scripts/record_path_offsets_validation.py'):
        snapshot(root/relative,relative)
    for path,data in snapshots.items():preserve(path,data);artifacts.append(path)
    bound=[dict(path=p.relative_to(root).as_posix(),sha256=sha(p),size_bytes=p.stat().st_size)
        for p in sorted(set(p.resolve() for p in artifacts))]
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),implementation_hash=IMPLEMENTATION_HASH,
        test_count=277,new_test_count=9,tools=78,packaged_files=83,
        previous_checkpoint=dict(path=previous_path.relative_to(root).as_posix(),sha256=sha(previous_path),verified_artifacts=308),
        wheel=dict(path=wheel.relative_to(root).as_posix(),sha256=sha(wheel),size_bytes=wheel.stat().st_size),
        source_asset=source_asset,sessions=[{k:c[k] for k in ('label','session_id','revision','frames','fps','restart_restored')} for c in protocol['cases']],
        jobs=jobs,selected_variant='cast_with_sparse_path_offsets_and_exact_source_boundaries',
        original_cast_and_rest_preserved=True,source_poses_outside_edit_exact=True,source_release_pose_exact=True,
        geometry_intersection_pairs=5,geometry_sample_times=709,bend_string_bug_reproduced_and_fixed=True,
        aaa_accepted=False,independent_visual_acceptance=False,native_runtime_acceptance=False,
        continuous_visual_playback_acceptance=False,new_independent_critic_rounds=0,goal_complete=False,artifacts=bound)
    preserve(target,json_bytes(record));print(json.dumps(dict(status=record['status'],artifacts=len(bound),tests=277,aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
