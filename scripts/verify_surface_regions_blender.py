"""Check weighted surface witnesses and plane spaces on the unchanged source skin."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/stopping_step/source_r3/stopped'
    code='''import copy
import json
import math
from pathlib import Path
import bpy_ops
from surface_regions import measure_surface_regions
from animation_mcp.library import RigProfile
from animation_mcp.surface_support import regions_for_rig
source=Path(SOURCE)
raw=json.loads((source/'rig.json').read_text(encoding='utf-8'))
program=json.loads((source/'program.json').read_text(encoding='utf-8'))
bpy_ops.new_scene(raw,program['fps']);bpy_ops.solve(program)
bpy.context.scene.frame_set(47,subframe=.25)
regions=regions_for_rig({
 'sole':dict(joints=['foot_l','ball_l','ball_leaf_l'],min_weight=.5),
 'strict':dict(joints=['foot_l'],min_weight=.999),
 'wall':dict(joints=['foot_l','ball_l','ball_leaf_l'],plane_point=[-8,1,.2],plane_normal=[2,0,0]),
 'tilted_palm':dict(joints=['hand_l'],plane_point=[1,.2,-.3],plane_normal=[1,2,-3])},RigProfile.load(raw))
for row in regions.values():row.update(start_frame=160,end_frame=161)
measured=measure_surface_regions(regions,subsamples=2)
assert measured['regions']['sole']['eligible_vertices']==105
assert measured['regions']['strict']['eligible_vertices']==10
for label,row in measured['regions'].items():
 assert len(row['samples'])==3
 for sample in row['samples']:
  witness=sample['witness'];spec=regions[label]
  expected=sum((p-o)*n for p,o,n in zip(witness['position'],spec['plane_point'],spec['plane_normal']))
  assert abs(expected-sample['minimum_distance'])<3e-6
  assert sum(w for j,w in witness['weights'].items() if j in spec['joints'])>=spec['min_weight']
assert (bpy.context.scene.frame_current,bpy.context.scene.frame_subframe)==(47,.25)
try:measure_surface_regions({'empty':dict(regions['sole'],joints=['not_a_source_group'])},subsamples=2)
except ValueError as error:assert 'no original vertices' in str(error)
else:raise AssertionError('Empty regions must fail')
original=bpy_ops.G['program'];oversized=copy.copy(original);oversized.frames=100000000
bpy_ops.G['program']=oversized
try:
 try:bpy_ops.measure_surface_ground()
 except ValueError as error:assert '40000000' in str(error)
 else:raise AssertionError('Ground measurement budget must reject before frame iteration')
finally:bpy_ops.G['program']=original
assert (bpy.context.scene.frame_current,bpy.context.scene.frame_subframe)==(47,.25)
result=dict(status='passed',source_asset=raw['mesh_source'],measurement=measured,
 checks=['Mixed foot/calf skin membership includes 105 eligible foot-region vertices; strict foot-only filter includes 10',
 'Canonical floor, wall and tilted palm plane distances match actual source-vertex witnesses',
 'Read-only measurement and empty-region failure preserve the current frame/subframe',
 'Ground measurement budget rejects before evaluating an oversized timeline'])
'''.replace('SOURCE',repr(str(source)))
    job=jobs.submit(None,code,'Verify original weighted skin regions and plane spaces',timeout_seconds=180,operation='animation')
    (out/'job.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    status=jobs.status(job['job_id']);assert status['status']=='complete',status
    result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,job_id=job['job_id'],result=result)
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',checks=result['checks'],job_id=job['job_id'])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
