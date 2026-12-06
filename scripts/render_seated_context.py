"""Review seated motion with an existing licensed chair, preserving its mesh."""
import json,time
from pathlib import Path
from animation_mcp import blender_jobs as jobs,kinematics as K
from animation_mcp.library import Library
from animation_mcp.geometry import world_transforms,part_bottom

folder=Path('exports/quality_upgrade/sourced/r4/r15_native/Sitting_Enter').resolve()
bake=json.loads((folder/'bake.json').read_text());rig=Library().rig('r15_native')
pos,q=world_transforms(rig,{j:bake['local_quats'][j][-1] for j in rig.joints},bake['root_pos'][-1])
seat_y=min(part_bottom(rig,j,pos[j],q[j]) for j in ('LeftUpperLeg','RightUpperLeg'))
chair='C:/AI/Local-3D-Models/Kenney-Furniture-Kit/source/Models/GLTF format/chair.glb'
code='''from motion_assets import import_file
from mathutils import Matrix
objects=import_file(CHAIR)
meshes=[o for o in objects if o.type=='MESH']
assert len(meshes)==1,'Expected the inspected single existing chair mesh'
chair=meshes[0]
# Measured original chair: x/y 0..0.2, seat top z=.24, back toward +Y.
# Scene transform only: existing mesh/material data are not reconstructed.
matrix=Matrix(((11,0,0,-1.1),(0,-6,0,-.15),(0,0,SEAT/.24,0),(0,0,0,1)))
chair.matrix_world=matrix @ chair.matrix_world
chair['source_page']='https://kenney.nl/assets/furniture-kit';chair['license']='CC0-1.0'
subjects=[o.name for o in bpy.data.objects if o.name.endswith('_box')]+[chair.name]
result=render_views(str(output_dir/'seated_context'),subjects=subjects,environment_subjects=['Floor'],
    frames=list(range(79)),views=['three_quarter','right'],size=448,video=True,fps=60,forward_axis='positive_y',camera_elevation=.2)
result['chair_source']=CHAIR;result['seat_height']=SEAT
result['scope']='Offline part-bound fixture and existing chair; native mesh/playback acceptance remains separate'
'''.replace('CHAIR',repr(chair)).replace('SEAT',repr(seat_y))
job=jobs.submit(str(folder/'editable.blend'),code,'Render seated contact with sourced Kenney chair',operation='render')
try:
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.2)
    status=jobs.status(job['job_id'])
    if status['status']!='complete':raise RuntimeError(status.get('error',status['status']))
    report=dict(job_id=job['job_id'],result=json.loads(Path(status['result_file']).read_text()))
    (folder/'seated_context.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(dict(job_id=job['job_id'],seat_height=seat_y,videos=report['result']['videos']),indent=2))
finally:
    if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])
