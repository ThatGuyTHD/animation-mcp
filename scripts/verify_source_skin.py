"""Compare the actual imported skin with replayed vertices and source renders."""
import json
import time
from pathlib import Path
from animation_mcp import blender_jobs as jobs

root=Path('exports/quality_upgrade/sourced/r2').resolve()
rows=json.loads((root/'report.json').read_text())
row=next(r for r in rows if r['rig']=='quaternius_mannequin' and r['action']=='Walk_Loop')
receipt=jobs.status(row['import_job_id'])
data=json.loads(Path(receipt['result_file']).read_text())
replay=root/'quaternius_mannequin'/'Walk_Loop'/'editable.blend'
code='''from mathutils import Vector
import math
requests=REQUESTS
errors=[]
for name,request in requests.items():
    obj=bpy.data.objects[name]
    if len(obj.data.vertices)!=request['vertex_count']:raise ValueError('Vertex topology changed')
    for frame,points in request['frames'].items():
        bpy.context.scene.frame_set(int(frame))
        dg=bpy.context.evaluated_depsgraph_get();evaluated=obj.evaluated_get(dg);mesh=evaluated.to_mesh()
        try:
            for point in points:
                v=evaluated.matrix_world @ mesh.vertices[point['index']].co
                expected=point['position']
                error=math.dist((v.x,v.z,-v.y),expected)
                errors.append(dict(mesh=name,frame=int(frame),vertex=point['index'],error=error))
        finally:evaluated.to_mesh_clear()
result=dict(schema='animmcp-skin-comparison/1',samples=len(errors),
    max_vertex_position_error=max(e['error'] for e in errors),worst=sorted(errors,key=lambda e:e['error'],reverse=True)[:8])
if result['max_vertex_position_error']>.0001:raise AssertionError('Skin replay does not match source')
'''.replace('REQUESTS',repr(data['source_mesh_samples']))
skin=jobs.submit(str(replay),code,'Compare sourced skinned mesh with actual replayed vertices',operation='inspection')
source_code='''from mathutils import Matrix
import math
arm=bpy.data.objects['Armature']
action=arm.animation_data.action.copy()
arm.animation_data.action=action
curves=[]
if hasattr(action,'fcurves'):curves=list(action.fcurves)
else:
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:curves.extend(bag.fcurves)
factor=60/(bpy.context.scene.render.fps/bpy.context.scene.render.fps_base)
for curve in curves:
    for point in curve.keyframe_points:
        point.co.x*=factor;point.handle_left.x*=factor;point.handle_right.x*=factor
arm.matrix_world=Matrix.Rotation(math.pi,4,'Z') @ Matrix.Scale(3,4) @ arm.matrix_world
# Reuse the existing diagnostic floor so reference and replay share context.
with bpy.data.libraries.load(REPLAY,link=False) as (available,loaded):loaded.objects=['Floor']
for obj in loaded.objects:
    if obj:bpy.context.scene.collection.objects.link(obj)
bpy.context.scene.render.fps=60;bpy.context.scene.render.fps_base=1
result=render_views(str(output_dir/'source_reference'),subjects=['Mannequin'],environment_subjects=['Floor'],
    frames=list(range(81)),views=['three_quarter'],size=448,video=True,fps=60,
    forward_axis='positive_y',camera_elevation=.20)
result['scope']='Original imported skin and source action; only global viewing scale/orientation and time units converted'
'''.replace('REPLAY',repr(str(replay)))
source=jobs.submit(str(Path(receipt['output_directory'])/'result.blend'),source_code,
                   'Render the unmodified source Walk_Loop at matching times and view',operation='render')
results={}
(root/'source_fidelity_jobs.json').write_text(json.dumps(dict(skin=skin['job_id'],source_reference=source['job_id'])))
try:
    for label,r in [('skin',skin),('source_reference',source)]:
        while jobs.status(r['job_id'])['status']=='running':time.sleep(.2)
        status=jobs.status(r['job_id'])
        if status['status']!='complete':raise RuntimeError(status)
        path=Path(status.get('result_file',str(Path(status['output_directory'])/'result.json')))
        results[label]=dict(job_id=r['job_id'],result=json.loads(path.read_text()))
finally:
    for r in (skin,source):
        if jobs.status(r['job_id'])['status']=='running':jobs.cancel(r['job_id'])
(root/'source_fidelity.json').write_text(json.dumps(results,indent=2))
print(json.dumps(results,indent=2))
