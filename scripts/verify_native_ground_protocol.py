"""Exercise part ground fitting through fresh public MCP sessions and restart."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    rows=[]
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert 'measured native part bounds' in catalog['fit_model_ground'].description
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for rig in ('r6_classic','r15_native'):
                for kind in ('melee','lie_down','boss_cast'):
                    label=rig+'_'+kind;folder=out/label
                    sid=(await call('create_rig_session',rig=rig,fps=30,engine='fallback'))['session_id']
                    await call('create_motion_study',session_id=sid,kind=kind,name=label)
                    await call('solve_animation',session_id=sid)
                    before=read(out/'state'/(sid+'.json'))
                    automatic=before['plan']['metadata'].get('surface_ground_fit')
                    if rig=='r6_classic' and kind=='melee':
                        assert automatic and automatic['measurement_kind']=='oriented_part_bounds'
                        assert automatic['mode']=='support'
                        assert automatic['minimum_clearance']>=.002-1e-8
                        assert before['plan']['metadata']['surface_fit_source']['beats'][0]['id']=='guard'
                    baseline_plan=await call('get_plan',session_id=sid)
                    for bad in ({'subsamples':0},{'clearance':-.001}):
                        rejected=await client.call_tool('fit_model_ground',dict(session_id=sid,**bad))
                        assert rejected.isError
                        assert await call('get_plan',session_id=sid)==baseline_plan
                    mode='support' if kind=='melee' else 'lift'
                    fitted=await call('fit_model_ground',session_id=sid,clearance=.005,smooth_seconds=.1,subsamples=4,mode=mode)
                    assert fitted['mode']==mode
                    assert fitted['measurement_kind']=='oriented_part_bounds' and fitted['mesh_vertices']==0
                    assert fitted['part_corners'] in (48,120)
                    await call('solve_animation',session_id=sid);after=read(out/'state'/(sid+'.json'))
                    a,b=before['bake'],after['bake']
                    rotation=max(K.q_angle_deg(x,y) for j in a['joints'] for x,y in zip(a['local_quats'][j],b['local_quats'][j]))
                    assert rotation<.00001 and a['frames']==b['frames']
                    assert max(abs(x[i]-y[i]) for x,y in zip(a['root_pos'],b['root_pos']) for i in (0,2))<1e-12
                    assert before['program']['markers']==after['program']['markers']
                    assert before['program']['gameplay_root']==after['program']['gameplay_root']
                    assert after['plan']['metadata']['surface_fit_source']==before['plan']
                    for stage,state in [('before',before),('after',after)]:
                        for name,value in [('rig',state['rigs'][state['rig_name']]),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                            write(folder/stage/(name+'.json'),value)
                    exported=await call('export_for_roblox',session_id=sid,serve=False)
                    rows.append(dict(label=label,session_id=sid,revision=after['revision'],fit=fitted,
                        maximum_rotation_change_deg=rotation,automatic_r6_melee_ground=bool(automatic),export=exported,
                        invalid_edits_preserved_plan=True,source_hash=after['source_hash']))
                    await call('release_session_engine',session_id=sid)
                    print(json.dumps(dict(label=label,status='passed',maximum_lift=fitted['max_lift'],minimum_clearance=fitted['minimum_clearance'])),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            for row in rows:
                sid=row['session_id'];before=read(out/'state'/(sid+'.json'))
                unpack(await client.call_tool('get_plan',dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
                after=read(out/'state'/(sid+'.json'))
                for key in ('plan','program','bake','source_hash','revision'):assert before[key]==after[key]
                unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),cases=rows,restart_restored=True,
        scope='Native part-bound floor fitting, public argument validation, retained acting/timing/cues/source and restart; these varied starting studies are not artistic acceptance samples'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
