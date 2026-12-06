"""Freeze weighted-skin inspection and editable gesture evidence without artistic claims."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from animation_mcp import kinematics as K
from animation_mcp.library import RigProfile
from animation_mcp.motion_metrics import inspect_landmarks
from animation_mcp.schemas import BakeResult
from animation_mcp.sessions import IMPLEMENTATION_HASH, digest
from record_surface_support_validation import read, sha, preserve, json_bytes


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/charge_gesture'
    destination=out/'validation.json';assert not destination.exists(),'Preserve completed checkpoints'
    assert IMPLEMENTATION_HASH=='4b2118bc4eb54642e5bf16718f482f7e5506e3c53c0aee225fc07cb7e5c83d5f'
    previous_path=root/'exports/quality_upgrade/scene_transitions/validation.json';previous=read(previous_path)
    assert len(previous['artifacts'])==161
    for artifact in previous['artifacts']:
        assert sha(root/artifact['path'])==artifact['sha256'],artifact['path']
    artifacts=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
        and p.name!='validation_console.txt']+[previous_path,root/'exports/quality_upgrade/charge_gesture_prototype_r1_console.txt']
    snapshots={};jobs=[]

    def snapshot(path,relative):
        snapshots[out/'checkpoint_snapshots'/relative]=path.read_bytes()

    def add_job(identifier,expected='complete'):
        directory=root/'exports/.jobs'/identifier;job=read(directory/'job.json')
        assert job['status']==expected and job['exit_code']==(0 if expected=='complete' else 1)
        assert job['code_hash']==digest((directory/'author.py').read_text(encoding='utf-8'))
        for artifact in job['artifacts']:
            path=Path(artifact['path']);assert sha(path)==artifact['sha256'];artifacts.append(path)
        if job['source']:
            path=Path(job['source']);assert sha(path)==job['source_hash'];artifacts.append(path)
        artifacts.extend([directory/'job.json',directory/'blender.log'])
        jobs.append(dict(job_id=identifier,status=expected,artifact_count=len(job['artifacts'])))
        return read(directory/'result.json') if expected=='complete' else None

    package=read(out/'package/report.json');wheel=Path(package['wheel']);artifacts.append(wheel)
    assert package['status']=='passed' and package['tool_count']==78 and package['source_files_compared']==83
    assert sha(wheel)==package['sha256']=='6ddf65145c15690deda20382366c89b80d197db1d7916f2ce02b8169443a46cf'
    assert wheel.stat().st_size==package['size_bytes']==319608
    suite=(out/'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 268 tests',suite) and suite.strip().endswith('OK')
    tests=re.findall(r'def (test_\w+)\(',(root/'scripts/test_mesh_regions.py').read_text(encoding='utf-8'))
    assert len(tests)==4 and all(t in suite for t in tests)

    regions=read(out/'region_checks_r1/report.json')
    assert regions['status']=='passed' and regions['implementation_hash']==IMPLEMENTATION_HASH
    assert sha(Path(regions['source']['path']))==regions['source']['sha256']
    region_result=add_job(regions['job_id'])
    assert region_result==regions['result'] and len(region_result['checks'])==9
    assert region_result['source_vertices_and_weights_unchanged'] and not region_result['new_mesh_geometry']
    legacy=read(out/'legacy_inspector_r1/report.json');legacy_result=add_job(legacy['job_id'])
    assert legacy['status']=='passed' and len(legacy['checks'])==10
    assert legacy_result['checks']==legacy['checks'] and legacy['original_vertices_unchanged']
    assert legacy['inspector_sha256']==sha(root/'blender/contact_inspection.py')

    inspections={}
    for label in ('inspection_r1','inspection_r3'):
        report=read(out/label/'report.json');assert report['implementation_hash']==IMPLEMENTATION_HASH
        actual=add_job(report['job_id']);inspections[label]=actual
        assert actual['contacts']['frames']==[360+i/2 for i in range(709)]
        assert actual['source_meshes']==['Mannequin'] and actual['max_world_error']<.000015935
        assert len(actual['ground']['samples'])==1453
        assert actual['minimum_skin_clearance']==min(s['minimum_y']-actual['ground']['ground_y'] for s in actual['ground']['samples'])==.002713426831178367
        assert {k:v for k,v in actual.items() if k not in ('ground','contacts')}==report['result']
        assert [{k:v for k,v in r.items() if k!='samples'} for r in actual['contacts']['pairs']]==report['contacts']
        assert sha(Path(report['source']['path']))==report['source']['sha256']
        for frames in actual['render']['views'].values():
            assert len(frames)==10;artifacts.extend(Path(f) for f in frames)
    initial=inspections['inspection_r1'];corrected=inspections['inspection_r3']
    assert initial['contacts']['pairs'][0]['intersection_frames']==[401+i/2 for i in range(16)]
    assert all(not r['intersection_frames'] for r in corrected['contacts']['pairs'])
    assert corrected['contacts']['pairs'][0]['minimum_sampled_surface_distance']==.02612379565834999
    assert all(not row['geometry']['containment_supported'] for values in corrected['contacts']['topology'].values() for row in values)
    add_job('94dce1fb1982425fa3da4c3c37b76c59','failed')
    assert read(out/'inspection_r2/harness_failure.json')['status']=='harness_camera_error'

    protocol=read(out/'protocol_r2/report.json');assert protocol['status']=='passed'
    assert protocol['implementation_hash']==IMPLEMENTATION_HASH and protocol['tool_count']==78
    assert protocol['revision']==6 and protocol['frames']==727 and protocol['fps']==120
    for flag in ('original_beats_exact','original_objects_exact','root_exact','leg_local_channels_exact',
                 'cues_exact','default_controls_match','invalid_edit_preserved','read_only_preserved',
                 'original_blend_preserved','restart_restored'):
        assert protocol[flag],flag
    state_path=out/'protocol_r2/state'/(protocol['session_id']+'.json');state=read(state_path)
    assert state['implementation_hash']==IMPLEMENTATION_HASH and state['revision']==6
    snapshot(state_path,'gesture_state.json')
    for key in ('plan','program','bake'):
        assert state[key]==read(out/'protocol_r2/authored'/(key+'.json'))
    final=state['bake'];plan=state['plan'];program=state['program'];profile=read(out/'protocol_r2/authored/rig.json')
    baseline=read(out/'protocol_r2/baseline/bake.json')
    source=Path(protocol['source']['path']);assert sha(source)==protocol['source']['sha256']
    artifacts.extend(source.parent/(key+'.json') for key in ('rig','plan','program','bake'))
    assert baseline==read(source.parent/'bake.json') and final==read(out/'prototype_r3/authored/bake.json')
    assert final['root_pos']==baseline['root_pos']
    changed=[j for j,qs in baseline['local_quats'].items() if qs!=final['local_quats'][j]]
    expected={'upperarm_r','lowerarm_r','hand_r'}|{f'{finger}_0{n}_r' for finger in ('index','middle','ring','pinky') for n in (1,2,3)}
    assert set(changed)==expected
    assert all(qs[-1]==final['local_quats'][j][-1] for j,qs in baseline['local_quats'].items())
    foot_error=max(K.vdist(a,b) for j in ('foot_l','foot_r') for a,b in zip(baseline['world_pos'][j],final['world_pos'][j]))
    assert foot_error==protocol['maximum_foot_world_difference']<1e-10
    assert len(plan['pose_layers'])==4 and len(plan['objects'])==7 and len(program['markers'])==10
    assert plan['objects']==program['objects'] and len(program['constraints'])==1
    assert program['markers']==read(out/'protocol_r2/baseline/program.json')['markers']
    metrics=read(out/'protocol_r2/contact_metrics.json')
    measured=inspect_landmarks(RigProfile.load(profile),BakeResult.from_dict(final),
        {name:row['landmark'] for name,row in metrics['landmarks'].items()},
        objects=program['objects'],contacts={name:row['contact'] for name,row in metrics['scene_contacts'].items()},
        start_time=3.65,end_time=5.5,subsamples=2,include_samples=True,part_bounds=False)
    assert json.loads(json_bytes(measured))=={k:metrics[k] for k in measured}
    assert metrics['revision']==6 and metrics['source_hash']==state['source_hash']
    assert metrics['scene_contacts']['cup']['peak_position_error']==protocol['max_subframe_contact_error']<.002
    exported=protocol['export'];assert exported['source_hash']==state['source_hash']
    for path in exported['files'].values():
        if Path(path).is_file():artifacts.append(Path(path))
    cues=read(Path(exported['files']['cues_json']));assert cues['source_hash']==state['source_hash']
    assert [(c['frame'],c['name'],c['value']) for c in cues['cues']]==[(c['frame'],c['name'],c['value']) for c in program['markers']]
    assert [c['frame'] for c in cues['cues'] if c['value']=='release']==[626,626]
    mesh=add_job(protocol['mesh_job_id']);assert mesh==read(out/'protocol_r2/mesh_measurements.json')
    assert mesh['frames']==[400+i/2 for i in range(19)]+[480,600,626,700]
    assert all(not r['intersection_frames'] for r in mesh['pairs'])
    source_asset=profile['mesh_source'];assert source_asset==corrected['source_asset']
    assert sha(Path(source_asset['path']))==source_asset['sha256']=='69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    failed_states=list((out/'protocol_r1/state').glob('*.json'));assert len(failed_states)==1
    snapshot(failed_states[0],'incomplete_protocol_state.json')
    assert read(out/'protocol_r1/harness_failure.json')['status']=='harness_dependency_not_ready'
    assert read(out/'prototype_r1/harness_failure.json')['status']=='harness_assertion_failed'

    render=read(out/'render_r1/report.json');media=read(out/'media/report.json')
    assert render['status']=='passed' and render['implementation_hash']==IMPLEMENTATION_HASH
    assert len(render['cases'])==2 and media['status']=='verified_media'
    for row in render['cases']:
        actual=add_job(row['job_id']);assert {k:v for k,v in actual.items() if k!='ground'}==row['result']
        assert actual['source_asset']==source_asset and actual['source_meshes']==['Mannequin']
        assert actual['source_frames']==727 and actual['source_fps']==120 and actual['video_frames']==364
        assert actual['max_world_error']<.000015935 and actual['max_rotation_error_deg']<.000496167
        assert actual['preview_world_error']<.000015935 and actual['repeat_exact']
        assert actual['minimum_skin_clearance']==.002713426831178367 and len(actual['ground']['samples'])==1453
        assert actual['render']['frames']==list(range(364))
        for view,video in media['cases'][row['variant']]['videos'].items():
            assert video['full_decode_passed'] and sha(Path(video['file']['path']))==video['file']['sha256']
            assert video['file']['path'] in actual['render']['videos']
            assert video['probe']['nb_read_frames']=='364' and video['probe']['avg_frame_rate']=='60/1'
            assert abs(float(video['probe']['duration'])-364/60)<1e-6
            for frame in media['sheets'][0]['frames']:
                artifacts.append(Path(actual['render']['views'][view][frame]))
    for sheet in media['sheets']:
        assert sha(Path(sheet['file']['path']))==sheet['file']['sha256'] and len(sheet['frames'])==12
    assert read(out/'render_r1/harness_failure.json')['status']=='harness_progress_file_exists'
    author=read(out/'author_inspection.json');assert author['implementation_hash']==IMPLEMENTATION_HASH
    assert len(author['viewed_sheets'])==2 and author['new_independent_rounds']==0
    assert not any(author[key] for key in ('aaa_accepted','independent_visual_acceptance','continuous_playback_visually_reviewed','native_runtime_acceptance'))
    artifacts.extend(root/path for path in author['additional_viewed_images'])
    catalog=read(out/'catalog_visibility.json');assert catalog['catalogOnly'] and catalog['tool_count']==71
    assert catalog['live_list_sessions']['isError'] is False
    for relative in ('server/animation_mcp/mesh_regions.py','server/animation_mcp/blender_jobs.py',
        'blender/contact_inspection.py','assets/docs/scene_workbench.md','assets/docs/motion_authoring.md',
        'docs/QUALITY_UPGRADE_REPORT.md','scripts/test_mesh_regions.py','scripts/verify_mesh_region_contacts.py',
        'scripts/verify_mesh_contact_inspection.py','scripts/build_charge_gesture.py','scripts/inspect_charge_gesture.py',
        'scripts/verify_charge_gesture_protocol.py','scripts/render_charge_gesture.py','scripts/inspect_charge_gesture_media.py',
        'scripts/render_aim_workflows.py','scripts/verify_sequence_objects_protocol.py','scripts/verify_joint_motion_protocol.py',
        'scripts/verify_wheel.py','scripts/write_charge_gesture_report.py','scripts/record_charge_gesture_validation.py'):
        snapshot(root/relative,relative)
    for path,data in snapshots.items():preserve(path,data);artifacts.append(path)
    bound=[dict(path=p.relative_to(root).as_posix(),sha256=sha(p),size_bytes=p.stat().st_size)
        for p in sorted(set(p.resolve() for p in artifacts))]
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,test_count=268,new_test_count=4,tools=78,packaged_files=83,
        previous_checkpoint=dict(path=previous_path.relative_to(root).as_posix(),sha256=sha(previous_path),verified_artifacts=161),
        wheel=dict(path=wheel.relative_to(root).as_posix(),sha256=sha(wheel),size_bytes=wheel.stat().st_size),
        source_asset=source_asset,session=dict(session_id=protocol['session_id'],revision=6,frames=727,fps=120,restart_restored=True),
        checks=dict(weighted_skin_regressions=9,legacy_mesh_regressions=10,paired_regions=3,half_frame_skin_samples=709,
            before_hand_torso_intersection_samples=16,after_paired_region_intersection_samples=0,
            maximum_subframe_grip_error=protocol['max_subframe_contact_error'],maximum_foot_world_difference=foot_error,
            unchanged_source_vertices_and_weights=True),
        changed_local_joint_channels=changed,jobs=jobs,selected_variant='supporting_hand_technical_working_variant',
        preserved_source_cast=True,preserved_previous_rest_selection=True,
        aaa_accepted=False,independent_visual_acceptance=False,native_runtime_acceptance=False,
        continuous_visual_playback_acceptance=False,goal_complete=False,new_independent_critic_rounds=0,artifacts=bound)
    preserve(destination,json_bytes(record))
    print(json.dumps(dict(status=record['status'],artifacts=len(bound),tests=268,previous_artifacts_verified=161,
        implementation_hash=IMPLEMENTATION_HASH,aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
