"""Object/joint-relative contacts shared by the analytic and Blender backends.

No bone stretching. Ordered iterative projection handles coupled grips; the
final error report exposes conflicting, underweighted and unreachable targets.
"""

from __future__ import annotations
import math
from . import kinematics as K
from .object_tracks import prepare_tracks, sample_object  # noqa: F401 (sample_object is re-exported)


def position_delta(c, first, last):
    """Difference on the authored canonical world axes of a body constraint."""
    delta = K.vsub(first, last)
    axes = c.get('position_axes', ('x', 'y', 'z'))
    return tuple(value if axis in axes else 0. for axis, value in zip(('x', 'y', 'z'), delta))


def direction_angle(first, last):
    """Angular ray residual; a coincident target has no defined direction."""
    if K.vlen(first) < 1e-8 or K.vlen(last) < 1e-8:
        return 180.
    a, b = K.vnorm(first), K.vnorm(last)
    return math.degrees(math.atan2(K.vlen(K.vcross(a, b)), max(-1., min(1., K.vdot(a, b)))))


def aim_rotation(source_world, direction, c):
    """Minimal swing from the authored orientation, with an explicit cone cap.

    The authored twist is retained. up_axis chooses the deterministic turn axis
    only for an exactly opposite ray; no world-up roll is imposed on the pose.
    """
    if K.vlen(direction) < 1e-8:
        return source_world, 180., True
    first = K.qrot(source_world, K.vnorm(c.get('aim_axis', (0, 0, -1))))
    last = K.vnorm(direction)
    axis = K.vcross(first, last)
    angle = math.atan2(K.vlen(axis), max(-1., min(1., K.vdot(first, last))))
    if K.vlen(axis) < 1e-8:
        up = K.qrot(source_world, K.vnorm(c.get('up_axis', (0, 1, 0))))
        axis = K.vsub(up, K.vscale(first, K.vdot(up, first)))
    limited = min(angle, math.radians(c.get('max_angle_deg', 180.)))
    return K.qmul(K.q_axis_angle(K.vnorm(axis), limited), source_world), math.degrees(angle), False


def clamp_local_range(desired_world, parent_q, c):
    """An aim result held within the constraint's local_range {turn, nod_down, nod_up} (degrees of
    the aim axis from its parent's -Z: turn right/left, nod down, nod up), keeping its roll."""
    limits = c.get('local_range')
    if not limits:
        return desired_world
    local = K.qmul(K.qconj(parent_q), desired_world)
    f = K.vnorm(K.qrot(local, K.vnorm(c.get('aim_axis', (0, 0, -1)))))
    turn = math.degrees(math.atan2(f[0], -f[2]))
    nod = math.degrees(math.asin(max(-1., min(1., -f[1]))))
    held_turn = max(-limits['turn'], min(limits['turn'], turn))
    held_nod = max(-limits['nod_up'], min(limits['nod_down'], nod))
    if abs(held_turn - turn) < 1e-9 and abs(held_nod - nod) < 1e-9:
        return desired_world
    t, n = math.radians(held_turn), math.radians(held_nod)
    held = (math.sin(t) * math.cos(n), -math.sin(n), -math.cos(t) * math.cos(n))
    return K.qmul(parent_q, K.qmul(K.q_from_to(f, held), local))


def blend_bend_pole(source, target, axis, weight, previous_angle=None):
    """Interpolate an elbow plane around the current limb axis without shrinking it."""
    axis=K.vnorm(axis)
    def projected(v):return K.vsub(v,K.vscale(axis,K.vdot(v,axis)))
    first,last=projected(source),projected(target)
    if K.vlen(first)<1e-8:first=last
    if K.vlen(last)<1e-8:last=first
    if K.vlen(first)<1e-8:return source, 0.
    first,last=K.vnorm(first),K.vnorm(last)
    angle=math.atan2(K.vdot(axis,K.vcross(first,last)),K.vdot(first,last))
    # The shortest-angle branch changes at 180 degrees. Retain its continuous
    # representation while an authored contact is active, so a tiny source
    # change cannot move an acquiring elbow to the other side of the body.
    if previous_angle is not None:
        angle += 2*math.pi*round((previous_angle-angle)/(2*math.pi))
    return K.qrot(K.q_axis_angle(axis,angle*weight),first), angle


