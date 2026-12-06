"""Reload the saved source-FPS blend and compare original skin witnesses."""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    base = root / 'exports/quality_upgrade/surface_support'
    rendered = json.loads((base / 'render_r2/report.json').read_text(encoding='utf-8'))
    blend = Path(rendered['cases']['fitted']['blend'])
    code = '''import json, math
from pathlib import Path
import bpy_ops
plan=json.loads(Path(PLAN).read_text(encoding='utf-8'))
measured=plan['metadata']['surface_support_fit']['after']
scene=bpy.context.scene
assert scene.render.fps==120 and scene.render.fps_base==1
assert scene.frame_end==750,scene.frame_end
obj=bpy.data.objects['Mannequin']
assert len(obj.data.vertices)==8546
frame_before=(scene.frame_current,scene.frame_subframe)
observations=[]
for side,region in measured['regions'].items():
 for sample in region['samples']:
  frame=sample['frame'];scene.frame_set(math.floor(frame),subframe=frame%1)
  evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
  mesh=evaluated.to_mesh()
  try:
   witness=sample['witness']
   point=list(bpy_ops.from_bl_v(evaluated.matrix_world@mesh.vertices[witness['vertex']].co))
   error=math.dist(point,witness['position'])
   assert error<.00002,(side,frame,error)
   observations.append(dict(region=side,frame=frame,vertex=witness['vertex'],world_error=error))
  finally:evaluated.to_mesh_clear()
scene.frame_set(frame_before[0],subframe=frame_before[1])
result=dict(status='passed',source_blend=SOURCE,source_fps=scene.render.fps,
 source_frame_end=scene.frame_end,source_frames=751,mesh_vertices=len(obj.data.vertices),
 witness_observations=len(observations),max_world_error=max(s['world_error'] for s in observations),
 observations=observations,scope='Read-only reload of the saved 120 FPS blend, comparing 434 original-skin witness positions. No animation regeneration, source save, artistic or gameplay acceptance.')
'''.replace('PLAN', repr(str(base / 'protocol_r6/fitted/plan.json'))).replace('SOURCE', repr(str(blend)))
    job = jobs.submit(str(blend), code, 'Reload saved support animation and verify source-FPS skin witnesses',
                      timeout_seconds=120, operation='animation')
    (out / 'job.json').write_text(json.dumps(job, indent=2), encoding='utf-8')
    while jobs.status(job['job_id'])['status'] == 'running':
        time.sleep(.5)
    status = jobs.status(job['job_id'])
    assert status['status'] == 'complete', status
    result = json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    report = dict(status='passed', implementation_hash=IMPLEMENTATION_HASH, job_id=job['job_id'], result=result)
    (out / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k != 'observations'}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    main(parser.parse_args())
