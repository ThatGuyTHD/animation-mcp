"""Compare pose-aware root choices on the preserved rigid walking failure.

This script patches only its own process. It does not promote a candidate or
change the production solver. Source plans and previous evidence stay intact.
"""
import argparse
import json
import math
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp import foot_contacts
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library,RigProfile
from animation_mcp.mechanical_review import review
from animation_mcp.rigid_support import closest_rigid_translation,part_vertices
from animation_mcp.schemas import Plan


def nearest_support_rotation(q,point,vertices):
    """Project local gravity onto a measured support feature's normal cone."""
    gravity=K.qrot(K.qconj(q),(0,1,0))
    normals=[K.vnorm(K.vsub(v,point)) for v in vertices if K.vdist(v,point)>1e-10]
    candidates=[gravity]
    for n in normals:
        p=K.vsub(gravity,K.vscale(n,K.vdot(gravity,n)))
        if K.vlen(p)>1e-10:candidates.append(K.vnorm(p))
    for i,a in enumerate(normals):
        for b in normals[i+1:]:
            p=K.vcross(a,b)
            if K.vlen(p)>1e-10:
                p=K.vnorm(p);candidates.extend((p,K.vscale(p,-1)))
    feasible=[p for p in candidates if all(K.vdot(p,n)>=-1e-8 for n in normals)]
    if not feasible:raise ValueError('No supporting orientation')
    best=max(feasible,key=lambda p:K.vdot(gravity,p))
    return K.qnorm(K.qmul(K.q_from_to(K.qrot(q,best),(0,1,0)),q))


def nearest_clear_rotation(q,vertices,height,previous=None):
    gravity=K.qrot(K.qconj(q),(0,1,0))
    limits=[(K.vnorm(v),height/K.vlen(v)) for v in vertices if K.vlen(v)>1e-10]
    if all(K.vdot(gravity,n)>=d-1e-9 for n,d in limits):return q,True
    candidates=[]
    for n,d in limits:
        if abs(d)>1:continue
        tangent=K.vsub(gravity,K.vscale(n,K.vdot(gravity,n)))
        if K.vlen(tangent)<1e-9:
            tangent=K.vcross(n,(1,0,0) if abs(n[0])<.9 else (0,0,1))
        candidates.append(K.vadd(K.vscale(n,d),K.vscale(K.vnorm(tangent),math.sqrt(max(0,1-d*d)))))
    for i,(a,da) in enumerate(limits):
        for b,db in limits[i+1:]:
            dot=K.vdot(a,b);den=1-dot*dot
            if den<1e-10:continue
            center=K.vadd(K.vscale(a,(da-db*dot)/den),K.vscale(b,(db-da*dot)/den))
            if K.vdot(center,center)>1+1e-9:continue
            axis=K.vscale(K.vnorm(K.vcross(a,b)),math.sqrt(max(0,1-K.vdot(center,center))))
            candidates.extend((K.vadd(center,axis),K.vsub(center,axis)))
    feasible=[p for p in candidates if all(K.vdot(p,n)>=d-1e-8 for n,d in limits)]
    if not feasible:return q,False
    prior=K.qrot(K.qconj(previous),(0,1,0)) if previous else gravity
    best=max(feasible,key=lambda p:K.vdot(gravity,p)+.01*K.vdot(prior,p))
    return K.qnorm(K.qmul(K.q_from_to(K.qrot(q,best),(0,1,0)),q)),True


def clear_rotation_options(q,vertices,height):
    options=[]
    nearest,feasible=nearest_clear_rotation(q,vertices,height)
    if feasible:options.append(nearest)
    normals=[(K.vnorm(v),height/K.vlen(v)) for v in vertices if K.vlen(v)>1e-10]
    for n,d in normals:
        if abs(d)>1:continue
        u=K.vnorm(K.vcross(n,(1,0,0) if abs(n[0])<.9 else (0,0,1)));v=K.vcross(n,u)
        radius=math.sqrt(max(0,1-d*d))
        for i in range(32):
            t=i*2*math.pi/32
            g=K.vadd(K.vscale(n,d),K.vscale(K.vadd(K.vscale(u,math.cos(t)),K.vscale(v,math.sin(t))),radius))
            if not all(K.vdot(g,a)>=b-1e-8 for a,b in normals):continue
            candidate=K.qnorm(K.qmul(K.q_from_to(K.qrot(q,g),(0,1,0)),q))
            if K.q_angle_deg(candidate,q)<60:options.append(candidate)
    unique={tuple(round(v,7) for v in p):p for p in options}
    return list(unique.values()) or [q]


def motion_cost(a,b):
    return 1-min(1.,abs(sum(x*y for x,y in zip(a,b))))


