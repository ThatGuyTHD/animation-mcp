"""Measure the existing weighted foot surfaces during the authored stopping step."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    code='''import math
import json
from pathlib import Path
import bpy_ops
source=Path(SOURCE_FOLDER)
rig=json.loads((source/'stopped/rig.json').read_text(encoding='utf-8'))
program=json.loads((source/'stopped/program.json').read_text(encoding='utf-8'))
heel=json.loads((source/'heel_measurement.json').read_text(encoding='utf-8'))
bpy_ops.new_scene(rig,program['fps']);bpy_ops.solve(program)
selected=heel['vertices'];groups={}
for name in bpy_ops.G['source_meshes']:
    obj=bpy.data.objects[name];groups[name]={}
    for side in ('l','r'):
        indices={g.index for g in obj.vertex_groups if g.name in ('foot_'+side,'ball_'+side,'ball_leaf_'+side)}
        groups[name][side]=[v.index for v in obj.data.vertices if sum(g.weight for g in v.groups if g.group in indices)>=.5]
samples=[]
for k in range(160*2,205*2+1):
    frame=k/2;bpy.context.scene.frame_set(math.floor(frame),subframe=frame%1)
    deps=bpy.context.evaluated_depsgraph_get();positions=[];minimum={'l':float('inf'),'r':float('inf')}
    for name in bpy_ops.G['source_meshes']:
        obj=bpy.data.objects[name];evaluated=obj.evaluated_get(deps);mesh=evaluated.to_mesh()
        try:
            assert len(mesh.vertices)==len(obj.data.vertices)
            for item in selected:
                if item['mesh']==name:positions.append(tuple(bpy_ops.from_bl_v(evaluated.matrix_world@mesh.vertices[item['vertex']].co)))
            for side,ids in groups[name].items():
                minimum[side]=min(minimum[side],min((evaluated.matrix_world@mesh.vertices[i].co).z for i in ids))
        finally:evaluated.to_mesh_clear()
    point=[sum(p[i] for p in positions)/len(positions) for i in range(3)]
    samples.append(dict(frame=frame,heel_vertex=point,heel_clearance=point[1]-rig['ground_y'],
        foot_region_clearance={side:y-rig['ground_y'] for side,y in minimum.items()}))
anchor=samples[0]['heel_vertex']
plant=[s for s in samples if 172<=s['frame']<=196]
drift=lambda p:math.hypot(p[0]-anchor[0],p[2]-anchor[2])
result=dict(source_asset=rig['mesh_source'],vertex_count=sum(len(bpy.data.objects[n].data.vertices) for n in groups),
    tracked_vertices=selected,samples=samples,
    metrics=dict(heel_horizontal_drift=max(drift(s['heel_vertex']) for s in samples),
        heel_full_plant_horizontal_drift=max(drift(s['heel_vertex']) for s in plant),
        left_contact_window=[172,196],left_contact_clearance_range=[min(s['foot_region_clearance']['l'] for s in plant),max(s['foot_region_clearance']['l'] for s in plant)],
        right_landing_clearance=next(s['foot_region_clearance']['r'] for s in samples if s['frame']==196),
        right_swing_peak_clearance=max(s['foot_region_clearance']['r'] for s in samples)),
    scope='Actual evaluated existing skin vertices at frames and half frames. The tracked heel vertex is influenced by foot and calf bones. Region membership uses at least 0.5 total foot/toe weight; it is not a complete collision hull. No continuous collision or artistic acceptance.')
'''.replace('SOURCE_FOLDER',repr(str(source)))
    job=jobs.submit(None,code,'Measure actual source foot surfaces during stopping',timeout_seconds=240,operation='animation')
    (out/'job.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    status=jobs.status(job['job_id']);assert status['status']=='complete',status
    result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    report=dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,job_id=job['job_id'],result=result)
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='measured',metrics=result['metrics'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
