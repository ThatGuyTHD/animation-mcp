"""Compare a source and chosen scene join on the unchanged downloaded skin."""
import argparse
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.sessions import IMPLEMENTATION_HASH
from render_aim_workflows import CODE


def main(args):
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    rows = []; active = []
    try:
        for variant in ('baseline', 'selected'):
            folder = args.source.resolve()/variant
            assert (folder/'program.json').is_file()
            code = CODE.replace('SOURCE', repr(str(folder)))
            job = jobs.submit(None, code, 'Original skin transition comparison: '+variant,
                              timeout_seconds=1800, operation='animation')
            active.append(job)
            (out/'jobs.json').write_text(json.dumps(active, indent=2), encoding='utf-8')
            print(json.dumps(dict(variant=variant, job_id=job['job_id'], status='started')), flush=True)
            while jobs.status(job['job_id'])['status'] == 'running':
                time.sleep(.5)
            terminal = jobs.status(job['job_id']); assert terminal['status'] == 'complete', terminal
            result = json.loads(Path(terminal['result_file']).read_text(encoding='utf-8'))
            rows.append(dict(variant=variant, job_id=job['job_id'], result_file=terminal['result_file'],
                blend=str(Path(terminal['output_directory'])/'result.blend'),
                result={k: v for k, v in result.items() if k != 'ground'}))
            (out/'progress.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
            print(json.dumps(dict(variant=variant, status='passed', max_world_error=result['max_world_error'],
                minimum_skin_clearance=result['minimum_skin_clearance'])), flush=True)
    finally:
        for job in active:
            if jobs.status(job['job_id'])['status'] == 'running':
                jobs.cancel(job['job_id'])
    (out/'report.json').write_text(json.dumps(dict(status='passed', implementation_hash=IMPLEMENTATION_HASH,
        cases=rows), indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    main(parser.parse_args())
