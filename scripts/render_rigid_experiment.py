"""Render the preserved experimental gait as explicit, reproducible pose curves."""
import asyncio
import argparse
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.library import Library
from animation_mcp.schemas import Plan
from verify_joint_motion_protocol import unpack


async def main():
    root=Path(__file__).resolve().parents[1]
    parser=argparse.ArgumentParser()
    parser.add_argument('--source-bake',type=Path,default=Path('exports/quality_upgrade/rigid_support/root_experiment_r5/1.0_True_path/bake.json'))
    parser.add_argument('--plan',type=Path,default=Path('exports/quality_upgrade/foot_contacts/walk_r7/r6_classic/plan.json'))
    parser.add_argument('--output',type=Path,default=Path('exports/quality_upgrade/rigid_support/root_experiment_r5/render'))
    args=parser.parse_args();out=(root/args.output).resolve()
    out.mkdir(parents=True,exist_ok=True)
    if (out/'report.json').exists():raise ValueError('Keep existing render evidence')
    source=(root/args.source_bake).resolve()
    data=json.loads(source.read_text(encoding='utf-8'))
    plan=Plan.from_dict(json.loads((root/args.plan).read_text(encoding='utf-8')))
    plan.name='r6_supported_walk_experiment';plan.foot_locks=[]
    for f,b in enumerate(plan.beats):
        b.joints={};b.joint_quaternions={j:data['local_quats'][j][f] for j in data['joints']}
        b.root_offset=data['root_pos'][f];b.ease='linear'
    plan.metadata['experiment']={'source_bake_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
        'scope':'Solved poses replayed for self-inspection; the source bake is preserved.'}
    (out/'plan.json').write_text(json.dumps(plan.to_dict(),indent=2),encoding='utf-8')
    lib=Library();rig=lib.rig(plan.rig);prog=compile_plan(plan,lib)
    blender=BlenderEngine()
    try:
        blender.new_scene(rig.raw,plan.fps);blender.solve(prog);baked=blender.bake()
        deviation=max(K.vdist(baked.world_pos[j][f],data['world_pos'][j][f]) for j in data['joints'] for f in range(data['frames']))
        assert deviation<.0001,deviation
        blend=out/'editable.blend';blender.save_blend(str(blend))
    finally:blender.close()
    env={**os.environ,'ANIMMCP_JOB_DIR':str(out/'jobs'),'ANIMMCP_STATE_DIR':str(out/'state')}
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],env=env,cwd=str(root))
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            job=await call('render_asset_views',blend_file=str(blend),subjects=[j+'_box' for j in rig.raw['parts']],
                frames=list(range(data['frames'])),views=['right','three_quarter'],size=640,video=True,
                framing='follow',forward_axis='positive_y')
            (out/'pending.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
            print(json.dumps({'job_id':job['job_id'],'status':job['status']}),flush=True)
            while job['status']=='running':
                await asyncio.sleep(3)
                job=await call('get_blender_job',job_id=job['job_id'])
            assert job['status']=='complete',job
            result=json.loads(Path(job['result_file']).read_text(encoding='utf-8'))
            report={'status':'complete','blender_max_joint_error':deviation,'job_id':job['job_id'],
                    'result':result,'scope':'Offline candidate self-inspection only; no independent review or AAA acceptance'}
            (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
            print(json.dumps({'status':'complete','max_joint_error':deviation,'videos':result['videos']}),flush=True)


if __name__=='__main__':asyncio.run(main())
