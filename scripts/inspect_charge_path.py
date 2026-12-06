"""Inspect both arms of the shaped cast using the unchanged weighted source skin."""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH
from inspect_charge_gesture import CODE as BASE_CODE
from verify_sequence_objects_protocol import read, write, binding


def code(source):
    result=BASE_CODE.replace('SOURCE',repr(str(source)))
    old=" 'right_forearm':dict(object=obj.name,vertex_groups=['lowerarm_r'],min_weight=.55),"
    assert old in result
    result=result.replace(old,old+"\n 'left_forearm':dict(object=obj.name,vertex_groups=['lowerarm_l'],min_weight=.55),")
    old="[['right_hand','torso'],['right_forearm','torso'],['left_hand','right_hand']]"
    assert old in result
    result=result.replace(old,"[['right_hand','torso'],['right_forearm','torso'],['left_hand','right_hand'],['left_hand','torso'],['left_forearm','torso']]")
    old='frames=[360,400,440,480,535,600,626,660,700,726]';assert old in result
    return result.replace(old,'frames=[384,402,450,492,528,558,594,618,626,660,726]')


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);source=args.source.resolve()
    job=jobs.submit(None,code(source),'Inspect both arms through the casting path edit',timeout_seconds=900,operation='animation')
    write(out/'submitted.json',job);print(json.dumps(dict(job_id=job['job_id'],status='started')),flush=True)
    while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
    terminal=jobs.status(job['job_id']);write(out/'terminal.json',terminal)
    assert terminal['status']=='complete',terminal
    actual=read(Path(terminal['result_file']))
    write(out/'report.json',dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,
        source=binding(source/'plan.json'),job_id=job['job_id'],result_file=terminal['result_file'],
        blend=str(Path(terminal['output_directory'])/'result.blend'),
        result={k:v for k,v in actual.items() if k not in ('ground','contacts')},
        contacts=[{k:v for k,v in r.items() if k!='samples'} for r in actual['contacts']['pairs']]))
    print(json.dumps(dict(status='measured',skin_clearance=actual['minimum_skin_clearance'],
        intersections=[dict(pair=r['objects'],frames=r['intersection_frames']) for r in actual['contacts']['pairs']])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);main(p.parse_args())
