"""Verify direct Program replay and render unchanged original source skins."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


CODE = '''import hashlib,json,math
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.schemas import Program,FKKey
import bpy_ops
folder=Path(SOURCE)
profile=json.loads((folder/'rig.json').read_text(encoding='utf-8'))
program=json.loads((folder/'program.json').read_text(encoding='utf-8'))
expected=json.loads((folder/'bake.json').read_text(encoding='utf-8'))
assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest()==profile['mesh_source']['sha256']
bpy_ops.new_scene(profile,program['fps']);bpy_ops.solve(program)
actual=bpy_ops.bake()
error=max(K.vdist(p,expected['world_pos'][j][f]) for j,ps in actual['world_pos'].items() for f,p in enumerate(ps))
angle=max(K.q_angle_deg(q,expected['local_quats'][j][f]) for j,qs in actual['local_quats'].items() for f,q in enumerate(qs))
assert error<.0001 and angle<.002,(error,angle)
bpy_ops.solve(program);repeated=bpy_ops.bake()
assert repeated==actual
ground=bpy_ops.measure_surface_ground(subsamples=2)
preview=Program.from_dict(program)
preview.constraints=[];preview.locks=[];preview.ik_tasks=[];preview.pose_layers=[]
preview.fps=60;preview.frames=round((program['frames']-1)/program['fps']*60)+1
preview.fk_keys=[];rig=RigProfile.load(profile)
expected_preview={j:[] for j in [*rig.joints,*rig.landmarks()]}
for f in range(preview.frames):
    frame=f/60*program['fps'];a=min(program['frames']-1,math.floor(frame));b=min(program['frames']-1,a+1);u=frame-a
    pose={j:K.qslerp(qs[a],qs[b],u) for j,qs in expected['local_quats'].items()}
    root=K.vlerp(expected['root_pos'][a],expected['root_pos'][b],u)
    wp,wq=world_transforms(rig,pose,root)
    for name,point in rig.landmarks().items():
        expected_preview[name].append(K.vadd(wp[point['joint']],K.qrot(wq[point['joint']],point['offset'])))
    for j in rig.joints:
        expected_preview[j].append(wp[j])
        preview.fk_keys.append(FKKey(joint=j,frame=f,quat=pose[j],pos=root if j==rig.root_joint else None,ease='linear',overshoot=0))
bpy_ops.G['fps']=60;bpy.context.scene.render.fps=60;bpy_ops.solve(preview.to_dict())
preview_bake=bpy_ops.bake()
preview_error=max(K.vdist(p,expected_preview[j][f]) for j,ps in preview_bake['world_pos'].items() for f,p in enumerate(ps))
assert preview_error<.0001,preview_error
render=render_views(str(output_dir/'playback'),subjects=bpy_ops.G['source_meshes'],environment_subjects=['Floor'],
 frames=list(range(preview.frames)),views=['left','rear','three_quarter'],size=512,video=True,fps=60,
 forward_axis='positive_y',camera_elevation=.20,framing='follow')
bpy_ops.G['fps']=program['fps'];bpy.context.scene.render.fps=program['fps'];bpy_ops.solve(program)
result=dict(status='passed',source=str(folder),source_asset=profile['mesh_source'],source_meshes=bpy_ops.G['source_meshes'],
 source_fps=program['fps'],source_frames=program['frames'],video_fps=60,video_frames=preview.frames,
 max_world_error=error,max_rotation_error_deg=angle,repeat_exact=True,preview_world_error=preview_error,
 minimum_skin_clearance=min(s['minimum_y']-ground['ground_y'] for s in ground['samples']),
 ground=ground,render=render,
 scope='Original weighted skin and direct raw Program replay. Entire offline clips at their original elapsed duration; no gameplay or independent artistic acceptance.')
'''


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);source=args.source.resolve();rows=[]
    for label in args.labels:
        for variant in args.variants:
            folder=source/label/variant
            code=CODE.replace('SOURCE',repr(str(folder)))
            job=jobs.submit(None,code,f'Original skin {label}: {variant} weighted replacement replay',timeout_seconds=1800,operation='animation')
            (out/(label+'_'+variant+'_job.json')).write_text(json.dumps(job,indent=2),encoding='utf-8')
            print(json.dumps(dict(label=label,variant=variant,job_id=job['job_id'],status='started')),flush=True)
            while jobs.status(job['job_id'])['status']=='running': time.sleep(.5)
            terminal=jobs.status(job['job_id']);assert terminal['status']=='complete',terminal
            result=json.loads(Path(terminal['result_file']).read_text(encoding='utf-8'))
            rows.append(dict(label=label,variant=variant,job_id=job['job_id'],result_file=terminal['result_file'],
                blend=str(Path(terminal['output_directory'])/'result.blend'),
                result={k:v for k,v in result.items() if k!='ground'}))
            (out/'progress.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
            print(json.dumps(dict(label=label,variant=variant,status='passed',max_world_error=result['max_world_error'],
                                  minimum_skin_clearance=result['minimum_skin_clearance'])),flush=True)
    (out/'report.json').write_text(json.dumps(dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows),indent=2),encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--labels',nargs='+',default=['cast'])
    parser.add_argument('--variants',nargs='+',choices=['baseline','authored','fitted'],default=['baseline','fitted'])
    main(parser.parse_args())
