"""Experiment: third-difference regularization with unchanged support constraints."""
import argparse
import copy
import inspect
import json
from pathlib import Path
from unittest.mock import patch
from animation_mcp import trajectory_fairing
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan
from probe_melee_support import solve
from probe_contact_root_edges import measure
from verify_sequence_objects_protocol import read,write


def with_jerk(scale):
    source=inspect.getsource(trajectory_fairing.fair_projected_vectors)
    old='[((0, 1), (-1, 1), 2), ((-1, 0, 1), (1, -2, 1), 4)]'
    assert source.count(old)==1
    source=source.replace(old,old[:-1]+', ((-1, 0, 1, 2), (-1, 3, -3, 1), 6)]')
    source=source.replace('weight = (fps * min(seconds[i] for i in ids)) ** power',
        'weight = (fps * min(seconds[i] for i in ids)) ** power * ('+repr(scale)+' if power==6 else 1.)')
    namespace=dict(vars(trajectory_fairing));exec(compile(source,'<contact-jerk>','exec'),namespace)
    return namespace['fair_projected_vectors']


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/contact_fades/protocol_r3';rows=[]
    for kind,fps,fade in [('grounded_fade',30,.1),('grounded_fade',60,.1),('grounded_fade',120,.1),
            ('raw_fade',60,.1),('grounded_fade',60,.2),('grounded_fade',60,.3),('flat_fade',60,.1)]:
        label=f'{kind}_{fps}_{fade}';rig=RigProfile.load(read(source/kind/'rig.json'))
        lib=Library();lib._rigs[rig.name]=rig;plan=Plan.from_dict(read(source/kind/'plan.json'));plan.fps=fps
        for lock in plan.foot_locks:lock.fade_in=lock.fade_out=fade
        unlocked=copy.deepcopy(plan);unlocked.foot_locks=[];_,original=solve(unlocked,rig,lib)
        variants={}
        for scale in (None,.01,.1,1.):
            name='before' if scale is None else f'jerk_{scale}'
            if scale is None:prog,bake=solve(plan,rig,lib)
            else:
                with patch.object(trajectory_fairing,'fair_projected_vectors',with_jerk(scale)):
                    prog,bake=solve(plan,rig,lib)
            variants[name]=measure(rig,prog,bake,original)
            variants[name]['failed_diagnostics']=[d for d in bake.diagnostics if d['status']=='failed']
            write(out/label/name/'bake.json',bake.to_dict())
        rows.append(dict(label=label,variants=variants))
        print(json.dumps(dict(label=label,variants={k:dict(acceleration=v['motion']['peak_acceleration'],
            speed=v['motion']['peak_speed'],plant=v['plants'][0]['sampled_full_plant_error'],
            floor=v['floor']['minimum_clearance'],leg_step=v['floor']['maximum_leg_step_deg'],
            failed=len(v['failed_diagnostics'])) for k,v in variants.items()})),flush=True)
    write(out/'report.json',dict(cases=rows,scope='Experimental jerk regularization; no production edits or artistic acceptance'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
