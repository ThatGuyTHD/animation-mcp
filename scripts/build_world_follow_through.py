"""Author staggered world-axis follow-through from the measured casting direction."""
import argparse
import asyncio
import copy
from datetime import timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as f: json.dump(value, f, indent=2, allow_nan=False)


def controls(bake):
    release=650/bake['fps']
    hand,chest=(bake['world_pos'][j][650] for j in ('hand_l','spine_03'))
    direction=K.vsub(hand,chest);direction=K.vnorm((direction[0],0,direction[2]))
    axis=K.vnorm(K.vcross((0,1,0),direction))
    driver=[(-.12,-2.),(0,2.),(.075,6.),(.22,3.),(.4,.6),(.55,-1.),(.66,0.)]
    joints=[dict(joint='spine_01',gain=.25,delay=0),dict(joint='spine_02',gain=.35,delay=.025),
            dict(joint='spine_03',gain=.4,delay=.05),dict(joint='clavicle_l',gain=-.35,delay=.08),
            dict(joint='clavicle_r',gain=-.15,delay=.1)]
    layers=[]
    for spec in joints:
        j=spec['joint']
        keys=[dict(time=0,joint_quaternions={j:list(K.IDENTITY)},ease='spline'),
              dict(time=4.733333333333333,joint_quaternions={j:list(K.IDENTITY)},ease='spline')]
        for offset,degrees in driver:
            keys.append(dict(time=release+offset+spec['delay'],joint_quaternions={j:list(K.q_axis_angle(axis,math.radians(degrees*spec['gain'])))},ease='spline'))
        keys.append(dict(time=(bake['frames']-1)/bake['fps'],joint_quaternions={j:list(K.IDENTITY)},ease='spline'))
        layers.append(dict(layer_id='cast_world_'+j,rotation_space='world',mode='additive',keys=keys))
    return dict(reference_frame=650,direction=list(direction),rotation_axis=list(axis),driver=driver,joints=joints,layers=layers,
                intent='Let the chest continue toward the release after the pelvis, with a later, smaller shoulder counter-rotation and a soft return.',
                scope='Editable world-axis rotations measured from the casting arm direction; an authored timing design, not inferred physical dynamics.')


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/body_axes/protocol_r1/cast/fitted'
    profile=read(source/'rig.json');plan=read(source/'plan.json');original=read(source/'bake.json')
    reference=dict(plan=str(source/'plan.json'),sha256=hashlib.sha256((source/'plan.json').read_bytes()).hexdigest())
    plan['metadata']=dict(source=reference,provenance=plan['metadata'].get('provenance',{}))
    editing=read(args.controls) if args.controls else controls(original)
    write(out/'controls.json',editing)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            sid=(await call('create_rig_session',rig=profile['name'],rig_profile=profile,fps=120,engine='fallback'))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            async def save(variant):
                await call('solve_animation',session_id=sid)
                state=read(out/'state'/(sid+'.json'))
                for name,value in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                    write(out/'cast'/variant/(name+'.json'),value)
                return state
            baseline=await save('baseline');assert baseline['bake']==original
            for layer in editing['layers']:
                await call('add_pose_layer',session_id=sid,stage='before_contacts',**layer)
            last=editing['layers'][-1]
            await call('add_pose_layer',session_id=sid,stage='before_contacts',layer_id=last['layer_id'],keys=last['keys'])
            before=await call('get_plan',session_id=sid)
            invalid=await client.call_tool('add_pose_layer',dict(session_id=sid,stage='before_contacts',
                layer_id=last['layer_id'],keys=last['keys'],rotation_space='camera'))
            assert invalid.isError and await call('get_plan',session_id=sid)==before
            write(out/'invalid_edit.json',dict(is_error=True,source_unchanged=True,source_hash=before['source_hash']))
            authored=await save('authored')
            assert authored['plan']['beats']==baseline['plan']['beats']
            assert authored['plan']['constraints']==baseline['plan']['constraints']
            assert authored['plan']['pose_layers'][:3]==baseline['plan']['pose_layers']
            assert all(x['rotation_space']=='world' for x in authored['plan']['pose_layers'][3:])
            supports=copy.deepcopy(read(root/'exports/quality_upgrade/body_axes/protocol_r1/report.json')['supports'])
            fit=await call('fit_model_supports',session_id=sid,supports=supports,max_adjustment=.15,tolerance=.001,iterations=10,subsamples=2)
            fitted=await save('fitted')
            assert fitted['plan']['pose_layers']==authored['plan']['pose_layers']
            assert fitted['bake']['root_pos']==baseline['bake']['root_pos']
            assert fitted['program']['markers']==baseline['program']['markers']
            assert fitted['program']['gameplay_root']==baseline['program']['gameplay_root']
            assert all(d['status']=='passed' for d in fitted['bake']['diagnostics'])
            exported=await call('export_for_roblox',session_id=sid,serve=False)
            report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,revision=fitted['revision'],
                source=reference,source_asset=profile['mesh_source'],source_bake_exactly_reproduced=True,
                editable_layers=editing['layers'],space_preserved=True,invalid_edit_preserved=True,
                markers_and_gameplay_root_retained=True,visual_root_retained=True,supports=supports,fit=fit,export=exported,
                scope='World-space follow-through and actual-skin support checks through fresh public MCP. Visual quality and gameplay acceptance require separate evidence.')
            await call('release_session_engine',session_id=sid)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize()
            restored=unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            assert restored['plan']==fitted['plan'] and restored['revision']==report['revision']
            report['restart_restored']=True
    write(out/'report.json',report)
    print(json.dumps(dict(status='passed',session_id=sid,revision=report['revision'],source_hash=exported['source_hash'],
        layers=len(editing['layers']),minimum_skin_clearance=fit['minimum_ground_clearance'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--controls',type=Path)
    asyncio.run(main(p.parse_args()))
