"""Refine reduced local curves against the world points they drive."""
from bisect import bisect_right
import math
from . import kinematics as K
from .object_tracks import prepare_tracks
from .geometry import Pose, world_transforms


def measurement_points(rig, prog, bake=None):
    from .rigid_support import part_vertices
    points=[];seen=set()
    def add(joint,offset=(0,0,0),obj=None):
        key=(joint,tuple(offset),obj)
        if key not in seen:
            seen.add(key);points.append(key)
    for joint in rig.order:add(joint)
    # Assembly, layers and other solved-pose workflows may no longer carry
    # live contact diagnostics. Measure the actual bound corners regardless;
    # joint pivots or default tips cannot bound a rotating sole/hand surface.
    for joint in rig.order:
        if joint in rig.raw.get('parts',{}):
            for offset in part_vertices(rig,joint):add(joint,offset)
    for point in rig.landmarks().values():add(point['joint'],point['offset'])
    for chain in rig.chains.values():add(chain['effector'],chain.get('effector_offset',(0,0,0)))
    for c in prog.constraints:
        if c.get('weight',1.)<=1e-10:continue
        if c.get('kind') == 'aim':
            # A unit ray preserves the direction as well as the joint pivot.
            add(c['joint'], K.vnorm(c.get('aim_axis', (0, 0, -1))))
        elif c.get('kind')=='root_position':add(c['joint'],c.get('effector_offset',(0,0,0)))
        elif c.get('chain'):
            chain=rig.chains[c['chain']]
            add(chain['effector'],c.get('effector_offset',chain.get('effector_offset',(0,0,0))))
        elif c.get('joint'):add(c['joint'],c.get('offset',(0,0,0)))
        if c.get('target_joint'):add(c['target_joint'],c.get('offset',(0,0,0)))
        elif c.get('target_object'):
            obj=prog.objects[c['target_object']]
            if obj.get('parent_joint'):add(obj['parent_joint'],c.get('offset',(0,0,0)),c['target_object'])
    for lock in prog.locks:
        # Explicit sole offsets are not necessarily the chain's default tip.
        if getattr(lock,'effector_offset',None) is not None:
            add(rig.chains[lock.chain]['effector'],lock.effector_offset)
    # The foot fitter resolves measured soles and R6 support faces after Plan
    # compilation. Use those exact points, including chosen support corners.
    for report in bake.diagnostics if bake else []:
        c=report.get('resolved_contact',{})
        if c.get('chain') in rig.chains:
            eff=rig.chains[c['chain']]['effector']
            add(eff,c.get('effector_offset',(0,0,0)))
            for offset in c.get('support_vertices') or []:add(eff,offset)
    return points


def refine_spatial_keys(bake,prog,rig,kept,tolerance,angle_tolerance):
    """Bound reduction error at baked frames and midpoints before serialization.

    A contact's target can be attached to another part of the same hierarchy.
    Check both endpoints separately, along with measured tips and every joint.
    Retain source keys on contributing ancestors; never change a source pose.
    """
    if not math.isfinite(tolerance) or tolerance<=0:
        raise ValueError('position_tolerance must be finite and positive')
    points=measurement_points(rig,prog,bake)
    tracks=prepare_tracks(prog.objects,loop=prog.loop)
    ancestors={}
    for joint in rig.order:
        ancestors[joint]=[joint]+ancestors.get(rig.parent(joint),[])
    kept={j:set(v) for j,v in kept.items()};initial=sum(map(len,kept.values()))
    times=[i*.5 for i in range(2*bake.frames-1)]
    def sample(values,indices,t,rotation=False):
        idx=max(0,min(len(indices)-2,bisect_right(indices,t)-1));a=indices[idx];b=indices[min(idx+1,len(indices)-1)]
        if a==b:return values[a]
        return (K.qslerp if rotation else K.vlerp)(values[a],values[b],(t-a)/(b-a))
    def positions(pose,root,t):
        wp,wq=world_transforms(rig,pose,root);result=[]
        for joint,offset,obj in points:
            if obj:
                p,q=tracks[obj].sample(t,prog.fps);offset=K.vadd(p,K.qrot(q,offset))
            result.append(K.vadd(wp[joint],K.qrot(wq[joint],offset)))
        return result
    dense=list(range(bake.frames));reference=[]
    def slid(indices,t):
        return {j:sample(row,indices(j),t) for j,row in bake.local_pos.items()}
    for t in times:
        pose=Pose({j:sample(bake.local_quats[j],dense,t,True) for j in rig.order},slid(lambda j:dense,t))
        root=sample(bake.root_pos,dense,t)
        reference.append((pose,positions(pose,root,t)))
    iteration=0;dense_fallback=False
    while True:
        indices={j:sorted(v) for j,v in kept.items()};added={j:set() for j in rig.order}
        peak=0.;angle_peak=0.
        for t,(original,expected) in zip(times,reference):
            pose=Pose({j:sample(bake.local_quats[j],indices[j],t,True) for j in rig.order},slid(lambda j:indices[j],t))
            root=sample(bake.root_pos,indices[rig.root_joint],t)
            actual=positions(pose,root,t);frames={math.floor(t),math.ceil(t)}
            for point,a,b in zip(points,actual,expected):
                error=K.vdist(a,b);peak=max(peak,error)
                if error>tolerance:
                    for joint in ancestors[point[0]]:added[joint].update(frames)
            for joint in rig.order:
                error=K.q_angle_deg(original[joint],pose[joint]);angle_peak=max(angle_peak,error)
                if error>max(angle_tolerance,1e-5):added[joint].update(frames)
        if not any(added[j]-kept[j] for j in rig.order):break
        iteration+=1
        for joint in rig.order:kept[joint].update(added[joint])
        if iteration>=12:
            # Finite fallback for pathological curves; complete sampling is the
            # original transport, so no new approximation is introduced.
            for joint in rig.order:kept[joint].update(dense)
            dense_fallback=True
    return {j:sorted(v) for j,v in kept.items()},dict(position_tolerance=tolerance,
        position_checked_points=len(points),position_checked_times=len(times),
        position_checked_part_corners=8*sum(j in rig.raw.get('parts',{}) for j in rig.order),
        pre_serialization_max_position_error=peak,pre_serialization_max_angle_error_deg=angle_peak,
        spatially_retained_keys=sum(map(len,kept.values()))-initial,spatial_refinement_iterations=iteration,
        dense_fallback=dense_fallback,
        position_error_scope='Reduction versus baked FK at keys and half frames, including measured part bounds, before numeric serialization; excludes unlisted skin/MeshPart vertices and continuous collision')
