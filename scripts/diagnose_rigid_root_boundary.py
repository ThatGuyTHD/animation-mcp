"""Record actual support inputs around a reproduced native R6 body discontinuity."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch
from animation_mcp import kinematics as K
from animation_mcp import rigid_support
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from probe_melee_support import solve, metrics
from verify_sequence_objects_protocol import read, write


def main(args):
    root=Path(__file__).resolve().parents[1]
    source=root/'exports/quality_upgrade/melee_support/probe_r2/left_pose'
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    rig=RigProfile.load(read(source/'rig.json'));lib=Library();lib._rigs[rig.name]=rig
    plan=Plan.from_dict(read(source/'plan.json'));rows=[]
    original=rigid_support.pose_rigid_translation
    def trace(spheres,cap,preferred,minimum_y=None):
        result=original(spheres,cap,preferred,minimum_y)
        unconstrained=original(spheres,cap,preferred)
        rows.append(dict(frame=len(rows),spheres=spheres,cap=cap,preferred=preferred,minimum_y=minimum_y,
            shift=result,unconstrained=unconstrained,cap_margin=cap-K.vlen(result),
            floor_margin=result[1]-minimum_y if minimum_y is not None else None,
            support_error=max(abs(K.vdist(result,c)-radius) for c,radius in spheres)))
        return result
    with patch.object(rigid_support,'pose_rigid_translation',side_effect=trace):
        program,bake=solve(plan,rig,lib)
    for name,value in [('rig',rig.raw),('plan',plan.to_dict()),('program',program.to_dict()),('bake',bake.to_dict()),
            ('metrics',metrics(rig,bake,8)),('inputs',rows)]:write(out/(name+'.json'),value)
    print(json.dumps([r for r in rows if r['frame'] in (13,14,15,16,23,24,25)],indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
