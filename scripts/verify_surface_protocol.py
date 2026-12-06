"""Verify that actual-skin fitting commits through the public MCP workflow."""
import asyncio
import json
import os
from pathlib import Path
import sys
from datetime import timedelta
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from verify_joint_motion_protocol import unpack


async def main():
    root=Path(__file__).resolve().parents[1]
    out=root/'exports'/'quality_upgrade'/'kimodo'/'surface_protocol';out.mkdir(parents=True,exist_ok=True)
    env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],env=env,cwd=str(root))
    plan=(root/'exports'/'quality_upgrade'/'kimodo'/'lie_down'/'mannequin_r1'/'plan.json').read_text()
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool,**kw):return unpack(await client.call_tool(tool,kw))
            session=await call('create_session_from_motion_asset',job_id='fa709aca21354da786c34611a8541951',engine='fallback')
            changed=await call('set_plan',plan_json=plan,session_id=session['session_id'],expected_revision=session['revision'])
            assert changed['accepted']
            result=await call('fit_model_ground',session_id=session['session_id'],expected_revision=changed['revision'])
            assert result['mesh_vertices']==8546 and result['samples']==359
            assert result['minimum_clearance']>=.0099 and result['max_lift']>.6
            current=await call('get_plan',session_id=session['session_id'])
            assert current['plan']['metadata']['surface_ground_fit']['after']['samples']
            await call('release_session_engine',session_id=session['session_id'])
            report=dict(status='passed',result=result,scope='Actual mesh fitting and durable MCP commit; no visual acceptance')
            (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
            print(json.dumps(report,indent=2))


if __name__=='__main__':asyncio.run(main())
