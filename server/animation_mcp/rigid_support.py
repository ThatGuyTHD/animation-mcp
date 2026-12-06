"""Rigid support geometry without synthetic joints or changing limb lengths."""
import itertools
import math
from . import kinematics as K


def part_vertices(rig, joint):
    part = rig.raw.get('parts', {}).get(joint)
    if not part:
        raise ValueError('Support-point contact requires measured part bounds')
    rest = part.get('rest_cframe')
    q = K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]]) if rest else K.IDENTITY
    center = K.vsub(part['center'],rig.pivot(joint))
    return [K.vadd(center,K.qrot(q,tuple(sign[i]*part['size'][i]/2 for i in range(3))))
            for sign in itertools.product((-1,1),repeat=3)]


def support_point(rig, joint, rotation):
    """Center of the lowest measured face/edge, or the lowest corner."""
    vertices = part_vertices(rig,joint)
    heights = [K.qrot(rotation,v)[1] for v in vertices]
    low = min(heights)
    selected = [v for v,h in zip(vertices,heights) if h-low <= 1e-7]
    return tuple(sum(v[i] for v in selected)/len(selected) for i in range(3)), vertices


def support_twist(rotation, offset, vertices, direction, reference=None):
    """Nearest twist about a planted vector that keeps all corners above it.

    Each corner gives A*cos(t)+B*sin(t)+C >= 0. Intersect its allowed arcs
    and choose the feasible angle nearest the authored orientation. If no twist
    can satisfy the surface, preserve the closest aiming pose and report failure.
    """
    axis = K.vnorm(direction)
    if K.vlen(axis)<.5:
        return rotation, False
    intervals = [(-math.pi,math.pi)]
    for vertex in vertices:
        v = K.qrot(rotation,K.vsub(vertex,offset))
        constant = axis[1]*K.vdot(axis,v)
        a, b = v[1]-constant, K.vcross(axis,v)[1]
        radius = math.hypot(a,b)
        if radius < 1e-12:
            if constant < -1e-8:return rotation,False
            continue
        limit = (-constant-1e-8)/radius
        if limit <= -1:continue
        if limit > 1:return rotation,False
        phase, half = math.atan2(b,a), math.acos(max(-1.,min(1.,limit)))
        allowed = [(phase-half+turn*2*math.pi,phase+half+turn*2*math.pi) for turn in (-1,0,1)]
        intervals = [(max(lo,a),min(hi,b)) for lo,hi in intervals for a,b in allowed if max(lo,a)<=min(hi,b)]
        if not intervals:return rotation,False
    preferred=0.
    if reference is not None:
        relative=K.qmul(reference,K.qconj(rotation))
        preferred=2*math.atan2(K.vdot(relative[:3],axis),relative[3])
        preferred=(preferred+math.pi)%(2*math.pi)-math.pi
    candidates=[max(lo,min(hi,preferred+turn*2*math.pi)) for lo,hi in intervals for turn in (-1,0,1)]
    angle=min(candidates,key=lambda a:abs((a-preferred+math.pi)%(2*math.pi)-math.pi))
    return K.qnorm(K.qmul(K.q_axis_angle(axis,angle),rotation)),True


def _on_sphere(center,radius,point=(0.,0.,0.)):
    direction=K.vsub(point,center)
    return K.vadd(center,K.vscale(K.vnorm(direction) if K.vlen(direction)>1e-10 else (0,1,0),radius))


def closest_rigid_translation(spheres,cap):
    """Minimum shift for one sphere or a pair's intersection; bounded always.

    Disjoint/multiple supports use a bounded residual minimization. They are not
    claimed feasible: final contact and surface checks decide actual validity.
    Each sphere is (contact minus original hip, fixed hip-to-contact distance).
    """
    if not spheres:return (0.,0.,0.)
    result=None
    if len(spheres)==1:
        result=_on_sphere(*spheres[0])
    elif len(spheres)==2:
        (c1,r1),(c2,r2)=spheres
        axis=K.vsub(c2,c1);distance=K.vlen(axis)
        if distance<1e-10 and abs(r1-r2)<1e-10:
            result=_on_sphere(c1,r1)
        elif distance>1e-10 and abs(r1-r2)-1e-10<=distance<=r1+r2+1e-10:
            axis=K.vscale(axis,1/distance)
            along=(r1*r1-r2*r2+distance*distance)/(2*distance)
            center=K.vadd(c1,K.vscale(axis,along))
            radius=math.sqrt(max(0.,r1*r1-along*along))
            toward=K.vsub(K.vscale(center,-1),K.vscale(axis,-K.vdot(center,axis)))
            if K.vlen(toward)<1e-10:
                toward=K.vsub((0,1,0),K.vscale(axis,axis[1]))
                if K.vlen(toward)<1e-10:toward=K.vsub((0,0,1),K.vscale(axis,axis[2]))
            result=K.vadd(center,K.vscale(K.vnorm(toward),radius))
    if result is None:
        result=(0.,0.,0.)
        for _ in range(96):
            projections=[_on_sphere(c,r,result) for c,r in spheres]
            target=tuple(sum(p[i] for p in projections)/len(projections) for i in range(3))
            if K.vlen(target)>cap:target=K.vscale(target,cap/K.vlen(target))
            if K.vdist(target,result)<1e-10:break
            result=target
    length=K.vlen(result)
    return K.vscale(result,cap/length) if length>cap else result


