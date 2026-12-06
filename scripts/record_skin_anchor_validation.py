"""Bind original-skin anchor controls, source preservation and limited visual evidence."""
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
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/skin_anchors'
    destination=out/'validation.json';assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH=='3e150cc6f4b11dea1009a96e33f0255f297aae8796f2c7539fc9b87471ad6736'
    names=('protocol_r1','geometry_r1','render_r1','reload_r1')
    reports={name:read(out/name/'report.json') for name in names}
    for report in reports.values():
        assert report['status']=='passed' and report['implementation_hash']==IMPLEMENTATION_HASH
    protocol,geometry,rendered,reloaded=(reports[name] for name in names)
    package=read(out/'package/report.json');wheel=Path(package['wheel'])
    assert package['status']=='passed' and package['tool_count']==78 and package['source_files_compared']==79
    assert package['sha256']==sha(wheel)=='9300e2a7b3ef4aa27a56c2b7308f1265330cd15547b5f71fff0c5f1668ac5136'
    assert package['size_bytes']==wheel.stat().st_size==294930
    for file,count in (('full_suite_r1.txt',194),('targeted_r1.txt',7)):
        log=(out/file).read_text(encoding='utf-8')
        assert re.search(rf'Ran {count} tests',log) and log.strip().endswith('OK')
    artifacts=[p for p in out.glob('*.txt') if p.name!='validation_console.txt']
    artifacts.extend(out/name/'report.json' for name in names)
    artifacts.extend([out/'package/report.json',wheel,out/'selection.json',out/'self_inspection/receipt.json',
        out/'self_inspection/sheets.json',out/'tail_comparison.json',out/'render_baseline_reference.json'])
    snapshots={}
    for path in (root/'docs/QUALITY_UPGRADE_REPORT.md',root/'assets/docs/motion_authoring.md',root/'scripts/verify_wheel.py'):
        snapshots[out/'checkpoint_snapshots'/path.name]=path.read_bytes()

    source_asset=protocol['source_asset']
    assert sha(Path(source_asset['path']))==source_asset['sha256']=='69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    source_plan=Path(protocol['source_plan_file'])
    assert sha(source_plan)==protocol['source_plan_sha256']
    folder=out/'protocol_r1'
    baseline={n:read(folder/'baseline'/(n+'.json')) for n in ('rig','plan','program','bake')}
    fitted={n:read(folder/'fitted'/(n+'.json')) for n in ('rig','plan','program','bake')}
    fit=fitted['plan']['metadata']['surface_support_fit']
    assert fitted['plan']['metadata']['surface_support_source']==baseline['plan']
    original=read(source_plan)
    for name,value in original.items():
        if name!='metadata': assert baseline['plan'][name]==value,name
    assert baseline['bake']==read(source_plan.with_name('bake.json'))
    assert fitted['rig']==baseline['rig']
    for key in ('beats','markers','gameplay_root_keys','root_motion','constraints'):
        assert fitted['plan'][key]==baseline['plan'][key],key
    assert fitted['bake']['root_pos']==baseline['bake']['root_pos']
    assert fitted['program']['gameplay_root']==baseline['program']['gameplay_root']
    assert fitted['program']['markers']==baseline['program']['markers']
    assert fitted['bake']['fps']==120 and fitted['bake']['frames']==751
    assert fit['iterations']==2 and fit['max_adjustment']==.08 and fit['tolerance']==.001
    assert fit['supports']==protocol['supports'] and 'position' not in fit['supports']['l']['tangent_anchor']
    maximum=0
    for target,obj in fitted['plan']['objects'].items():
        original_keys=baseline['plan']['objects'][target]['keys']
        assert len(obj['keys'])==len(original_keys)==751
        for a,b in zip(original_keys,obj['keys']):
            assert a['time']==b['time'] and b['ease']=='linear'
            assert K.q_angle_deg(a['quaternion'],b['quaternion'])<.000005
            maximum=max(maximum,math.dist(a['position'],b['position']))
    assert abs(maximum-fit['maximum_applied_adjustment'])<1e-12 and .02552<maximum<.02553
    anchor=fit['resolved']['l']['anchor_position']
    assert anchor==protocol['before']['regions']['l']['samples'][0]['tracked_point']
    assert fit['resolved']['l']['track_vertex']==dict(mesh='Mannequin',vertex=251)
    for spec in fit['resolved'].values():
        assert (spec['start_frame'],spec['end_frame'],spec['active_start'],spec['active_end'])==(320,428,308,440)
    drift={}
    for label in ('before','after'):
        measured=protocol[label];check_regions(measured)
        row=measured['regions']['l'];samples=row['samples'];first=samples[0]['tracked_point']
        assert row['tracked_vertex']['mesh']=='Mannequin' and row['tracked_vertex']['vertex']==251
        assert .67<row['tracked_vertex']['weights']['foot_l']<.69 and .31<row['tracked_vertex']['weights']['calf_l']<.33
        assert row['sample_count']==217 and row['eligible_vertices']==105
        assert [s['frame'] for s in samples]==[320+k/2 for k in range(217)]
        drift[label]=max(math.hypot(s['tracked_point'][0]-first[0],s['tracked_point'][2]-first[2]) for s in samples)
        assert drift[label]==row['maximum_tangent_drift']
    assert .02650<drift['before']<.02651 and .000403<drift['after']<.000405
    check_regions(fit['after'])
    fitted_left=fit['after']['regions']['l']
    error=max(math.hypot(s['tracked_point'][0]-anchor[0],s['tracked_point'][2]-anchor[2]) for s in fitted_left['samples'])
    assert abs(error-protocol['fit']['regions']['l']['max_tangent_error'])<1e-12
    assert .00036<error<.000362
    assert .004954<fitted_left['minimum_distance']<.004955 and fitted_left['maximum_distance']<.005289
    for diagnostic in fit['diagnostics']:
        assert diagnostic['status']=='passed' and diagnostic['full_strength_frames']==109
        assert diagnostic['transition_frames']==24 and not diagnostic['failed_frames'] and not diagnostic['unreachable_frames']
    ground=fit['ground_after']
    assert ground['vertex_count']==8546 and len(ground['samples'])==1501
    assert [s['frame'] for s in ground['samples']]==[k/2 for k in range(1501)]
    clearance=min(s['minimum_y']-ground['ground_y'] for s in ground['samples'])
    assert clearance==protocol['fit']['minimum_ground_clearance'] and .004828<clearance<.004829
    tail=read(out/'tail_comparison.json')
    for joint in baseline['bake']['joints']:
        assert baseline['bake']['world_pos'][joint][440:]==fitted['bake']['world_pos'][joint][440:]
        assert baseline['bake']['local_quats'][joint][440:]==fitted['bake']['local_quats'][joint][440:]
    assert tail['max_joint_position_difference']==tail['max_local_rotation_difference_deg']==0
    invalid=read(folder/'invalid_edit.json')
    assert invalid['is_error'] and invalid['unchanged'] and invalid['source_hash_before']==invalid['source_hash_after']
    assert all(protocol[k] for k in ('invalid_vertex_preserved','read_only_inspection','source_poses_roots_cues_retained','restart_restored'))
    state_path=folder/'state'/(protocol['session_id']+'.json');state=read(state_path)
    assert state['implementation_hash']==IMPLEMENTATION_HASH and state['revision']==protocol['revision']==2
    assert state['source_hash']==protocol['fit']['source_hash']==protocol['export']['source_hash']
    assert state['plan']==fitted['plan'] and state['bake']==fitted['bake']
    snapshots[out/'checkpoint_snapshots/fitted_state.json']=state_path.read_bytes()
    cues=read(Path(protocol['export']['files']['cues_json']))
    assert cues['source_hash']==state['source_hash'] and cues['duration']==6.25
    cue_events=[(c['frame'],c['name'],c['value']) for c in cues['cues']]
    assert cue_events==[(m['frame'],m['name'],m['value']) for m in baseline['program']['markers']]
    assert len([x for x in cue_events if x==(650,'VFX','release')])==2
    artifacts.extend(Path(p) for p in protocol['export']['files'].values() if Path(p).is_file())
    artifacts.extend([folder/'invalid_edit.json',folder/'before.json',source_plan])
    for label in ('baseline','fitted'):artifacts.extend((folder/label).glob('*.json'))

    actual_geometry=geometry['result'];check_regions(actual_geometry['measurement'])
    assert actual_geometry['source_asset']==source_asset and len(actual_geometry['checks'])==3
    assert actual_geometry['tracked_point_independent_of_lowest_vertex'] and actual_geometry['invalid_member_rejected']
    assert actual_geometry['read_only_frame_preserved']
    reload_result=reloaded['result']
    assert reload_result['source_fps']==120 and reload_result['source_frames']==751
    assert reload_result['minimum_witnesses']==434 and reload_result['tracked_points']==217
    assert reload_result['max_world_error']==0
    assert sha(Path(reload_result['source_blend']))==reloaded['source_blend_sha256']
    reference=read(out/'render_baseline_reference.json')
    assert reference['reuse']['canonical_bake_equal']
    assert sha(Path(reference['reuse']['source_report']))==reference['reuse']['source_report_sha256']
    assert rendered['cases']['baseline']==reference['cases']['baseline']
    jobs=[geometry['job_id'],reloaded['job_id']]+[c['job_id'] for c in rendered['cases'].values()]
    for job in jobs:
        job_folder=root/'exports/.jobs'/job;terminal=read(job_folder/'job.json')
        assert terminal['status']=='complete' and terminal['exit_code']==0
        for a in terminal['artifacts']:
            assert sha(Path(a['path']))==a['sha256'];artifacts.append(Path(a['path']))
        artifacts.extend([job_folder/'job.json',job_folder/'blender.log'])
    for report in (geometry,reloaded):assert report['result']==read(root/'exports/.jobs'/report['job_id']/'result.json')
    videos=[]
    for label,case in rendered['cases'].items():
        result=case['result']
        assert result['source_asset']==source_asset and result['source_meshes']==['Mannequin']
        assert result['frames']==751 and result['source_fps']==120
        assert result['video_frame_indices']==list(range(376)) and result['video_fps']==60
        assert result['rendered_frames']==list(range(0,751,2))
        assert result['max_world_error']<.000016 and result['preview_world_error']<.000016
        assert read(Path(case['blend']).with_suffix('.json'))==result
        for video in result['render']['videos']:
            path=Path(video)
            probe=subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-count_frames','-show_entries',
                'stream=nb_read_frames,r_frame_rate,width,height,duration','-of','json',str(path)],capture_output=True,text=True,check=True,timeout=60)
            stream=json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames'])==376 and stream['r_frame_rate']=='60/1' and stream['width']==stream['height']==640
            decoded=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-f','null','-'],capture_output=True,text=True,check=True,timeout=60)
            assert not decoded.stderr.strip(),decoded.stderr
            videos.append(dict(label=label,path=str(path),sha256=sha(path),stream=stream,complete_decode=True))
            artifacts.append(path)
    assert len(videos)==6
    snapshots[out/'video_integrity.json']=json_bytes(dict(videos=videos,scope='Complete file decode and timing integrity only.'))
    selection=read(out/'selection.json');visual=read(out/'self_inspection/receipt.json');sheets=read(out/'self_inspection/sheets.json')
    assert selection['preferred_variant']=='protocol_r1/fitted' and not selection['aaa_accepted']
    assert not visual['aaa_accepted'] and not visual['independent_critic_round'] and visual['independent_rounds_already_used']==3
    assert visual['sheets_inspected']==len(sheets['sheets'])==19
    assert visual['frame_instances']==sheets['frame_instances']==608
    assert sum(w['frames'] for s in sheets['sheets'] for w in s['windows'])==608
    assert visual['inspected_sheets']==[dict(path=s['path'],sha256=s['sha256']) for s in sheets['sheets']]
    for sheet in sheets['sheets']:
        assert sha(Path(sheet['path']))==sheet['sha256'];artifacts.append(Path(sheet['path']))
    artifacts.extend(root/'scripts'/name for name in ('test_skin_anchors.py','verify_skin_anchors_protocol.py',
        'verify_skin_anchor_geometry.py','assemble_skin_anchor_inspection.py','verify_saved_skin_supports.py','record_skin_anchor_validation.py'))
    prior=[]
    for name,count in (('surface_support',207),('stopping_step',163),('blended_transitions',66),
                        ('phase_selection',43),('motion_retiming',72),('sequence_alignment',40)):
        path=root/'exports/quality_upgrade'/name/'validation.json';old=read(path)
        assert len(old['artifacts'])==count and all(sha(root/a['path'])==a['sha256'] for a in old['artifacts']),name
        prior.append(dict(checkpoint=name,artifact_hashes_verified=count,manifest_sha256=sha(path)))
    artifacts=list(dict.fromkeys(p.resolve() for p in artifacts))
    for path in artifacts:assert path.is_file() and path.is_relative_to(root),path
    for path,data in snapshots.items():preserve(path,data);artifacts.append(path)
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,python_tests=194,tool_count=78,packaged_source_files=79,package=package,
        source_asset=source_asset,source_plan_file=str(source_plan),source_plan_sha256=sha(source_plan),
        public_mcp=dict(tracked_vertex_inspection=True,tangent_anchor_fit=True,invalid_vertex_preserved=True,
            source_pose_root_gameplay_and_cues_retained=True,restart_restored=True),
        source_study=dict(frames=751,fps=120,duration=6.25,heel_drift=drift,drift_reduction_percent=100*(1-drift['after']/drift['before']),
            anchor=anchor,max_tangent_error=error,maximum_guide_adjustment=maximum,fit_regions=protocol['fit']['regions'],
            minimum_whole_skin_clearance=clearance,whole_skin_samples=1501,skin_vertices=8546,diagnostics=fit['diagnostics'],
            full_strength_frames=[320,428],active_frames=[308,440],tail_comparison=tail,cues=cue_events),
        original_geometry_checks=actual_geometry['checks'],reloaded_blend={k:v for k,v in reload_result.items() if k!='observations'},
        selection=selection,visual=visual,video_count=6,prior_checkpoints=prior,
        next_quality_constraint='Improve landing compression, body weight transfer and cast acting; a stable single skin point does not establish whole-body balance or consistent AAA animation.',
        artifacts=[dict(path=str(p.relative_to(root)),sha256=sha(p),size=p.stat().st_size) for p in artifacts])
    preserve(destination,json_bytes(record))
    assert all(sha(root/a['path'])==a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'],tests=194,implementation_hash=IMPLEMENTATION_HASH,artifacts=len(artifacts),
        heel_drift=drift,drift_reduction_percent=record['source_study']['drift_reduction_percent'],videos=len(videos),prior_checkpoints=prior)),flush=True)


if __name__=='__main__':main()
