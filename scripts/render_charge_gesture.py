"""Replay the unchanged source and supporting-hand variant with matching cameras."""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH, digest
from render_aim_workflows import CODE
from verify_sequence_objects_protocol import read, write, binding


def code_for(folder):
    code=CODE.replace('SOURCE',repr(str(folder)))
    code=code.replace("views=['right','three_quarter']", "views=['left','front']")
    return code.replace("forward_axis='positive_y'", "forward_axis='negative_y'")


def collect(source,out):
    rows=[]
    for variant in ('baseline','authored'):
        terminal=read(out/(variant+'_terminal.json'))
        assert terminal['status']=='complete' and terminal['exit_code']==0
        assert terminal['code_hash']==digest(code_for(source/variant))
        for artifact in terminal['artifacts']:
            assert binding(Path(artifact['path']))['sha256']==artifact['sha256']
        result=read(Path(terminal['result_file']))
        assert result['source']==str(source/variant) and result['status']=='passed'
        rows.append(dict(variant=variant,job_id=terminal['job_id'],result_file=terminal['result_file'],
            blend=str(Path(terminal['output_directory'])/'result.blend'),
            result={k:v for k,v in result.items() if k!='ground'}))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,
        collection='Both completed job receipts, code hashes and artifact hashes verified.'))


def main(args):
    out=args.output.resolve()
    if args.collect:
        collect(args.source.resolve(),out)
        return
    out.mkdir(parents=True,exist_ok=False)
    for variant in ('baseline','authored'):
        folder=args.source.resolve()/variant
        code=code_for(folder)
        job=jobs.submit(None,code,'Original source skin supporting hand: '+variant,
            timeout_seconds=1800,operation='animation')
        write(out/(variant+'_job.json'),job)
        print(json.dumps(dict(variant=variant,job_id=job['job_id'],status='started')),flush=True)
        while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
        terminal=jobs.status(job['job_id']);write(out/(variant+'_terminal.json'),terminal)
        assert terminal['status']=='complete',terminal
        result=read(Path(terminal['result_file']))
        write(out/(variant+'_result.json'),{k:v for k,v in result.items() if k!='ground'})
        print(json.dumps(dict(variant=variant,status='passed',max_world_error=result['max_world_error'],
            video_frames=result['video_frames'])),flush=True)
    collect(args.source.resolve(),out)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--collect',action='store_true')
    main(p.parse_args())
