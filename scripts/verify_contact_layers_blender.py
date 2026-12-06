"""Direct Blender job replay of persistent acting layers and their contacts."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    code='''import hashlib,json
from pathlib import Path
from animation_mcp import kinematics as K
import bpy_ops
source=Path(SOURCE)
rig=json.loads((source/'rig.json').read_text(encoding='utf-8'))
program=json.loads((source/'program.json').read_text(encoding='utf-8'))
expected=json.loads((source/'bake.json').read_text(encoding='utf-8'))
assert len(program['pose_layers'])==3 and len(program['constraints'])==4
assert hashlib.sha256(Path(rig['mesh_source']['path']).read_bytes()).hexdigest()==rig['mesh_source']['sha256']
bpy_ops.new_scene(rig,program['fps']);bpy_ops.solve(program);first=bpy_ops.bake()
assert bpy_ops.G['program'].pose_layers==[] and bpy_ops.G['program'].constraints==[]
error=max(K.vdist(p,expected['world_pos'][j][f]) for j,ps in first['world_pos'].items() for f,p in enumerate(ps))
angle=max(K.q_angle_deg(q,expected['local_quats'][j][f]) for j,qs in first['local_quats'].items() for f,q in enumerate(qs))
assert error<.0001 and angle<.001,(error,angle)
bpy_ops.solve(program);second=bpy_ops.bake()
repeat=max(K.vdist(p,first['world_pos'][j][f]) for j,ps in second['world_pos'].items() for f,p in enumerate(ps))
assert repeat==0,repeat
result=dict(status='passed',source_asset=rig['mesh_source'],source_meshes=bpy_ops.G['source_meshes'],
 layers=[x['id'] for x in program['pose_layers']],constraints=len(program['constraints']),frames=program['frames'],fps=program['fps'],
 max_world_error=error,max_local_rotation_error_deg=angle,repeat_world_error=repeat,
 scope='Raw Blender job solve applies the authored layers and contact solve once. Repeating the operation does not accumulate offsets. Original sourced skin; no artistic or gameplay acceptance.')
'''.replace('SOURCE',repr(str(args.source.resolve())))
    job=jobs.submit(None,code,'Verify raw Blender acting layer order and repeat solve',timeout_seconds=240,operation='animation')
    (out/'job.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    try:
        while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
        status=jobs.status(job['job_id']);assert status['status']=='complete',status
        result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
        report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,job_id=job['job_id'],result=result)
        (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report),flush=True)
    finally:
        if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
