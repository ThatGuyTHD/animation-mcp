"""Experiment only: release exact rigid reach during partial contact strength."""
import argparse
import copy
import inspect
import json
import math
from pathlib import Path
from unittest.mock import patch
from animation_mcp import foot_contacts, rigid_support, kinematics as K
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from probe_melee_support import solve
from probe_contact_root_edges import measure
from verify_sequence_objects_protocol import read, write


def softened_adjuster():
    source=inspect.getsource(foot_contacts.adjust_rigid_root)
    old='spheres.append((center,current+fade*(radius-current)))'
    assert source.count(old)==1
    source=source.replace(old,"if not pose_mode or fade>=1-1e-8:"+old)
    namespace=dict(vars(foot_contacts))
    exec(compile(source,'<soft-contact-fades>','exec'),namespace)
    return namespace['adjust_rigid_root']


def unconstrained_shift(preferred,cap,minimum_y):
    length=K.vlen(preferred)
    result=K.vscale(preferred,cap/length) if length>cap else preferred
    if minimum_y is not None and result[1]<minimum_y:
        y=min(cap,minimum_y);radius=math.sqrt(max(0.,cap*cap-y*y))
        horizontal=math.hypot(result[0],result[2]);scale=min(1.,radius/horizontal) if horizontal else 0.
        result=(result[0]*scale,y,result[2]*scale)
    return result


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/contact_fades/protocol_r3';rows=[]
    adjust=softened_adjuster();project=rigid_support.pose_rigid_translation
    def soft_project(spheres,cap,preferred,minimum_y=None):
        return project(spheres,cap,preferred,minimum_y) if spheres else unconstrained_shift(preferred,cap,minimum_y)
    for kind,fps,fade in [('grounded_fade',60,.1),('raw_fade',60,.1),('grounded_fade',30,.1),
            ('grounded_fade',120,.1),('grounded_fade',60,.2),('grounded_fade',60,.3),('flat_fade',60,.1)]:
        label=f'{kind}_{fps}_{fade}';rig=RigProfile.load(read(source/kind/'rig.json'))
        lib=Library();lib._rigs[rig.name]=rig;plan=Plan.from_dict(read(source/kind/'plan.json'));plan.fps=fps
        for lock in plan.foot_locks:lock.fade_in=lock.fade_out=fade
        unlocked=copy.deepcopy(plan);unlocked.foot_locks=[];_,original=solve(unlocked,rig,lib)
        variants={}
        for variant in ('before','soft_fades'):
            if variant=='before':prog,bake=solve(plan,rig,lib)
            else:
                with patch.object(foot_contacts,'adjust_rigid_root',adjust),patch.object(rigid_support,'pose_rigid_translation',soft_project):
                    prog,bake=solve(plan,rig,lib)
            variants[variant]=measure(rig,prog,bake,original)
            variants[variant]['diagnostics']=bake.diagnostics
            write(out/label/variant/'bake.json',bake.to_dict())
        write(out/label/'plan.json',plan.to_dict());write(out/label/'rig.json',rig.raw)
        rows.append(dict(label=label,variants=variants))
        print(json.dumps(dict(label=label,variants={k:{n:v for n,v in row.items() if n!='diagnostics'} for k,row in variants.items()})),flush=True)
    write(out/'report.json',dict(implementation_hash=IMPLEMENTATION_HASH,cases=rows,
        scope='Experimental partial contact relaxation; no production changes or artistic acceptance.'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
