"""Fit the selected sourced sequence to its measured floor through public MCP."""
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
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    profile=json.loads((source/'rig.json').read_text(encoding='utf-8'));plan=json.loads((source/'plan.json').read_text(encoding='utf-8'))
    before=json.loads((source/'bake.json').read_text(encoding='utf-8'));before_program=json.loads((source/'program.json').read_text(encoding='utf-8'))
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
            await call('set_plan',session_id=session['session_id'],plan_json=json.dumps(plan))
            fitted=await call('fit_model_ground',session_id=session['session_id'],clearance=.005,smooth_seconds=.12,subsamples=2)
            await call('solve_animation',session_id=session['session_id'])
            current=await call('get_plan',session_id=session['session_id'])
            saved=json.loads((out/'state'/(session['session_id']+'.json')).read_text(encoding='utf-8'));bake=saved['bake']
            pose_error=max(K.q_angle_deg(q,before['local_quats'][j][f]) for j,qs in bake['local_quats'].items() for f,q in enumerate(qs))
            xz_error=max(abs(p[i]-before['root_pos'][f][i]) for f,p in enumerate(bake['root_pos']) for i in (0,2))
            assert pose_error<1e-5 and xz_error<1e-9
            assert saved['program']['markers']==before_program['markers']
            actual_gameplay=saved['program']['gameplay_root'];original_gameplay=before_program['gameplay_root']
            assert [f for f,p in actual_gameplay]==[f for f,p in original_gameplay]
            gameplay_error=max(K.vdist(a,b) for (_,a),(_,b) in zip(actual_gameplay,original_gameplay))
            assert gameplay_error<1e-10
            folder=out/'velocity';folder.mkdir()
            for name,value in (('rig.json',profile),('plan.json',current['plan']),('program.json',saved['program']),('bake.json',bake)):
                (folder/name).write_text(json.dumps(value,indent=2),encoding='utf-8')
            report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,source=str(source),selected='velocity',
                fit=fitted,pose_error_deg=pose_error,xz_error=xz_error,unchanged_cues=True,gameplay_error=gameplay_error,
                scope='Original skinned surfaces fitted at frames and half frames; no inferred foot plants, balance or artistic acceptance')
            (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
            await call('release_session_engine',session_id=session['session_id'])
            print(json.dumps(report),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
