"""Compare fade-boundary smoothing on identical measured source performances."""
import argparse
import copy
import json
import inspect
from pathlib import Path
from unittest.mock import patch
from animation_mcp import kinematics as K, rigid_support
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade
from animation_mcp.foot_contacts import correction_motion
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from probe_melee_support import solve, metrics
from verify_sequence_objects_protocol import read, write


def expanded_fits(fits, shifts):
    expanded=copy.deepcopy(fits)
    for frame,fit in fits.items():
        for neighbor in (frame-1,frame+1):
            if neighbor in fits or not 0<=neighbor<len(shifts) or K.vlen(shifts[neighbor])>1e-12:
                continue
            for f in (neighbor,neighbor+(neighbor-frame)):
                if f in fits or not 0<=f<len(shifts) or K.vlen(shifts[f])>1e-12:
                    continue
                expanded[f]=dict(spheres=[],cap=0.,minimum_y=None,smooth_seconds=fit['smooth_seconds'])
    return expanded


def with_zero_boundaries(fits, shifts, fps, loop=False):
    return rigid_support.fair_rigid_translations_original(expanded_fits(fits,shifts), shifts, fps, loop)


def with_exact_boundaries(fits, shifts, fps, loop=False):
    from animation_mcp import trajectory_fairing as T
    assert not loop
    expanded=expanded_fits(fits,shifts)
    active=[f for f in fits if f-1 in expanded and f+1 in expanded]
    active.sort();inverse={f:i for i,f in enumerate(active)}
    factor=T._band_solver
    def reduced_factor(matrix,diagonal,loop):
        reduced=[{inverse[j]:v for j,v in matrix[f].items() if j in inverse} for f in active]
        linear=factor(reduced,diagonal,loop)
        def solve(rhs):
            projected=[]
            for f in active:
                value=rhs[f]
                for j,coefficient in matrix[f].items():
                    if j not in inverse:value=K.vsub(value,K.vscale(shifts[j],coefficient))
                projected.append(value)
            values=list(shifts)
            for f,v in zip(active,linear(projected)):values[f]=v
            return values
        return solve
    with patch.object(T,'_band_solver',side_effect=reduced_factor):
        namespace=dict(vars(T))
        exec(compile(inspect.getsource(T.fair_projected_vectors).replace('range(256)','range(1024)'),'<iteration-probe>','exec'),namespace)
        with patch.object(T,'fair_projected_vectors',namespace['fair_projected_vectors']):
            return rigid_support.fair_rigid_translations_original(expanded, shifts, fps, loop)


def with_faded_caps(fits,shifts,fps,loop=False):
    changed=copy.deepcopy(fits);bounded=list(shifts)
    for f,fit in changed.items():
        fade=max(contact_fade(c,f,fps) for c in FADE_CONTACTS if c['start']<=f<=c['end'])
        fit['cap']*=fade
        bounded[f]=rigid_support.pose_rigid_translation(fit['spheres'],fit['cap'],shifts[f],fit['minimum_y'])
    return with_zero_boundaries(changed,bounded,fps,loop)


def measure(rig,prog,bake,original):
    contacts=[d for d in bake.diagnostics if d.get('source')=='foot_lock']
    ground=metrics(rig,bake,8)
    plants=[]
    for diagnostic in contacts:
        c=diagnostic['resolved_contact'];eff=rig.chains[c['chain']]['effector'];errors=[]
        for index in range((bake.frames-1)*8+1):
            frame=index/8
            if not c['start']<=frame<=c['end'] or contact_fade(c,frame,bake.fps)<1-1e-8:continue
            a=int(frame);b=min(a+1,bake.frames-1);u=frame-a
            local={j:K.qslerp(bake.local_quats[j][a],bake.local_quats[j][b],u) for j in rig.order}
            root=K.vlerp(bake.root_pos[a],bake.root_pos[b],u);p,q=world_transforms(rig,local,root)
            errors.append(K.vdist(K.vadd(p[eff],K.qrot(q[eff],c['effector_offset'])),c['offset']))
        plants.append(dict(id=c['id'],sampled_full_plant_error=max(errors,default=0.),
            baked_error=diagnostic['max_error'],root_motion=diagnostic['root_correction_motion']))
    return dict(motion=correction_motion(original.root_pos,bake.root_pos,bake.fps,0,bake.frames-1),
        maximum_adjustment=max(K.vdist(a,b) for a,b in zip(original.root_pos,bake.root_pos)),
        floor={k:v for k,v in ground.items() if k!='samples'},plants=plants)


def main(args):
    global FADE_CONTACTS
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/contact_fades/protocol_r3'
    original_fair=rigid_support.fair_rigid_translations
    rigid_support.fair_rigid_translations_original=original_fair
    rows=[]
    for kind,fps,fade in [('grounded_fade',60,.1),('raw_fade',60,.1),('grounded_fade',30,.1),
                          ('grounded_fade',120,.1),('grounded_fade',60,.2),('grounded_fade',60,.3)]:
        label=f'{kind}_{fps}_{fade}'
        rig=RigProfile.load(read(source/kind/'rig.json'));lib=Library();lib._rigs[rig.name]=rig
        plan=Plan.from_dict(read(source/kind/'plan.json'));plan.fps=fps
        for lock in plan.foot_locks:lock.fade_in=lock.fade_out=fade
        compiled=compile_plan(plan,lib)
        FADE_CONTACTS=[dict(start=l.start,end=l.end,fade_in=l.fade_in,fade_out=l.fade_out) for l in compiled.locks]
        unlocked=copy.deepcopy(plan);unlocked.foot_locks=[];_,original=solve(unlocked,rig,lib)
        write(out/label/'plan.json',plan.to_dict());write(out/label/'rig.json',rig.raw)
        variants={}
        for name,method in [('before',original_fair),('exact_boundaries',with_exact_boundaries)]:
            captured={}
            def capture(fits,shifts,fps,loop=False):
                captured.update(fits=copy.deepcopy(fits),shifts=copy.deepcopy(shifts),fps=fps,loop=loop)
                return method(fits,shifts,fps,loop)
            with patch.object(rigid_support,'fair_rigid_translations',side_effect=capture):
                prog,bake=solve(plan,rig,lib)
            variants[name]=measure(rig,prog,bake,original)
            for joint in ('Torso','Head','Left Arm','Right Arm'):
                assert bake.local_quats[joint]==original.local_quats[joint]
            for f in range(bake.frames):
                if f<=prog.locks[0].start or f>=prog.locks[0].end:
                    assert bake.root_pos[f]==original.root_pos[f]
            for key,value in [('bake',bake.to_dict()),('program',prog.to_dict()),('fits',captured)]:
                write(out/label/name/(key+'.json'),value)
        rows.append(dict(label=label,variants=variants))
        print(json.dumps(rows[-1]),flush=True)
    write(out/'report.json',rows)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
