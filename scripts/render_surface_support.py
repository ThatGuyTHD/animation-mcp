"""Replay support edits with canonical solved joints and correct preview timing."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    cases={};active=[]
    if args.baseline_report:
        old=json.loads(args.baseline_report.read_text(encoding='utf-8'))
        cases['baseline']=old['cases']['baseline']
        assert cases['baseline']['result']['source_asset']==json.loads((source/'baseline/rig.json').read_text(encoding='utf-8'))['mesh_source']
    try:
        for label in ('baseline','fitted'):
            if label in cases:continue
            directory=source/label
            code='''import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.schemas import Program, FKKey
import bpy_ops
source=Path(SOURCE)
rig=json.loads((source/'rig.json').read_text(encoding='utf-8'))
program=Program.from_dict(json.loads((source/'program.json').read_text(encoding='utf-8')))
expected=json.loads((source/'bake.json').read_text(encoding='utf-8'))
program.constraints=[];program.ik_tasks=[];program.locks=[]
program.fk_keys=[FKKey(joint=j,frame=f,quat=expected['local_quats'][j][f],
 pos=expected['root_pos'][f] if j==rig['root_joint'] else None,ease='linear',overshoot=0)
 for j in expected['joints'] for f in range(program.frames)]
bpy_ops.new_scene(rig,program.fps);bpy_ops.solve(program.to_dict())
actual=bpy_ops.bake()
error=max(K.vdist(p,expected['world_pos'][j][f]) for j,positions in actual['world_pos'].items() for f,p in enumerate(positions))
assert error<.0001,error
indices=list(range(376)) if LABEL=='fitted' else list(range(148,216))
frames=[round(i/60*program.fps) for i in indices]
assert all(abs(f/program.fps-i/60)<1e-8 for f,i in zip(frames,indices))
full_program=program.to_dict();source_fps=program.fps
preview=Program.from_dict(full_program);preview.fps=60;preview.frames=376
preview.fk_keys=[FKKey(joint=j,frame=f,quat=expected['local_quats'][j][round(f/60*source_fps)],
 pos=expected['root_pos'][round(f/60*source_fps)] if j==rig['root_joint'] else None,ease='linear',overshoot=0)
 for j in expected['joints'] for f in range(preview.frames)]
bpy_ops.G['fps']=60;bpy.context.scene.render.fps=60;bpy_ops.solve(preview.to_dict())
preview_bake=bpy_ops.bake()
preview_error=max(K.vdist(p,expected['world_pos'][j][round(f/60*source_fps)])
 for j,positions in preview_bake['world_pos'].items() for f,p in enumerate(positions))
assert preview_error<.0001,preview_error
render=render_views(str(output_dir/'playback'),subjects=bpy_ops.G['source_meshes'],environment_subjects=['Floor'],
 frames=indices,views=['front','right','three_quarter'],size=640,video=True,fps=60,
 forward_axis='positive_y',camera_elevation=.20,framing='follow')
bpy_ops.G['fps']=source_fps;bpy.context.scene.render.fps=source_fps;bpy_ops.solve(full_program)
result=dict(label=LABEL,max_world_error=error,frames=program.frames,source_fps=program.fps,
 preview_world_error=preview_error,
 rendered_frames=frames,rendered_times=[i/60 for i in indices],video_frame_indices=indices,video_fps=60,
 source_meshes=bpy_ops.G['source_meshes'],source_asset=rig['mesh_source'],render=render,
 scope='Original sourced skin replaying the canonical solved pose samples. 60 FPS preview at unchanged performance time; editable blend retains source FPS. No independent visual acceptance.')
'''.replace('SOURCE',repr(str(directory))).replace('LABEL',repr(label))
            job=jobs.submit(None,code,'Original skin surface-support comparison: '+label,timeout_seconds=1800,operation='animation')
            active.append(job);(out/'jobs.json').write_text(json.dumps(active,indent=2),encoding='utf-8')
            while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
            status=jobs.status(job['job_id']);assert status['status']=='complete',status
            result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
            cases[label]=dict(job_id=job['job_id'],result=result,blend=str(Path(status['output_directory'])/'result.blend'))
            (out/'report.json').write_text(json.dumps(dict(status='passed' if len(cases)==2 else 'running',
                implementation_hash=IMPLEMENTATION_HASH,cases=cases),indent=2),encoding='utf-8')
            print(json.dumps(dict(label=label,max_world_error=result['max_world_error'],video_frames=len(result['rendered_frames']))),flush=True)
    finally:
        for job in active:
            if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--baseline-report',type=Path)
    main(parser.parse_args())