def contact_fade(c,frame,fps):
    """Authored contact acquisition/release; zero leaves the base pose intact."""
    u=1.
    if c.get('fade_in',0)>0:u=min(u,(frame-c['start'])/(c['fade_in']*fps))
    if c.get('fade_out',0)>0:u=min(u,(c['end']-frame)/(c['fade_out']*fps))
    u=max(0.,min(1.,u))
    return u*u*u*(10+u*(-15+6*u))


def pose_bend_pole(rig, chain, positions, rotations, previous_local=None):
    """Use a measured knee plane only when its bend is well determined.

    Near a straight knee a tiny source hyperextension reverses the measured
    plane. Magnifying that into a corrected bend produces a visible knee flip.
    Carry the last reliable plane in parent space through that singularity.
    """
    upper, lower = chain['joints']
    parent = rig.parent(upper)
    parent_q = rotations[parent] if parent else K.IDENTITY
    axis = K.vnorm(K.vsub(positions[chain['effector']], positions[upper]))
    bent = K.vsub(positions[lower], positions[upper])
    bent = K.vsub(bent, K.vscale(axis, K.vdot(bent, axis)))
    if K.vlen(bent) > .1*min(chain['lengths']):
        pole = K.vnorm(bent)
    else:
        pole = K.qrot(parent_q, previous_local if previous_local is not None else chain['pole'])
    return pole, K.qrot(K.qconj(parent_q), pole)


def interpolated_contact_errors(rig, prog, bake, fractions=(.25, .5, .75)):
    """Predict contact drift between baked keys using local quaternion interpolation.

    This is a transport diagnostic, not proof of a particular native player's
    interpolation. Continuous native playback remains separate evidence.
    """
    reports = []
    tracks=prepare_tracks(prog.objects,loop=getattr(prog,'loop',False))
    for c in prog.constraints:
        if c.get('weight',1.) <= 1e-10:
            continue
        if c.get('kind', 'grip') == 'clearance':
            continue
        aim = c.get('kind') == 'aim'
        body = c.get('kind') == 'root_position'
        chain = {} if body or aim else rig.chains[c['chain']]
        eff = c['joint'] if body or aim else chain['effector']
        offset = c.get('effector_offset', chain.get('effector_offset', (0, 0, 0)))
        peak, at, samples = 0.0, 0.0, 0
        for f in range(max(0, c['start']), min(bake.frames - 1, c['end'])):
            for u in fractions:
                if contact_fade(c,f+u,prog.fps)<1.-1e-8:
                    continue  # Acquisition/release intentionally leaves contact.
                samples += 1
                wp, wq = {}, {}
                for j in rig.order:
                    local = K.qslerp(bake.local_quats[j][f], bake.local_quats[j][f+1], u)
                    par = rig.parent(j)
                    wq[j] = K.qmul(wq[par], local) if par else local
                    wp[j] = (K.vadd(wp[par], K.qrot(wq[par], K.vsub(rig.pivot(j), rig.pivot(par))))
                             if par else K.vlerp(bake.world_pos[j][f], bake.world_pos[j][f+1], u))
                if c.get('target_object'):
                    obj = prog.objects[c['target_object']]
                    p, q = tracks[c['target_object']].sample(f+u, prog.fps)
                    par = obj.get('parent_joint')
                    if par:
                        p, q = K.vadd(wp[par], K.qrot(wq[par], p)), K.qmul(wq[par], q)
                elif c.get('target_joint'):
                    p, q = wp[c['target_joint']], wq[c['target_joint']]
                else:
                    p, q = (0, 0, 0), K.IDENTITY
                p = K.vadd(p, K.qrot(q, c.get('offset', (0, 0, 0))))
                actual = K.vadd(wp[eff], K.qrot(wq[eff], offset))
                error = (direction_angle(K.qrot(wq[eff], c.get('aim_axis', (0, 0, -1))), K.vsub(p, wp[eff]))
                         if aim else K.vlen(position_delta(c, actual, p)) if body else K.vdist(actual, p))
                if error > peak:
                    peak, at = error, (f+u)/prog.fps
        row = dict(id=c.get('id'), max_error=peak, time=at,
                   tolerance=c.get('orientation_tolerance_deg', 2.) if aim else c.get('tolerance', .02),
                   fractions=list(fractions), samples=samples,
                   status='sampled' if samples else 'not_sampled')
        if aim:
            row.update(kind='aim', unit='degrees')
        elif body and 'position_axes' in c:
            row.update(kind='root_position', unit='studs', position_axes=list(c['position_axes']))
        reports.append(row)
    return reports


