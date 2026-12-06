"""Exercise optional external-motion imports through a fresh MCP process."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
from datetime import timedelta
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'exports'/'quality_upgrade'/'kimodo'/'protocol'


def unpack(result):
    if result.isError: raise RuntimeError(str(result.content))
    for block in result.content:
        if hasattr(block,'text'):
            try: return json.loads(block.text)
            except ValueError: pass
    return result.structuredContent


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    env={**os.environ,'ANIMMCP_STATE_DIR':str(OUT/'state'),'ANIMMCP_EXPORT_DIR':str(OUT/'exports')}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],env=env,cwd=str(ROOT))
    rows=[]
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool,**kwargs): return unpack(await client.call_tool(tool,kwargs))
            tools={t.name:t for t in (await client.list_tools()).tools}
            assert 'motion_file' in tools['create_session_from_motion_asset'].inputSchema['properties']
            assert 'chains' in tools['import_motion_asset'].inputSchema['properties']
            for name in ('walk','lie_down','cast'):
                path=ROOT/'exports'/'quality_upgrade'/'kimodo'/name/'joint_motion_r1.json'
                checksum=hashlib.sha256(path.read_bytes()).hexdigest()
                source=await call('create_session_from_motion_asset',motion_file=str(path),expected_sha256=checksum,engine='fallback')
                assert source['joints']==77 and source['frames']==180
                await call('solve_animation',session_id=source['session_id'])
                row=dict(name=name,source=source,targets={})
                for rig in ('r6_classic','r15_native'):
                    target=await call('create_rig_session',rig=rig,engine='fallback')
                    result=await call('retarget_motion_asset',motion_file=str(path),expected_sha256=checksum,
                                      ground_mode='prevent_penetration',session_id=target['session_id'],
                                      expected_revision=target['revision'])
                    assert result['frames']==180
                    await call('solve_animation',session_id=target['session_id'])
                    exported=await call('export_for_roblox',session_id=target['session_id'])
                    row['targets'][rig]=dict(session_id=target['session_id'],result=result,export=exported)
                    await call('release_session_engine',session_id=target['session_id'])
                await call('release_session_engine',session_id=source['session_id'])
                rows.append(row)
                print(json.dumps(dict(name=name,source_error=source['fidelity']['max_joint_position_error'],
                                      targets=list(row['targets']),status='passed')),flush=True)
            bad=await client.call_tool('create_session_from_motion_asset',dict(motion_file=str(path),expected_sha256='0'*64))
            assert bad.isError, 'A changed source must be rejected over MCP'
    report=dict(status='passed',tools=len(tools),cases=rows,checks=['Three measured source imports',
        'Six R6/R15 adaptations, solves and exports','Hash mismatch fails over the protocol'],
        acceptance_scope='Protocol and import/export integration; visual and runtime acceptance remain separate')
    (OUT/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')


if __name__=='__main__':asyncio.run(main())
