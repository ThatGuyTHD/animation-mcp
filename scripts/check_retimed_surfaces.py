"""Inspect the actual saved source skins after temporal and root-trajectory edits."""
import argparse
import json
from pathlib import Path
import time
from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    report=json.loads(args.renders.read_text(encoding='utf-8'));active={};results={}
    try:
        for label,case in report['cases'].items():
            source=args.source.resolve()/label
            code='''import json
from pathlib import Path
from animation_mcp.schemas import Program
import bpy_ops
source=Path(SOURCE)
bpy_ops.G.update(rig=json.loads((source/'rig.json').read_text(encoding='utf-8')),
    program=Program.from_dict(json.loads((source/'program.json').read_text(encoding='utf-8'))),source_meshes=['Mannequin'])
result=bpy_ops.measure_surface_ground(subsamples=2)
'''.replace('SOURCE',repr(str(source)))
            active[label]=jobs.submit(case['blend'],code,'Measure original source skin after motion edit: '+label,
                timeout_seconds=600,operation='inspection')
        (out/'jobs.json').write_text(json.dumps(active,indent=2),encoding='utf-8')
        for label,job in active.items():
            while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
            status=jobs.status(job['job_id']);assert status['status']=='complete',status
            data=json.loads(Path(status['result_file']).read_text(encoding='utf-8'))
            worst=min(data['samples'],key=lambda s:s['minimum_y'])
            results[label]=dict(job_id=job['job_id'],measurement_file=status['result_file'],minimum_clearance=worst['minimum_y']-data['ground_y'],
                worst_frame=worst['frame'],samples=len(data['samples']),vertices=data['vertex_count'])
        (out/'report.json').write_text(json.dumps(dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,cases=results,
            scope='All source-skin vertices at frames and half frames; no continuous clearance, contact or artistic approval'),indent=2),encoding='utf-8')
        print(json.dumps(results),flush=True)
    finally:
        for job in active.values():
            if jobs.status(job['job_id'])['status']=='running':jobs.cancel(job['job_id'])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--renders',type=Path,required=True);p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