def validate_constraints(rig, objects, constraints):
    """Reject impossible references/coordinate spaces before an edit is committed."""
    for c in constraints:
        kind = c.get('kind', 'grip')
        if 'position_axes' in c:
            axes = c['position_axes']
            if (kind != 'root_position' or not isinstance(axes, list) or not 1 <= len(axes) <= 3 or
                    any(not isinstance(axis, str) or axis not in ('x', 'y', 'z') for axis in axes) or
                    len(set(axes)) != len(axes)):
                raise ValueError('position_axes requires root_position and a nonempty list of distinct x, y, z world axes')
        if kind not in ('clearance', 'root_position', 'aim') and c.get("chain") not in rig.chains:
            raise ValueError(f"constraint {c.get('id')}: unknown chain {c.get('chain')}")
        if c.get("target_object") and c["target_object"] not in objects:
            raise ValueError(f"constraint {c.get('id')}: unknown target object")
        if c.get("target_joint") and c["target_joint"] not in rig.joints:
            raise ValueError(f"constraint {c.get('id')}: unknown target joint")
        if c.get('target_joint') and c.get('target_object'):
            raise ValueError('Choose target_object or target_joint, not both')
        if c.get('pole_joint') and c['pole_joint'] not in rig.joints:
            raise ValueError(f"constraint {c.get('id')}: unknown pole joint")
        if c.get('pole_object') and c['pole_object'] not in objects:
            raise ValueError(f"constraint {c.get('id')}: unknown pole object")
        if c.get('pole_joint') and c.get('pole_object'):
            raise ValueError('Choose pole_joint or pole_object, not both')
        if kind in ('root_position','clearance','aim') and (c.get('pole_joint') or c.get('pole_object') or c.get('blend_space','joint')!='joint' or 'approach_offset' in c):
            raise ValueError('Pole frames and effector approaches apply only to limb grip/position contacts')
        if 'approach_offset' in c and c.get('blend_space','joint')!='effector':
            raise ValueError('approach_offset requires blend_space=effector')
        if kind == 'aim':
            joint = c.get('joint')
            if joint not in rig.joints:
                raise ValueError(f"aim {c.get('id')}: choose a measured joint")
            if any(key in c for key in ('chain', 'quaternion', 'effector_offset', 'pole', 'max_root_adjustment')):
                raise ValueError('aim rotates joint aim_axis toward a point; limb, grip and body-translation controls do not apply')
            for key, default in (('aim_axis', (0, 0, -1)), ('up_axis', (0, 1, 0))):
                axis = c.get(key, default)
                if (not isinstance(axis, (tuple, list)) or len(axis) != 3 or
                        any(type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1e6 for x in axis) or K.vlen(axis) < 1e-8):
                    raise ValueError(f'aim {key} needs three finite components and a nonzero length')
            if K.vlen(K.vcross(K.vnorm(c.get('aim_axis', (0, 0, -1))), K.vnorm(c.get('up_axis', (0, 1, 0))))) < 1e-6:
                raise ValueError('aim_axis and up_axis must not be parallel')
            limit = c.get('max_angle_deg', 180.)
            if type(limit) not in (int, float) or not math.isfinite(limit) or not 0 <= limit <= 180:
                raise ValueError('aim max_angle_deg must be finite within 0..180')
            reach = c.get('local_range')
            if reach is not None and (not isinstance(reach, dict) or set(reach) != {'turn', 'nod_down', 'nod_up'} or any(
                    type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 180 for v in reach.values())):
                raise ValueError('aim local_range is {turn, nod_down, nod_up} in degrees, 0..180')
            related = c.get('target_joint') or objects.get(c.get('target_object'), {}).get('parent_joint')
            while related:
                if related not in rig.joints:
                    raise ValueError('aim target has an unknown parent_joint')
                if related == joint:
                    raise ValueError('aim target must not be attached to the aimed joint or its descendants')
                related = rig.parent(related)
        if kind == 'root_position':
            if c.get('joint') not in rig.joints:
                raise ValueError(f"root_position {c.get('id')}: choose a measured joint")
            if c.get('chain') or c.get('quaternion'):
                raise ValueError('root_position translates the body; use joint and effector_offset, without chain/quaternion')
            obj = objects.get(c.get('target_object'), {})
            if c.get('target_joint') or obj.get('parent_joint'):
                raise ValueError('root_position needs an external world target; translating a rig cannot reach its own attached target')
        if (
            c.get("kind") == "clearance"
            and c.get("joint") not in rig.joints
            and not c.get("target_object")
        ):
            raise ValueError("clearance needs a measured joint or target_object")
    for name, obj in objects.items():
        if obj.get("parent_joint") and obj["parent_joint"] not in rig.joints:
            raise ValueError(f"object {name}: unknown parent_joint")


