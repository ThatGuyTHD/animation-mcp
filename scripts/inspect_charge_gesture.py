"""Inspect the authored hand phrase on the unchanged evaluated source skin."""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


CODE = '''
import hashlib,json
from pathlib import Path
from animation_mcp import kinematics as K
from contact_inspection import measure_mesh_contacts
import bpy_ops
folder=Path(SOURCE)
profile=json.loads((folder/'rig.json').read_text(encoding='utf-8'))
program=json.loads((folder/'program.json').read_text(encoding='utf-8'))
expected=json.loads((folder/'bake.json').read_text(encoding='utf-8'))
assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest()==profile['mesh_source']['sha256']
bpy_ops.new_scene(profile,program['fps']);bpy_ops.solve(program)
actual=bpy_ops.bake()
error=max(K.vdist(p,expected['world_pos'][j][f]) for j,ps in actual['world_pos'].items() for f,p in enumerate(ps))
assert error<.0001,error
obj=bpy.data.objects['Mannequin'];names=list(obj.vertex_groups.keys())
def hand(side):
 return [n for n in names if n=='hand_'+side or (n.endswith('_'+side) and n.startswith(('index_','middle_','ring_','pinky_','thumb_')))]
regions={
 'right_hand':dict(object=obj.name,vertex_groups=hand('r'),min_weight=.55),
 'left_hand':dict(object=obj.name,vertex_groups=hand('l'),min_weight=.55),
 'right_forearm':dict(object=obj.name,vertex_groups=['lowerarm_r'],min_weight=.55),
 'torso':dict(object=obj.name,vertex_groups=['pelvis','spine_01','spine_02','spine_03'],min_weight=.55)}
contacts=measure_mesh_contacts([['right_hand','torso'],['right_forearm','torso'],['left_hand','right_hand']],
 frames=[360+i/2 for i in range((714-360)*2+1)],regions=regions)
ground=bpy_ops.measure_surface_ground(subsamples=2)
(output_dir/'measurements.json').write_text(json.dumps(dict(contacts=contacts,ground=ground,max_world_error=error)),encoding='utf-8')
frames=[360,400,440,480,535,600,626,660,700,726]
render=render_views(str(output_dir/'poses'),subjects=bpy_ops.G['source_meshes'],environment_subjects=['Floor'],
 frames=frames,views=['left','front'],size=640,video=False,
 forward_axis='negative_y',camera_elevation=.20,framing='follow')
result=dict(status='measured',source=str(folder),source_asset=profile['mesh_source'],source_meshes=bpy_ops.G['source_meshes'],
 frames=program['frames'],fps=program['fps'],max_world_error=error,contacts=contacts,
 minimum_skin_clearance=min(s['minimum_y']-ground['ground_y'] for s in ground['samples']),ground=ground,render=render,
 scope='Actual weighted skin, explicitly paired disjoint regions at half frames and whole-skin floor samples. Sampled poses for author inspection; no continuous collision or artistic acceptance.')
'''


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=args.source.resolve();job=jobs.submit(None,CODE.replace('SOURCE',repr(str(source))),
        'Inspect supporting hand gesture on original skin',timeout_seconds=600,operation='animation')
    write(out/'submitted.json',job);print(json.dumps(dict(job_id=job['job_id'],status='started')),flush=True)
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    terminal=jobs.status(job['job_id']);write(out/'terminal.json',terminal)
    assert terminal['status']=='complete',terminal
    result=read(Path(terminal['result_file']))
    write(out/'report.json',dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,
        source=binding(source/'plan.json'),job_id=job['job_id'],result_file=terminal['result_file'],
        blend=str(Path(terminal['output_directory'])/'result.blend'),
        result={k:v for k,v in result.items() if k not in ('ground','contacts')},
        contacts=[{k:v for k,v in row.items() if k!='samples'} for row in result['contacts']['pairs']]))
    print(json.dumps(dict(status='measured',skin_clearance=result['minimum_skin_clearance'],
        contacts=[dict(pair=r['objects'],intersections=len(r['intersection_frames']),penetrations=len(r['penetration_frames']),distance=r['minimum_sampled_surface_distance']) for r in result['contacts']['pairs']])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
