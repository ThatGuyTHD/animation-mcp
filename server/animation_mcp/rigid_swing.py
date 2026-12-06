"""Choose a continuous rigid swing path around root-induced floor intrusion.

The finite candidate path minimizes pose change and angular travel. It is not
gait synthesis, continuous collision detection or a physical balance model.
"""
import math
from . import kinematics as K
from .constraints import contact_fade
from .geometry import world_transforms
from .rigid_support import part_vertices,rotation_above_plane


def _cost(a,b):
    return 1-min(1.,abs(sum(x*y for x,y in zip(a,b))))


def clearance_options(rotation,vertices,height):
    """Feasible boundary samples plus the closest feasible authored rotation."""
    nearest,feasible=rotation_above_plane(rotation,vertices,height)
    options=[nearest] if feasible else []
    limits=[(K.vnorm(v),height/K.vlen(v)) for v in vertices if K.vlen(v)>1e-10]
    for n,d in limits:
        if abs(d)>1:continue
        u=K.vnorm(K.vcross(n,(1,0,0) if abs(n[0])<.9 else (0,0,1)));v=K.vcross(n,u)
        radius=math.sqrt(max(0.,1-d*d))
        for i in range(32):
            angle=i*2*math.pi/32
            g=K.vadd(K.vscale(n,d),K.vscale(K.vadd(K.vscale(u,math.cos(angle)),K.vscale(v,math.sin(angle))),radius))
            if not all(K.vdot(g,a)>=b-1e-8 for a,b in limits):continue
            q=K.qnorm(K.qmul(K.q_from_to(K.qrot(rotation,g),(0,1,0)),rotation))
            if K.q_angle_deg(q,rotation)<60:options.append(q)
    unique={tuple(round(v,7) for v in p):p for p in options}
    return list(unique.values()) or [rotation]


def choose_path(choices,reference,fps):
    """Dynamic programming across the complete interval, including fixed poses."""
    weight=(6/fps)**2  # About 1/6 second of smoothing, independent of sample rate.
    costs=[weight*_cost(q,reference[0]) for q in choices[0]];back=[]
    for f,current in enumerate(choices[1:],1):
        indices=[];next_cost=[]
        for q in current:
            values=[cost+_cost(q,p) for cost,p in zip(costs,choices[f-1])]
            best=min(range(len(values)),key=values.__getitem__)
            indices.append(best);next_cost.append(values[best]+weight*_cost(q,reference[f]))
        back.append(indices);costs=next_cost
    index=min(range(len(costs)),key=costs.__getitem__);selected=[]
    for f in range(len(choices)-1,-1,-1):
        selected.append(choices[f][index])
        if f:index=back[f-1][index]
    return list(reversed(selected))


def fit_swing_paths(rig,prog,contacts,local,root,original_pos,original_rot,positions,rotations):
    drivers=[c for c in contacts if c['root_adjustment']=='pose']
    if not drivers:return []
    enabled={f:max(c['swing_clearance']*contact_fade(c,f,prog.fps) for c in drivers
                   if c['start']<=f<=c['end'])
             for f in range(prog.frames) if any(c['start']<=f<=c['end'] and contact_fade(c,f,prog.fps)>1e-10 for c in drivers)}
    reports=[];floor=rig.raw.get('ground_y',0)
    for name in ('leg_l','leg_r'):
        chain=rig.chains.get(name)
        if not chain or len(chain['joints'])!=1:continue
        eff=chain['effector'];vertices=part_vertices(rig,eff)
        fixed=set(range(prog.frames))-enabled.keys()
        fixed.update((0,prog.frames-1))
        planted=set()
        for c in contacts:
            if c['chain']==name:
                planted.update(f for f in range(c['start'],c['end']+1) if contact_fade(c,f,prog.fps)>=1-1e-8)
        fixed.update(planted)
        # Preserve explicit constraints and dependencies on this foot, including
        # object parents. A clearance request cannot silently break a grip.
        for c in prog.constraints:
            obj=prog.objects.get(c.get('target_object'),{})
            related=(c.get('chain')==name or c.get('joint')==eff or c.get('target_joint')==eff or obj.get('parent_joint')==eff)
            if related:fixed.update(range(c['start'],c['end']+1))
        reference=[q[eff] for q in original_rot];choices=[];heights={}
        transition_strength={}
        for c in contacts:
            if c['chain']!=name:continue
            for f in range(c['start'],c['end']+1):
                strength=contact_fade(c,f,prog.fps)
                if 1e-10<strength<1-1e-8:
                    # The contact solver already authored this transition pose.
                    # Clearing the floor should preserve that blend rather than
                    # pulling the foot back towards its pre-contact rotation.
                    reference[f]=rotations[f][eff]
                    transition_strength[f]=max(transition_strength.get(f,0.),strength)
        for f in range(prog.frames):
            if f in fixed:
                choices.append([rotations[f][eff]])
                continue
            # An intruding source pose does not lower the requested floor.
            # A contact blend may intentionally touch the floor. Requiring a
            # positive free-swing margin can kick a flat rigid sole sideways:
            # without an ankle, even tiny lifts may require a finite rotation.
            target=floor if f in transition_strength else floor+enabled[f]
            heights[f]=target
            already_clear=positions[f][eff][1]+min(K.qrot(reference[f],v)[1] for v in vertices)>=target-1e-8
            choices.append([reference[f]] if f in transition_strength and already_clear else
                clearance_options(reference[f],vertices,target-positions[f][eff][1]))
        # Leave unaffected intervals exactly authored; never smooth an entire
        # performance just because it contains one pose-aware support span.
        fixed_free=set(enabled).intersection(fixed)-planted
        if not heights and not fixed_free:continue
        selected=choose_path(choices,reference,prog.fps)
        errors=[];adjusted=[];maximum=0.;blend_adjustment=0.
        for f,target in heights.items():
            q=selected[f];parent=rig.parent(eff)
            local[f][eff]=K.qnorm(K.qmul(K.qconj(rotations[f][parent] if parent else K.IDENTITY),q))
            positions[f],rotations[f]=world_transforms(rig,local[f],root[f])
            error=max(0.,target-positions[f][eff][1]-min(K.qrot(q,v)[1] for v in vertices))
            errors.append((f,error));delta=K.q_angle_deg(q,original_rot[f][eff]);maximum=max(maximum,delta)
            if f in transition_strength:blend_adjustment=max(blend_adjustment,K.q_angle_deg(q,reference[f]))
            if delta>1e-5:adjusted.append(f)
        fixed_errors=[]
        for f in sorted(fixed_free):
            low=positions[f][eff][1]+min(K.qrot(rotations[f][eff],v)[1] for v in vertices)
            fixed_errors.append((f,max(0.,floor-low)))
        errors.extend(fixed_errors)
        failures=[f for f,e in errors if e>.002]
        reports.append(dict(id='rigid_swing_'+name,kind='clearance',source='rigid_swing',
            status='failed' if failures else 'passed',max_error=max((e for _,e in errors),default=0.),
            max_orientation_error_deg=0.,max_pose_adjustment_deg=maximum,tolerance=.002,
            failed_frames=failures[:24],failed_frames_count=len(failures),frames_adjusted=len(adjusted),
            fixed_pose_failed_frames=[f for f,e in fixed_errors if e>.002],
            max_contact_blend_adjustment_deg=blend_adjustment,
            scope='Sampled clearance against the actual floor. Free feet use the requested margin; contact transitions preserve their solved blend when clear and may touch the plane. Fixed free-foot poses retain their controls but report floor penetration. Full-strength plants use contact checks. Review interpolated clearance and acting.'))
    return reports
