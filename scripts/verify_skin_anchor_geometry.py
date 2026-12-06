"""Check tracked original skin points on floor, wall and tilted palm planes."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/surface_support/protocol_r6/fitted'
    blend=root/'exports/.jobs/640c4f6420ee401591d62034f0e94db5/result.blend'
    code='''import json, math
from pathlib import Path
import bpy_ops
from animation_mcp.schemas import Program
from surface_regions import measure_surface_regions
source=Path(SOURCE)
profile=json.loads((source/'rig.json').read_text(encoding='utf-8'))
bpy_ops.G.update(program=Program.from_dict(json.loads((source/'program.json').read_text(encoding='utf-8'))),
 rig=profile,source_meshes=['Mannequin'])
obj=bpy.data.objects['Mannequin'];hand_group=obj.vertex_groups['hand_l'].index
palm=next(v.index for v in obj.data.vertices if sum(g.weight for g in v.groups if g.group==hand_group)>=.5)
normal=[1/14**.5,2/14**.5,-3/14**.5]
sole=dict(joints=['foot_l','ball_l','ball_leaf_l'],min_weight=.5,plane_point=[0,profile['ground_y'],0],
 plane_normal=[0,1,0],start_frame=320,end_frame=328,track_vertex=dict(mesh='Mannequin',vertex=251))
specs=dict(sole=sole,wall=dict(sole,plane_point=[-8,0,0],plane_normal=[1,0,0]),
 palm=dict(joints=['hand_l'],min_weight=.5,plane_point=[1,.2,-.3],plane_normal=normal,
 start_frame=320,end_frame=321,track_vertex=dict(mesh='Mannequin',vertex=palm)))
scene=bpy.context.scene;scene.frame_set(47,subframe=.25)
measured=measure_surface_regions(specs,subsamples=2)
assert (scene.frame_current,scene.frame_subframe)==(47,.25)
checks=[]
for label,row in measured['regions'].items():
 first=row['samples'][0]['tracked_point'];observed=[]
 for sample in row['samples']:
  frame=sample['frame'];scene.frame_set(math.floor(frame),subframe=frame%1)
  evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh()
  try:
   point=list(bpy_ops.from_bl_v(evaluated.matrix_world@mesh.vertices[row['tracked_vertex']['vertex']].co))
   assert point==sample['tracked_point']
  finally:evaluated.to_mesh_clear()
  delta=[a-b for a,b in zip(point,first)];along=sum(d*n for d,n in zip(delta,row['plane_normal']))
  observed.append(math.sqrt(sum((d-along*n)**2 for d,n in zip(delta,row['plane_normal']))))
 assert abs(max(observed)-row['maximum_tangent_drift'])<1e-12
 assert sum(row['tracked_vertex']['weights'].get(j,0) for j in row['joints'])>=row['min_weight']
 checks.append(dict(region=label,tracked_vertex=row['tracked_vertex'],samples=len(observed),
 maximum_tangent_drift=max(observed),positions_match_original_skin=True))
assert measured['regions']['sole']['samples'][-1]['witness']['vertex']!=251
assert all(a['tracked_point']==b['tracked_point'] for a,b in zip(measured['regions']['sole']['samples'],measured['regions']['wall']['samples']))
scene.frame_set(47,subframe=.25)
for invalid in (dict(mesh='Mannequin',vertex=1000000),dict(mesh='Mannequin',vertex=palm),dict(mesh='Missing',vertex=251)):
 try:measure_surface_regions({'bad':dict(sole,track_vertex=invalid)},subsamples=2)
 except ValueError as error:assert 'original member' in str(error)
 else:raise AssertionError('Invalid tracked vertex was accepted')
 assert (scene.frame_current,scene.frame_subframe)==(47,.25)
result=dict(status='passed',source_asset=profile['mesh_source'],source_blend=BLEND,
 checks=checks,tracked_point_independent_of_lowest_vertex=True,invalid_member_rejected=True,
 read_only_frame_preserved=True,measurement=measured,
 scope='Read-only original-skin vertex tracking and plane tangent measurements in a saved Blender animation; not an actual palm anchor fit or artistic acceptance.')
'''.replace('SOURCE',repr(str(source))).replace('BLEND',repr(str(blend)))
    job=jobs.submit(str(blend),code,'Track original weighted skin points against floor/wall/palm planes',timeout_seconds=120,operation='animation')
    (out/'job.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    status=jobs.status(job['job_id']);assert status['status']=='complete',status
    result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    (out/'report.json').write_text(json.dumps(dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,job_id=job['job_id'],result=result),indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',checks=result['checks'])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
