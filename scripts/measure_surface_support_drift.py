"""Track the same existing weighted heel vertex before and after plane fitting."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    code='''import json
import math
from pathlib import Path
import bpy_ops
from animation_mcp.schemas import Program,FKKey
source=Path(SOURCE)
cases={}
for label in ('baseline','fitted'):
 folder=source/label
 rig=json.loads((folder/'rig.json').read_text(encoding='utf-8'))
 program=Program.from_dict(json.loads((folder/'program.json').read_text(encoding='utf-8')))
 expected=json.loads((folder/'bake.json').read_text(encoding='utf-8'))
 program.constraints=[];program.ik_tasks=[];program.locks=[]
 program.fk_keys=[FKKey(joint=j,frame=f,quat=expected['local_quats'][j][f],
  pos=expected['root_pos'][f] if j==rig['root_joint'] else None,ease='linear',overshoot=0)
  for j in expected['joints'] for f in range(program.frames)]
 bpy_ops.new_scene(rig,program.fps);bpy_ops.solve(program.to_dict())
 obj=bpy.data.objects['Mannequin'];vertex=obj.data.vertices[251]
 weights={obj.vertex_groups[g.group].name:g.weight for g in vertex.groups}
 assert set(weights)=={'foot_l','calf_l'}
 samples=[]
 for tick in range(154*4,230*4+1):
  t=tick/240;frame=t*program.fps
  bpy.context.scene.frame_set(math.floor(frame),subframe=frame%1)
  deps=bpy.context.evaluated_depsgraph_get();evaluated=obj.evaluated_get(deps);mesh=evaluated.to_mesh()
  try:
   assert len(mesh.vertices)==len(obj.data.vertices)
   p=list(bpy_ops.from_bl_v(evaluated.matrix_world@mesh.vertices[251].co))
  finally:evaluated.to_mesh_clear()
  samples.append(dict(time=t,source_frame=frame,heel=p))
 anchor=next(s['heel'] for s in samples if abs(s['time']-160/60)<1e-9)
 def drift(first,last):
  return max(math.hypot(s['heel'][0]-anchor[0],s['heel'][2]-anchor[2]) for s in samples if first/60-1e-9<=s['time']<=last/60+1e-9)
 cases[label]=dict(source_fps=program.fps,samples=samples,vertex=dict(mesh='Mannequin',vertex=251,weights=weights),
  anchor_time=160/60,anchor=anchor,horizontal_drift_160_205=drift(160,205),horizontal_drift_160_214=drift(160,214))
result=dict(source_asset=rig['mesh_source'],cases=cases,
 scope='The same original skin vertex, sampled at 240 Hz. Horizontal drift is relative to each candidate heel position at the same heel-strike time. It is not a whole-foot lock, balance or collision test.')
'''.replace('SOURCE',repr(str(source)))
    job=jobs.submit(None,code,'Measure weighted heel drift after surface support fitting',timeout_seconds=240,operation='animation')
    (out/'job.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    status=jobs.status(job['job_id']);assert status['status']=='complete',status
    result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    report=dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,job_id=job['job_id'],result=result)
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({label:{k:v for k,v in case.items() if k not in ('samples','vertex')} for label,case in result['cases'].items()}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
