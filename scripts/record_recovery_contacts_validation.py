"""Bind the measured contact correction without declaring artistic acceptance."""
from datetime import datetime,timezone
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH,digest
from author_model_plants import metrics,transition_metrics
from record_surface_support_validation import read,sha,preserve,json_bytes
from render_aim_workflows import CODE


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/recovery_contacts'
    target=out/'validation.json';assert not target.exists()
    prior_path=root/'exports/quality_upgrade/roll_travel/validation.json';prior=read(prior_path)
    assert IMPLEMENTATION_HASH==prior['implementation_hash']=='5ee623aaaa4edc31bdd9d60fa14d8a56217ba8b46c5b2267d13a3094a5bdaf67'
    assert len(prior['artifacts'])==337 and prior['tests']==292
    for row in prior['artifacts']:assert sha(root/row['path'])==row['sha256'],row['path']
    before=read(out/'reproduction_before.json')
    assert before['previous_turn']=='progress' and before['previous_checkpoint_sha256']==sha(prior_path)
    assert before['verified_previous_artifacts']==337
    artifacts=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
               and p.name!='validation_console.txt']+[prior_path]
    source=root/'exports/quality_upgrade/roll_travel/protocol_r3/combat/authored'
    source_bake=read(source/'bake.json');asset=read(source/'rig.json')['mesh_source']
    assert sha(Path(asset['path']))==asset['sha256']=='69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    reports={}
    for run,last in [('protocol_r2',683),('protocol_r3',960)]:
        p=read(out/run/'report.json');reports[run]=p
        assert p['status']=='passed' and p['implementation_hash']==IMPLEMENTATION_HASH
        assert p['source']['sha256']==sha(source/'plan.json') and p['source_asset']==asset
        state=read(out/run/'state'/(p['session_id']+'.json'))
        assert state['revision']==p['revision'] and state['implementation_hash']==IMPLEMENTATION_HASH and p['restart_restored']
        for key in ('plan','program','bake'):assert state[key]==read(out/run/'fitted'/(key+'.json'))
        a=read(out/run/'baseline/bake.json');z=state['bake'];assert a==source_bake
        base_plan=read(out/run/'baseline/plan.json');base_program=read(out/run/'baseline/program.json')
        guided=read(out/run/'guided/plan.json');assert state['plan']['metadata']['surface_support_source']==guided
        assert p['maximum_neutral_guide_world_change']<1e-10
        assert z['root_pos']==a['root_pos'] and state['program']['gameplay_root']==base_program['gameplay_root']
        assert state['plan']['beats']==base_plan['beats'] and state['program']['markers']==base_program['markers']
        assert len(state['program']['markers'])==18 and p['frames']==961 and p['fps']==120
        assert p['maximum_unaffected_rotation_error_deg']<.00001
        specs=read(out/run/'derived_guides.json')['specs'];anchors=read(out/run/'anchors.json')
        tracked_before=read(out/run/'before_regions.json');tracked_after=read(out/run/'after_regions.json')
        for name,spec in specs.items():
            assert spec['start_frame']==607 and spec['end_frame']==last
            assert p['before'][name]==metrics(tracked_before[name],607,last,anchors[name]['position'])
            assert p['after'][name]==metrics(tracked_after[name],607,last,anchors[name]['position'])
            assert p['after'][name]['maximum_tangent_drift']<.002
            assert abs(p['after'][name]['minimum_clearance']-.005)<.002
            assert abs(p['after'][name]['maximum_clearance']-.005)<.002
            assert p['supports'][name]['tangent_anchor']==anchors[name]
            if run=='protocol_r3':
                assert p['transitions'][name]['before']==transition_metrics(tracked_before[name],spec)
                assert p['transitions'][name]['after']==transition_metrics(tracked_after[name],spec)
                assert p['transitions'][name]['after']['release']['sample_count']==1
        exported=p['export'];assert exported['source_hash']==state['source_hash'] and exported['revision']==state['revision']
        cues=read(Path(exported['files']['cues_json']))
        assert cues['source_hash']==state['source_hash'] and len(cues['cues'])==18
        assert [(c['frame'],c['name'],c['value']) for c in cues['cues']]==[(c['frame'],c['name'],c['value']) for c in state['program']['markers']]
        for value in exported['files'].values():
            path=Path(value)
            if path.is_file():artifacts.append(path)
    diagnosis=read(out/'short_release_diagnosis.json');assert diagnosis['status']=='rejected_as_selected_candidate'
    for name,row in diagnosis['transitions'].items():
        assert row['before']['release']['endpoint_tangent_travel']<.006
        assert row['after']['release']['endpoint_tangent_travel']>.18
    pose=read(out/'pose_preservation.json')
    assert pose['root_exact'] and pose['first_changed_frame']==597 and pose['maximum_world_change_before_acquisition']<1e-10
    assert max(pose['maximum_limb_local_rotation_change_deg'].values())<15.3
    packages={}
    for run in ('package','package_r2'):
        p=read(out/run/'report.json');assert p['status']=='passed' and p['source_files_compared']==83 and p['tool_count']==78
        wheel=Path(p['wheel']);assert sha(wheel)==p['sha256'] and wheel.stat().st_size==p['size_bytes'];artifacts.append(wheel);packages[run]=p
    package=packages['package_r2'];wheel=Path(package['wheel'])
    assert package['sha256']=='005b053e7f4fdf16ca1ae58ab773a14b668afdbdec590ad635a7a1baaddd40e9' and package['size_bytes']==325437
    jobs=[];rendered={}
    for run,protocol in [('render','protocol_r2'),('render_sustained','protocol_r3')]:
        report=read(out/run/'report.json');assert report['status']=='passed' and report['implementation_hash']==IMPLEMENTATION_HASH
        folder=root/'exports/.jobs'/report['job_id'];job=read(folder/'job.json')
        code=CODE.replace('SOURCE',repr(str(out/protocol/'fitted'))).replace("forward_axis='positive_y'","forward_axis='negative_y'")
        code=code.replace("framing='follow'","framing='static'").replace('size=512','size=640')
        assert job['status']=='complete' and job['exit_code']==0
        assert job['code_hash']==digest(code)==digest((folder/'author.py').read_text(encoding='utf-8'))
        for row in job['artifacts']:
            path=Path(row['path']);assert sha(path)==row['sha256'];artifacts.append(path)
        artifacts.extend([folder/'job.json',folder/'blender.log'])
        actual=read(folder/'result.json');assert {k:v for k,v in actual.items() if k!='ground'}==report['result']
        assert actual['source_asset']==asset and actual['source_meshes']==['Mannequin'] and actual['repeat_exact']
        assert actual['max_world_error']<.0001 and actual['max_rotation_error_deg']<.002 and actual['preview_world_error']<.0001
        assert actual['source_frames']==961 and actual['video_frames']==481 and actual['video_fps']==60
        assert actual['render']['framing']=='static' and report['required_minimum_clearance']==.004
        ground=actual['ground'];assert len(ground['samples'])==1921 and ground['vertex_count']==8546
        minimum=min(s['minimum_y'] for s in ground['samples'])-ground['ground_y']
        assert abs(minimum-actual['minimum_skin_clearance'])<1e-12 and minimum>=.004
        jobs.append(dict(job_id=report['job_id'],role=run));rendered[run]=actual
    media=read(out/'media/report.json');assert media['status']=='verified_media' and len(media['frames'])==20
    baseline_report=root/'exports/quality_upgrade/roll_travel/render_r2/report.json'
    baseline_render=read(baseline_report)
    assert read(Path(baseline_render['result']['source'])/'bake.json')==source_bake
    for label,render_report in [('baseline',baseline_report),('fitted',out/'render_sustained/report.json')]:
        case=media['cases'][label];assert case['render_report']['sha256']==sha(render_report)
        render=read(render_report)['result']['render']
        for view,video in case['videos'].items():
            assert video['full_decode_passed'] and sha(Path(video['file']['path']))==video['file']['sha256']
            assert video['file']['path'] in render['videos'] and video['probe']['nb_read_frames']=='481'
            assert video['probe']['avg_frame_rate']=='60/1'
            artifacts.extend(Path(render['views'][view][f]) for f in media['frames'])
    author=read(out/'author_inspection.json');assert author['implementation_hash']==IMPLEMENTATION_HASH
    assert author['new_independent_rounds']==0 and author['previous_independent_rounds_exhausted']==3
    assert not any(author[k] for k in ('aaa_accepted','continuous_playback_visually_reviewed','native_runtime_acceptance','independent_visual_acceptance'))
    assert set(author['viewed_sheets'])=={Path(s['file']['path']).relative_to(out).as_posix() for s in media['sheets']}
    artifacts.extend(root/path for path in author['additional_viewed_images'])
    snapshots={}
    for run in ('protocol_r2','protocol_r3'):
        for path in (out/run/'state').glob('*.json'):snapshots[out/'checkpoint_snapshots'/run/path.name]=path.read_bytes()
    for relative in ('scripts/author_model_plants.py','scripts/render_roll_travel.py','scripts/inspect_model_plants_media.py',
        'scripts/write_recovery_contacts_report.py','scripts/record_recovery_contacts_validation.py',
        'scripts/render_aim_workflows.py','scripts/verify_wheel.py','scripts/verify_sequence_objects_protocol.py',
        'scripts/verify_joint_motion_protocol.py','assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md'):
        snapshots[out/'checkpoint_snapshots'/relative]=(root/relative).read_bytes()
    for path,data in snapshots.items():preserve(path,data);artifacts.append(path)
    bound=[dict(path=p.relative_to(root).as_posix(),sha256=sha(p),size_bytes=p.stat().st_size) for p in sorted(set(p.resolve() for p in artifacts))]
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),implementation_hash=IMPLEMENTATION_HASH,
        previous_checkpoint=dict(path=prior_path.relative_to(root).as_posix(),sha256=sha(prior_path),verified_artifacts=337),
        core_unchanged=True,applicable_core_tests=292,new_core_tests=0,tools=78,packaged_files=83,
        wheel=dict(path=wheel.relative_to(root).as_posix(),sha256=sha(wheel),size_bytes=wheel.stat().st_size),source_asset=asset,jobs=jobs,
        selected_variant='sustained_measured_recovery_and_standing_combo_plants',source_baseline_exact=True,
        short_contact_rejected_due_to_release_drift=True,before=reports['protocol_r3']['before'],after=reports['protocol_r3']['after'],
        minimum_sampled_skin_clearance=rendered['render_sustained']['minimum_skin_clearance'],frames=961,fps=120,cues=18,
        continuous_visual_playback_acceptance=False,new_independent_critic_rounds=0,aaa_accepted=False,
        independent_visual_acceptance=False,native_runtime_acceptance=False,goal_complete=False,artifacts=bound)
    preserve(target,json_bytes(record));print(json.dumps(dict(status=record['status'],artifacts=len(bound),aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
