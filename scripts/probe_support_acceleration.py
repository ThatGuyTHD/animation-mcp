"""Compare constrained support trajectory objectives on an unchanged source."""
import argparse
import copy
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from animation_mcp import kinematics as K
from animation_mcp import rigid_support
from animation_mcp.foot_contacts import correction_motion
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from probe_melee_support import solve, metrics
from record_root_continuity_validation import point_metrics
from verify_sequence_objects_protocol import read, write


def fair_acceleration(fits, shifts, fps, loop=False, factor=1., iterations=256):
    if len(shifts)<3 or not any(v['smooth_seconds']>0 for v in fits.values()):
        return shifts
    result=list(shifts);count=len(result);closed=False
    if loop and 0 in fits and count-1 in fits:
        a,b=fits[0],fits[count-1]
        same_floor=(a['minimum_y'] is None and b['minimum_y'] is None or
            a['minimum_y'] is not None and b['minimum_y'] is not None and abs(a['minimum_y']-b['minimum_y'])<1e-8)
        sa,sb=sorted(a['spheres']),sorted(b['spheres'])
        closed=(same_floor and abs(a['cap']-b['cap'])<1e-8 and len(sa)==len(sb) and
            K.vdist(shifts[0],shifts[-1])<1e-8 and
            all(K.vdist(c,d)<1e-8 and abs(r-s)<1e-8 for (c,r),(d,s) in zip(sa,sb)))
    if closed:count-=1
    neighbors=lambda f: ((f-1)%count,(f+1)%count) if closed else (f-1,f+1)
    indices=[f for f in range(count) if f in fits and fits[f]['smooth_seconds']>0
        and all(n in fits and 0<=n<count for n in neighbors(f))]
    terms={f:[] for f in indices}
    for f in range(count):
        for offsets,coefficients,power,scale in [((0,1),(-1,1),2,1.),((-1,0,1),(1,-2,1),4,factor)]:
            ids=[(f+i)%count if closed else f+i for i in offsets]
            if not all(0<=i<count and i in fits for i in ids):continue
            weight=(fps*min(fits[i]['smooth_seconds'] for i in ids))**power*scale
            if weight<=0:continue
            term=list(zip(ids,coefficients))
            for i,a in term:
                if i in terms:terms[i].append((weight,a,[(j,b) for j,b in term if j!=i]))
    for _ in range(iterations):
        changed=0.
        for order in (indices,reversed(indices)):
            for f in order:
                fit=fits[f];total=1.;target=shifts[f]
                for weight,a,others in terms[f]:
                    total+=weight*a*a
                    for j,b in others:target=K.vadd(target,K.vscale(result[j],-weight*a*b))
                value=rigid_support.pose_rigid_translation(fit['spheres'],fit['cap'],K.vscale(target,1/total),fit['minimum_y'])
                if any(abs(K.vdist(value,c)-r)>1e-7 for c,r in fit['spheres']):continue
                changed=max(changed,K.vdist(value,result[f]));result[f]=value
                if closed and f==0:result[-1]=value
        if changed<1e-9:break
    return result


