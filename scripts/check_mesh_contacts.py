"""Exercise reusable evaluated-mesh contact inspection through a fresh MCP process."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from verify_joint_motion_protocol import unpack


def arm_pairs():
    pairs=[]
    for side,other in [('Left','Right'),('Right','Left')]:
        for suffix in ('Hand','LowerArm'):
            for second in ('UpperTorso','LowerTorso',side+'UpperLeg',other+'UpperLeg',other+'LowerArm',other+'Hand'):
                pair=sorted([side+suffix+'_box',second+'_box'])
                if pair not in pairs:pairs.append(pair)
    return pairs


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_JOB_DIR':str(out/'jobs'),'ANIMMCP_STATE_DIR':str(out/'state')})
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=60)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            job=await call('inspect_mesh_contacts',blend_file=str(args.blend.resolve()),pairs=arm_pairs())
            (out/'pending.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
            print(json.dumps(dict(job_id=job['job_id'],status=job['status'])),flush=True)
            while job['status']=='running':
                await asyncio.sleep(2);job=await call('get_blender_job',job_id=job['job_id'])
            assert job['status']=='complete',job
            result=json.loads(Path(job['result_file']).read_text(encoding='utf-8'))
            (out/'report.json').write_text(json.dumps(dict(status='complete',job=job,result=result),indent=2),encoding='utf-8')
            print(json.dumps(dict(topology={name:rows[0]['geometry'] for name,rows in result['topology'].items()},
                pairs=[dict(objects=p['objects'],depth=p['max_vertex_depth'],intersections=len(p['intersection_frames']),
                            penetrations=len(p['penetration_frames'])) for p in sorted(result['pairs'],key=lambda row:row['max_vertex_depth'],reverse=True)]),indent=2),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--blend',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