def rotation_above_plane(rotation,vertices,height):
    """Closest rotation whose measured vertices clear a horizontal plane.

    Local unit gravity satisfies linear inequalities. Its closest feasible
    direction is inside the region, on one boundary circle, or at two boundary
    planes' intersection with the unit sphere. Empty regions remain failures.
    """
    gravity=K.qrot(K.qconj(rotation),(0,1,0))
    limits=[]
    for vertex in vertices:
        length=K.vlen(vertex)
        if length<1e-10:
            if height>1e-9:return rotation,False
            continue
        limits.append((K.vscale(vertex,1/length),height/length))
    def feasible(p):return all(K.vdot(p,n)>=d-1e-8 for n,d in limits)
    if feasible(gravity):return rotation,True
    candidates=[]
    for n,d in limits:
        if abs(d)>1:continue
        tangent=K.vsub(gravity,K.vscale(n,K.vdot(gravity,n)))
        if K.vlen(tangent)<1e-10:
            tangent=K.vcross(n,(1,0,0) if abs(n[0])<.9 else (0,0,1))
        candidates.append(K.vadd(K.vscale(n,d),K.vscale(K.vnorm(tangent),math.sqrt(max(0.,1-d*d)))))
    for i,(a,da) in enumerate(limits):
        for b,db in limits[i+1:]:
            dot=K.vdot(a,b);den=1-dot*dot
            if den<1e-10:continue
            center=K.vadd(K.vscale(a,(da-db*dot)/den),K.vscale(b,(db-da*dot)/den))
            if K.vdot(center,center)>1+1e-9:continue
            axis=K.vscale(K.vnorm(K.vcross(a,b)),math.sqrt(max(0.,1-K.vdot(center,center))))
            candidates.extend((K.vadd(center,axis),K.vsub(center,axis)))
    candidates=[p for p in candidates if feasible(p)]
    if not candidates:return rotation,False
    best=max(candidates,key=lambda p:K.vdot(gravity,p))
    return K.qnorm(K.qmul(K.q_from_to(K.qrot(rotation,best),(0,1,0)),rotation)),True


def _closest_unit_direction(preferred,limits):
    """Closest unit vector inside linear half-spaces, or None if infeasible.

    The optimum lies in the interior, on a boundary circle, or where two
    boundary planes meet the sphere. Enumerating those sets also handles
    equalities represented by opposite inequalities without iterative clipping.
    """
    normalized=[]
    for normal,distance in limits:
        length=K.vlen(normal)
        if length<1e-12:
            if distance>1e-9:return None
            continue
        n,d=K.vscale(normal,1/length),distance/length
        if d>1+1e-9:return None
        if d<-1:continue
        normalized.append((n,min(1.,d)))
    direction=K.vnorm(preferred) if K.vlen(preferred)>1e-12 else (0,1,0)
    def feasible(point):return all(K.vdot(point,n)>=d-1e-9 for n,d in normalized)
    if feasible(direction):return direction
    candidates=[]
    for n,d in normalized:
        tangent=K.vsub(direction,K.vscale(n,K.vdot(direction,n)))
        if K.vlen(tangent)<1e-12:
            tangent=K.vcross(n,(1,0,0) if abs(n[0])<.9 else (0,0,1))
        candidates.append(K.vadd(K.vscale(n,d),K.vscale(K.vnorm(tangent),math.sqrt(max(0.,1-d*d)))))
    for i,(a,da) in enumerate(normalized):
        for b,db in normalized[i+1:]:
            dot=K.vdot(a,b);den=1-dot*dot
            if den<1e-12:continue
            center=K.vadd(K.vscale(a,(da-db*dot)/den),K.vscale(b,(db-da*dot)/den))
            length2=K.vdot(center,center)
            if length2>1+1e-9:continue
            axis=K.vscale(K.vnorm(K.vcross(a,b)),math.sqrt(max(0.,1-length2)))
            candidates.extend((K.vadd(center,axis),K.vsub(center,axis)))
    candidates=[p for p in candidates if feasible(p)]
    return max(candidates,key=lambda p:K.vdot(direction,p)) if candidates else None


