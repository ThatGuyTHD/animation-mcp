"""Import exact licensed source actions for a reproducible combat authoring study."""
import argparse
import hashlib
import json
from pathlib import Path
import time

from animation_mcp import blender_jobs as jobs
from animation_mcp.motion_assets import imported_result
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    previous=root/'exports/quality_upgrade/path_offsets/validation.json';record=read(previous)
    for row in record['artifacts']:
        assert hashlib.sha256((root/row['path']).read_bytes()).hexdigest()==row['sha256'],row['path']
    assert record['implementation_hash']==IMPLEMENTATION_HASH
    write(out/'reproduction_before.json',dict(previous_turn='progress',previous_checkpoint=binding(previous),
        verified_artifacts=len(record['artifacts']),implementation_hash=IMPLEMENTATION_HASH))
    rig=read(root/'exports/quality_upgrade/path_offsets/prototype_r2/authored/rig.json')
    asset=rig['mesh_source'];assert binding(Path(asset['path']))['sha256']==asset['sha256']
    rows=[]
    for action in args.actions:
        settings=dict(path=asset['path'],action_name=action,rig_name=rig['name'],root_bone=rig['root_joint'],
            armature=asset['armature'],fps=120,units_scale=asset['units_scale'],source_forward=asset['source_forward'],
            loop=action.endswith('_Loop'),chains=rig['chains'],provenance=rig['provenance'])
        job=jobs.submit(None,'from motion_assets import extract\nresult=extract(**'+repr(settings)+')',
            'Import unchanged combat source '+action,operation='animation',timeout_seconds=300)
        write(out/action/'job.json',job)
        print(json.dumps(dict(action=action,job_id=job['job_id'],status='started')),flush=True)
        while jobs.status(job['job_id'])['status']=='running':time.sleep(.5)
        terminal=jobs.status(job['job_id']);write(out/action/'terminal.json',terminal)
        assert terminal['status']=='complete' and terminal['exit_code']==0,terminal
        data=imported_result(job['job_id']);write(out/action/'motion.json',data)
        assert data['rig']['mesh_source']==asset
        for key in ('rig','plan'):write(out/action/(key+'.json'),data[key])
        rows.append(dict(action=action,job_id=job['job_id'],frames=len(data['plan']['beats']),fidelity=data['fidelity']))
        print(json.dumps(dict(action=action,status='imported',frames=len(data['plan']['beats']))),flush=True)
    write(out/'report.json',dict(status='imported',implementation_hash=IMPLEMENTATION_HASH,source_asset=asset,cases=rows))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    p.add_argument('--actions',nargs='+',default=['Punch_Jab','Punch_Cross','Hit_Chest','Roll'])
    main(p.parse_args())