def fair_admm(fits,shifts,fps,loop=False,factor=1.,iterations=256):
    count=len(shifts)
    if count<3 or not any(v['smooth_seconds']>0 for v in fits.values()):return shifts
    closed=False
    if loop and 0 in fits and count-1 in fits:
        a,b=fits[0],fits[count-1];sa,sb=sorted(a['spheres']),sorted(b['spheres'])
        same_floor=(a['minimum_y'] is None and b['minimum_y'] is None or
            a['minimum_y'] is not None and b['minimum_y'] is not None and abs(a['minimum_y']-b['minimum_y'])<1e-8)
        closed=(same_floor and abs(a['cap']-b['cap'])<1e-8 and len(sa)==len(sb) and K.vdist(shifts[0],shifts[-1])<1e-8
            and all(K.vdist(c,d)<1e-8 and abs(r-s)<1e-8 for (c,r),(d,s) in zip(sa,sb)))
    if closed:count-=1
    neighbors=lambda f:((f-1)%count,(f+1)%count) if closed else (f-1,f+1)
    active=[f for f in range(count) if f in fits and fits[f]['smooth_seconds']>0
        and all(n in fits and 0<=n<count for n in neighbors(f))]
    matrix=[{f:1.} for f in range(count)]
    for f in range(count):
        for offsets,coefficients,power,scale in [((0,1),(-1,1),2,1.),((-1,0,1),(1,-2,1),4,factor)]:
            ids=[(f+i)%count if closed else f+i for i in offsets]
            if not all(0<=i<count and i in fits for i in ids):continue
            weight=(fps*min(fits[i]['smooth_seconds'] for i in ids))**power*scale
            if weight<=0:continue
            for i,a in zip(ids,coefficients):
                for j,b in zip(ids,coefficients):matrix[i][j]=matrix[i].get(j,0.)+weight*a*b
    # Interleave both ends of a ring to retain a small matrix bandwidth.
    order=list(range(count)) if not closed else [v for i in range((count+1)//2) for v in (i,count-1-i) if v>=i][:count]
    inverse={f:i for i,f in enumerate(order)}
    band=max(abs(inverse[f]-inverse[j]) for f,row in enumerate(matrix) for j in row)
    rho=max(1.,max(sum(abs(v) for v in row.values()) for row in matrix)**.5)
    lower=[{} for _ in order]
    for i,f in enumerate(order):
        for j in range(max(0,i-band),i+1):
            value=matrix[f].get(order[j],0.)+(rho if i==j else 0.)
            value-=sum(lower[i].get(k,0.)*lower[j].get(k,0.) for k in range(max(0,i-band,j-band),j))
            lower[i][j]=max(0.,value)**.5 if i==j else value/lower[j][j]
    def linear(rhs):
        y=[]
        for i,f in enumerate(order):
            value=rhs[f]
            for j,v in lower[i].items():
                if j!=i:value=K.vsub(value,K.vscale(y[j],v))
            y.append(K.vscale(value,1/lower[i][i]))
        x=[None]*count
        for i in range(count-1,-1,-1):
            value=y[i]
            for j in range(i+1,min(count,i+band+1)):value=K.vsub(value,K.vscale(x[j],lower[j].get(i,0.)))
            x[i]=K.vscale(value,1/lower[i][i])
        result=[None]*count
        for i,f in enumerate(order):result[f]=x[i]
        return result
    z=list(shifts[:count]);u=[(0.,0.,0.)]*count
    for _ in range(iterations):
        x=linear([K.vadd(shifts[f],K.vscale(K.vsub(z[f],u[f]),rho)) for f in range(count)])
        previous=list(z)
        for f in active:
            fit=fits[f];value=rigid_support.pose_rigid_translation(fit['spheres'],fit['cap'],K.vadd(x[f],u[f]),fit['minimum_y'])
            if all(abs(K.vdist(value,c)-r)<1e-7 for c,r in fit['spheres']):z[f]=value
        u=[K.vadd(u[f],K.vsub(x[f],z[f])) for f in range(count)]
        if max(K.vdist(x[f],z[f]) for f in range(count))<1e-8 and max(K.vdist(z[f],previous[f]) for f in range(count))<1e-8:break
    return z+[z[0]] if closed else z


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/root_continuity/protocol_r3/R6_melee_0.08'
    rig=RigProfile.load(read(source/'rig.json'));lib=Library();lib._rigs[rig.name]=rig
    plan=Plan.from_dict(read(source/'plan.json'))
    if args.fps:plan.fps=args.fps
    original_plan=copy.deepcopy(plan);original_plan.foot_locks=[]
    _,original=solve(original_plan,rig,lib)
    current=rigid_support.fair_rigid_translations;captured={}
    def capture(fits,shifts,fps,loop=False):
        captured.update(fits=fits,shifts=shifts,fps=fps,loop=loop)
        return current(fits,shifts,fps,loop)
    rows={}
    for label,factor in [('before',None),*[(f'acceleration_{x}',x) for x in args.factors]]:
        start=perf_counter()
        method=fair_admm if args.method=='admm' else fair_acceleration
        fun=capture if factor is None else lambda fits,shifts,fps,loop=False:method(fits,shifts,fps,loop,factor,args.iterations)
        with patch.object(rigid_support,'fair_rigid_translations',side_effect=fun):
            prog,bake=solve(plan,rig,lib)
        elapsed=perf_counter()-start
        measured=metrics(rig,bake,8);d=next(d for d in bake.diagnostics if d.get('source')=='foot_lock')
        point=point_metrics(rig,bake,d['resolved_contact'],8)
        result={k:v for k,v in measured.items() if k!='samples'}
        result.update(correction_motion=correction_motion(original.root_pos,bake.root_pos,bake.fps,0,bake.frames-1),
            maximum_fractional_plant=point['maximum'],maximum_root_adjustment=max(K.vdist(a,b) for a,b in zip(original.root_pos,bake.root_pos)),
            solve_seconds=elapsed,full_strength_plant_error=d['max_error'])
        for j in ('Torso','Head','Left Arm','Right Arm'):assert bake.local_quats[j]==original.local_quats[j]
        for name,value in [('rig',rig.raw),('plan',plan.to_dict()),('program',prog.to_dict()),('bake',bake.to_dict()),('metrics',measured),('contact',point)]:
            write(out/label/(name+'.json'),value)
        rows[label]=result;print(json.dumps(dict(label=label,**result)),flush=True)
    write(out/'fits.json',captured);write(out/'report.json',rows)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--factors',type=float,nargs='+',default=[.05,.25,1.])
    parser.add_argument('--iterations',type=int,default=256);parser.add_argument('--fps',type=int)
    parser.add_argument('--method',choices=['coordinate','admm'],default='coordinate')
    main(parser.parse_args())
