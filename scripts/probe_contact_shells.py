"""Experiment: tighten bounded contact distance bands with the fade envelope."""
import argparse
import copy
import inspect
import json
import math
from pathlib import Path
from unittest.mock import patch
from animation_mcp import foot_contacts,rigid_support,kinematics as K
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan
from probe_melee_support import solve
from probe_contact_root_edges import measure
from verify_sequence_objects_protocol import read,write


def unconstrained_shift(preferred,cap,minimum_y):
    length=K.vlen(preferred)
    result=K.vscale(preferred,cap/length) if length>cap else preferred
    if minimum_y is not None and result[1]<minimum_y:
        y=min(cap,minimum_y);radius=math.sqrt(max(0.,cap*cap-y*y))
        horizontal=math.hypot(preferred[0],preferred[2])
        scale=min(1.,radius/horizontal) if horizontal else 0.
        result=(preferred[0]*scale,y,preferred[2]*scale)
    return result


def project_shells(spheres,cap,preferred,minimum_y=None):
    """Enumerate active shell boundaries with exact cap/height intersections."""
    if not spheres:return unconstrained_shift(preferred,cap,minimum_y)
    ranges=[(c,max(0.,r-slack),r+slack) for c,r,slack in spheres]
    def feasible(p):return all(lo-1e-7<=K.vdist(p,c)<=hi+1e-7 for c,lo,hi in ranges)
    projected=unconstrained_shift(preferred,cap,minimum_y)
    if feasible(projected):return projected
    candidates=[]
    for center,lo,hi in ranges:
        for radius in sorted({lo,hi}):
            if radius<1e-10:
                if K.vlen(center)<=cap+1e-8 and (minimum_y is None or center[1]>=minimum_y-1e-8) and feasible(center):
                    candidates.append(center)
                continue
            limits=[(K.vscale(center,-1),(K.vdot(center,center)+radius*radius-cap*cap)/(2*radius))]
            if minimum_y is not None:limits.append(((0,1,0),(minimum_y-center[1])/radius))
            for other,lower,upper in ranges:
                delta=K.vsub(other,center);square=K.vdot(delta,delta)+radius*radius
                limits.append((delta,(square-upper*upper)/(2*radius)))
                limits.append((K.vscale(delta,-1),(lower*lower-square)/(2*radius)))
            unit=rigid_support._closest_unit_direction(K.vsub(preferred,center),limits)
            if unit is not None:
                result=K.vadd(center,K.vscale(unit,radius))
                if feasible(result):candidates.append(result)
    if candidates:return min(candidates,key=lambda p:K.vdist(preferred,p))
    # This diagnostic prototype leaves infeasible cases bounded and visible.
    return rigid_support.pose_rigid_translation_original([(c,r) for c,r,_ in spheres],cap,preferred,minimum_y)


def adjuster(scale):
    source=inspect.getsource(foot_contacts.adjust_rigid_root)
    old='spheres.append((center,current+fade*(radius-current)))'
    assert source.count(old)==1
    source=source.replace(old,"spheres.append((center,current+fade*(radius-current),fade*(1-fade)*min(c['max_root_adjustment'] for c in drivers)*"+repr(scale)+'))')
    namespace=dict(vars(foot_contacts));exec(compile(source,'<contact-shells>','exec'),namespace)
    return namespace['adjust_rigid_root']


def fairer():
    source=inspect.getsource(rigid_support.fair_rigid_translations)
    source=source.replace('abs(K.vdist(value,c)-r)<=1e-7 for c,r',
        'abs(K.vdist(value,c)-r)<=1e-7+slack for c,r,slack')
    namespace=dict(vars(rigid_support));namespace['pose_rigid_translation']=project_shells
    exec(compile(source,'<contact-shell-fairing>','exec'),namespace)
    return namespace['fair_rigid_translations']


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/contact_fades/protocol_r3';rows=[]
    rigid_support.pose_rigid_translation_original=rigid_support.pose_rigid_translation
    fair=fairer()
    for kind,fps,fade in [('grounded_fade',30,.1),('grounded_fade',60,.1),('grounded_fade',120,.1),
            ('raw_fade',60,.1),('grounded_fade',60,.2),('grounded_fade',60,.3),('flat_fade',60,.1)]:
        label=f'{kind}_{fps}_{fade}';rig=RigProfile.load(read(source/kind/'rig.json'))
        lib=Library();lib._rigs[rig.name]=rig;plan=Plan.from_dict(read(source/kind/'plan.json'));plan.fps=fps
        for lock in plan.foot_locks:lock.fade_in=lock.fade_out=fade
        unlocked=copy.deepcopy(plan);unlocked.foot_locks=[];_,original=solve(unlocked,rig,lib)
        variants={}
        for scale in (None,.1,.25,.5,1.,2.):
            name='before' if scale is None else f'slack_{scale}'
            if scale is None:prog,bake=solve(plan,rig,lib)
            else:
                with patch.object(foot_contacts,'adjust_rigid_root',adjuster(scale)),\
                        patch.object(rigid_support,'pose_rigid_translation',project_shells),\
                        patch.object(rigid_support,'fair_rigid_translations',fair):
                    prog,bake=solve(plan,rig,lib)
            variants[name]=measure(rig,prog,bake,original)
            variants[name]['failed_diagnostics']=[d for d in bake.diagnostics if d['status']=='failed']
            write(out/label/name/'bake.json',bake.to_dict())
        rows.append(dict(label=label,variants=variants))
        print(json.dumps(dict(label=label,variants={k:dict(acceleration=v['motion']['peak_acceleration'],
            speed=v['motion']['peak_speed'],plant=v['plants'][0]['sampled_full_plant_error'],
            floor=v['floor']['minimum_clearance'],leg_step=v['floor']['maximum_leg_step_deg'],
            failed=len(v['failed_diagnostics'])) for k,v in variants.items()})),flush=True)
    write(out/'report.json',dict(cases=rows,scope='Experimental contact-shell projection; no production edits or artistic acceptance'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
