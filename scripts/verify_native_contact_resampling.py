"""Measure different contact sample rates on the existing native R6 model."""
import argparse
import asyncio
import copy
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.studio_adapter import studio_call
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    templates=read(args.templates);rows=[];payload=[];receipts={}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            target=await studio_call('execute_luau',dict(studio_id=args.studio_id,datamodel_type='Server',code="""
assert(game.PlaceId==126793210818305)
assert(game:GetService('RunService'):IsRunning())
assert(workspace.AnimMCPQualityLab:GetAttribute('Owner')=='Animation MCP quality validation')
local floor=workspace.Baseplate
assert(floor.CFrame.UpVector.Y>.999999)
return game:GetService('HttpService'):JSONEncode({place_id=game.PlaceId,world_floor_y=(floor.CFrame*CFrame.new(0,floor.Size.Y/2,0)).Position.Y})
"""),args.studio_id)
            measured=await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab','R6'],
                name='live_studies_R6',datamodel_type='Server')
            profile=measured['profile']
            for key in ('joints','parts','chains'):assert profile[key]==templates['rig_profile'][key],key
            profile['ground_y']=target['world_floor_y']-profile['source']['origin'][1]
            rig=RigProfile.load(profile);write(out/'target.json',dict(studio_id=args.studio_id,**target,profile=profile))
            for label,template in templates['plans'].items():
                source=copy.deepcopy(template['plan']);source['rig']=rig.name;fps=source['fps']
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=fps))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(source))
                await call('solve_animation',session_id=sid)
                initial=read(out/'state'/(sid+'.json'));cycle=initial['bake']['frames']-1
                await call('assemble_sequence',session_id=sid,name=label,
                    clips=[dict(plan=source,repeat=template['repeat'],transition=0,root_alignment='absolute')])
                await call('solve_animation',session_id=sid)
                state=read(out/'state'/(sid+'.json'));folder=out/label
                assert state['bake']['fps']==fps
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                animation=read(Path(exported['files']['anim_json']));landmarks={};contacts={}
                for c in template['contacts']:
                    name=c['id'];contacts[name]=dict(c)
                    contacts[name]['sample_windows']=[[(c['start']+n*cycle)/fps+c['fade_in'],
                        (c['end']+n*cycle)/fps-c['fade_out']] for n in range(template['repeat'])]
                    landmarks[name]=dict(joint=rig.chains[c['chain']]['effector'],offset=c['effector_offset'])
                for leg in ('leg_l','leg_r'):
                    eff=rig.chains[leg]['effector'];part=rig.raw['parts'][eff]
                    rest=part.get('rest_cframe');q=K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]]) if rest else K.IDENTITY
                    for x in (-1,1):
                        for z in (-1,1):
                            landmarks[f'{leg}_{x}_{z}']=dict(joint=eff,offset=K.vadd(K.vsub(part['center'],rig.pivot(eff)),
                                K.qrot(q,(x*part['size'][0]/2,-part['size'][1]/2,z*part['size'][2]/2))))
                preview=await call('preview_motion_in_studio',studio_id=args.studio_id,
                    model_path=['Workspace','AnimMCPQualityLab','R6'],session_id=sid,
                    expected_revision=state['revision'],observed_joints=list(rig.joints),observed_landmarks=landmarks)
                write(folder/'pending.json',preview)
                for _ in range(60):
                    await asyncio.sleep(1)
                    status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                    if status['status'] in ('complete','failed','cancelled'):break
                else:raise RuntimeError('Native playback did not finish')
                assert status['status']=='complete',status
                receipt=read(Path(status['receipt']));assert not receipt['missing_markers']
                assert abs(receipt['loaded_length']-animation['length'])<1e-5
                item=dict(label=label,profile=profile,landmarks=landmarks,animation=animation)
                comparison=compare([item],{label:receipt})[label]
                assert max(comparison['max_joint_error'],comparison['max_landmark_error'])<.003
                plants={}
                for name,c in contacts.items():
                    points=[s['landmark_positions'][name] for s in receipt['samples']
                        if any(a+1e-6<s['animation_time']<b-1e-6 for a,b in c['sample_windows'])]
                    assert points
                    error=max(K.vdist(p,c['offset']) for p in points)
                    plants[name]=dict(samples=len(points),maximum_error=error,declared_tolerance=c['tolerance'],
                        within_declared_tolerance=error<=c['tolerance'],sample_windows_seconds=c['sample_windows'])
                samples=[s for s in receipt['samples'] if 0<s['animation_time']<animation['length']-1e-6]
                floor=[min(p[1] for name,p in s['landmark_positions'].items() if name.startswith(('leg_l_','leg_r_')))-profile['ground_y'] for s in samples]
                row=dict(label=label,fps=fps,session_id=sid,revision=state['revision'],source_hash=state['source_hash'],
                    job_id=preview['job_id'],length=animation['length'],native_ended=receipt['native_ended'],
                    missing_markers=receipt['missing_markers'],comparison=comparison,plants=plants,
                    minimum_foot_clearance=min(floor),maximum_lowest_foot_clearance=max(floor))
                for name,value in [('plan',state['plan']),('program',state['program']),('bake',state['bake']),('receipt',receipt),('report',row)]:
                    write(folder/(name+'.json'),value)
                rows.append(row);payload.append(item);receipts[label]=receipt
                await call('release_session_engine',session_id=sid)
                print(json.dumps(row),flush=True)
    write(out/'payload.json',payload);write(out/'receipts.json',receipts)
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,
        scope='Server native curve, point, timing and cue telemetry on the existing measured rig. Plant errors are separately reported and may exceed tolerance. No video or artistic acceptance.',
        continuous_visual_review=False,aaa_accepted=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--studio-id',required=True);parser.add_argument('--templates',type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
