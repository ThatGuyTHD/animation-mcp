"""Public MCP edits, restart persistence, Blender parity and optional native body contacts."""
import argparse
import asyncio
import copy
from datetime import timedelta
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.library import Library
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.studio_adapter import studio_call
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports'),'ANIMMCP_ENGINE':'fallback'}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],env=env,cwd=str(root))
    rig=Library().rig('r6_classic')
    target=K.vadd(rig.pivot(rig.root_joint),(.1,.35,-.2))
    r6=Plan(rig=rig.name,name='body_support_r6',fps=60,beats=[Beat('a',t=0,dur=0),Beat('b',t=.5,dur=0),Beat('z',t=2,dur=0)],
        constraints=[dict(id='body_support',kind='root_position',joint=rig.root_joint,from_beat='a',to_beat='z',
            offset=list(target),max_root_adjustment=.5,fade_in=.4,fade_out=.4)],
        markers=[MarkerSpec('b','VFX','support'),MarkerSpec('b','VFX','support')])
    if args.arm_contacts:
        chain=rig.chains['arm_r'];eff=chain['effector']
        point=K.vadd(K.vsub(rig.pivot(eff),rig.pivot(rig.root_joint)),
            K.qrot(K.q_from_euler_deg([65,0,-15]),chain['effector_offset']))
        r6.objects['vfx_focus']=dict(parent_joint=rig.root_joint,position=point)
        r6.constraints.append(dict(id='cast_hand',kind='position',chain='arm_r',from_beat='a',to_beat='z',
            target_object='vfx_focus',blend_space='effector',approach_offset=[0,.2,-.2],
            fade_in=.4,fade_out=.4,priority=1))
    r15=Plan.from_dict(json.loads(args.candidate.joinpath('plan.json').read_text(encoding='utf-8')))
    source_bake=json.loads(args.candidate.joinpath('bake.json').read_text(encoding='utf-8'))
    r15.markers.extend([MarkerSpec('f78','VFX','seated'),MarkerSpec('f78','VFX','seated')])
    rows=[];native_payload=[];native_reports={}
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label,source in (('R6',r6),('R15',r15)):
                plan=copy.deepcopy(source)
                if args.studio_id:
                    inspected=await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                        name='body_native_'+label,datamodel_type='Server')
                    profile=inspected['profile']
                    original=Library().rig(source.rig).raw
                    assert set(profile['joints'])==set(original['joints'])
                    shift=K.vsub(profile['joints'][profile['root_joint']]['pivot'],original['joints'][original['root_joint']]['pivot'])
                    assert max(K.vdist(profile['joints'][j]['pivot'],K.vadd(original['joints'][j]['pivot'],shift)) for j in profile['joints'])<.0001
                    for j in profile.get('parts',{}):
                        assert K.vdist(profile['parts'][j]['size'],original['parts'][j]['size'])<.0001
                    # Live coordinates use the actual model pivot. Translate
                    # external contact references and the declared ground into
                    # that measured space; retain every pose/root displacement.
                    profile['ground_y']=original.get('ground_y',0)+shift[1]
                    for obj in plan.objects.values():
                        if not obj.get('parent_joint'):
                            if 'position' in obj:obj['position']=list(K.vadd(obj['position'],shift))
                            for key in obj.get('keys',[]):key['position']=list(K.vadd(key.get('position',[0,0,0]),shift))
                    for c in plan.constraints:
                        if not c.get('target_object') and not c.get('target_joint') and c['kind']!='clearance':
                            c['offset']=list(K.vadd(c.get('offset',[0,0,0]),shift))
                    for lock in plan.foot_locks:
                        if lock.ground_y is not None:lock.ground_y+=shift[1]
                        if lock.anchor is not None:lock.anchor=K.vadd(lock.anchor,shift)
                    plan.metadata['native_coordinate_translation']=list(shift)
                    session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                    plan.rig=profile['name']
                else:
                    profile=Library().rig(plan.rig).raw
                    session=await call('create_rig_session',rig=plan.rig,engine='fallback',fps=60)
                sid=session['session_id'];constraints=copy.deepcopy(plan.constraints);objects=copy.deepcopy(plan.objects)
                plan.constraints=[];plan.objects={}
                changed=await call('set_plan',session_id=sid,expected_revision=session['revision'],plan_json=json.dumps(plan.to_dict()))
                fitted=await call('set_object_constraints',session_id=sid,expected_revision=changed['revision'],objects=objects,constraints=constraints)
                checked=await call('critique_motion',session_id=sid)
                assert all(c['status']=='passed' for c in checked['constraint_metrics']),checked['constraint_metrics']
                current=await call('get_plan',session_id=sid)
                invalid=copy.deepcopy(constraints);next(c for c in invalid if c['kind']=='root_position')['target_joint']=profile['root_joint']
                result=await client.call_tool('set_object_constraints',dict(session_id=sid,objects=objects,constraints=invalid))
                assert result.isError
                after=await call('get_plan',session_id=sid)
                assert after['revision']==current['revision'] and after['plan']==current['plan']
                if args.arm_contacts:
                    invalid=copy.deepcopy(constraints)
                    limb=next(c for c in invalid if c.get('blend_space')=='effector')
                    limb['pole_joint']='MissingContactFrame'
                    result=await client.call_tool('set_object_constraints',dict(session_id=sid,objects=objects,constraints=invalid))
                    assert result.isError
                    after=await call('get_plan',session_id=sid)
                    assert after['revision']==current['revision'] and after['plan']==current['plan']
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                saved=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'))
                assert saved['plan']['constraints']==json.loads(json.dumps(constraints))
                if label=='R15':
                    deviation=max(K.q_angle_deg(q,source_bake['local_quats'][j][f]) for j,quats in saved['bake']['local_quats'].items() for f,q in enumerate(quats))
                    root_deviation=max(K.vdist(a,b) for a,b in zip(saved['bake']['root_pos'],source_bake['root_pos']))
                    assert deviation<.0001 and root_deviation<.0001,(deviation,root_deviation)
                else:deviation=root_deviation=0.
                row=dict(label=label,session_id=sid,revision=current['revision'],constraints=checked['constraint_metrics'],export=exported,
                         rejected_edit_preserved=True,candidate_pose_error_deg=deviation,candidate_root_error=root_deviation)
                if args.studio_id:
                    body=next(c for c in constraints if c['kind']=='root_position')
                    landmarks={'body_support':dict(joint=body['joint'],offset=body.get('effector_offset',[0,0,0]))}
                    if args.arm_contacts:
                        for c in constraints:
                            if c.get('blend_space')!='effector':continue
                            chain=profile['chains'][c['chain']]
                            landmarks['contact_'+c['id']]=dict(joint=chain['effector'],offset=c.get('effector_offset',chain.get('effector_offset',[0,0,0])))
                            if c.get('target_joint'):
                                target_joint=c['target_joint'];target_offset=c.get('offset',[0,0,0])
                            else:
                                obj=objects[c['target_object']];assert obj.get('parent_joint') and not obj.get('keys')
                                target_joint=obj['parent_joint'];target_offset=K.vadd(obj.get('position',[0,0,0]),K.qrot(obj.get('quaternion',K.IDENTITY),c.get('offset',[0,0,0])))
                            landmarks['target_'+c['id']]=dict(joint=target_joint,offset=target_offset)
                    preview=await call('preview_motion_in_studio',studio_id=args.studio_id,session_id=sid,expected_revision=current['revision'],
                        model_path=['Workspace','AnimMCPQualityLab',label],observed_joints=list(profile['joints']),
                        observed_landmarks=landmarks)
                    row['native_job']=preview
                    (out/(label+'_pending.json')).write_text(json.dumps(preview,indent=2),encoding='utf-8')
                    while True:
                        await asyncio.sleep(2)
                        status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                        if status['status'] in ('complete','failed','cancelled'):break
                    assert status['status']=='complete',status
                    receipt=json.loads(Path(status['receipt']).read_text(encoding='utf-8'))
                    (out/(label+'_native_receipt.json')).write_text(json.dumps(dict(receipt=status['receipt'],landmarks=landmarks),indent=2),encoding='utf-8')
                    assert not receipt['missing_markers'],receipt['missing_markers']
                    desired=objects[body['target_object']]['position'] if body.get('target_object') else body['offset']
                    prog=saved['program'];contact=next(c for c in prog['constraints'] if c['kind']=='root_position')
                    start=contact['start']/60+body.get('fade_in',0);end=contact['end']/60-body.get('fade_out',0)
                    samples=[s for s in receipt['samples'] if start<=s['animation_time']<=end and 0<s['animation_time']<receipt['loaded_length']]
                    error=max(K.vdist(s['landmark_positions']['body_support'],desired) for s in samples)
                    assert len(samples)>=8 and error<.01,(len(samples),error)
                    row['native']=dict(receipt=status['receipt'],samples=len(samples),max_body_contact_error=error,
                        loaded_length=receipt['loaded_length'],missing_markers=receipt['missing_markers'])
                    if args.arm_contacts:
                        hand_metrics=[]
                        for c in prog['constraints']:
                            if c.get('blend_space')!='effector':continue
                            first=c['start']/60+c.get('fade_in',0);last=c['end']/60-c.get('fade_out',0)
                            samples=[s for s in receipt['samples'] if first<=s['animation_time']<=last and 0<s['animation_time']<receipt['loaded_length']-1e-6]
                            hand_error=max(K.vdist(s['landmark_positions']['contact_'+c['id']],s['landmark_positions']['target_'+c['id']]) for s in samples)
                            # Hand acquisition ends later than body acquisition:
                            # this candidate has only .25 s of full palm contact.
                            assert len(samples)>=3 and hand_error<.01,(c['id'],len(samples),hand_error)
                            hand_metrics.append(dict(id=c['id'],samples=len(samples),max_contact_error=hand_error))
                        row['native']['hand_contacts']=hand_metrics
                    native_payload.append(dict(label=label,profile=profile,landmarks=landmarks,animation=json.loads(Path(exported['files']['anim_json']).read_text(encoding='utf-8'))))
                    native_reports[label]=receipt
                await call('release_session_engine',session_id=sid)
                rows.append(row)
                (out/'progress.json').write_text(json.dumps(dict(status='running',cases=rows,native_payload=native_payload,
                    native_receipts={label:r.get('native',{}).get('receipt') for label,r in ((x['label'],x) for x in rows)}),indent=2),encoding='utf-8')
                print(json.dumps(dict(label=label,status='passed',native=row.get('native'))),flush=True)
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as client:
            await client.initialize()
            for row in rows:
                restored=unpack(await client.call_tool('critique_motion',dict(session_id=row['session_id'])))
                assert restored['constraint_metrics']==row['constraints']
                row['restart_restored']=True
    # Same native-measured program through Blender's canonical solve and sampled bake.
    parity=[]
    for row in rows:
        saved=json.loads((out/'state'/(row['session_id']+'.json')).read_text(encoding='utf-8'))
        from animation_mcp.schemas import Program
        engine=BlenderEngine()
        try:
            profile=next(p['profile'] for p in native_payload if p['label']==row['label']) if native_payload else Library().rig(saved['plan']['rig']).raw
            engine.new_scene(profile,60);engine.solve(Program.from_dict(saved['program']));actual=engine.bake()
            error=max(K.vdist(p,saved['bake']['world_pos'][j][f]) for j,positions in actual.world_pos.items() for f,p in enumerate(positions))
            assert error<.00003,error
            parity.append(dict(label=row['label'],max_world_error=error))
        finally:engine.close()
    comparisons=compare(native_payload,native_reports) if native_payload else {}
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,effector_controls_checked=args.arm_contacts,cases=rows,blender_parity=parity,native_curve_comparison=comparisons,
        scope='Native point/curve telemetry and offline source geometry checks; no native bench context, client video, audio or new independent visual acceptance.')
    if any(v['max_joint_error']>=.003 or v.get('max_landmark_error',0)>=.003 for v in comparisons.values()):report['status']='failed'
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    assert report['status']=='passed',comparisons
    print(json.dumps(dict(status='passed',report=str(out/'report.json'),parity=parity,native=comparisons)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id')
    p.add_argument('--arm-contacts',action='store_true')
    p.add_argument('--candidate',type=Path,default=Path('exports/quality_upgrade/body_contact/probe_r7/r15_aligned_fitted'))
    asyncio.run(main(p.parse_args()))