def pose_rigid_translation(spheres,cap,preferred,minimum_y=None):
    """Nearest support-preserving shift inside the root cap and height bound.

    On one support sphere the root cap and every additional support become
    linear restrictions of a unit direction. Solve their intersection together;
    rejecting a preferred plane point and falling back across the sphere causes
    a body pop. If the free leg's height is impossible, retain planted reach
    and the cap at the highest feasible root, leaving swing clearance to its
    own solver. Incompatible planted spheres still report contact failure.
    """
    if not spheres:return (0.,0.,0.)
    ordered=sorted(spheres,key=lambda item:(*item[0],item[1]))
    center,radius=ordered[0]
    if radius>1e-10:
        limits=[(K.vscale(center,-1),(K.vdot(center,center)+radius*radius-cap*cap)/(2*radius))]
        for other,other_radius in ordered[1:]:
            delta=K.vsub(other,center)
            distance=(radius*radius-other_radius*other_radius+K.vdot(delta,delta))/(2*radius)
            limits.extend(((delta,distance),(K.vscale(delta,-1),-distance)))
        direction=K.vsub(preferred,center)
        constrained=limits+([((0,1,0),(minimum_y-center[1])/radius)] if minimum_y is not None else [])
        unit=_closest_unit_direction(direction,constrained)
        if unit is None and minimum_y is not None:
            highest=_closest_unit_direction((0,1,0),limits)
            if highest is not None:
                unit=_closest_unit_direction(direction,[*limits,((0,1,0),highest[1])])
        if unit is not None:
            return K.vadd(center,K.vscale(unit,radius))
    # No support-preserving position fits the cap. Keep a bounded residual
    # result; the existing contact diagnostics expose the incompatibility.
    shifted=[(K.vsub(c,preferred),r) for c,r in ordered]
    result=K.vadd(preferred,closest_rigid_translation(shifted,cap+K.vlen(preferred)))
    length=K.vlen(result)
    return K.vscale(result,cap/length) if length>cap else result


def fair_rigid_translations(fits,shifts,fps,loop=False):
    """Smooth the correction trajectory while reprojecting every edited frame.

    A global temporal solve penalizes departure from the per-frame solution,
    correction velocity and correction acceleration, followed by exact support
    projections. Only pose-enabled spans participate; other fitting modes and
    inactive frames retain their results. Authored acting remains independent.
    """
    if len(shifts)<2 or not any(v['smooth_seconds']>0 for v in fits.values()):return shifts
    result=list(shifts);count=len(result)
    closed=False
    if loop and 0 in fits and count-1 in fits:
        a,b=fits[0],fits[count-1]
        same_floor=(a['minimum_y'] is None and b['minimum_y'] is None or
            a['minimum_y'] is not None and b['minimum_y'] is not None and abs(a['minimum_y']-b['minimum_y'])<1e-8)
        sa,sb=sorted(a['spheres']),sorted(b['spheres'])
        closed=(same_floor and abs(a['cap']-b['cap'])<1e-8 and len(sa)==len(sb) and
            K.vdist(shifts[0],shifts[-1])<1e-8 and
            all(K.vdist(c,d)<1e-8 and abs(r-s)<1e-8 for (c,r),(d,s) in zip(sa,sb)))
    if closed:count-=1
    def neighbors(f):
        return ((f-1)%count,(f+1)%count) if closed else (f-1,f+1)
    # Open spans retain their independent boundary fits. Moving those poses
    # changes clip placement/displacement during later sequence assembly.
    indices=[f for f in range(count) if f in fits and fits[f]['smooth_seconds']>0 and not fits[f].get('fixed',False)
        and all(n in fits and 0<=n<count for n in neighbors(f))]
    from .trajectory_fairing import fair_projected_vectors
    def project(f,preferred):
        fit=fits[f]
        value=pose_rigid_translation(fit['spheres'],fit['cap'],preferred,fit['minimum_y'])
        # Incompatible supports keep their initial bounded residual fit; their
        # ordinary contact diagnostics remain responsible for the failure.
        return value if all(abs(K.vdist(value,c)-r)<=1e-7 for c,r in fit['spheres']) else None
    result=fair_projected_vectors(shifts[:count],{f:v['smooth_seconds'] for f,v in fits.items() if f<count},
        indices,project,fps,closed)
    return result+[result[0]] if closed else result