def solve_contacts(rig, prog, local, root_offsets):
    F = prog.frames
    constraints = sorted(prog.constraints, key=lambda c: (c.get("priority", 0), c.get("id", "")))
    validate_constraints(rig, prog.objects, constraints)
    tracks=prepare_tracks(prog.objects,loop=getattr(prog,'loop',False))
    reports = {
        i: {
            "id": c.get("id", f"constraint_{i}"),
            "kind": c.get("kind", "grip"),
            "max_error": 0.0,
            "max_orientation_error_deg": 0.0,
            "failed_frames": [],
            "unreachable_frames": [],
            "tolerance": c.get("tolerance", 0.02),
            "priority": c.get("priority", 0),
            "full_strength_frames": 0,
            "transition_frames": 0,
            "max_transition_target_distance": 0.,
        }
        for i, c in enumerate(constraints)
    }
    all_pos, all_rot = [], []
    previous_axes = {}
    previous_poles = {}
    previous_pole_angles = {}
    previous_support_rotations = {}
    for f in range(F):
        wp, wq = {}, {}

        def fk():
            for j in rig.order:
                par = rig.parent(j)
                wq[j] = K.qmul(wq[par], local[f][j]) if par else local[f][j]
                wp[j] = (
                    K.vadd(wp[par], K.qrot(wq[par], K.vsub(rig.pivot(j), rig.pivot(par))))
                    if par
                    else K.vadd(rig.pivot(j), root_offsets[f])
                )

        fk()
        baseline_pos, baseline_rot = wp.copy(), wq.copy()
        baseline_root = root_offsets[f]
        baseline_local=local[f].copy()
        frame_poles = {}
        frame_pole_angles = {}

        def target(c):
            if c.get("target_object"):
                obj = prog.objects[c["target_object"]]
                p, q = tracks[c['target_object']].sample(f, prog.fps)
                par = obj.get("parent_joint")
                if par:
                    p, q = K.vadd(wp[par], K.qrot(wq[par], p)), K.qmul(wq[par], q)
            elif c.get("target_joint"):
                p, q = wp[c["target_joint"]], wq[c["target_joint"]]
            else:
                p, q = (0, 0, 0), K.IDENTITY
            p = K.vadd(p, K.qrot(q, c.get("offset", (0, 0, 0))))
            q = K.qmul(q, K.qnorm(c.get("quaternion", K.IDENTITY)))
            return p, q

        def effector_path(c, chain, fade):
            eff=chain['effector'];offset=c.get('effector_offset',chain.get('effector_offset',(0,0,0)))
            initial=K.vadd(K.vadd(baseline_pos[eff],K.qrot(baseline_rot[eff],offset)),K.vsub(root_offsets[f],baseline_root))
            p,q=target(c)
            frame_q=K.qmul(q,K.qconj(K.qnorm(c.get('quaternion',K.IDENTITY))))
            amount=fade*c.get('weight',1.)
            p=K.vlerp(initial,p,amount)
            # A smooth normal/sideways approach that vanishes at both endpoints.
            bow=16*fade*fade*(1-fade)*(1-fade)*c.get('weight',1.)
            p=K.vadd(p,K.vscale(K.qrot(frame_q,c.get('approach_offset',(0,0,0))),bow))
            desired=K.qslerp(baseline_rot[eff],q,amount) if c.get('kind','grip')=='grip' else baseline_rot[eff]
            return p,desired

        active = [(i, c) for i, c in enumerate(constraints) if c["start"] <= f <= c["end"]]
        body_cap = min((c.get('max_root_adjustment', .5) for _, c in active
                        if c.get('kind') == 'root_position' and c.get('weight',1.)>1e-10
                        and contact_fade(c,f,prog.fps)>1e-10), default=0.)
        for _ in range(6):
            for i, c in active:
                if c.get("kind") == "clearance" or c.get('weight',1.)<=1e-10:
                    continue
                fade=contact_fade(c,f,prog.fps)
                if fade<=1e-10:
                    continue
                if c.get('kind') == 'root_position':
                    joint = c['joint']
                    offset = c.get('effector_offset', (0,0,0))
                    initial = K.vadd(baseline_pos[joint], K.qrot(baseline_rot[joint], offset))
                    desired = K.vlerp(initial, target(c)[0], fade*c.get('weight',1.))
                    actual = K.vadd(wp[joint], K.qrot(wq[joint], offset))
                    adjustment = K.vsub(K.vadd(root_offsets[f], position_delta(c, desired, actual)), baseline_root)
                    length = K.vlen(adjustment)
                    if length > body_cap:
                        adjustment = K.vscale(adjustment, body_cap/length)
                    root_offsets[f] = K.vadd(baseline_root, adjustment)
                    fk()
                    continue
                if c.get('kind') == 'aim':
                    joint = c['joint']
                    parent = rig.parent(joint)
                    parent_q = wq[parent] if parent else K.IDENTITY
                    # Every projection starts from the authored local pose.
                    # Repeated coupling iterations must not compound a fade or
                    # bypass the authored angle cap as the parent moves.
                    source_world = K.qmul(parent_q, baseline_local[joint])
                    desired, _, _ = aim_rotation(source_world, K.vsub(target(c)[0], wp[joint]), c)
                    desired = clamp_local_range(desired, parent_q, c)
                    solution = K.qmul(K.qconj(parent_q), desired)
                    local[f][joint] = K.qslerp(baseline_local[joint], solution, fade*c.get('weight', 1.))
                    fk()
                    continue
                chain = rig.chains[c["chain"]]
                eff = chain["effector"]
                contact_offset = c.get("effector_offset", chain.get("effector_offset", (0, 0, 0)))
                p, q = target(c)
                desired_q = q if c.get("kind", "grip") == "grip" else baseline_rot[eff]
                weight = c.get("weight", 1.0)
                initial_contact = K.vadd(
                    baseline_pos[eff],
                    K.qrot(baseline_rot[eff], contact_offset),
                )
                p = K.vlerp(initial_contact, p, weight)
                desired_q = K.qslerp(baseline_rot[eff], desired_q, weight)
                task_blend=c.get('blend_space','joint')=='effector'
                joint_blend=fade
                if task_blend:
                    p,desired_q=effector_path(c,chain,fade)
                    joint_blend=1.
                if len(chain["joints"]) == 1:
                    # A rigid limb can aim its tip; it cannot independently orient
                    # a wrist or change its length. Preserve target twist, then
                    # prioritize position and report the remaining orientation error.
                    direction = K.vsub(p, wp[eff])
                    desired_q = K.qmul(K.q_from_to(K.qrot(desired_q, contact_offset), direction), desired_q)
                    if c.get('support_vertices'):
                        from .rigid_support import support_twist
                        previous=previous_support_rotations.get(i)
                        desired_q,_ = support_twist(desired_q,contact_offset,c['support_vertices'],direction,
                            previous[1] if previous and previous[0]==f-1 else None)
                    parent = rig.parent(eff)
                    solution=K.qmul(K.qconj(wq[parent] if parent else K.IDENTITY), desired_q)
                    local[f][eff] = K.qslerp(baseline_local[eff],solution,joint_blend)
                    fk()
                    continue
                upper, lower = chain["joints"]
                p = K.vsub(p, K.qrot(desired_q, contact_offset))
                parent = rig.parent(upper)
                parent_q = wq[parent] if parent else K.IDENTITY
                l1, l2 = chain["lengths"]
                pole = tuple(c.get("pole", chain["pole"]))
                if c.get('pole_joint'):
                    pole=K.qrot(wq[c['pole_joint']],pole)
                elif c.get('pole_object'):
                    obj=prog.objects[c['pole_object']];_,pole_q=tracks[c['pole_object']].sample(f,prog.fps)
                    if obj.get('parent_joint'):pole_q=K.qmul(wq[obj['parent_joint']],pole_q)
                    pole=K.qrot(pole_q,pole)
                bend_hint = (1., 0., 0.)
                if c.get('preserve_bend') or task_blend:
                    # Keep the source knee plane when fitting a planted foot.
                    # A fixed world pole can flip a turning character's knees.
                    prior = previous_poles.get(i)
                    source_pole, frame_poles[i] = pose_bend_pole(rig, chain, baseline_pos, baseline_rot,
                        prior[1] if prior and prior[0] == f-1 else None)
                    if c.get('preserve_bend'):
                        pole=source_pole
                    else:
                        previous=previous_pole_angles.get(i)
                        pole,frame_pole_angles[i]=blend_bend_pole(source_pole,pole,K.vsub(p,wp[upper]),fade*weight,
                            previous[1] if previous and previous[0]==f-1 else None)
                    bend_hint = K.qrot(baseline_rot[upper], (1., 0., 0.))
                rest1 = K.vnorm(K.vsub(rig.pivot(lower), rig.pivot(upper)))
                rest2 = K.vnorm(K.vsub(rig.pivot(eff), rig.pivot(lower)))
                prior = previous_axes.get(i)
                qu, ql, _ = K.two_bone_ik(
                    wp[upper], p, l1, l2, pole, rest_dir=rest1, hinge_sign=0,
                    bend_hint_world=bend_hint,
                    orientation_hint_world=prior[1] if prior and prior[0] == f - 1 else None,
                )
                ql = K.qmul(ql, K.q_from_to(rest2, rest1))
                if c.get('preserve_bend') or task_blend:
                    # IK chooses segment directions. Retain the authored twist;
                    # replacing it with a bend-plane frame can pop when a small
                    # contact correction first activates or finishes.
                    qu = K.qmul(K.q_from_to(K.qrot(baseline_rot[upper], rest1), K.qrot(qu, rest1)), baseline_rot[upper])
                    ql = K.qmul(K.q_from_to(K.qrot(baseline_rot[lower], rest2), K.qrot(ql, rest2)), baseline_rot[lower])
                local[f][upper] = K.qslerp(baseline_local[upper], K.qmul(K.qconj(parent_q), qu), joint_blend)
                local[f][lower] = K.qslerp(baseline_local[lower], K.qmul(K.qconj(qu), ql), joint_blend)
                fk()
                if c.get("kind", "grip") == "grip" or c.get('preserve_orientation') or K.vlen(contact_offset)>1e-10:
                    # A nonzero contact offset was subtracted using desired_q.
                    # Letting the wrist inherit the new forearm rotation would
                    # move that point away from the solved target again.
                    local[f][eff] = K.qslerp(
                        baseline_local[eff], K.qmul(K.qconj(wq[lower]), desired_q), joint_blend
                    )
                    fk()
        for i, c in active:
            r = reports[i]
            if c.get('weight',1.)<=1e-10:
                r['disabled']=True
                continue
            support_failure = False
            if c.get('kind') == 'aim':
                joint = c['joint']
                direction = K.vsub(target(c)[0], wp[joint])
                parent = rig.parent(joint)
                source_world = K.qmul(wq[parent] if parent else K.IDENTITY, baseline_local[joint])
                desired, requested, degenerate = aim_rotation(source_world, direction, c)
                desired = clamp_local_range(desired, wq[parent] if parent else K.IDENTITY, c)
                r['max_requested_angle_deg'] = max(r.get('max_requested_angle_deg', 0.), requested)
                r['max_applied_angle_deg'] = max(r.get('max_applied_angle_deg', 0.), K.q_angle_deg(local[f][joint], baseline_local[joint]))
                r['angle_limit_deg'] = c.get('max_angle_deg', 180.)
                error = direction_angle(K.qrot(wq[joint], c.get('aim_axis', (0, 0, -1))), direction)
                fade = contact_fade(c, f, prog.fps)
                expected = K.qslerp(source_world, desired, fade*c.get('weight', 1.))
                r['max_blend_error_deg'] = max(r.get('max_blend_error_deg', 0.), K.q_angle_deg(expected, wq[joint]))
                if fade < 1.-1e-8:
                    r['transition_frames'] += 1
                    r['max_transition_angle_error_deg'] = max(r.get('max_transition_angle_error_deg', 0.), error)
                    continue
                r['full_strength_frames'] += 1
                r['max_orientation_error_deg'] = max(r['max_orientation_error_deg'], error)
                if degenerate:
                    r.setdefault('degenerate_frames', []).append(f)
                if requested > c.get('max_angle_deg', 180.) + 1e-7 or degenerate:
                    r['unreachable_frames'].append(f)
                if error > c.get('orientation_tolerance_deg', 2.):
                    r['failed_frames'].append(f)
                continue
            if c.get("kind") == "clearance":
                p = (
                    target(c)[0]
                    if c.get("target_object")
                    else K.vadd(wp[c["joint"]], K.qrot(wq[c["joint"]], c.get("offset", (0, 0, 0))))
                )
                error = max(0, c.get("min_y", 0) - p[1])
                angle = 0
            elif c.get('kind') == 'root_position':
                point = K.vadd(wp[c['joint']], K.qrot(wq[c['joint']], c.get('effector_offset',(0,0,0))))
                target_point = target(c)[0]
                error, angle = K.vlen(position_delta(c, point, target_point)), 0
                if 'position_axes' in c:
                    r['position_axes'] = list(c['position_axes'])
                    r['position_space'] = 'canonical_world'
                    # Expose the complete gap without treating deliberately free
                    # axes as a failed contact or silently steering them.
                    r['max_unmasked_target_distance'] = max(r.get('max_unmasked_target_distance', 0.), K.vdist(point, target_point))
                movement = K.vdist(root_offsets[f], baseline_root)
                r['max_root_adjustment'] = max(r.get('max_root_adjustment',0.), movement)
                r['root_adjustment_limit'] = c.get('max_root_adjustment',.5)
                r['root_adjustment_scope'] = 'Shared contact-stage XYZ translation measured after foot-support root fitting'
                if contact_fade(c,f,prog.fps)<1.-1e-8:
                    r['transition_frames'] += 1
                    r['max_transition_target_distance'] = max(r['max_transition_target_distance'], error)
                    continue
            else:
                chain = rig.chains[c["chain"]]
                eff = chain["effector"]
                contact_offset = c.get("effector_offset", chain.get("effector_offset", (0, 0, 0)))
                p, q = target(c)
                actual = K.vadd(wp[eff], K.qrot(wq[eff], contact_offset))
                error = K.vdist(actual, p)
                angle = K.q_angle_deg(wq[eff], q) if c.get("kind", "grip") == "grip" else 0
                if c.get('source')=='foot_lock':
                    r['max_pose_adjustment_deg']=max(r.get('max_pose_adjustment_deg',0.),
                        K.q_angle_deg(wq[eff],baseline_rot[eff]))
                if contact_fade(c,f,prog.fps)<1.-1e-8:
                    r['transition_frames']+=1
                    r['max_transition_target_distance']=max(r['max_transition_target_distance'],error)
                    if c.get('blend_space','joint')=='effector':
                        r['blend_space']='effector'
                        path=effector_path(c,chain,contact_fade(c,f,prog.fps))[0]
                        r['max_transition_path_error']=max(r.get('max_transition_path_error',0.),K.vdist(actual,path))
                    continue
                if c.get('support_vertices'):
                    low=min(K.vadd(wp[eff],K.qrot(wq[eff],v))[1] for v in c['support_vertices'])
                    penetration=max(0.,p[1]-low)
                    r['max_support_penetration']=max(r.get('max_support_penetration',0.),penetration)
                    support_failure=penetration>r['tolerance']
                rigid = len(chain["joints"]) == 1
                contact_q=q if c.get('kind','grip')=='grip' else wq[eff]
                reach = K.vdist(wp[chain["joints"][0]], p if rigid else K.vsub(p, K.qrot(contact_q, contact_offset)))
                lengths = [K.vlen(contact_offset)] if rigid else chain["lengths"]
                min_reach = lengths[0] if rigid else abs(lengths[0] - lengths[1])
                if (
                    reach > sum(lengths) + r["tolerance"]
                    or reach < min_reach - r["tolerance"]
                ):
                    r["unreachable_frames"].append(f)
            r['full_strength_frames']+=1
            r["max_error"] = max(r["max_error"], error)
            r["max_orientation_error_deg"] = max(r["max_orientation_error_deg"], angle)
            if error > r["tolerance"] or angle > c.get("orientation_tolerance_deg", 2) or support_failure:
                r["failed_frames"].append(f)
        all_pos.append(wp.copy())
        all_rot.append(wq.copy())
        # Update only after all coupled projections, never from an intermediate
        # solver iteration. Reset across inactive windows instead of leaking pose.
        for i, c in active:
            if c.get('kind') not in ('clearance','root_position','aim') and c.get('weight',1.)>1e-10:
                chain = rig.chains[c['chain']]
                if len(chain['joints']) == 2:
                    previous_axes[i] = (f, K.qrot(wq[chain['joints'][0]], (1, 0, 0)))
                    if i in frame_poles:
                        previous_poles[i] = (f, frame_poles[i])
                    if i in frame_pole_angles:
                        previous_pole_angles[i] = (f, frame_pole_angles[i])
                elif c.get('support_vertices'):
                    previous_support_rotations[i]=(f,wq[chain['effector']])
    for r in reports.values():
        r["status"] = "failed" if r["failed_frames"] else "passed"
        if not r['full_strength_frames']:r['status']='transition_only'
        if r.get('disabled'):r['status']='disabled'
        r['scope']=('Aim residuals are angular and cover full-strength frames; limits, singular targets and transition residuals remain explicit. No collision or artistic acceptance.'
                    if r['kind'] == 'aim' else 'Contact residuals cover full-strength frames; acquisition/release require visual review')
        for key in ("failed_frames", "unreachable_frames"):
            r[key + "_count"] = len(r[key])
            r[key] = r[key][:24]
        if 'degenerate_frames' in r:
            r['degenerate_frames_count'] = len(r['degenerate_frames'])
            r['degenerate_frames'] = r['degenerate_frames'][:24]
    return all_pos, all_rot, list(reports.values())
