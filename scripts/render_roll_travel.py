"""Show full-body travel in fixed cameras on the unchanged imported skin."""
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
    code=CODE.replace('SOURCE',repr(str(source)))
    code=code.replace("forward_axis='positive_y'","forward_axis='negative_y'").replace("framing='follow'","framing='static'").replace('size=512','size=640')
    job=jobs.submit(None,code,'Grounded forward roll with fixed-camera travel evidence',operation='animation',timeout_seconds=1800)
    write(out/'job.json',job);print(json.dumps(dict(job_id=job['job_id'],status='started')),flush=True)
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    terminal=jobs.status(job['job_id']);write(out/'terminal.json',terminal)
    assert terminal['status']=='complete' and terminal['exit_code']==0 and terminal['code_hash']==digest(code),terminal
    for row in terminal['artifacts']:assert binding(Path(row['path']))['sha256']==row['sha256']
    result=read(Path(terminal['result_file']));assert result['status']=='passed'
    assert result['minimum_skin_clearance']>=args.minimum_clearance
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,job_id=job['job_id'],
        blend=str(Path(terminal['output_directory'])/'result.blend'),result_file=terminal['result_file'],
        required_minimum_clearance=args.minimum_clearance,
        result={k:v for k,v in result.items() if k!='ground'}))
    print(json.dumps(dict(status='passed',skin_clearance=result['minimum_skin_clearance'],world_error=result['max_world_error'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--minimum-clearance',type=float,default=.0049)
    main(p.parse_args())
