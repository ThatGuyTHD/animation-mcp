"""Render an entire sourced combat phrase with original-skin replay checks."""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH,digest
from render_aim_workflows import CODE
from verify_sequence_objects_protocol import read,write,binding


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    code=CODE.replace('SOURCE',repr(str(source))).replace("views=['right','three_quarter']","views=['front','three_quarter']")
    code=code.replace("forward_axis='positive_y'","forward_axis='negative_y'")
    job=jobs.submit(None,code,'Complete original-skin combat phrase '+args.variant,operation='animation',timeout_seconds=1800)
    write(out/'job.json',job);print(json.dumps(dict(job_id=job['job_id'],status='started',variant=args.variant)),flush=True)
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    terminal=jobs.status(job['job_id']);write(out/'terminal.json',terminal)
    assert terminal['status']=='complete' and terminal['exit_code']==0 and terminal['code_hash']==digest(code),terminal
    for row in terminal['artifacts']:assert binding(Path(row['path']))['sha256']==row['sha256']
    result=read(Path(terminal['result_file']));assert result['status']=='passed'
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,variant=args.variant,
        job_id=job['job_id'],blend=str(Path(terminal['output_directory'])/'result.blend'),result_file=terminal['result_file'],
        result={k:v for k,v in result.items() if k!='ground'}))
    print(json.dumps(dict(status='passed',variant=args.variant,skin_clearance=result['minimum_skin_clearance'],
        world_error=result['max_world_error'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--variant',required=True);main(p.parse_args())
