"""Replay sourced shared scenes and materialize their editable control empties.

This is a workbench example; the core character exporter does not create an
independent scene-object player. No new mesh geometry is authored.
"""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


CODE = '''import hashlib,json
from pathlib import Path
import bpy
from mathutils import Matrix
from animation_mcp import kinematics as K
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.object_tracks import prepare_tracks
import bpy_ops
folder=Path(SOURCE)
profile=json.loads((folder/'rig.json').read_text(encoding='utf-8'))
program=json.loads((folder/'program.json').read_text(encoding='utf-8'))
expected=json.loads((folder/'bake.json').read_text(encoding='utf-8'))
asset=profile['mesh_source']
assert hashlib.sha256(Path(asset['path']).read_bytes()).hexdigest()==asset['sha256']
bpy_ops.new_scene(profile,program['fps']);bpy_ops.solve(program)
actual=bpy_ops.bake()
body_error=max(K.vdist(p,expected['world_pos'][j][f]) for j,ps in actual['world_pos'].items() for f,p in enumerate(ps))
body_angle=max(K.q_angle_deg(q,expected['local_quats'][j][f]) for j,qs in actual['local_quats'].items() for f,q in enumerate(qs))
assert body_error<.0001 and body_angle<.002,(body_error,body_angle)
tracks=prepare_tracks(program['objects'],loop=program['loop'])
scene=bpy.context.scene;arm=bpy_ops.G['arm'];objects={}
for name,track in tracks.items():
    spec=program['objects'][name]
    obj=bpy.data.objects.new('SceneTrack_'+name,None);scene.collection.objects.link(obj)
    obj.empty_display_type='ARROWS';obj.empty_display_size=.12
    obj['animmcp_object']=name
    obj['animmcp_source_attributes']=json.dumps({k:v for k,v in spec.items() if k not in ('position','quaternion','keys')})
    parent=spec.get('parent_joint')
    if parent:
        obj.parent=arm;obj.parent_type='BONE';obj.parent_bone=parent
        # Blender bone parenting uses the tail and the rest-oriented bone
        # basis. Canonical object offsets use the joint head and deformation
        # rotation, so remove both before applying the authored local track.
        obj.matrix_parent_inverse=(Matrix.Translation((0,-arm.data.bones[parent].length,0)) @
            bpy_ops.G['rest_rot'][parent].inverted().to_matrix().to_4x4())
    obj.rotation_mode='QUATERNION';previous=None
    for f in range(program['frames']):
        p,q=track.sample(f,program['fps'])
        rotation=bpy_ops.to_bl_q(q)
        if previous is not None and previous.dot(rotation)<0:rotation.negate()
        obj.location=bpy_ops.to_bl_v(p);obj.rotation_quaternion=rotation
        obj.keyframe_insert(data_path='location',frame=f);obj.keyframe_insert(data_path='rotation_quaternion',frame=f)
        previous=rotation.copy()
    for curve in bpy_ops._fcurves(obj):
        for key in curve.keyframe_points:key.interpolation='LINEAR'
    objects[name]=obj
rig=RigProfile.load(profile)
errors={name:dict(position=0.,rotation_deg=0.,parent_joint=program['objects'][name].get('parent_joint'),samples=0) for name in tracks}
for f in range(program['frames']):
    scene.frame_set(f);depsgraph=bpy.context.evaluated_depsgraph_get()
    wp,wq=world_transforms(rig,{j:qs[f] for j,qs in expected['local_quats'].items()},expected['root_pos'][f])
    for name,track in tracks.items():
        p,q=track.sample(f,program['fps']);parent=program['objects'][name].get('parent_joint')
        if parent:p,q=K.vadd(wp[parent],K.qrot(wq[parent],p)),K.qmul(wq[parent],q)
        matrix=objects[name].evaluated_get(depsgraph).matrix_world
        row=errors[name]
        row['position']=max(row['position'],K.vdist(p,bpy_ops.from_bl_v(matrix.translation)))
        row['rotation_deg']=max(row['rotation_deg'],K.q_angle_deg(q,bpy_ops.from_bl_q(matrix.to_quaternion())))
        row['samples']+=1
for row in errors.values():assert row['position']<.0001 and row['rotation_deg']<.002,row
assert len([o for o in scene.objects if o.get('animmcp_object')])==len(tracks)
scene.frame_set(0)
result=dict(status='passed',source=str(folder),source_asset=asset,source_meshes=bpy_ops.G['source_meshes'],
    frames=program['frames'],fps=program['fps'],seconds=(program['frames']-1)/program['fps'],
    max_body_world_error=body_error,max_body_rotation_error_deg=body_angle,
    object_errors=errors,scene_objects={name:obj.name for name,obj in objects.items()},
    scope='Original skin replay and evaluated editable world/joint-parented control empties at every integer source frame. No new mesh geometry, video viewing, subframe guarantee, native scene player or artistic acceptance.')
'''


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    rows=[]
    for label in args.labels:
        folder=args.source.resolve()/label/'assembled'
        code=CODE.replace('SOURCE',repr(str(folder)))
        job=jobs.submit(None,code,'Shared scene controls on original source skin: '+label,timeout_seconds=1800,operation='animation')
        (out/(label+'_job.json')).write_text(json.dumps(job,indent=2),encoding='utf-8')
        print(json.dumps(dict(label=label,job_id=job['job_id'],status='started')),flush=True)
        while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
        terminal=jobs.status(job['job_id']);assert terminal['status']=='complete',terminal
        result=json.loads(Path(terminal['result_file']).read_text(encoding='utf-8'))
        rows.append(dict(label=label,job_id=job['job_id'],result=result,result_file=terminal['result_file'],
                         blend=str(Path(terminal['output_directory'])/'result.blend')))
        (out/'progress.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
        print(json.dumps(dict(label=label,status=result['status'],object_errors=result['object_errors'])),flush=True)
    (out/'report.json').write_text(json.dumps(dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows),indent=2),encoding='utf-8')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--labels',nargs='+',default=['supported_cast','long_performance']);main(p.parse_args())
