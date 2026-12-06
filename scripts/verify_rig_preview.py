"""Compare visible proxy vertices with measured canonical part transforms."""
import json
import time
from pathlib import Path
from animation_mcp import blender_jobs as jobs

root=Path('exports/quality_upgrade/sourced/r3').resolve()
results=[]
for rig,action,frame in [('r6_classic','Punch_Cross',24),('r15_blocky','Sitting_Enter',78)]:
    folder=root/rig/action
    raw=json.loads((Path('assets/rigs')/(rig+'.json')).read_text())
    bake=json.loads((folder/'bake.json').read_text())
    code='''from animation_mcp import kinematics as K
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
rig=RigProfile.load(RAW)
bake=BAKE
errors=[]
for f in [0,FRAME]:
    bpy.context.scene.frame_set(f)
    dg=bpy.context.evaluated_depsgraph_get()
    pose={j:bake['local_quats'][j][f] for j in rig.order}
    pos,rot=world_transforms(rig,pose,bake['root_pos'][f])
    for j,part in rig.raw['parts'].items():
        obj=bpy.data.objects[j+'_box'].evaluated_get(dg)
        rest=part.get('rest_cframe')
        rest_q=K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]]) if rest else K.IDENTITY
        for v in obj.data.vertices:
            local=(v.co.x,v.co.z,-v.co.y)
            expected=K.vadd(pos[j],K.qrot(rot[j],K.vsub(K.vadd(part['center'],K.qrot(rest_q,local)),rig.pivot(j))))
            seen=obj.matrix_world @ v.co
            error=K.vdist(expected,(seen.x,seen.z,-seen.y))
            errors.append(dict(part=j,frame=f,vertex=v.index,error=error))
result=dict(max_vertex_error=max(e['error'] for e in errors),samples=len(errors),
    worst=sorted(errors,key=lambda e:e['error'],reverse=True)[:8])
result['views']=render_views(str(output_dir/'diagnostic'),subjects=[o.name for o in bpy.data.objects if o.name.endswith('_box')],
    environment_subjects=['Floor'],frames=[0,FRAME],views=['front','right'],size=600,forward_axis='positive_y',camera_elevation=.05)
'''.replace('RAW',repr(raw)).replace('BAKE',repr(bake)).replace('FRAME',str(frame))
    job=jobs.submit(str(folder/'editable.blend'),code,'Validate visible native-rig proxy geometry',operation='inspection')
    try:
        while jobs.status(job['job_id'])['status']=='running':time.sleep(.2)
        result=jobs.status(job['job_id'])
        if result['status']!='complete':raise RuntimeError(result)
        results.append(dict(rig=rig,action=action,job_id=job['job_id'],result=json.loads(Path(result['result_file']).read_text())))
    finally:
        if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])
(root/'preview_geometry.json').write_text(json.dumps(results,indent=2))
print(json.dumps(results,indent=2))
