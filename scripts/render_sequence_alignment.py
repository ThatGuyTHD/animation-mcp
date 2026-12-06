"""Replay assembled plans on the unchanged source skin, with complete sample videos."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    results={};active=[]
    full_labels=set(args.full_labels) if args.full_labels is not None else {args.labels[-1]}
    if not full_labels.issubset(args.labels):raise ValueError('Full labels must be included in labels')
    try:
        for label in args.labels:
            directory=source/label
            assert (directory/'program.json').is_file()
            code='''import json
from pathlib import Path
from animation_mcp import kinematics as K
import bpy_ops
source=Path(SOURCE)
rig=json.loads((source/'rig.json').read_text(encoding='utf-8'))
program=json.loads((source/'program.json').read_text(encoding='utf-8'))
expected=json.loads((source/'bake.json').read_text(encoding='utf-8'))
bpy_ops.new_scene(rig,program['fps'])
bpy_ops.solve(program)
actual=bpy_ops.bake()
error=max(K.vdist(p,expected['world_pos'][j][f]) for j,positions in actual['world_pos'].items() for f,p in enumerate(positions))
if error>.0001:raise AssertionError(('Source skin rig replay diverged',error))
subjects=bpy_ops.G['source_meshes']
frames=list(range(program['frames'])) if FULL else list(range(WINDOW_START,WINDOW_END))
render=render_views(str(output_dir/'playback'),subjects=subjects,environment_subjects=['Floor'],
    frames=frames,views=VIEWS,size=448,video=True,fps=60,
    forward_axis='positive_y',camera_elevation=.20,framing='follow')
result=dict(label=LABEL,max_world_error=error,frames=program['frames'],rendered_frames=frames,
    source_meshes=subjects,source_asset=rig['mesh_source'],render=render,
    scope='Original sourced skin with assembled animation; offline complete frame playback, no independent visual acceptance')
'''.replace('SOURCE',repr(str(directory))).replace('LABEL',repr(label)).replace('FULL',repr(label in full_labels)).replace('WINDOW_START',str(args.baseline_window[0])).replace('WINDOW_END',str(args.baseline_window[1])).replace('VIEWS',repr(args.views))
            job=jobs.submit(None,code,'Original skinned long sequence: '+label,timeout_seconds=1800,operation='animation')
            active.append(job)
            (out/'jobs.json').write_text(json.dumps(active,indent=2),encoding='utf-8')
            while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
            status=jobs.status(job['job_id']);assert status['status']=='complete',status
            value=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
            results[label]=dict(job_id=job['job_id'],result=value,blend=str(Path(status['output_directory'])/'result.blend'))
            (out/'report.json').write_text(json.dumps(dict(status='passed' if len(results)==len(args.labels) else 'running',
                implementation_hash=IMPLEMENTATION_HASH,cases=results),indent=2),encoding='utf-8')
            print(json.dumps(dict(label=label,max_world_error=value['max_world_error'],render_frames=len(value['rendered_frames']))),flush=True)
    finally:
        for job in active:
            if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--labels',nargs='+',default=['preserve','matched']);p.add_argument('--baseline-window',nargs=2,type=int,default=[200,300])
    p.add_argument('--full-labels',nargs='+');p.add_argument('--views',nargs='+',choices=['front','rear','left','right','top','three_quarter'],default=['three_quarter'])
    main(p.parse_args())
