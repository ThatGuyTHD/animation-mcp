"""Exercise the new authoring workflow through a real fresh MCP stdio process."""
import asyncio
import json
import os
import sys
from pathlib import Path
from datetime import timedelta
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'exports'/'quality_upgrade'/'protocol'


def unpack(result):
    if result.isError:raise RuntimeError(str(result.content))
    for c in result.content:
        if hasattr(c,'text'):
            try:return json.loads(c.text)
            except ValueError:pass
    if result.structuredContent:return result.structuredContent
    raise ValueError('No structured tool response')


async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    asset=next(Path('C:/AI/Local-3D-Models/Quaternius-Universal-Animation-Library-3.0/source').rglob('UAL1_Standard.glb'))
    env={**os.environ,'ANIMMCP_STATE_DIR':str(OUT/'state'),'ANIMMCP_EXPORT_DIR':str(OUT/'exports')}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],env=env,cwd=str(ROOT))
    checks=[]
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            names={t.name for t in (await client.list_tools()).tools}
            required={'list_rig_profiles','create_motion_study','assemble_sequence','add_motion_layer','add_pose_layer','condition_loop',
                      'inspect_motion_asset','import_motion_asset','create_session_from_motion_asset','retarget_motion_asset'}
            assert required<=names,required-names
            checks.append('Fresh MCP discovers all ten new workflow tools')
            async def call(tool_name,**args):return unpack(await client.call_tool(tool_name,args))
            rigs=await call('list_rig_profiles');assert any(r['name']=='r6_classic' and r['joints']==6 for r in rigs['rigs'])
            target=await call('create_rig_session',rig='r6_classic',engine='fallback')
            sid=target['session_id']
            study=await call('create_motion_study',kind='walk',session_id=sid,expected_revision=target['revision'])
            assert study['session_id']==sid and study['revision']>target['revision']
            checks.append('Dictionary tool responses include session ID and revision')
            imported=await call('import_motion_asset',path=str(asset),action='Walk_Loop',rig_name='protocol_source',
                root_bone='pelvis',units_scale=3.,loop=True,provenance={'source_page':'https://quaternius.itch.io/universal-animation-library','license':'CC0-1.0'})
            while True:
                status=await call('get_blender_job',job_id=imported['job_id'])
                if status['status']!='running':break
                await asyncio.sleep(.5)
            assert status['status']=='complete',status
            source=await call('create_session_from_motion_asset',job_id=imported['job_id'],engine='fallback')
            assert source['session_id']!=sid and source['joints']==64
            await call('solve_animation',session_id=source['session_id'])
            adapted=await call('retarget_motion_asset',job_id=imported['job_id'],ground_mode='prevent_penetration',
                               session_id=sid,expected_revision=study['revision'])
            assert adapted['adaptation']['torso_mode']=='landmarks'
            conditioned=await call('condition_loop',session_id=sid,expected_revision=adapted['revision'])
            await call('solve_animation',session_id=sid)
            current=await call('get_plan',session_id=sid)
            assert current['plan']['rig']=='r6_classic'
            result=await call('assemble_sequence',name='protocol_walk_sequence',clips=[dict(plan=current['plan'],repeat=4,transition=0)],
                              session_id=sid,expected_revision=conditioned['revision'])
            assert result['frames']==321
            result=await call('add_pose_layer',keys=[dict(time=0,joints={'Head':[0,0,0]}),
                dict(time=1,joints={'Head':[0,25,0]}),dict(time=2,joints={'Head':[0,0,0]})],
                session_id=sid,expected_revision=result['revision'])
            assert result['frames']==321
            await call('solve_animation',session_id=sid)
            exported=await call('export_for_roblox',session_id=sid)
            checks.append('Source import, adoption, R6 adaptation, seam conditioning and four-cycle assembly complete over MCP')
            checks.append('Sparse pose layer and R6 export complete from the assembled revision')
            for session in (sid,source['session_id']):await call('release_session_engine',session_id=session)
            result=dict(status='passed',tool_count=len(names),checks=checks,source_import_job=imported['job_id'],
                        target_session=sid,source_session=source['session_id'],export=exported,
                        acceptance_scope='Protocol and integration checks; visual and gameplay acceptance remain separate')
            (OUT/'report.json').write_text(json.dumps(result,indent=2))
            print(json.dumps({k:result[k] for k in ('status','tool_count','checks','target_session','source_session')},indent=2))


if __name__=='__main__':asyncio.run(main())
