"""Exercise readable travelling-motion renders through the public job tool."""
import asyncio
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from verify_joint_motion_protocol import unpack


async def main():
    root=Path(__file__).resolve().parents[1]
    out=root/'exports/quality_upgrade/foot_contacts/follow_camera';out.mkdir(parents=True,exist_ok=True)
    source=root/'exports/quality_upgrade/foot_contacts/walk_r4/r15_native/editable.blend'
    before=hashlib.sha256(source.read_bytes()).hexdigest()
    rig=json.loads((source.parent/'rig.json').read_text())
    env={**os.environ,'ANIMMCP_JOB_DIR':str(out/'jobs'),'ANIMMCP_STATE_DIR':str(out/'state')}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],env=env,cwd=str(root))
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            job=await call('render_asset_views',blend_file=str(source),subjects=[j+'_box' for j in rig['parts']],
                frames=list(range(180)),views=['right','three_quarter'],size=640,video=True,
                framing='follow',forward_axis='positive_y')
            print(json.dumps(dict(job_id=job['job_id'],status=job['status'])),flush=True)
            while job['status']=='running':
                await asyncio.sleep(3)
                job=await call('get_blender_job',job_id=job['job_id'])
            assert job['status']=='complete',job
            data=json.loads(Path(job['result_file']).read_text())
            assert data['framing']=='follow' and len(data['tracking_centers'])==180
            assert len(data['videos'])==2 and all(Path(p).is_file() for p in data['videos'])
            assert data['camera_ortho_scale']<10
            assert hashlib.sha256(source.read_bytes()).hexdigest()==before
            report=dict(status='passed',source=str(source),source_sha256=before,job_id=job['job_id'],result=data,
                scope='Offline following camera at constant scale; source file preserved; not player-camera evidence')
            (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
            print(json.dumps(dict(status='passed',videos=data['videos'],scale=data['camera_ortho_scale'])),flush=True)


if __name__=='__main__':asyncio.run(main())
