"""Exercise ground-plane assembly and a sourced combat phrase through public MCP."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from datetime import timedelta

from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_planar_alignment import PlanarAlignmentTests
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write,binding


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=args.source.resolve();cases=[]
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize();catalog=(await client.list_tools()).tools
            assert len(catalog)==78
            assert 'planar' in next(t for t in catalog if t.name=='assemble_sequence').description
            async def call(tool,**kw):return unpack(await client.call_tool(tool,kw))
            async def saved(sid,label,variant,rig):
                await call('solve_animation',session_id=sid)
                data=read(out/'state'/(sid+'.json'))
                for key,value in [('rig',rig),*[(key,data[key]) for key in ('plan','program','bake')]]:write(out/label/variant/(key+'.json'),value)
                return data
            fixture=PlanarAlignmentTests();fixture.setUp()
            for name in ('r6_classic','r15_native'):
                guard,rise=fixture.sources(name);rig=fixture.lib.rig(name).raw
                sid=(await call('create_rig_session',rig=name,fps=60,engine='fallback'))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(guard.to_dict()))
                baseline=await saved(sid,name,'baseline',rig)
                candidates=[dict(label=mode,incoming_settings=dict(root_alignment=mode,root_blend='velocity',transition=.2)) for mode in ('relative','planar')]
                evaluation=await call('evaluate_motion_transitions',session_id=sid,incoming_plan=rise.to_dict(),candidates=candidates,
                    landmarks={'root':dict(joint=rig['root_joint'])},context_seconds=.2)
                assert evaluation['all_evaluated'];write(out/name/'evaluation.json',evaluation)
                clips=[dict(plan=guard.to_dict(),transition=0),dict(plan=rise.to_dict(),transition=.2,root_alignment='planar',root_blend='velocity')]
                await call('assemble_sequence',session_id=sid,name=name+'_grounded_rise',clips=clips)
                final=await saved(sid,name,'selected',rig)
                assert final['bake']['root_pos'][-1][1]==0 and len(final['program']['markers'])==2
                before=await call('get_plan',session_id=sid)
                clips[1]['root_alignment']='floor_guess'
                invalid=await client.call_tool('assemble_sequence',dict(session_id=sid,name='invalid',clips=clips))
                assert invalid.isError and await call('get_plan',session_id=sid)==before
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                cases.append(dict(label=name,session_id=sid,revision=final['revision'],frames=final['bake']['frames'],
                    fps=60,export=exported,invalid_preserved=True))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(stage='native_passed',rig=name)),flush=True)
            rig=read(source/'rig.json');plan=read(source/'plan.json');label='combat'
            sid=(await call('create_rig_session',rig=rig['name'],rig_profile=rig,fps=120,engine='fallback'))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan['metadata']['composition'][0]['plan']))
            await call('assemble_sequence',session_id=sid,name=plan['name'],clips=plan['metadata']['composition'])
            authored=await saved(sid,label,'assembled',rig)
            assert authored['bake']==read(source/'bake.json') and authored['plan']==plan
            assert len(authored['program']['markers'])==18 and authored['bake']['frames']==961
            print(json.dumps(dict(stage='source_assembly_exact',frames=961,cues=18)),flush=True)
            fit=await call('fit_model_ground',session_id=sid,clearance=.005,smooth_seconds=.1,subsamples=2)
            final=await saved(sid,label,'selected',rig)
            rotation_error=max(K.q_angle_deg(q,final['bake']['local_quats'][j][f])
                for j,qs in authored['bake']['local_quats'].items() for f,q in enumerate(qs))
            assert rotation_error<.00001,rotation_error
            assert final['program']['markers']==authored['program']['markers']
            assert final['plan']['metadata']['surface_fit_source']==plan
            assert fit['minimum_clearance']>=.0049
            exported=await call('export_for_roblox',session_id=sid,serve=False)
            cases.append(dict(label=label,session_id=sid,revision=final['revision'],frames=961,fps=120,fit=fit,
                export=exported,source=binding(source/'plan.json'),source_asset=rig['mesh_source'],source_assembly_exact=True,
                maximum_fitting_rotation_error_deg=rotation_error))
            await call('release_session_engine',session_id=sid)
            print(json.dumps(dict(stage='sourced_combat_fitted',fit=fit)),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize()
            for case in cases:
                current=unpack(await client.call_tool('get_plan',dict(session_id=case['session_id'])))
                assert current['revision']==case['revision'] and current['plan']==read(out/case['label']/'selected/plan.json')
                case['restart_restored']=True
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tool_count=len(catalog),cases=cases,
        scope='Fresh public MCP with offline R6/R15 fixtures and the unchanged original-skin combat phrase. No native gameplay or artistic acceptance.'))
    print(json.dumps(dict(status='passed',cases=len(cases))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
