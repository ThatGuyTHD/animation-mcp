"""Render the sourced skin at true performance time with acting applied once."""
import argparse
import hashlib
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    previous=args.baseline_report.resolve();old=json.loads(previous.read_text(encoding='utf-8'))
    baseline=old['cases']['fitted']
    saved=json.loads((source/'baseline/bake.json').read_text(encoding='utf-8'))
    original=Path('exports/quality_upgrade/skin_anchors/protocol_r1/fitted/bake.json').resolve()
    assert saved==json.loads(original.read_text(encoding='utf-8'))
    cases={'baseline':baseline}
    reference=dict(report=str(previous),sha256=hashlib.sha256(previous.read_bytes()).hexdigest(),
        source_bake=str(original),source_bake_sha256=hashlib.sha256(original.read_bytes()).hexdigest(),exact_bake_equality=True)
    (out/'baseline_reference.json').write_text(json.dumps(reference,indent=2),encoding='utf-8')
    code='''import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.schemas import Program, FKKey
import bpy_ops
source=Path(SOURCE)
rig=json.loads((source/'rig.json').read_text(encoding='utf-8'))
program=Program.from_dict(json.loads((source/'program.json').read_text(encoding='utf-8')))
expected=json.loads((source/'bake.json').read_text(encoding='utf-8'))
program.constraints=[];program.ik_tasks=[];program.locks=[];program.pose_layers=[]
program.fk_keys=[FKKey(joint=j,frame=f,quat=expected['local_quats'][j][f],
 pos=expected['root_pos'][f] if j==rig['root_joint'] else None,ease='linear',overshoot=0)
 for j in expected['joints'] for f in range(program.frames)]
bpy_ops.new_scene(rig,program.fps);bpy_ops.solve(program.to_dict())
actual=bpy_ops.bake()
error=max(K.vdist(p,expected['world_pos'][j][f]) for j,ps in actual['world_pos'].items() for f,p in enumerate(ps))
assert error<.0001,error
full=program.to_dict();source_fps=program.fps;preview=Program.from_dict(full)
preview.fps=60;preview.frames=round((program.frames-1)/source_fps*60)+1
assert all(abs(round(f/60*source_fps)/source_fps-f/60)<1e-8 for f in range(preview.frames))
preview.fk_keys=[FKKey(joint=j,frame=f,quat=expected['local_quats'][j][round(f/60*source_fps)],
 pos=expected['root_pos'][round(f/60*source_fps)] if j==rig['root_joint'] else None,ease='linear',overshoot=0)
 for j in expected['joints'] for f in range(preview.frames)]
bpy_ops.G['fps']=60;bpy.context.scene.render.fps=60;bpy_ops.solve(preview.to_dict())
preview_bake=bpy_ops.bake()
preview_error=max(K.vdist(p,expected['world_pos'][j][round(f/60*source_fps)])
 for j,ps in preview_bake['world_pos'].items() for f,p in enumerate(ps))
assert preview_error<.0001,preview_error
indices=[184,190,196,201,205,210,216,224,284,298,306,314,318,322,325,330,333,338,345,354,362,370,375] if DRAFT else list(range(preview.frames))
render=render_views(str(output_dir/'playback'),subjects=bpy_ops.G['source_meshes'],environment_subjects=['Floor'],
 frames=indices,views=['front','right','three_quarter'],size=640,video=not DRAFT,fps=60,
 forward_axis='positive_y',camera_elevation=.20,framing='follow')
bpy_ops.G['fps']=source_fps;bpy.context.scene.render.fps=source_fps;bpy_ops.solve(full)
result=dict(label='fitted',max_world_error=error,preview_world_error=preview_error,frames=program.frames,source_fps=source_fps,
 video_frame_indices=indices,video_fps=60,rendered_frames=[round(i/60*source_fps) for i in indices],rendered_times=[i/60 for i in indices],
 source_meshes=bpy_ops.G['source_meshes'],source_asset=rig['mesh_source'],render=render,draft=DRAFT,
 scope='Original source skin, canonical solved samples with sparse layers applied once. Static draft poses or consecutive offline playback as explicitly recorded. No independent or gameplay acceptance.')
'''.replace('SOURCE',repr(str(source/args.candidate))).replace('DRAFT',repr(args.draft))
    job=jobs.submit(None,code,'Original skin landing and cast acting',timeout_seconds=1800,operation='animation')
    (out/'job.json').write_text(json.dumps(job,indent=2),encoding='utf-8')
    try:
        while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
        status=jobs.status(job['job_id']);assert status['status']=='complete',status
        result=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
        cases['fitted']=dict(job_id=job['job_id'],result=result,blend=str(Path(status['output_directory'])/'result.blend'))
        (out/'report.json').write_text(json.dumps(dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,
            baseline_reference=reference,cases=cases),indent=2),encoding='utf-8')
        print(json.dumps(dict(status='passed',job_id=job['job_id'],draft=args.draft,frames=len(result['video_frame_indices']),max_world_error=result['max_world_error'])),flush=True)
    finally:
        if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--baseline-report',type=Path,default=Path('exports/quality_upgrade/skin_anchors/render_r1/report.json'))
    p.add_argument('--candidate',default='fitted');p.add_argument('--draft',action='store_true')
    main(p.parse_args())
