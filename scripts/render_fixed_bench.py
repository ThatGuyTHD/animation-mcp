"""Replay an unchanged candidate with captured original avatar meshes and a fixed prop."""
import argparse
import hashlib
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs


CODE = r'''
import hashlib, json
from pathlib import Path
from mathutils import Matrix, Vector
import bpy_ops
from motion_assets import import_file
from animation_mcp import kinematics as K
from animation_mcp.library import RigProfile
from animation_mcp.geometry import world_transforms
from animation_mcp.schemas import Program, FKKey

cfg = CONFIG
source = Path(cfg['candidate'])
rig_data = json.loads((source/'rig.json').read_text(encoding='utf-8'))
program = json.loads((source/'program.json').read_text(encoding='utf-8'))
expected = json.loads((source/'bake.json').read_text(encoding='utf-8'))
bpy_ops.new_scene(rig_data, program['fps'])
replay = Program.from_dict(program)
replay.constraints, replay.ik_tasks, replay.locks = [], [], []
replay.fk_keys = [FKKey(joint=j,frame=f,quat=expected['local_quats'][j][f],
    pos=expected['root_pos'][f] if j==rig_data['root_joint'] else None,ease='linear',overshoot=0)
    for j in expected['joints'] for f in range(expected['frames'])]
bpy_ops.solve(replay.to_dict())
rig = RigProfile.load(rig_data)
manifest_file = Path(cfg['surfaces'])/'manifest.json'
manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
surfaces = {}
for row in manifest['parts']:
    file = Path(row['file'])
    assert hashlib.sha256(file.read_bytes()).hexdigest() == row['sha256']
    data = json.loads(file.read_text(encoding='utf-8'))
    name = row['name']
    assert max(abs(a-b) for a,b in zip(data['size'],rig_data['parts'][name]['size'])) < 1e-7
    obj = bpy.data.objects[name+'_box']
    mesh = bpy.data.meshes.new(name+'_original_surface')
    mesh.from_pydata([bpy_ops.to_bl_v(v) for v in data['vertices']], [], [f['vertices'] for f in data['faces']])
    mesh.update()
    uv = mesh.uv_layers.new(name='Source UV')
    normals = []
    for poly, face in zip(mesh.polygons,data['faces']):
        poly.use_smooth = True
        assert len(poly.loop_indices)==len(face['vertices'])
        for li, value in zip(poly.loop_indices,face['uvs']): uv.data[li].uv = value
        normals.extend([bpy_ops.to_bl_v(v) for v in face['normals']])
    mesh.normals_split_custom_set(normals)
    material = bpy.data.materials.new(name+'_source_color')
    material.diffuse_color = (*data['color'],1.)
    if cfg.get('neutral_inspection'):
        material.diffuse_color = (.4,.58,.78,1.) if 'Left' in name else (.78,.52,.39,1.) if 'Right' in name else (.72,.72,.72,1.)
        obj['inspection_material_override']=True
    mesh.materials.append(material)
    obj.data = mesh
    obj['mesh_source'] = data['mesh_id']
    obj['geometry_scope'] = 'Original static MeshPart surface; source vertex data and topology unchanged'
    surfaces[name] = data

# Verify all sampled original vertices against canonical FK before rendering.
max_error = 0.
floor_rows = []
for frame in range(expected['frames']):
    bpy.context.scene.frame_set(frame)
    wp,wq = world_transforms(rig,{j:expected['local_quats'][j][frame] for j in rig.joints},expected['root_pos'][frame])
    low = (float('inf'),'')
    for name,data in surfaces.items():
        obj = bpy.data.objects[name+'_box']
        part = rig_data['parts'][name]
        rest = part['rest_cframe']
        rest_q = K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]])
        offset = K.vsub(part['center'],rig.pivot(name))
        for vertex in data['vertices']:
            actual = bpy_ops.from_bl_v(obj.matrix_world @ bpy_ops.to_bl_v(vertex))
            predicted = K.vadd(wp[name],K.qrot(wq[name],K.vadd(offset,K.qrot(rest_q,vertex))))
            max_error = max(max_error,K.vdist(actual,predicted))
            low = min(low,(actual[1],name))
    floor_rows.append(dict(frame=frame,minimum_y=low[0],part=low[1]))
assert max_error < .00002, max_error

scene = json.loads(Path(cfg['scene']).read_text(encoding='utf-8'))
assert hashlib.sha256(Path(scene['asset']).read_bytes()).hexdigest() == scene['sha256']
objects = import_file(scene['asset'])
meshes = [o for o in objects if o.type=='MESH']
assert len(meshes)==1, 'Expected inspected single bench mesh'
bench = meshes[0]
# glTF import has already converted Y-up to Blender Z-up. Apply one uniform
# instance scale and canonical translation; keep source vertices/materials.
s = scene['scale']; tx,ty,tz = scene['translation']
bench.matrix_world = Matrix.Translation(Vector((tx,-tz,ty))) @ Matrix.Scale(s,4) @ bench.matrix_world
bench['source_page']=scene['source'];bench['license']=scene['license']
bpy.context.scene.frame_set(0)
subjects = [j+'_box' for j in rig_data['parts']] + [bench.name]
result = {'videos':[]} if cfg.get('inspect_only') else render_views(str(output_dir/'playback'),subjects=subjects,environment_subjects=['Floor'],
    frames=list(range(expected['frames'])),views=['three_quarter','right'],size=448,video=True,
    fps=program['fps'],forward_axis='positive_y',camera_elevation=.15)
result.update(original_surface_count=len(surfaces),unavailable_surfaces=manifest['unavailable'],
    maximum_vertex_transform_error=max_error,mesh_floor_samples=floor_rows,
    scene=scene,neutral_inspection_materials=cfg.get('neutral_inspection',False),
    scope='Offline self-inspection of original body geometry; Head is a measured bound proxy. No new independent acceptance.')
'''


def main(args):
    args.output.mkdir(parents=True,exist_ok=False)
    cfg = {k:str(getattr(args,k).resolve()) for k in ('candidate','surfaces','scene')}
    cfg.update(inspect_only=args.inspect_only,neutral_inspection=args.neutral_inspection)
    cfg['input_hashes']={name:hashlib.sha256((args.candidate/name).read_bytes()).hexdigest()
                         for name in ('bake.json','program.json','rig.json')}
    job=jobs.submit(None,CODE.replace('CONFIG',repr(cfg)),'Inspect fixed-bench motion with original native body surfaces',
                    operation='render',timeout_seconds=600)
    (args.output/'pending.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    print(json.dumps(dict(job_id=job['job_id'],status=job['status'])),flush=True)
    try:
        while jobs.status(job['job_id'])['status']=='running':time.sleep(1)
        status=jobs.status(job['job_id'])
        if status['status']!='complete':raise RuntimeError(status.get('error',status['status']))
        result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
        report=dict(status='complete',job_id=job['job_id'],inputs=cfg,result=result)
        (args.output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(dict(status='complete',job_id=job['job_id'],
            vertex_error=result['maximum_vertex_transform_error'],videos=result['videos'])),flush=True)
    finally:
        if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('candidate','surfaces','scene','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--inspect-only',action='store_true');parser.add_argument('--neutral-inspection',action='store_true')
    main(parser.parse_args())
