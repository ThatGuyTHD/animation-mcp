"""Native selected-axis steering retains independent visual-root and cue motion."""
import argparse
import asyncio
from datetime import timedelta
import json
import math
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from test_sequence_alignment import SequenceAlignmentTests
from verify_joint_motion_protocol import unpack


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream: json.dump(value, stream, indent=2, allow_nan=False)


async def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);root=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    fixture=SequenceAlignmentTests();fixture.setUp();rows=[];payload=[];receipts={}
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label,rig_name in [('R6','r6_classic'),('R15','r15_native')]:
                measured=await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                    name='body_axes_native_'+label,datamodel_type='Server')
                profile=measured['profile'];rig=RigProfile.load(profile)
                assert len(rig.joints)==(6 if label=='R6' else 15)
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=60))['session_id']
                turn,walk=fixture.clips(rig_name);turn.rig=walk.rig=rig.name
                await call('assemble_sequence',session_id=sid,name='native_body_axes_'+label,clips=[dict(plan=turn.to_dict(),transition=0),
                    dict(plan=walk.to_dict(),transition=.2,heading_alignment='match')])
                await call('add_pose_layer',session_id=sid,stage='before_contacts',layer_id='vertical_motion',keys=[
                    dict(time=0,root_offset=[0,.1,0]),dict(time=.9,root_offset=[0,.3,0]),dict(time=1.8,root_offset=[0,.1,0])])
                await call('solve_animation',session_id=sid)
                baseline=read(out/'state'/(sid+'.json'));plan=baseline['plan'];bake=baseline['bake']
                guides=[dict(time=f/60,position=[p[0]+.08*math.sin(math.pi*f/(bake['frames']-1)),1000,1000])
                        for f,p in enumerate(bake['world_pos'][rig.root_joint])]
                plan['objects']['body_guide']=dict(keys=guides)
                plan['constraints']=[dict(id='body_axis',kind='root_position',joint=rig.root_joint,target_object='body_guide',
                    position_axes=['x'],from_beat='f0',to_beat=f"f{bake['frames']-1}",fade_in=.2,fade_out=.2,max_root_adjustment=.12)]
                edit=await call('set_object_constraints',session_id=sid,objects=plan['objects'],constraints=plan['constraints'])
                await call('solve_animation',session_id=sid)
                fitted=read(out/'state'/(sid+'.json'))
                assert all(d['status']=='passed' for d in fitted['bake']['diagnostics'])
                assert [p[1:] for p in fitted['bake']['root_pos']]==[p[1:] for p in bake['root_pos']]
                assert fitted['bake']['local_quats']==bake['local_quats']
                assert fitted['program']['markers']==baseline['program']['markers']
                assert fitted['program']['gameplay_root']==baseline['program']['gameplay_root']
                export=await call('export_for_roblox',session_id=sid,serve=False)
                landmarks={'body':dict(joint=rig.root_joint,offset=[0,0,0]),'head_ray':dict(joint='Head',offset=[0,0,-1])}
                preview=await call('preview_motion_in_studio',studio_id=args.studio_id,session_id=sid,expected_revision=edit['revision'],
                    model_path=['Workspace','AnimMCPQualityLab',label],observed_joints=list(profile['joints']),observed_landmarks=landmarks)
                write(out/(label+'_pending.json'),preview)
                while True:
                    await asyncio.sleep(2);status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                    if status['status'] in ('complete','failed','cancelled'):break
                assert status['status']=='complete',status
                receipt=read(Path(status['receipt']));assert not receipt['missing_markers']
                payload.append(dict(label=label,profile=profile,landmarks=landmarks,animation=read(Path(export['files']['anim_json']))))
                receipts[label]=receipt
                for variant,state in [('baseline',baseline),('steered',fitted)]:
                    for name,value in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                        write(out/label/variant/(name+'.json'),value)
                rows.append(dict(label=label,session_id=sid,edit=edit,receipt=status['receipt'],export=export,markers=receipt['markers'],
                    missing_markers=receipt['missing_markers'],diagnostics=fitted['bake']['diagnostics'],
                    authored_yz_and_rotations_retained=True,gameplay_root_retained=True))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,status='passed')),flush=True)
    comparison=compare(payload,receipts)
    for row in comparison.values():assert row['max_joint_error']<.003 and row['max_landmark_error']<.003,row
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,studio_id=args.studio_id,cases=rows,comparison=comparison,
        scope='Actual native R6/R15 selected-X steering with independent vertical/facing/travel motion and duplicate cue telemetry. Kinematic test, not artistic acceptance.')
    write(out/'payload.json',payload);write(out/'report.json',report)
    print(json.dumps(dict(status='passed',comparison=comparison)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id',required=True)
    asyncio.run(main(p.parse_args()))
