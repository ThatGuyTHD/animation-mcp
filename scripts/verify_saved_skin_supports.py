"""Reload a saved render blend and verify its measured original skin positions."""
import argparse
import hashlib
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    rendered=json.loads(args.render_report.read_text(encoding='utf-8'))
    blend=Path(rendered['cases']['fitted']['blend'])
    before_hash=hashlib.sha256(blend.read_bytes()).hexdigest()
    code='''import json, math
from pathlib import Path
import bpy_ops
plan=json.loads((Path(SOURCE)/'plan.json').read_text(encoding='utf-8'))
expected=plan['metadata']['surface_support_fit']['after'];scene=bpy.context.scene
assert scene.render.fps==expected['fps'] and scene.render.fps_base==1
assert scene.frame_end==expected['frames']-1
original=(scene.frame_current,scene.frame_subframe);observations=[];tracked=[]
for name,region in expected['regions'].items():
 for sample in region['samples']:
  frame=sample['frame'];scene.frame_set(math.floor(frame),subframe=frame%1)
  points=[dict(kind='minimum_witness',mesh=sample['witness']['mesh'],vertex=sample['witness']['vertex'],position=sample['witness']['position'])]
  if 'tracked_point' in sample:
   points.append(dict(kind='tracked_vertex',mesh=region['tracked_vertex']['mesh'],vertex=region['tracked_vertex']['vertex'],position=sample['tracked_point']))
  for item in points:
   obj=bpy.data.objects[item['mesh']];evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh()
   try:point=list(bpy_ops.from_bl_v(evaluated.matrix_world@mesh.vertices[item['vertex']].co))
   finally:evaluated.to_mesh_clear()
   error=math.dist(point,item['position']);assert error<.00002,(name,frame,error)
   observations.append(dict(region=name,frame=frame,kind=item['kind'],vertex=item['vertex'],world_error=error))
scene.frame_set(original[0],subframe=original[1])
result=dict(status='passed',source_blend=BLEND,source_fps=scene.render.fps,source_frames=expected['frames'],
 minimum_witnesses=sum(s['kind']=='minimum_witness' for s in observations),
 tracked_points=sum(s['kind']=='tracked_vertex' for s in observations),max_world_error=max(s['world_error'] for s in observations),
 observations=observations,scope='Saved Blender animation reloaded without regenerating its poses. Original weighted skin positions at recorded timestamps only; no artistic or gameplay acceptance.')
'''.replace('SOURCE',repr(str(args.source.resolve()))).replace('BLEND',repr(str(blend)))
    job=jobs.submit(str(blend),code,'Verify saved weighted-skin support and anchor positions',timeout_seconds=120,operation='animation')
    (out/'job.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    status=jobs.status(job['job_id']);assert status['status']=='complete',status
    assert hashlib.sha256(blend.read_bytes()).hexdigest()==before_hash
    result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,job_id=job['job_id'],source_blend_sha256=before_hash,result=result)
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='observations'}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--render-report',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
