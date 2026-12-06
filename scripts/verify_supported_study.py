"""Public MCP creation, Blender replay and editable exports for a supported shift."""
import asyncio
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from verify_joint_motion_protocol import unpack


async def main():
    root=Path(__file__).resolve().parents[1]
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=Path('exports/quality_upgrade/rigid_support/weight_shift_r2'))
    args=parser.parse_args()
    out=(root/args.output).resolve()
    out.mkdir(parents=True,exist_ok=True)
    if (out/'report.json').exists():raise ValueError('Preserve the previous evidence; choose a new output revision')
    env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],env=env,cwd=str(root))
    rows=[]
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            for rig in ('r6_classic','r15_native'):
                s=await call('create_rig_session',rig=rig,fps=30,engine='blender')
                sid=s['session_id']
                try:
                    study=await call('create_motion_study',kind='weight_shift',session_id=sid,expected_revision=s['revision'])
                    assert study['frames']==91
                    unsupported=await client.call_tool('export_for_roblox',dict(session_id=sid,formats=['rbxmx'],serve=False))
                    assert unsupported.isError, 'Unsupported export format must be an MCP error'
                    solved=await call('solve_animation',session_id=sid)
                    checked=await call('critique_motion',session_id=sid)
                    assert checked['mechanical_status']=='passed',checked['findings']
                    rendered=await call('render_preview',session_id=sid,mode='both')
                    exported=await call('export_for_roblox',session_id=sid,formats=['json','fbx','blend'],serve=False)
                    assert exported['exported'] and exported['formats']==['json','fbx','blend']
                    for key in ('anim_json','cues_json','fbx','blend'):
                        assert Path(exported['files'][key]).is_file(), (key,exported['files'])
                    with Path(exported['files']['fbx']).open('rb') as stream:
                        assert stream.read(23)==b'Kaydara FBX Binary  \x00\x1a\x00'
                    plan=await call('get_plan',session_id=sid)
                    (out/(rig+'_plan.json')).write_text(json.dumps(plan,indent=2),encoding='utf-8')
                    rows.append(dict(rig=rig,session_id=sid,solved=solved,mechanical=checked,
                        render=rendered,export=exported,unsupported_format_rejected=True,
                        visual_review='Self-inspection pending; independent critic rounds exhausted'))
                    (out/'report.json').write_text(json.dumps(dict(cases=rows,status='progress',
                        scope='Supported bracing study and public tools; not a walking-quality approval'),indent=2),encoding='utf-8')
                    print(json.dumps(dict(rig=rig,status='passed',frames=solved['frames'],mp4=rendered['files']['mp4'],
                        formats=exported['formats'])),flush=True)
                finally:await call('release_session_engine',session_id=sid)
    report=dict(status='passed',cases=rows,scope='Public study creation, Blender solve/render and editable export; no AAA acceptance')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')


if __name__=='__main__':asyncio.run(main())
