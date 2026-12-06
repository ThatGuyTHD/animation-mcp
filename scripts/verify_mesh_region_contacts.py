"""Blender region regressions on the existing downloaded skin and linked instances."""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


CODE = r'''
import copy
from mathutils import Vector
from contact_inspection import measure_mesh_contacts, _mesh
source=bpy.data.objects['Mannequin']
original_vertices=[tuple(v.co) for v in source.data.vertices]
original_groups=list(source.vertex_groups.keys())
original_weights=[[(g.group,g.weight) for g in v.groups] for v in source.data.vertices]
scene=bpy.context.scene; original_frame=(scene.frame_current,scene.frame_subframe)
clone=None; probe=None; checks=[]
def groups(side):
    return [n for n in original_groups if n=='hand_'+side or
            (n.endswith('_'+side) and n.startswith(('index_','middle_','ring_','pinky_','thumb_')))]
def spec(obj,side):return dict(object=obj.name,vertex_groups=groups(side),min_weight=.55)
def measure(regions,pairs,frames=(480,)):
    scene.frame_set(123,subframe=.25)
    result=measure_mesh_contacts(pairs,frames=list(frames),regions=regions)
    assert (scene.frame_current,scene.frame_subframe)==(123,.25)
    return result
try:
    regions={'left':spec(source,'l'),'right':spec(source,'r')}
    same=measure(regions,[['left','right']],frames=(480,480.5))
    row=same['pairs'][0]
    assert not row['intersection_frames'] and not row['penetration_frames']
    assert row['minimum_sampled_surface_distance']>.2
    checks.append(dict(name='disjoint_regions_on_one_animated_skin',result=same))
    clone=source.copy(); clone.data=source.data;clone.name='RegionTest_LinkedSkin'
    scene.collection.objects.link(clone);clone.matrix_world=source.matrix_world.copy()
    assert clone.data is source.data
    crossing=measure({'original':spec(source,'r'),'linked':spec(clone,'r')},[['original','linked']])
    assert crossing['pairs'][0]['intersection_frames']==[480]
    assert crossing['pairs'][0]['samples'][0]['intersecting_triangle_pairs']>0
    checks.append(dict(name='coincident_linked_regions_detect_triangle_contacts',result=crossing))
    clone.location.x+=20
    apart=measure({'original':spec(source,'r'),'linked':spec(clone,'r')},[['original','linked']])
    assert not apart['pairs'][0]['intersection_frames'] and apart['pairs'][0]['minimum_sampled_surface_distance']>10
    checks.append(dict(name='separated_linked_regions_have_clear_distance',result=apart))
    whole=measure({'hand':spec(source,'r'),'other_actor':dict(object=clone.name)},[['hand','other_actor']])
    assert not whole['pairs'][0]['intersection_frames']
    assert whole['regions']['other_actor']['selected_original_vertices']==len(source.data.vertices)
    checks.append(dict(name='weighted_region_against_whole_mesh',result=whole))
    for label,regions,pairs in [
        ('unknown_group',{'a':dict(object=source.name,vertex_groups=['missing_group']),'b':spec(clone,'r')},[['a','b']]),
        ('overlapping_same_mesh_regions',{'a':spec(source,'r'),'b':spec(source,'r')},[['a','b']])]:
        scene.frame_set(123,subframe=.25)
        try:measure_mesh_contacts(pairs,frames=[480],regions=regions)
        except ValueError as error:checks.append(dict(name=label,error=str(error)))
        else:raise AssertionError(label+' was accepted')
        assert (scene.frame_current,scene.frame_subframe)==(123,.25)
    modifier=clone.modifiers.new('RegionTest_Subdivision','SUBSURF');modifier.levels=1
    try:
        try:measure({'a':spec(source,'r'),'b':spec(clone,'r')},[['a','b']])
        except ValueError as error:
            assert 'topology' in str(error)
            checks.append(dict(name='topology_changing_modifier_rejected',error=str(error)))
        else:raise AssertionError('Changed evaluated topology was accepted')
    finally:clone.modifiers.remove(modifier)
    assert (scene.frame_current,scene.frame_subframe)==(123,.25)
    # A temporary non-deforming group cuts existing triangles; no vertex is
    # created, moved or removed. Its open boundary must not claim containment.
    probe=source.vertex_groups.new(name='RegionTest_OpenSelection')
    source.data.calc_loop_triangles();removed=source.data.loop_triangles[0].vertices[0]
    position=source.data.vertices[removed].co
    keep=[v.index for v in source.data.vertices if (v.co-position).length>1e-6]
    probe.add(keep,1.,'REPLACE')
    opened=measure({'open':dict(object=source.name,vertex_groups=[probe.name],min_weight=1.),
                    'other':dict(object=clone.name)},[['open','other']])
    geometry=opened['topology']['open'][0]['geometry']
    assert geometry['boundary_edges']>0 and not geometry['containment_supported']
    checks.append(dict(name='cut_region_reports_open_surface',result=opened))
    source.vertex_groups.remove(probe);probe=None
    scene.frame_set(123,subframe=.25)
    legacy=measure_mesh_contacts([[source.name,clone.name]],frames=[480])
    assert 'regions' not in legacy and not legacy['pairs'][0]['intersection_frames']
    assert (scene.frame_current,scene.frame_subframe)==(123,.25)
    checks.append(dict(name='legacy_full_object_measurement_retained',result=legacy))
    assert original_vertices==[tuple(v.co) for v in source.data.vertices]
    assert original_groups==list(source.vertex_groups.keys())
    assert original_weights==[[(g.group,g.weight) for g in v.groups] for v in source.data.vertices]
    result=dict(status='passed',checks=checks,source_vertices_and_weights_unchanged=True,
        linked_instance_used=True,new_mesh_geometry=False,
        scope='Original downloaded skin and a temporary linked object instance. Technical surface-selection and frame-restoration checks; no artistic or continuous collision acceptance.')
finally:
    if probe:source.vertex_groups.remove(probe)
    if clone:bpy.data.objects.remove(clone,do_unlink=True)
    scene.frame_set(original_frame[0],subframe=original_frame[1])
'''


def main(args):
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    source = args.blend.resolve(); job = jobs.submit(str(source), CODE,
        'Verify weighted mesh region contact inspection on the existing source skin', timeout_seconds=300, operation='inspection')
    write(out/'submitted.json', job)
    print(json.dumps(dict(job_id=job['job_id'], status='started')), flush=True)
    while jobs.status(job['job_id'])['status'] == 'running':time.sleep(.5)
    terminal = jobs.status(job['job_id']); write(out/'terminal.json', terminal)
    assert terminal['status'] == 'complete', terminal
    result = read(Path(terminal['result_file'])); assert result['status'] == 'passed'
    write(out/'report.json', dict(status='passed', implementation_hash=IMPLEMENTATION_HASH,
        source=binding(source), job_id=job['job_id'], result=result))
    print(json.dumps(dict(status='passed', checks=len(result['checks']))), flush=True)


if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('--blend',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
