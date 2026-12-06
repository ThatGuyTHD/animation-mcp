"""Blender regressions use temporary instances of an existing captured body mesh."""
import argparse
import hashlib
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs


CODE=r'''
import bmesh
from mathutils import Matrix, Vector
from contact_inspection import measure_mesh_contacts
source=bpy.data.objects['UpperTorso_box']
assert source.get('mesh_source'), 'Require the existing captured native mesh'
before=[tuple(v.co) for v in source.data.vertices]
center=Vector(tuple((min(v[i] for v in before)+max(v[i] for v in before))/2 for i in range(3)))
width=max(v[0] for v in before)-min(v[0] for v in before)
owned=[];meshes=[];checks=[]
scene=bpy.context.scene;original=(scene.frame_current,scene.frame_subframe)
def instance(name,scale=(1,1,1),position=(0,0,0)):
    obj=bpy.data.objects.new('InspectionTest_'+name,source.data.copy())
    owned.append(obj);meshes.append(obj.data);scene.collection.objects.link(obj)
    obj.matrix_world=Matrix.Translation(Vector(position))@Matrix.Diagonal((*scale,1))@Matrix.Translation(-center)
    return obj
def measure(a,b,frames=(0,),tolerance=.001):
    scene.frame_set(2,subframe=.25)
    report=measure_mesh_contacts([[a.name,b.name]],frames=list(frames),tolerance=tolerance)
    assert (scene.frame_current,scene.frame_subframe)==(2,.25), 'Inspection changed caller frame'
    return report,report['pairs'][0]
try:
    outer=instance('Outer');inner=instance('Inner',(.2,.2,.2));separate=instance('Separated',position=(width*2,0,0))
    report,row=measure(outer,separate)
    assert not row['intersection_frames'] and not row['penetration_frames']
    assert row['minimum_sampled_surface_distance']>.1
    checks.append(dict(name='separated_closed_meshes',row=row))
    report,row=measure(outer,inner)
    assert not row['intersection_frames'] and row['max_vertex_depth']>.1
    contained_depth=row['max_vertex_depth'];checks.append(dict(name='complete_containment_without_triangle_crossings',row=row))
    assert all(rows[0]['geometry']['containment_supported'] for rows in report['topology'].values())
    crossing=instance('Crossing',position=(width*.55,0,0))
    report,row=measure(outer,crossing)
    assert row['intersection_frames'] and row['max_vertex_depth']>.05
    checks.append(dict(name='intersecting_original_mesh_instances',row=row))
    mirrored=instance('Mirrored',(-1,1,1));report,row=measure(mirrored,inner)
    assert row['max_vertex_depth']>.1 and not row['intersection_frames']
    assert report['topology'][mirrored.name][0]['geometry']['winding_sign']==-report['topology'][inner.name][0]['geometry']['winding_sign']
    checks.append(dict(name='negative_scale_containment',row=row))
    distant_outer=instance('DistantOuter',position=(100000,100000,100000))
    distant_inner=instance('DistantInner',(.2,.2,.2),position=(100000,100000,100000))
    report,row=measure(distant_outer,distant_inner)
    assert abs(row['max_vertex_depth']-contained_depth)<.003
    assert not row['intersection_frames']
    checks.append(dict(name='large_world_translation_preserves_surface_detail',row=row))
    opened=instance('Open')
    bm=bmesh.new();bm.from_mesh(opened.data);bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm,geom=[bm.faces[0]],context='FACES_ONLY');bm.to_mesh(opened.data);bm.free()
    report,row=measure(opened,inner)
    assert not report['topology'][opened.name][0]['geometry']['containment_supported']
    assert not row['penetration_frames'], 'Open surface must not classify enclosed vertices as inside'
    checks.append(dict(name='open_surface_contains_no_claim_of_volume',row=row))
    multiple=instance('MultipleShells')
    bm=bmesh.new();bm.from_mesh(multiple.data)
    duplicated=bmesh.ops.duplicate(bm,geom=list(bm.verts)+list(bm.edges)+list(bm.faces))['geom']
    for item in duplicated:
        if isinstance(item,bmesh.types.BMVert):item.co.x+=width*3
    bm.to_mesh(multiple.data);bm.free()
    report,row=measure(multiple,inner)
    topology=report['topology'][multiple.name][0]['geometry']
    assert topology['connected_shells']==2 and not topology['containment_supported']
    checks.append(dict(name='multiple_shell_volume_is_explicitly_unsupported',topology=topology))
    moving=instance('ShapeKeyMotion',(.2,.2,.2),position=(width*2,0,0))
    moving.shape_key_add(name='Basis');shape=moving.shape_key_add(name='Translation')
    for vertex in shape.data:vertex.co.x-=width*10
    shape.value=0;shape.keyframe_insert('value',frame=0)
    shape.value=1;shape.keyframe_insert('value',frame=1)
    report,row=measure(outer,moving,frames=(0,.5,1))
    assert row['samples'][0]['max_vertex_depth']==0
    assert row['samples'][-1]['max_vertex_depth']>.1
    assert report['frames']==[0,.5,1]
    checks.append(dict(name='evaluated_shape_key_and_subframe_sampling',row=row))
    modified=instance('ModifierSurface',(.2,.2,.2))
    modifier=modified.modifiers.new('SubdividedOriginal','SUBSURF');modifier.levels=1
    report,row=measure(outer,modified)
    assert report['topology'][modified.name][0]['geometry']['vertices']>len(before)
    assert row['max_vertex_depth']>.1
    checks.append(dict(name='evaluated_modifier_surface',row=row))
    for kw in (dict(pairs=[[outer.name,outer.name]]),dict(pairs=[[outer.name,'absent']]),
               dict(pairs=[[outer.name,inner.name]],frames=[float('nan')]),
               dict(pairs=[[outer.name,inner.name]],frames=[scene.frame_end+1]),
               dict(pairs=[[outer.name,inner.name]],tolerance=-1)):
        try:measure_mesh_contacts(**kw)
        except ValueError:pass
        else:raise AssertionError('Invalid inspection arguments were accepted')
    checks.append(dict(name='invalid_pairs_frames_and_tolerance_rejected'))
    assert before==[tuple(v.co) for v in source.data.vertices]
    result=dict(status='passed',checks=checks,original_vertices_unchanged=True,blender_version=bpy.app.version_string,
                fixture_source=source['mesh_source'],scope='Temporary instances of existing mesh geometry; technical regression evidence')
finally:
    for obj in owned:bpy.data.objects.remove(obj,do_unlink=True)
    for mesh in meshes:
        if mesh.users==0:bpy.data.meshes.remove(mesh)
    scene.frame_set(original[0],subframe=original[1])
'''


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    job=jobs.submit(str(args.blend.resolve()),CODE,'Validate evaluated-mesh contact measurements on existing geometry',operation='inspection')
    (out/'pending.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    print(json.dumps(dict(job_id=job['job_id'],status=job['status'])),flush=True)
    while jobs.status(job['job_id'])['status']=='running':time.sleep(1)
    status=jobs.status(job['job_id'])
    (out/'job.json').write_text(json.dumps(status,indent=2),encoding='utf-8')
    assert status['status']=='complete',status
    result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
    result.update(job_id=job['job_id'],inspector_sha256=hashlib.sha256(Path('blender/contact_inspection.py').read_bytes()).hexdigest())
    (out/'report.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],checks=len(result['checks']))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--blend',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
