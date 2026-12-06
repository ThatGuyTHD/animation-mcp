"""Follow direct retargeting with measured R6 floor fitting on an editable copy."""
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
from animation_mcp.geometry import measure_part_ground
from animation_mcp.library import RigProfile
from animation_mcp.schemas import BakeResult
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read, write


def measure(profile,bake):
    ground=measure_part_ground(RigProfile.load(profile),BakeResult.from_dict(bake),subsamples=4)
    worst=min(ground['samples'],key=lambda s:s['minimum_y'])
    y=[p[1] for p in bake['root_pos']];fps=bake['fps']
    return dict(minimum_clearance=worst['minimum_y']-ground['ground_y'],worst=worst,samples=len(ground['samples']),
        peak_vertical_speed=max(abs(b-a)*fps for a,b in zip(y,y[1:])),
        peak_vertical_acceleration=max(abs(c-2*b+a)*fps**2 for a,b,c in zip(y,y[1:],y[2:])))


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/current_retarget/protocol_r3/layered_cast_r6_classic'
    profile=read(source/'rig.json');plan=read(source/'plan.json')
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            sid=(await call('create_rig_session',rig=profile['name'],rig_profile=profile,fps=plan['fps'],engine='fallback'))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan));await call('solve_animation',session_id=sid)
            before=read(out/'state'/(sid+'.json'))
            fitted=await call('fit_model_ground',session_id=sid,clearance=.002,smooth_seconds=.12,subsamples=4,mode='lift')
            await call('solve_animation',session_id=sid);exported=await call('export_for_roblox',session_id=sid,serve=False)
            after=read(out/'state'/(sid+'.json'))
            stats={name:measure(profile,state['bake']) for name,state in [('before',before),('after',after)]}
            assert stats['before']['minimum_clearance']<-.6 and stats['after']['minimum_clearance']>=.002-1e-8
            rotation=max(K.q_angle_deg(a,b) for j in before['bake']['joints'] for a,b in zip(before['bake']['local_quats'][j],after['bake']['local_quats'][j]))
            assert rotation<1e-5 and before['bake']['frames']==after['bake']['frames']
            assert before['program']['markers']==after['program']['markers']
            a,b=before['program']['gameplay_root'],after['program']['gameplay_root']
            assert len(a)==len(b) and [x[0] for x in a]==[x[0] for x in b]
            travel_error=max(K.vdist(x[1],y[1]) for x,y in zip(a,b))
            assert travel_error<1e-12
            horizontal_error=max(abs(x[i]-y[i]) for x,y in zip(before['bake']['root_pos'],after['bake']['root_pos']) for i in (0,2))
            assert horizontal_error<1e-12
            assert after['plan']['metadata']['surface_fit_source']==before['plan']
            for name,state in [('before',before),('after',after)]:
                for field,value in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                    write(out/name/(field+'.json'),value)
            await call('release_session_engine',session_id=sid)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();previous=read(out/'state'/(sid+'.json'))
            unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
            current=read(out/'state'/(sid+'.json'))
            for key in ('plan','program','bake','source_hash','revision'):assert current[key]==previous[key]
            unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,
        measurements=stats,maximum_rotation_change_deg=rotation,maximum_gameplay_travel_error=travel_error,
        maximum_horizontal_root_error=horizontal_error,fit=fitted,export=exported,restart_restored=True,
        scope='A separate editable R6 cast with sampled part-bound floor fitting. Root height changes can affect grips and weight; horizontal plants, skin collisions, artistic and native playback acceptance remain unverified.'))
    print(json.dumps(dict(status='passed',measurements=stats)),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
