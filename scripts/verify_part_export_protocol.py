"""Check body-bound export across composed, retimed and layered public motions."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import BakeResult
from animation_mcp.sessions import IMPLEMENTATION_HASH
from diagnose_contact_export import measure
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    library=Library();rows=[]
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert 'Part bounds remain protected' in catalog['export_for_roblox'].description
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for name,kind in [('r6_classic','walk'),('r15_native','walk'),('r6_classic','melee'),
                    ('r15_native','sit'),('r6_classic','lie_down'),('r15_native','boss_cast')]:
                label=name+'_'+kind;folder=out/label;rig=library.rig(name)
                sid=(await call('create_rig_session',rig=name,engine='fallback',fps=30))['session_id']
                authored=await call('create_motion_study',session_id=sid,kind=kind,name=label)
                assembled=await call('assemble_sequence',session_id=sid,name=label,
                    clips=[dict(plan=authored['plan'],repeat=2,transition=0,speed=.8,root_alignment='planar',heading_offset_deg=25)],loop=False)
                await call('add_motion_layer',session_id=sid,joints=['Head'],axis=[1,0,0],amplitude_deg=.35,
                    frequency_hz=.75,fade_seconds=.1)
                await call('solve_animation',session_id=sid);before=read(out/'state'/(sid+'.json'))
                assert not before['program']['locks'] and not before['program']['constraints']
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                after=read(out/'state'/(sid+'.json'))
                for field in ('plan','program','bake','source_hash','revision'):assert before[field]==after[field]
                animation=read(Path(exported['files']['anim_json']))
                assert animation['stats']['position_checked_part_corners']==8*len(rig.raw['parts'])
                measured=measure(rig,BakeResult.from_dict(after['bake']),animation,subsamples=8)
                half_frame_peak=max(r['all_corner_reduction_error'] for r in measured['samples'] if abs(r['frame']*2-round(r['frame']*2))<1e-8)
                assert half_frame_peak<=.002001
                source_markers=[(m['frame'],m['name'],m['value']) for m in before['program']['markers']]
                export_markers=[(m['frame'],m['name'],m['value']) for m in animation['markers']]
                for marker in set(source_markers):assert source_markers.count(marker)==export_markers.count(marker)
                for key,value in [('rig',rig.raw),('plan',after['plan']),('program',after['program']),('bake',after['bake']),('measurement',measured)]:
                    write(folder/(key+'.json'),value)
                rows.append(dict(label=label,session_id=sid,revision=after['revision'],source_hash=after['source_hash'],
                    frames=after['bake']['frames'],seconds=assembled['seconds'],half_frame_corner_error=half_frame_peak,
                    finer_corner_error=measured['maximum_corner_reduction'],part_corners=animation['stats']['position_checked_part_corners'],
                    export_stats=animation['stats'],export=exported))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,status='passed',corner_error=half_frame_peak,frames=after['bake']['frames'])),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            for row in rows:
                sid=row['session_id'];before=read(out/'state'/(sid+'.json'))
                unpack(await client.call_tool('get_plan',dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
                after=read(out/'state'/(sid+'.json'))
                for field in ('plan','program','bake','source_hash','revision'):assert before[field]==after[field]
                unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    native=read(root/'exports/quality_upgrade/root_continuity/protocol_r3/native_templates.json')
    native['plans']={'after_default':native['plans']['after_default']}
    write(out/'native_templates.json',native)
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),cases=rows,restart_restored=True,
        scope='Composed, slowed, yaw-placed and head-layered R6/R15 transport fixtures; measures added export error, not artistic or original-contact quality'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