def smooth_clear_sequence(poses,rotations,rig,eff,fixed,floor):
    vertices=part_vertices(rig,eff);choices=[]
    for f,(wp,wq) in enumerate(poses):
        if f in fixed or f in (0,len(poses)-1):choices.append([wq[eff]])
        else:choices.append(clear_rotation_options(rotations[f][eff],vertices,floor-wp[eff][1]))
    costs=[.04*motion_cost(q,rotations[0][eff]) for q in choices[0]];back=[]
    for f,current in enumerate(choices[1:],1):
        indices=[];next_cost=[]
        for q in current:
            values=[cost+motion_cost(q,p) for cost,p in zip(costs,choices[f-1])]
            best=min(range(len(values)),key=values.__getitem__)
            indices.append(best);next_cost.append(values[best]+.04*motion_cost(q,rotations[f][eff]))
        back.append(indices);costs=next_cost
    index=min(range(len(costs)),key=costs.__getitem__);selected=[]
    for f in range(len(choices)-1,-1,-1):
        selected.append(choices[f][index])
        if f:index=back[f-1][index]
    return list(reversed(selected))


def closest_to_preference(spheres,cap,preferred,minimum_y=None):
    shifted=[(K.vsub(center,preferred),radius) for center,radius in spheres]
    # Solve the exact sphere geometry relative to the desired translation.
    result=K.vadd(preferred,closest_rigid_translation(shifted,100))
    if minimum_y is not None and result[1]<minimum_y:
        candidates=[]
        if len(spheres)==1:
            center,radius=spheres[0];dy=minimum_y-center[1]
            if abs(dy)<=radius:
                radial=math.sqrt(max(0.,radius*radius-dy*dy))
                d=(preferred[0]-center[0],0,preferred[2]-center[2])
                if K.vlen(d)<1e-8:d=(0,0,1)
                candidates.append(K.vadd((center[0],minimum_y,center[2]),K.vscale(K.vnorm(d),radial)))
        elif len(spheres)==2:
            (a,ra),(b,rb)=spheres;delta=K.vsub(b,a);dist=K.vlen(delta)
            if dist>1e-8 and abs(ra-rb)<=dist<=ra+rb:
                axis=K.vscale(delta,1/dist);along=(ra*ra-rb*rb+dist*dist)/(2*dist)
                center=K.vadd(a,K.vscale(axis,along));radius=math.sqrt(max(0.,ra*ra-along*along))
                u=K.vnorm(K.vcross(axis,(1,0,0) if abs(axis[0])<.9 else (0,0,1)));v=K.vcross(axis,u)
                A,B,D=radius*u[1],radius*v[1],minimum_y-center[1];R=math.hypot(A,B)
                if R>1e-8 and abs(D)<=R:
                    phase=math.atan2(B,A);half=math.acos(D/R)
                    for t in (phase-half,phase+half):
                        candidates.append(K.vadd(center,K.vscale(K.vadd(K.vscale(u,math.cos(t)),K.vscale(v,math.sin(t))),radius)))
        valid=[p for p in candidates if K.vlen(p)<=cap+1e-8]
        if valid:result=min(valid,key=lambda p:K.vdist(p,preferred))
    length=K.vlen(result)
    return K.vscale(result,cap/length) if length>cap else result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    if (out/'report.json').exists():raise ValueError('Preserve prior evidence; choose another output directory')
    source=Path('exports/quality_upgrade/foot_contacts/walk_r7/r6_classic')
    rig=RigProfile.load(json.loads((source/'rig.json').read_text(encoding='utf-8')))
    plan=Plan.from_dict(json.loads((source/'plan.json').read_text(encoding='utf-8')))
    before=json.loads((source/'before_bake.json').read_text(encoding='utf-8'))
    rotations=[world_transforms(rig,{j:before['local_quats'][j][f] for j in rig.order},before['root_pos'][f])[1]
               for f in range(before['frames'])]
    lib=Library();lib._rigs[rig.name]=rig;prog=compile_plan(plan,lib)
    original=foot_contacts.adjust_rigid_root;rows=[]
    try:
        for strength,preserve_swing,smooth in ((1.,True,0),(1.,True,'path')):
            def fit(rig,prog,contacts,world_pos,root_offsets,world_rot=None):
                for f in range(prog.frames):
                    active=[c for c in contacts if c['start']<=f<=c['end'] and contact_fade(c,f,prog.fps)>1e-10]
                    drivers=[c for c in active if c['root_adjustment']=='translate']
                    if not drivers:continue
                    spheres=[];preferences=[]
                    for c in active:
                        eff=rig.chains[c['chain']]['effector'];hip=world_pos[f][eff]
                        center=K.vsub(c['offset'],hip);current=K.vlen(center);radius=K.vlen(c['effector_offset'])
                        fade=contact_fade(c,f,prog.fps)
                        spheres.append((center,current+fade*(radius-current)))
                        q=rotations[f][eff]
                        if c['support_vertices']:q=nearest_support_rotation(q,c['effector_offset'],c['support_vertices'])
                        preferences.append(K.vscale(K.vsub(center,K.qrot(q,c['effector_offset'])),fade))
                    pref=tuple(strength*sum(p[i] for p in preferences)/len(preferences) for i in range(3))
                    minimum_y=None
                    if preserve_swing:
                        planted={rig.chains[c['chain']]['effector'] for c in active}
                        free=[chain['effector'] for name,chain in rig.chains.items() if name in ('leg_l','leg_r') and chain['effector'] not in planted]
                        if free:
                            low=min(world_pos[f][j][1]+K.qrot(rotations[f][j],v)[1] for j in free for v in part_vertices(rig,j))
                            minimum_y=rig.raw.get('ground_y',0)-low
                    shift=closest_to_preference(spheres,min(c['max_root_adjustment'] for c in drivers),pref,minimum_y)
                    root_offsets[f]=K.vadd(root_offsets[f],shift)
            foot_contacts.adjust_rigid_root=fit
            engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog);bake=engine.bake()
            adjusted=[];previous={}
            if preserve_swing:
                for f in range(bake.frames):
                    active={d['resolved_contact']['chain'] for d in bake.diagnostics
                            if d['resolved_contact']['start']<=f<=d['resolved_contact']['end'] and
                            contact_fade(d['resolved_contact'],f,prog.fps)>=1-1e-8}
                    local={j:bake.local_quats[j][f] for j in rig.order}
                    wp,wq=world_transforms(rig,local,bake.root_pos[f])
                    for name in ('leg_l','leg_r'):
                        if name in active:continue
                        eff=rig.chains[name]['effector'];vertices=part_vertices(rig,eff)
                        q,feasible=nearest_clear_rotation(wq[eff],vertices,rig.raw.get('ground_y',0)-wp[eff][1],previous.get(eff))
                        delta=K.q_angle_deg(q,wq[eff])
                        if delta>1e-6:adjusted.append({'frame':f,'joint':eff,'degrees':delta,'feasible':feasible})
                        previous[eff]=q
                        local[eff]=K.qmul(K.qconj(wq[rig.parent(eff)]),q)
                        bake.local_quats[eff][f]=local[eff]
                    wp,wq=world_transforms(rig,local,bake.root_pos[f])
                    for j in rig.order:bake.world_pos[j][f]=wp[j]
            if smooth:
                fixed={name:set() for name in ('leg_l','leg_r')}
                for d in bake.diagnostics:
                    c=d['resolved_contact']
                    for f in range(c['start'],c['end']+1):
                        if contact_fade(c,f,prog.fps)>=1-1e-8:fixed[c['chain']].add(f)
                poses=[world_transforms(rig,{j:bake.local_quats[j][f] for j in rig.order},bake.root_pos[f]) for f in range(bake.frames)]
                if smooth=='path':
                    for name in ('leg_l','leg_r'):
                        eff=rig.chains[name]['effector']
                        chosen=smooth_clear_sequence(poses,rotations,rig,eff,fixed[name],rig.raw.get('ground_y',0))
                        for f,q in enumerate(chosen):poses[f][1][eff]=q
                for _ in range(0 if smooth=='path' else 32):
                    updates=[]
                    for name in ('leg_l','leg_r'):
                        eff=rig.chains[name]['effector'];vertices=part_vertices(rig,eff)
                        for f in range(1,bake.frames-1):
                            if f in fixed[name]:continue
                            neighbour=K.qslerp(poses[f-1][1][eff],poses[f+1][1][eff],.5)
                            desired=K.qslerp(rotations[f][eff],neighbour,smooth)
                            q,feasible=nearest_clear_rotation(desired,vertices,rig.raw.get('ground_y',0)-poses[f][0][eff][1])
                            updates.append((f,eff,q))
                    for f,eff,q in updates:poses[f][1][eff]=q
                for f,(wp,wq) in enumerate(poses):
                    for name in ('leg_l','leg_r'):
                        eff=rig.chains[name]['effector']
                        bake.local_quats[eff][f]=K.qmul(K.qconj(wq[rig.parent(eff)]),wq[eff])
                    wp,_=world_transforms(rig,{j:bake.local_quats[j][f] for j in rig.order},bake.root_pos[f])
                    for j in rig.order:bake.world_pos[j][f]=wp[j]
            checked=review(bake,prog,plan,rig)
            row={'strength':strength,'preserve_swing':preserve_swing,'smooth':smooth,'status':checked['mechanical_status'],'fails':checked['fails'],'warns':checked['warns'],
                 'max_error':max(d['max_error'] for d in bake.diagnostics),
                 'max_pose_adjustment':max(d['max_pose_adjustment_deg'] for d in bake.diagnostics),
                 'min_clearance':checked['stats']['minimum_part_clearance'],
                 'max_swing_correction':max((a['degrees'] for a in adjusted),default=0),
                 'peak_speed_deg_s':checked['stats']['peak_angular_speed_deg_s'],
                 'max_root_shift':max(K.vdist(a,b) for a,b in zip(before['root_pos'],bake.root_pos))}
            rows.append(row);print(json.dumps(row),flush=True)
            folder=out/f'{strength}_{preserve_swing}_{smooth}';folder.mkdir(exist_ok=True)
            (folder/'bake.json').write_text(json.dumps(bake.to_dict()),encoding='utf-8')
            (folder/'review.json').write_text(json.dumps(checked,indent=2),encoding='utf-8')
    finally:foot_contacts.adjust_rigid_root=original
    (out/'report.json').write_text(json.dumps({'source':str(source),'scope':'Experimental pose-aware root fitting only; no quality approval','cases':rows},indent=2),encoding='utf-8')


if __name__=='__main__':main()
