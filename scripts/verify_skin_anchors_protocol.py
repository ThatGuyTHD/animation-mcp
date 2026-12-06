"""Exercise public weighted-skin anchor fitting on the preserved mannequin study."""
import argparse
import asyncio
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path):return json.loads(path.read_text(encoding='utf-8'))


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    previous=root/'exports/quality_upgrade/surface_support/protocol_r6/fitted'
    rig=read(previous/'rig.json');plan=read(previous/'plan.json')
    source_plan_hash=hashlib.sha256((previous/'plan.json').read_bytes()).hexdigest()
    plan['metadata']=dict(source_plan_file=str(previous/'plan.json'),source_plan_sha256=source_plan_hash,
        intent='Keep the fitted stopping sole on its plane and anchor the original weighted heel vertex along that plane.')
    base_specs=read(previous.parent/'report.json')['supports']
    supports=json.loads(json.dumps(base_specs))
    supports['l']['tangent_anchor']=dict(mesh='Mannequin',vertex=251)
    regions=json.loads(json.dumps(base_specs));regions['l']['track_vertex']=dict(mesh='Mannequin',vertex=251)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=600)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            sid=(await call('create_rig_session',rig=rig['name'],rig_profile=rig,engine='fallback',fps=120))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            async def save(label):
                await call('solve_animation',session_id=sid)
                state=read(out/'state'/(sid+'.json'));folder=out/label;folder.mkdir()
                for name,data in [('rig',rig),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                    (folder/(name+'.json')).write_text(json.dumps(data,indent=2),encoding='utf-8')
                return state
            original=await save('baseline')
            before=await call('inspect_model_regions',session_id=sid,regions=regions,
                start_time=160/60,end_time=214/60,include_samples=True)
            (out/'before.json').write_text(json.dumps(before,indent=2),encoding='utf-8')
            current=await call('get_plan',session_id=sid)
            invalid=json.loads(json.dumps(regions));invalid['l']['track_vertex']['vertex']=1000000
            failed=await client.call_tool('inspect_model_regions',dict(session_id=sid,regions=invalid,start_time=160/60,end_time=160/60))
            unchanged=await call('get_plan',session_id=sid)
            assert failed.isError and current==unchanged
            (out/'invalid_edit.json').write_text(json.dumps(dict(is_error=failed.isError,unchanged=True,
                source_hash_before=current['source_hash'],source_hash_after=unchanged['source_hash'],
                error=[c.text for c in failed.content if hasattr(c,'text')]),indent=2),encoding='utf-8')
            print(json.dumps(dict(stage='before',heel_drift=before['regions']['l']['maximum_tangent_drift'])),flush=True)
            fitted_result=await call('fit_model_supports',session_id=sid,supports=supports,
                max_adjustment=.08,tolerance=args.tolerance,iterations=8,subsamples=2)
            fitted=await save('fitted')
            after=await call('inspect_model_regions',session_id=sid,regions=regions,
                start_time=160/60,end_time=214/60,include_samples=True)
            compact=await call('inspect_model_regions',session_id=sid,regions=regions,start_time=160/60,end_time=214/60)
            assert all('samples' not in row for row in compact['regions'].values())
            assert compact['regions']['l']['maximum_tangent_drift']==after['regions']['l']['maximum_tangent_drift']
            assert fitted['plan']['metadata']['surface_support_source']==original['plan']
            assert fitted['bake']['root_pos']==original['bake']['root_pos']
            assert fitted['program']['gameplay_root']==original['program']['gameplay_root']
            assert fitted['program']['markers']==original['program']['markers']
            assert fitted['plan']['beats']==original['plan']['beats']
            exported=await call('export_for_roblox',session_id=sid,serve=False)
            report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,revision=fitted['revision'],
                source_plan_file=str(previous/'plan.json'),source_plan_sha256=source_plan_hash,source_asset=rig['mesh_source'],
                before=before,after=after,fit=fitted_result,supports=supports,export=exported,
                invalid_vertex_preserved=True,read_only_inspection=True,source_poses_roots_cues_retained=True,
                scope='Public MCP actual weighted-skin tangent anchor and plane fit; no artistic, balance or gameplay acceptance.')
            await call('release_session_engine',session_id=sid)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize()
            restored=unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            assert restored['plan']==fitted['plan'] and restored['revision']==report['revision']
            report['restart_restored']=True
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',before_drift=before['regions']['l']['maximum_tangent_drift'],
        after_drift=after['regions']['l']['maximum_tangent_drift'],fit=fitted_result)),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--tolerance',type=float,default=.001)
    asyncio.run(main(parser.parse_args()))
