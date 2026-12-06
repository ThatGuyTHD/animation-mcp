"""Public smooth-target edits and retiming with actual R6/R15 transport."""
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
from animation_mcp.foot_contacts import sole_geometry
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    rows=[];payload=[];receipts={}
    async with stdio_client(params) as (read,send):
        async with ClientSession(read,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label in ('R6','R15'):
                profile=(await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                    name='object_curve_native_'+label,datamodel_type='Server'))['profile']
                rig=RigProfile.load(profile);chain=rig.chains['arm_l'];offset,_=sole_geometry(rig,chain)
                landmarks={'hand_tip':dict(joint=chain['effector'],offset=list(offset))};joint=chain['joints'][0]
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=60))['session_id']
                await call('author_poses',session_id=sid,name='smooth_target_'+label,duration=1.4,poses=[
                    dict(id='a',time=0,joints={joint:[0,0,0]}),dict(id='turn',time=.4,joints={joint:[40,0,0]},ease='spline'),
                    dict(id='hold',time=1,joints={joint:[70,0,0]},ease='spline'),dict(id='z',time=1.4,joints={joint:[70,0,0]},ease='spline')])
                await call('add_markers',session_id=sid,markers=[dict(at_beat='hold',name='VFX',value='pulse')]*2+
                    [dict(at_beat='z',name='VFX',value='finish')])
                pivot=rig.pivot(rig.root_joint)
                keys=[dict(time=t,position=K.vadd(pivot,p),quaternion=K.q_from_euler_deg([0,y,0]),ease='spline')
                    for t,p,y in [(0,(0,0,0),0),(.4,(.2,.08,-.05),25),(1,(.35,.1,-.2),70),(1.4,(.35,.1,-.2),70)]]
                objects=json.loads(json.dumps({'guide':dict(keys=keys)}))
                constraints=[dict(id='guide_body',kind='root_position',joint=rig.root_joint,target_object='guide',
                    offset=[.08,0,0],effector_offset=[.08,0,0],from_beat='a',to_beat='z',max_root_adjustment=.8)]
                await call('set_object_constraints',session_id=sid,objects=objects,constraints=constraints)
                before=await call('get_plan',session_id=sid)
                bad=copy.deepcopy(objects);bad['guide']['keys'][1]['ease']='invalid'
                invalid=await client.call_tool('set_object_constraints',dict(session_id=sid,objects=bad,constraints=constraints))
                assert invalid.isError and await call('get_plan',session_id=sid)==before
                await call('retime_animation',session_id=sid,keys=[dict(time=0,source_time=0),dict(time=1,source_time=1),
                    dict(time=1.4,source_time=1),dict(time=1.8,source_time=1.4)])
                current=await call('get_plan',session_id=sid)
                assert current['plan']['metadata']['retime_source']['objects']==objects
                assert len(current['plan']['objects']['guide']['keys'])==109
                measured=await call('inspect_motion_landmarks',session_id=sid,landmarks=landmarks,start_time=1,end_time=1.4)
                assert measured['aggregate']['peak_speed']<1e-8
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                preview=await call('preview_motion_in_studio',studio_id=args.studio_id,session_id=sid,
                    expected_revision=current['revision'],model_path=['Workspace','AnimMCPQualityLab',label],
                    observed_joints=list(profile['joints']),observed_landmarks=landmarks)
                (out/(label+'_pending.json')).write_text(json.dumps(preview,indent=2),encoding='utf-8')
                while True:
                    await asyncio.sleep(2)
                    status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                    if status['status'] in ('complete','failed','cancelled'):break
                assert status['status']=='complete',status
                receipt=json.loads(Path(status['receipt']).read_text(encoding='utf-8'));assert not receipt['missing_markers']
                pulses=[m for m in receipt['markers'] if m['value']=='pulse']
                assert len(pulses)==2 and all(abs(m['animation_time']-1)<.04 for m in pulses)
                rows.append(dict(label=label,session_id=sid,revision=current['revision'],native_receipt=status['receipt'],
                    export=exported,invalid_edit_preserved=True,hold_measurement=measured))
                receipts[label]=receipt;payload.append(dict(label=label,profile=profile,landmarks=landmarks,
                    animation=json.loads(Path(exported['files']['anim_json']).read_text(encoding='utf-8'))))
                await call('release_session_engine',session_id=sid)
                (out/'progress.json').write_text(json.dumps(dict(cases=rows),indent=2),encoding='utf-8')
                print(json.dumps(dict(label=label,status='passed')),flush=True)
    async with stdio_client(params) as (read,send):
        async with ClientSession(read,send) as client:
            await client.initialize()
            for row in rows:
                value=unpack(await client.call_tool('get_plan',dict(session_id=row['session_id'])))
                assert value['revision']==row['revision'] and value['plan']['metadata']['retime_source']['objects']['guide']['keys'][1]['ease']=='spline'
                row['restart_restored']=True
    comparisons=compare(payload,receipts)
    assert all(r['max_joint_error']<.003 and r['max_landmark_error']<.003 for r in comparisons.values())
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,native_comparison=comparisons,
        scope='Actual native transport of eased target position and rotated offset, coupled authored limb motion, shared-clock retiming and exact hold; not an artistic or support acceptance test.')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',native=comparisons)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id',required=True)
    asyncio.run(main(p.parse_args()))
