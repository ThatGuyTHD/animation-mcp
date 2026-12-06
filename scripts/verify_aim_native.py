"""Exercise target-driven aiming with native R6/R15 contact and cue playback."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from test_sequence_alignment import SequenceAlignmentTests
from verify_joint_motion_protocol import unpack


async def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);root=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    fixture=SequenceAlignmentTests();fixture.setUp();rows=[];payload=[];receipts={}
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label,rig_name,arm in [('R6','r6_classic','Right Arm'),('R15','r15_native','RightUpperArm')]:
                measured=await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                    name='aim_native_'+label,datamodel_type='Server')
                profile=measured['profile'];rig=RigProfile.load(profile)
                assert len(rig.joints)==(6 if label=='R6' else 15)
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=60))['session_id']
                turn,walk=fixture.clips(rig_name);turn.rig=walk.rig=rig.name
                await call('assemble_sequence',session_id=sid,name='native_aim_'+label,clips=[dict(plan=turn.to_dict(),transition=0),
                    dict(plan=walk.to_dict(),transition=.2,heading_alignment='match')])
                await call('solve_animation',session_id=sid)
                state=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'))
                plan=state['plan'];bake=state['bake'];chain=rig.chains['arm_r'];eff=chain['effector'];offset=chain.get('effector_offset',[0,0,0])
                guides=[]
                for frame in range(bake['frames']):
                    p,q=world_transforms(rig,{j:qs[frame] for j,qs in bake['local_quats'].items()},bake['root_pos'][frame])
                    guides.append(dict(time=frame/60,position=K.vadd(p[eff],K.qrot(q[eff],offset))))
                plan['objects']['held_tip']=dict(keys=guides)
                plan['constraints']=[dict(id='held_tip',kind='position',chain='arm_r',target_object='held_tip',
                    from_beat='f0',to_beat=f"f{bake['frames']-1}",fade_in=.2,fade_out=.2,blend_space='effector',preserve_bend=True)]
                head_height=rig.pivot('Head')[1]-rig.pivot(rig.root_joint)[1]
                plan['objects']['attention']=dict(parent_joint=rig.root_joint,keys=[
                    dict(time=0,position=[2,head_height+.4,-4],ease='spline'),
                    dict(time=.9,position=[-2,head_height+.2,-4],ease='spline'),
                    dict(time=1.8,position=[1,head_height+.4,-4],ease='spline')])
                plan['constraints'].append(dict(id='attention',kind='aim',joint='Head',target_object='attention',
                    from_beat='f0',to_beat=f"f{bake['frames']-1}",fade_in=.2,fade_out=.2,max_angle_deg=75,
                    orientation_tolerance_deg=.2,priority=10))
                await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
                layer=await call('add_pose_layer',session_id=sid,stage='before_contacts',layer_id='gaze_and_arm',keys=[
                    dict(time=0,joints={'Head':[0,0,0],arm:[0,0,0]}),
                    dict(time=.8,joints={'Head':[8,25,0],arm:[15,0,0]}),
                    dict(time=1.8,joints={'Head':[0,0,0],arm:[0,0,0]})])
                await call('solve_animation',session_id=sid)
                fitted=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'))
                assert all(d['status']=='passed' for d in fitted['bake']['diagnostics'])
                assert len(fitted['plan']['pose_layers'])==1 and len(fitted['plan']['constraints'])==2
                assert fitted['program']['markers']==state['program']['markers']
                export=await call('export_for_roblox',session_id=sid,serve=False)
                landmarks={'gaze':dict(joint='Head',offset=[0,0,-1]),'held_tip':dict(joint=eff,offset=offset)}
                preview=await call('preview_motion_in_studio',studio_id=args.studio_id,session_id=sid,expected_revision=layer['revision'],
                    model_path=['Workspace','AnimMCPQualityLab',label],observed_joints=list(profile['joints']),observed_landmarks=landmarks)
                (out/(label+'_pending.json')).write_text(json.dumps(preview,indent=2),encoding='utf-8')
                while True:
                    await asyncio.sleep(2);status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                    if status['status'] in ('complete','failed','cancelled'):break
                assert status['status']=='complete',status
                receipt=json.loads(Path(status['receipt']).read_text(encoding='utf-8'));assert not receipt['missing_markers']
                payload.append(dict(label=label,profile=profile,landmarks=landmarks,animation=json.loads(Path(export['files']['anim_json']).read_text(encoding='utf-8'))))
                receipts[label]=receipt
                folder=out/label;folder.mkdir()
                for name,value in [('rig',profile),('plan',fitted['plan']),('program',fitted['program']),('bake',fitted['bake'])]:
                    (folder/(name+'.json')).write_text(json.dumps(value,indent=2),encoding='utf-8')
                rows.append(dict(label=label,session_id=sid,layer=layer,receipt=status['receipt'],export=export,markers=receipt['markers'],
                    missing_markers=receipt['missing_markers'],diagnostics=fitted['bake']['diagnostics']))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,status='passed')),flush=True)
    comparison=compare(payload,receipts)
    for row in comparison.values():assert row['max_joint_error']<.003 and row['max_landmark_error']<.003,row
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,studio_id=args.studio_id,cases=rows,comparison=comparison,
        scope='Actual native R6/R15 exported joints and head ray, a moving attached aim target, a held tip, contact fades, an acting layer and duplicate cue telemetry. Test motion is not an artistic acceptance sample.')
    (out/'payload.json').write_text(json.dumps(payload),encoding='utf-8')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id',required=True)
    asyncio.run(main(p.parse_args()))
