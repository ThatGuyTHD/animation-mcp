"""Capture a complete native preview receipt in the named, owned testing lab.

Run after starting Play in Animation MCP Testing Place. Only lab models/clones
are touched. The report is telemetry, not visual or gameplay acceptance.
"""
import argparse
import asyncio
import json
import uuid
from pathlib import Path
from animation_mcp.studio_adapter import studio_call,operation_code,read_preview_report
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan,MarkerSpec
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.retarget import retarget
from animation_mcp.roblox_export import build_anim_json
from animation_mcp.sessions import digest,IMPLEMENTATION_HASH
from animation_mcp import kinematics as K


async def main(studio_id,revision,motion_file=None,fit_observed_feet=False,selected_rigs=None,study=None,pose_support=False):
    folder=Path('exports/quality_upgrade/studio');folder.mkdir(parents=True,exist_ok=True)
    if pose_support and not fit_observed_feet:raise ValueError('Pose support verification requires observed source contacts')
    if study:
        if motion_file or fit_observed_feet:raise ValueError('Choose an authored study or source motion')
        data=None
    elif motion_file:
        from animation_mcp.motion_data import load_joint_motion
        data=load_joint_motion(motion_file)
    else:
        rows=json.loads(Path('exports/quality_upgrade/sourced/r2/report.json').read_text())
        reference=next(r for r in rows if r['rig']=='quaternius_mannequin' and r['action']=='Punch_Cross')
        from animation_mcp.motion_assets import imported_result
        data=imported_result(reference['import_job_id'])
    lib=Library();engine=FallbackEngine()
    if data:
        source=RigProfile.load(data['rig']);source_plan=Plan.from_dict(data['plan'])
        lib._rigs[source.name]=source
        engine.new_scene(source.raw,source_plan.fps);engine.solve(compile_plan(source_plan,lib));source_bake=engine.bake()
    measurement=operation_code({},r'''
assert(game.PlaceId==126793210818305,'Expected Animation MCP Testing Place')
local lab=workspace:FindFirstChild('AnimMCPQualityLab')
assert(lab and lab:GetAttribute('Owner')=='Animation MCP quality validation','Expected owned test lab')
local result={}
for _,name in ipairs({'R6','R15'}) do
    local model=lab[name]
    local box,size=model:GetBoundingBox()
    model:PivotTo(model:GetPivot()+Vector3.new(0,-box.Position.Y+size.Y/2,0))
    local profile=IO.inspectRig(model,'native_'..name)
    profile.ground_y=-model:GetPivot().Position.Y
    result[name]=profile
end
return game:GetService('HttpService'):JSONEncode(result)
''')
    rigs=await studio_call('execute_luau',dict(studio_id=studio_id,datamodel_type='Server',code=measurement),studio_id)
    (folder/f'native_measured_r{revision}.json').write_text(json.dumps(rigs,indent=2))
    payload=[];expected={};plans={}
    for name,raw in rigs.items():
        if selected_rigs and name not in selected_rigs:continue
        rig=RigProfile.load(raw);lib._rigs[rig.name]=rig
        if study:
            from animation_mcp.motion_studies import build_study
            plan=build_study(study,rig,fps=30)
        else:
            plan=retarget(source_plan,source_bake,source,rig,ground_mode='prevent_penetration')
        if fit_observed_feet:
            if not motion_file:raise ValueError('Observed foot fitting requires an explicit motion file')
            from verify_foot_contacts import observed_spans
            from animation_mcp.schemas import FootLock
            observations=json.loads(Path(motion_file).read_text())['contact_observations']
            plan.foot_locks=[FootLock(**{**s,'ground_y':rig.raw['ground_y']}) for s in
                observed_spans(observations,plan.fps,source_bake.frames)]
            if pose_support and name=='R6':
                for lock in plan.foot_locks:
                    lock.root_adjustment='pose';lock.contact_point='support'
        plan.markers=([MarkerSpec(plan.beats[len(plan.beats)//2].id,'VFX','support_test'),
                       MarkerSpec(plan.beats[len(plan.beats)//2].id,'VFX','support_test'),
                       MarkerSpec(plan.beats[-1].id,'VFX','cleanup_test')] if study else
                      [MarkerSpec('f'+str(round((source_bake.frames-1)/2)),'VFX','release_test'),
                       MarkerSpec('f'+str(source_bake.frames-1),'VFX','cleanup_test')]
                      if motion_file else [MarkerSpec('f30','VFX','impact_test')])
        prog=compile_plan(plan,lib);engine.new_scene(rig.raw,plan.fps);engine.solve(prog);bake=engine.bake()
        animation=build_anim_json(bake,prog,plan,rig,tol_deg=.1)
        animation['provenance']=dict(session_id='native_quality_validation',revision=revision,
            source_hash=digest(dict(plan=plan.to_dict(),rig=rig.raw,implementation_hash=IMPLEMENTATION_HASH)))
        from animation_mcp.foot_contacts import sole_geometry
        from animation_mcp.studio_adapter import prepare_landmarks
        landmarks={c:dict(joint=rig.chains[c]['effector'],offset=sole_geometry(rig,rig.chains[c])[0]) for c in ('leg_l','leg_r')}
        for d in bake.diagnostics:
            if d.get('source')=='foot_lock':
                c=d['resolved_contact']
                landmarks[c['id']]=dict(joint=rig.chains[c['chain']]['effector'],offset=c['effector_offset'])
        payload.append(dict(label=name,profile=raw,animation=animation,observed_joints=rig.order,
                            observed_landmarks=prepare_landmarks(raw,landmarks),
                            path=['Workspace','AnimMCPQualityLab',name],job_id=uuid.uuid4().hex))
        expected[name]=bake
        plans[name]=plan.to_dict()
    (folder/f'native_payload_r{revision}.json').write_text(json.dumps(payload))
    (folder/f'native_plans_r{revision}.json').write_text(json.dumps(plans))
    code=operation_code(payload,r'''
assert(game.PlaceId==126793210818305,'Expected Animation MCP Testing Place')
local reports={}
for _,item in ipairs(DATA) do IO.preview(item,IO.resolve(item.path),item.job_id) end
local deadline=os.clock()+12
while os.clock()<deadline do
    local all=true
    for _,item in ipairs(DATA) do
        local status=IO.previewStatus(item.job_id,false)
        reports[item.label]=status
        if status.status=='playing' or status.status=='preparing' then all=false end
    end
    if all then break end
    task.wait(.05)
end
return game:GetService('HttpService'):JSONEncode(reports)
''')
    statuses=await studio_call('execute_luau',dict(studio_id=studio_id,datamodel_type='Server',code=code),studio_id)
    if not isinstance(statuses,dict) or set(statuses)!=set(expected):
        raise RuntimeError('Native status reply was incomplete; preserve outputs and inspect Studio')
    reports={item['label']:await read_preview_report(studio_id,item['job_id']) for item in payload}
    if any(r.get('status') not in ('complete','failed','cancelled') for r in reports.values()):
        raise RuntimeError('Native preview did not finish; full telemetry was not retrieved')
    (folder/f'native_runtime_r{revision}.json').write_text(json.dumps(reports,indent=2))
    summary={}
    for name,r in reports.items():
        bake=expected[name]
        rows=[]
        for sample in r['samples']:
            t=sample['animation_time']*bake.fps
            if t<=0 or t>=bake.frames-1:continue
            a=int(t);b=min(a+1,bake.frames-1)
            for joint,p in sample['joint_positions'].items():
                value=K.vlerp(bake.world_pos[joint][a],bake.world_pos[joint][b],t-a)
                rows.append(dict(joint=joint,time=sample['animation_time'],error=K.vdist(p,value)))
        worst=sorted(rows,key=lambda x:x['error'],reverse=True)[:5]
        summary[name]={k:r.get(k) for k in ('status','reason','native_ended','max_animation_time','loaded_length','measured_frames','mean_frame_dt','p95_frame_dt','missing_markers')}
        summary[name].update(sample_count=len(r['samples']),worst_joint_samples=worst,
                             evidence_scope='Native Animator telemetry; visual, audio and gameplay acceptance pending')
        if fit_observed_feet or study:
            from animation_mcp.constraints import contact_fade
            contacts=[d['resolved_contact'] for d in bake.diagnostics if d.get('source')=='foot_lock']
            errors=[]
            for sample in r['samples']:
                frame=sample['animation_time']*bake.fps
                for c in contacts:
                    if 0<frame<bake.frames-1 and c['start']<=frame<=c['end'] and contact_fade(c,frame,bake.fps)>=1-1e-8:
                        errors.append(K.vdist(sample['landmark_positions'][c['id']],c['offset']))
            summary[name]['native_plant_samples']=len(errors)
            summary[name]['native_max_plant_error']=max(errors,default=None)
            summary[name]['fitted_contact_diagnostics']=bake.diagnostics
    (folder/f'native_summary_r{revision}.json').write_text(json.dumps(summary,indent=2))
    from compare_native_payload import compare
    curves=compare(payload,reports)
    (folder/f'native_curve_comparison_r{revision}.json').write_text(json.dumps(curves,indent=2))
    print(json.dumps({name:{k:v for k,v in row.items() if k!='fitted_contact_diagnostics'} for name,row in summary.items()},indent=2))
    assert all(r['status']=='complete' for r in reports.values()),'Native playback did not complete'
    assert all(not r.get('missing_markers') for r in reports.values()),'Expected native markers were not observed'
    assert all(s['samples'] and s['max_joint_error']<.03 for s in curves.values()),'Native joint trajectories differ from the exported curves'
    if fit_observed_feet or study:
        assert all(v['native_plant_samples']>30 and v['native_max_plant_error']<.015 for v in summary.values()),'Native planted sole samples lost contact'


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--studio-id',required=True);p.add_argument('--revision',type=int,required=True)
    p.add_argument('--motion')
    p.add_argument('--fit-observed-feet',action='store_true')
    p.add_argument('--rigs',nargs='+',choices=['R6','R15'])
    p.add_argument('--study',choices=['weight_shift'])
    p.add_argument('--pose-support',action='store_true')
    args=p.parse_args();asyncio.run(main(args.studio_id,args.revision,args.motion,args.fit_observed_feet,args.rigs,args.study,args.pose_support))
