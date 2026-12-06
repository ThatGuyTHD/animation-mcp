"""Automatic steps: a planted foot that moves to a new spot lifts on an arc.

Body controls key whole poses, so a foot given a new floor placement between two
body beats would otherwise be interpolated along, or through, the floor. Once
every beat is keyed, the stepping leg is solved at every frame of the swing
against the body pose the engine will sample there, so the sole leaves its
footprint (rolling off the toe if the heel was up), travels on an arc and lands
on the new placement. When both feet move between the same two poses they step
one after the other: the foot nearer the direction of travel first, while the
other stays planted. Planted spans are also checked frame by frame, so a blocky
shin never sinks through the floor between poses. Rigid R6 legs cannot bend to
lift a foot and are left as keyed.
"""

from __future__ import annotations

import math
from typing import Any

from . import kinematics as K
from .curves import Curve
from .geometry import world_transforms
from .schemas import FKKey, LockTask

SHUFFLE = 0.12  # studs; shorter adjustments slide instead of stepping
ROLL_OFF = 0.3  # fraction of the swing over which a raised heel settles flat
SPREAD = 6  # frames over which an automatic heel lift on a planted foot rises and settles
STEP_GRAZE = 0.05  # studs a stepping straight leg's corner may brush the floor (a block tilting off vertical dips its edge)
SLIDE_GRAZE = 0.05  # studs a sliding straight leg's corner may brush the floor between poses
STEP_CLEAR = 0.06  # studs a lifted straight-leg step must clear the floor by, or it slides instead
FLOAT = 0.15  # studs a planted straight leg's foot may hang above the floor between poses before it warns
STEP_LEAD = 0.75  # of the step's length a lifting straight leg may lead its foot's way at mid-step
SWING_RATE = 4.0  # degrees a stepping straight leg's lifting swing may change per frame


def step_lift(distance: float, requested: Any = None) -> float:
    """Arc height for a step of ``distance`` studs: the author's ``lift``, or a
    height that grows with the stride (small adjustments slide)."""
    if requested is not None:
        return float(requested)
    return 0.0 if distance < SHUFFLE else min(0.45, max(0.12, 0.3 * distance))


def _smooth(u: float) -> float:
    return u * u * (3 - 2 * u)


def _centre(rig, limb, placement):
    """World centre of the sole for a placement, raised when it stands on its toe."""
    from .body_pose import _foot_rotation, _sole, toe_offset

    heel = placement.get("heel_up", 0.0)
    if heel <= 0:
        return tuple(placement["point"])
    edge = K.qrot(_foot_rotation(placement["turn"], heel), K.vsub(toe_offset(rig, limb), _sole(rig, limb)))
    return K.vsub(tuple(placement["toe"]), edge)


def _flat_centre(rig, limb, placement):
    """Floor point under the sole's centre, also for a placement rolled onto its toe."""
    from .body_pose import _foot_rotation, _sole, toe_offset

    point = tuple(placement["point"])
    if placement.get("heel_up", 0.0) > 0:
        edge = K.qrot(_foot_rotation(placement["turn"], 0.0), K.vsub(toe_offset(rig, limb), _sole(rig, limb)))
        point = K.vsub(point, (edge[0], 0.0, edge[2]))
    return point


def _contact(rig, limb, centre, turn, heel):
    """The point _solve_leg aims at: the sole centre when flat, the toe edge when rolled."""
    from .body_pose import _foot_rotation, _sole, toe_offset

    if heel <= 0:
        return centre
    return K.vadd(centre, K.qrot(_foot_rotation(turn, heel), K.vsub(toe_offset(rig, limb), _sole(rig, limb))))


def _toe_target(rig, limb, toe, turn, heel):
    """The point _solve_leg aims at for a foot pinned at its toe edge."""
    from .body_pose import _foot_rotation, _sole, toe_offset

    if heel > 0:
        return toe
    edge = K.qrot(_foot_rotation(turn, 0.0), K.vsub(toe_offset(rig, limb), _sole(rig, limb)))
    return K.vsub(toe, edge)


def add_steps(plan, rig, prog, beat_meta, foot_track, plant_locks=(), bodies=None) -> None:
    """Key every automatic step, stagger feet that move together, keep planted
    shins above the floor between poses, and shape take-offs and landings."""
    from .body_pose import SHIN_CLEARANCE, _clear_shin, _lowest_corner, _solve_leg, anatomy

    a = anatomy(rig)
    specs = {b.id: (bodies or {}).get(b.id, b.body or {}) for b in plan.beats}
    transitions: dict[tuple[str, str], list] = {}
    flights = []
    rigid_spans = []  # straight legs planted at two consecutive poses
    for key, track in foot_track.items():
        limb = a.limbs.get(key)
        if limb is not None and limb.rigid:
            # Every pair of poses: planted, taking off or landing, a swinging straight leg can dip.
            # (Two unplanted ends are authored leg keys or a jump in the air: left as keyed.)
            rigid_spans.extend((key, limb, b1, p1, b2, p2) for (b1, p1), (b2, p2) in zip(track, track[1:])
                               if p1 is not None or p2 is not None)
        if limb is None or limb.rigid:
            continue
        for (b1, p1), (b2, p2) in zip(track, track[1:]):
            if p1 is not None and p2 is not None and K.vdist(p1["toe"], p2["toe"]) >= 0.02:
                transitions.setdefault((b1, b2), []).append((key, limb, p1, p2))
            elif (p1 is None) != (p2 is None) and _aimed(specs[b1 if p1 is None else b2].get(key)):
                flights.append((key, limb, b1, p1, b2, p2))
    if not transitions and not flights and not plant_locks and not rigid_spans:
        return
    rot_keys: dict[str, list] = {}
    pos_keys = []
    for k in prog.fk_keys:
        if k.quat is not None:
            rot_keys.setdefault(k.joint, []).append((k.frame, tuple(k.quat), k.ease, k.overshoot))
        if k.pos is not None:
            pos_keys.append((k.frame, tuple(k.pos), k.ease, k.overshoot))
    curves = {j: Curve(keys, rotation=True, loop=prog.loop) for j, keys in rot_keys.items()}
    root = Curve(pos_keys, loop=prog.loop)
    keyed = {(k.joint, k.frame) for k in prog.fk_keys if k.quat is not None}
    paused = {f for start, end in prog.pauses for f in range(start, end + 1)}
    added: list[FKKey] = []
    plant_spans = list(plant_locks)
    heel_at: dict[tuple[str, int], float] = {}  # heel the clearance pass keyed on a planted foot

    torso_at: dict[int, K.Quat] = {}  # straight-leg spans: the torso turned, leaned and tilted apart

    def body_at(f):
        pose = {j: curves[j].sample(f) if j in curves else K.IDENTITY for j in rig.order}
        if f in torso_at:
            pose[rig.root_joint] = torso_at[f]
        return (pose, *world_transforms(rig, pose, root.sample(f)))

    def key_leg(limb, f, solved):
        for j in (*limb.joints, limb.effector):
            if j in solved:
                added.append(FKKey(joint=j, frame=f, quat=solved[j], ease="spline", overshoot=0.0))
                keyed.add((j, f))

    def free(limb, f):
        return f not in paused and not any((j, f) in keyed for j in (*limb.joints, limb.effector))

    def locked(limb, f0, f1):
        return any(lk.chain == limb.chain and lk.start <= f1 and lk.end >= f0 for lk in prog.locks)

    def knee_plane(limb, pos, turn):
        """The knee direction a foot lock keeps (the animated knee plane), in the
        turned foot frame _solve_leg expects for an explicit pole."""
        hip, knee, ankle = pos[limb.joints[0]], pos[limb.joints[1]], pos[limb.effector]
        axis = K.vnorm(K.vsub(ankle, hip))
        bent = K.vsub(K.vsub(knee, hip), K.vscale(axis, K.vdot(K.vsub(knee, hip), axis)))
        if K.vlen(bent) < 1e-3:
            return {}
        return {"pole": list(K.qrot(K.q_axis_angle((0, 1, 0), math.radians(turn)), K.vnorm(bent)))}

    def hold(key, limb, placement, start, end, beat):
        """Keep a waiting foot planted while the other one steps."""
        from .body_pose import toe_offset

        lock = LockTask(chain=limb.chain, start=start, end=end, anchor=tuple(placement["toe"]),
                        effector_offset=tuple(toe_offset(rig, limb)),
                        orientation="free" if placement.get("heel_up", 0.0) > 0 else "flat", tolerance=0.02,
                        root_adjustment="vertical", max_root_adjustment=0.08)
        prog.locks.append(lock)
        prog.plants.append(dict(control=key, beat=beat, through=beat, frames=[start, end]))
        plant_spans.append((lock, limb, placement))

    # 1) Plan every step. Both feet moving between the same poses step one after
    # the other, the foot nearer the direction of travel first, so one foot is
    # always on the floor; the waiting foot is held where it stands.
    steps = []
    for (b1, b2), feet in transitions.items():
        f0, f1 = beat_meta[b1]["end"], beat_meta[b2]["frame"]
        plans = []
        for key, limb, p1, p2 in feet:
            spec = specs[b2].get(key) or {}
            origin, end = _flat_centre(rig, limb, p1), _flat_centre(rig, limb, p2)
            distance = math.hypot(end[0] - origin[0], end[2] - origin[2])
            plans.append(dict(key=key, limb=limb, p1=p1, p2=p2, spec=spec, origin=origin, end=end, b1=b1, b2=b2,
                              distance=distance, lift=step_lift(distance, spec.get("lift")), window=(f0, f1)))
        lifted = [p for p in plans if p["lift"] > 0]
        if len(lifted) == 2 and f1 - f0 >= 6:
            travel = K.vadd(K.vsub(lifted[0]["end"], lifted[0]["origin"]),
                            K.vsub(lifted[1]["end"], lifted[1]["origin"]))
            lead, trail = sorted(lifted, key=lambda p: -K.vdot(p["origin"], travel))
            mid = round((f0 + f1) / 2)
            lead["window"], trail["window"] = (f0, mid), (mid, f1)
            lead["order"], trail["order"] = "first", "second"
            if not locked(lead["limb"], mid, f1 - 1):
                hold(lead["key"], lead["limb"], lead["p2"], mid, f1 - 1, b2)
            if not locked(trail["limb"], f0 + 1, mid):
                hold(trail["key"], trail["limb"], trail["p1"], f0 + 1, mid, b1)
        steps.extend(plans)

    # 2) Planted spans: the lock pins the toe while the body moves, so find every
    # frame where the shin would dip, spread the heel lift that clears it so it
    # rises and settles gradually, and key the planted leg at every frame of that
    # span (the lock then keeps exactly this pitch about the toe).
    for lock, limb, placement in plant_spans:
        toe = tuple(placement["toe"])
        frames = [f for f in range(lock.start, lock.end + 1) if free(limb, f)]
        needed, base = {}, {}
        for f in frames:
            pose, pos, rot = body_at(f)
            # The pitch and turn the animation already has here (authored rolls,
            # pivots and key-pose heel lifts interpolate between keys), toe pinned.
            forward = K.qrot(rot[limb.effector], (0.0, 0.0, -1.0))
            turn = math.degrees(math.atan2(forward[0], -forward[2]))
            heel = max(0.0, math.degrees(math.asin(max(-1.0, min(1.0, -forward[1])))))
            base[f] = (turn, heel, knee_plane(limb, pos, turn))
            solved: dict[str, K.Quat] = {}
            target = _toe_target(rig, limb, toe, turn, heel)
            result = _solve_leg(rig, a, limb, base[f][2], pose, solved, pos, rot, target, turn, heel)
            if result.get("_shin_low") is not None and result["_shin_low"] < a.ground_y - SHIN_CLEARANCE:
                raised = _clear_shin(rig, a, limb, base[f][2], pose, solved, pos, rot, target, turn, heel, result)
                if raised is not None:
                    needed[f] = heel + raised["heel_lifted"]
        if not needed:
            continue
        for f in frames:
            turn, heel, pole = base[f]
            heel = max([heel] + [h * (1 - abs(g - f) / (SPREAD + 1)) for g, h in needed.items()
                                 if abs(g - f) <= SPREAD])
            pose, pos, rot = body_at(f)
            solved = {}
            _solve_leg(rig, a, limb, pole, pose, solved, pos, rot, _toe_target(rig, limb, toe, turn, heel), turn, heel)
            key_leg(limb, f, solved)
            heel_at[(limb.chain, f)] = heel
        lock.orientation = "free"

    # 3) Swings, solved at every frame against the body as the engine samples it.
    for p in steps:
        s0, s1 = p["window"]
        limb, p1, p2, lift = p["limb"], p["p1"], p["p2"], p["lift"]
        step = dict(control=p["key"], from_beat=p["b1"], to_beat=p["b2"], frames=[s0, s1], lift=round(lift, 3),
                    distance=round(p["distance"], 3))
        if "order" in p:
            step["order"] = p["order"]
        explicit = s1 - s0 >= 2 and locked(limb, s0 + 1, s1 - 1)
        if lift <= 0 or explicit or s1 - s0 < 3:
            step["note"] = ("slides (lift 0)" if lift <= 0 else "an explicit foot lock owns this span"
                            if explicit else f"too fast to lift ({s1 - s0} frames); allow at least 3")
            prog.steps.append(step)
            continue
        heel0 = heel_at.get((limb.chain, s0), p1.get("heel_up", 0.0))
        start = _centre(rig, limb, dict(p1, heel_up=heel0)) if heel0 > 0 else _flat_centre(rig, limb, p1)
        knee = {k: p["spec"][k] for k in ("knee", "pole") if k in p["spec"]}
        for f in range(s0 + 1, s1):
            if not free(limb, f):
                continue
            u = (f - s0) / (s1 - s0)
            s = _smooth(u)
            # Height follows a sine, the stride eases in and out, and a raised heel
            # settles flat early in the swing: the foot rolls off its toe.
            ground = K.vlerp(start, p["end"], s)
            arc = math.sin(math.pi * u)
            centre = (ground[0], ground[1] * (1 - arc) + a.ground_y * arc + lift * arc, ground[2])
            heel = heel0 * max(0.0, 1.0 - u / ROLL_OFF)
            turn = p1["turn"] + (p2["turn"] - p1["turn"]) * s
            target = _contact(rig, limb, centre, turn, heel)
            pose, pos, rot = body_at(f)
            solved: dict[str, K.Quat] = {}
            result = _solve_leg(rig, a, limb, knee, pose, solved, pos, rot, target, turn, heel)
            if result.get("_shin_low") is not None and result["_shin_low"] < a.ground_y - SHIN_CLEARANCE:
                # A deeply bent swing leg (a step into a crouch) points the toe down
                # so the shin clears the floor; the foot touches down toe first.
                _clear_shin(rig, a, limb, knee, pose, solved, pos, rot, target, turn, heel, result)
            key_leg(limb, f, solved)
        prog.steps.append(step)

    # 4) Take-offs and landings: a planted foot leaving for an aimed spot in the air
    # first rises over its footprint, and a foot coming down from one arrives
    # over its new footprint before it descends, instead of skimming the floor.
    for key, limb, b1, p1, b2, p2 in flights:
        f0, f1 = beat_meta[b1]["end"], beat_meta[b2]["frame"]
        if f1 - f0 < 4 or locked(limb, f0 + 1, f1 - 1):
            continue
        take_off = p1 is not None
        placement, airborne = (p1, b2) if take_off else (p2, b1)
        footprint = _flat_centre(rig, limb, placement)
        _, pos, rot = body_at(f1 if take_off else f0)
        air = K.vadd(pos[limb.effector], K.qrot(rot[limb.effector], _sole_offset(rig, limb)))
        height = air[1] - a.ground_y
        if height < 0.2 or math.hypot(air[0] - footprint[0], air[2] - footprint[2]) < 0.3:
            continue  # low, or already straight up and down (a jump): nothing skims the floor
        travel = 0.15 if take_off else 0.85
        ground = K.vlerp(footprint, air, travel) if take_off else K.vlerp(air, footprint, travel)
        f = round(f0 + (0.3 if take_off else 0.7) * (f1 - f0))
        if not free(limb, f):
            continue
        spec = specs[airborne].get(key) or {}
        knee = {k: spec[k] for k in ("knee", "pole") if k in spec}
        pose, pos, rot = body_at(f)
        solved = {}
        _solve_leg(rig, a, limb, knee, pose, solved, pos, rot,
                   (ground[0], a.ground_y + max(0.1, 0.3 * height), ground[2]), placement["turn"])
        key_leg(limb, f, solved)
    # 5) Straight (rigid R6) legs planted at one or both ends of a span. Between the keys
    # the body and the leg rotations interpolate separately: a planted foot drifts (a
    # torso turning over it) and a leg swinging out while the body lowers (a stance
    # spreading into a lunge) dips its block into the floor. A planted straight leg points
    # at its spot at every frame, and where any straight leg would dip into the floor the
    # body rises just enough, eased over a few frames: straight legs can only carry the
    # hips over them, as a pair of compasses walks. Swinging a leg aside instead slides a
    # planted foot off its spot or drives the leg into the other one.
    from .body_pose import GIVE_SINK, _rigid_support_height

    first_rigid_key = len(added)

    # On straight legs the torso is the hips. Blended as one rotation, a torso that turns while
    # it leans rolls on the way (no key asks for it), tipping one hip up and the other down: a
    # foot floats, the other sinks. Between the poses its turn, lean and tilt move apart.
    torso = curves.get(rig.root_joint)
    legs_in: dict[tuple[int, int], set] = {}
    for key, limb, b1, _, b2, _ in rigid_spans:
        f0, f1 = beat_meta[b1]["end"], beat_meta[b2]["frame"]
        if not locked(limb, f0, f1):  # feet held by lock_feet are the author's: their torso too
            legs_in.setdefault((f0, f1), set()).add(key)
    for (f0, f1), feet in sorted(legs_in.items()):
        if torso is None or f1 - f0 < 2 or len(feet) < 2:
            continue  # only where both straight legs are managed between the poses
        q0, q1 = torso.sample(f0), torso.sample(f1)
        total = K.q_angle_deg(q0, q1)
        if total < 1.0:
            continue
        e0, e1 = _turn_lean_tilt(q0), _turn_lean_tilt(q1)
        delta = (math.remainder(e1[0] - e0[0], math.tau), e1[1] - e0[1], e1[2] - e0[2])
        apart = {}
        for f in range(f0 + 1, f1):
            q = torso.sample(f)
            u = K.q_angle_deg(q0, q) / total
            if u > 1.0 + 1e-3 or K.q_angle_deg(q, q1) > total + 1e-3:
                apart = {}
                break  # an eased overshoot or a swing off the way between the poses: keep the blend
            apart[f] = _from_turn_lean_tilt(*(e + d * u for e, d in zip(e0, delta)))
        if apart and max(K.q_angle_deg(apart[f], torso.sample(f)) for f in apart) > 0.5:
            torso_at.update(apart)
            for f, q in apart.items():
                added.append(FKKey(joint=rig.root_joint, frame=f, quat=K.qnorm(q), ease="spline", overshoot=0.0))
                keyed.add((rig.root_joint, f))

    sliding: dict[tuple[str, str], dict[str, tuple]] = {}  # both ends planted, the foot moving
    for key, limb, b1, p1, b2, p2 in rigid_spans:
        if p1 is not None and p2 is not None and K.vdist(tuple(p1["point"]), tuple(p2["point"])) > 0.05:
            sliding.setdefault((b1, b2), {})[key] = (p1, p2)
    # A foot the author moves to a new spot with a `lift` steps (to where its straight leg
    # can stand, when that differs): the leg swings the foot up its arc. Without one, and
    # wherever the solver chose the spots (a lower body spreading the stance, a pivot),
    # the foot slides. Two feet stepping together go one after the other, the foot nearer
    # the direction of travel first.
    lifted: dict[tuple[str, str], dict[str, dict]] = {}
    for (b1, b2), pair in sliding.items():
        f0, f1 = beat_meta[b1]["end"], beat_meta[b2]["frame"]
        stepping = []
        for key, (p1, p2) in pair.items():
            spec = specs[b2].get(key)
            if not isinstance(spec, dict) or "at" not in spec:
                continue  # the solver moved it (a lower body, a pivot): it slides
            distance = K.vdist(tuple(p1["point"]), tuple(p2["point"]))
            lift = float(spec.get("lift") or 0.0)
            if lift > 0:
                stepping.append(dict(key=key, p1=p1, p2=p2, lift=lift, distance=distance, window=(f0, f1)))
        if len(stepping) == 2 and f1 - f0 >= 6:
            travel = K.vadd(K.vsub(tuple(stepping[0]["p2"]["point"]), tuple(stepping[0]["p1"]["point"])),
                            K.vsub(tuple(stepping[1]["p2"]["point"]), tuple(stepping[1]["p1"]["point"])))
            lead, trail = sorted(stepping, key=lambda st: -K.vdot(tuple(st["p1"]["point"]), travel))
            mid = round((f0 + f1) / 2)
            lead["window"], trail["window"] = (f0, mid), (mid, f1)
            lead["order"], trail["order"] = "first", "second"
        for st in stepping:
            if st["window"][1] - st["window"][0] >= 3:  # quicker than that it slides
                lifted.setdefault((b1, b2), {})[st["key"]] = st
    def stance_turn(b1, b2, rigid=False):
        """How far (radians) the line between two feet sliding together turns between the poses
        (0 for one foot). With ``rigid``, only a stance that keeps its width (a pivot) counts."""
        pair = sliding.get((b1, b2), {})
        if "left_foot" not in pair or "right_foot" not in pair:
            return 0.0
        (l1, l2), (r1, r2) = pair["left_foot"], pair["right_foot"]
        v1 = K.vsub(tuple(r1["point"]), tuple(l1["point"]))
        v2 = K.vsub(tuple(r2["point"]), tuple(l2["point"]))
        w1, w2 = math.hypot(v1[0], v1[2]), math.hypot(v2[0], v2[2])
        pivot = abs(w2 - w1) <= 0.25 * max(w1, w2)  # turning without changing width
        if rigid and not pivot:
            return 0.0
        # A stance spreading or drawing in slides each foot straight (round an arc it would tip
        # the straight legs across their blocks); only feet that would close in on straight ways
        # (a stance pivoting as it spreads) turn round their midpoint as well.
        closest = min(math.hypot(*(v1[i] + (v2[i] - v1[i]) * u for i in (0, 2))) for u in (k / 10 for k in range(11)))
        if not pivot and closest >= 0.9 * min(w1, w2, 1.0):
            return 0.0
        return math.atan2(v1[0] * v2[2] - v1[2] * v2[0], v1[0] * v2[0] + v1[2] * v2[2])

    def pivot_pace(b1, b2, f0, f1):
        """For two feet pivoting together as the torso turns: each frame's share of the way, as
        far as the torso has turned (never back). None for a stance that does not turn."""
        phi = stance_turn(b1, b2, rigid=True)
        yaw0, yaw1 = (_turn_lean_tilt(body_at(f)[0][rig.root_joint])[0] for f in (f0, f1))
        turned = math.remainder(yaw1 - yaw0, math.tau)
        if abs(phi) < math.radians(5) or abs(turned) < math.radians(5):
            return None
        shares, most = {}, 0.0
        for f in range(f0, f1 + 1):
            now = math.remainder(_turn_lean_tilt(body_at(f)[0][rig.root_joint])[0] - yaw0, math.tau)
            most = max(most, min(1.0, max(0.0, now / turned)))
            shares[f] = most
        return lambda f: shares.get(f, 1.0)

    def slide_path(b1, b2, p1, p2):
        """The foot's way along the floor between its spots, as a function of progress: when
        both feet slide between the same poses they turn and spread together about their
        midpoint (a pivot keeps them apart on arcs, never closing in), otherwise a straight
        line."""
        a1, a2 = tuple(p1["point"]), tuple(p2["point"])
        pair = sliding.get((b1, b2), {})
        (l1, l2), (r1, r2) = pair.get("left_foot", (None, None)), pair.get("right_foot", (None, None))
        if l1 is None or r1 is None or not stance_turn(b1, b2):
            return lambda u: K.vlerp(a1, a2, u)
        m1 = K.vscale(K.vadd(tuple(l1["point"]), tuple(r1["point"])), 0.5)
        m2 = K.vscale(K.vadd(tuple(l2["point"]), tuple(r2["point"])), 0.5)
        v1, v2 = K.vsub(tuple(r1["point"]), tuple(l1["point"])), K.vsub(tuple(r2["point"]), tuple(l2["point"]))
        phi = math.atan2(v1[0] * v2[2] - v1[2] * v2[0], v1[0] * v2[0] + v1[2] * v2[2])
        o1, o2 = K.vsub(a1, m1), _yawed(K.vsub(a2, m2), -phi)

        def at(u):
            o = _yawed(K.vlerp(o1, o2, u), phi * u)
            m = K.vlerp(m1, m2, u)
            return (m[0] + o[0], a1[1] + (a2[1] - a1[1]) * u, m[2] + o[2])
        return at

    # Straight legs held over a point (a planted spot, the way a sliding or stepping foot
    # takes) -> (limb, point, turn, kick (direction, swing radians, room to the target) or
    # None, how far its corner may graze the floor), and straight legs left as keyed (a
    # kick lifting off or setting down).
    aimed: dict[int, dict[str, tuple]] = {}
    as_keyed: dict[int, dict[str, Any]] = {}
    swung: dict[int, dict[str, tuple]] = {}  # sliding legs left as keyed, swung out along the slide where they dip
    span_of: dict[int, tuple] = {}  # frame -> (f0, f1, b1, b2) of the span it lies in
    for key, limb, b1, p1, b2, p2 in rigid_spans:
        f0, f1 = beat_meta[b1]["end"], beat_meta[b2]["frame"]
        frames = [f for f in range(f0 + 1, f1) if free(limb, f)]
        if not frames or locked(limb, f0, f1):
            continue  # an explicit foot lock owns the span or one of its ends
        joint = limb.joints[0]
        distance = K.vdist(tuple(p1["point"]), tuple(p2["point"])) if p1 is not None and p2 is not None else 0.0
        for f in frames:
            span_of[f] = (f0, f1, b1, b2)
        step = lifted.get((b1, b2), {}).get(key)
        if step is not None:
            # The foot lifts along an arc to its new spot (held where it stands while the other
            # foot steps first, and on its new spot once down). The planted leg sets the body's
            # height (a straight leg is a strut), so the stepping leg gets its height its own
            # way: past the hip along the step (a front foot reaching further forward, a back
            # foot further back, a foot stepping out) it reaches a little further up its arc,
            # never past its spot. Under the hip, or stepping in toward the other leg, it
            # cannot lift without the other foot leaving the floor.
            s0, s1 = step["window"]
            a1, a2 = tuple(p1["point"]), tuple(p2["point"])
            t1, t2 = p1.get("turn", 0.0), p2.get("turn", 0.0)
            along = K.vnorm((a2[0] - a1[0], 0.0, a2[2] - a1[2]))
            # How much of the swing each frame gets: the step's arc, faded in as the foot
            # passes the hip along the step and nothing stepping in toward the other leg.
            share, at = {}, {}
            for f in frames:
                if s0 < f < s1:
                    u = (f - s0) / (s1 - s0)
                    point = K.vlerp(a1, a2, _smooth(u))
                    _, pos, rot = body_at(f)
                    out = K.qrot(rot[rig.root_joint], (limb.side, 0.0, 0.0))
                    inward = K.vdot(along, (out[0], 0.0, out[2])) < -0.5
                    ahead = K.vdot(K.vsub(point, pos[joint]), along)  # past the hip along the step
                    share[f] = 0.0 if inward or ahead <= 0 else math.sin(math.pi * u) * _smooth(min(1.0, ahead / 0.4))
                    # The kick leads the foot a little ahead of its way (most mid-step, none at
                    # either end), never past its spot: it lifts, it does not leap out and sink.
                    room = max(0.0, min(K.vdot(K.vsub(a2, point), along),
                                        STEP_LEAD * step["distance"] * math.sin(math.pi * u)))
                    at[f] = (point, t1 + (t2 - t1) * _smooth(u), pos[joint], room)
            # The swing (degrees past where the leg would stand on the way) that lifts the foot's
            # lowest corner by the asked height where the arc is fullest, at most 45 degrees.
            swing = 0.0
            fullest = max(share, key=share.get) if share else None
            if fullest is not None and share[fullest] > 0.05:
                point, turn, hip, room = at[fullest]
                for deg in range(1, 46):
                    world = _rigid_over(rig, limb, hip, point, turn, (along, math.radians(deg), room))
                    swing = deg / share[fullest]
                    if _lowest_corner(rig, joint, hip, world) - a.ground_y >= step["lift"]:
                        break
                swing = min(swing, 45.0)
            # Never past its spot, and a quick leg swing, not a snap: at most SWING_RATE degrees
            # more or less each frame.
            angle = {f: min(swing * share[f], math.degrees(_kick_room(rig, limb, hip, point, along, room)))
                     for f, (point, _, hip, room) in at.items()}
            order = sorted(angle)
            for seq in (order, order[::-1]):
                for prev, f in zip(seq, seq[1:]):
                    angle[f] = min(angle[f], angle[prev] + SWING_RATE)
            if order:
                angle[order[0]] = min(angle[order[0]], SWING_RATE)
                angle[order[-1]] = min(angle[order[-1]], SWING_RATE)
                for seq in (order, order[::-1]):
                    for prev, f in zip(seq, seq[1:]):
                        angle[f] = min(angle[f], angle[prev] + SWING_RATE)
            way, peak = {}, 0.0
            for f, (point, turn, hip, room) in at.items():
                kick = (along, math.radians(angle[f]), room) if angle[f] > 0.01 else None
                way[f] = (point, turn, kick, STEP_GRAZE)
                low = _lowest_corner(rig, joint, hip, _rigid_over(rig, limb, hip, point, turn, kick))
                peak = max(peak, (low or 0.0) - a.ground_y)
            entry = dict(control=key, from_beat=b1, to_beat=b2, frames=[s0, s1], lift=round(step["lift"], 3),
                         distance=round(step["distance"], 3))
            if "order" in step:
                entry["order"] = step["order"]
            if peak < max(STEP_CLEAR, 0.25 * step["lift"]):
                # The arc cannot clear the floor here: a foot brushing along it would drag further
                # than a plain slide, so it slides (declared) and says why.
                way = {f: (point, turn, None, SLIDE_GRAZE) for f, (point, turn, _, _) in at.items()}
                entry.update(lift=0.0, slide=True, asked_lift=round(step["lift"], 3), lifted=round(max(0.0, peak), 3),
                             note="a straight leg cannot lift this step (it would have to swing under the hip or in "
                                  "toward the other leg), so the foot slides to its spot")
                prog.warnings.append(
                    f"beat '{b2}' {key}: the straight R6 leg cannot lift this step, so it slides; a straight leg "
                    "lifts its foot only past the hip along the step (a front foot reaching further forward, a back "
                    "foot further back, a foot stepping out), not under the hip or in toward the other leg")
            elif peak < 0.9 * step["lift"]:
                entry["lifted"] = round(peak, 3)
                entry["slide"] = True  # it skims the floor near the hip: declared, not skating
                entry["note"] = (f"a straight leg lifts its foot only once it swings past the hip along the step: "
                                 f"{peak:.2f} of {step['lift']:g} studs; under the hip it skims the floor")
                if peak < 0.5 * step["lift"]:
                    prog.warnings.append(
                        f"beat '{b2}' {key}: the straight R6 leg lifts its foot {peak:.2f} of the {step['lift']:g} "
                        "studs asked; it can only lift past the hip along the step (forward of a forward step, out "
                        "from the body), not under the hip or in toward the other leg")
            for f in frames:
                if f in way:
                    aimed.setdefault(f, {})[key] = (limb, *way[f])
                else:
                    aimed.setdefault(f, {})[key] = (limb, a1 if f <= s0 else a2, t1 if f <= s0 else t2, None, 0.0)
            prog.steps.append(entry)
            continue
        if (p1 is None) != (p2 is None):
            # A straight leg cannot bend to pick its foot up: lifting into a kick or setting down
            # from one, the foot sweeps along the floor (declared, not skating).
            prog.steps.append(dict(control=key, from_beat=b1, to_beat=b2, frames=[f0, f1], lift=0.0, slide=True,
                                   distance=0.0, note="straight R6 leg sweeps its foot along the floor as it "
                                                      + ("lifts" if p2 is None else "sets down")))
            for f in frames:
                as_keyed.setdefault(f, {})[key] = limb
            continue
        if distance > 0.05:
            # A stance change or pivot: the straight leg slides to its new spot (declared), along
            # its own way (both feet arcing round together in a pivot), the leg over it.
            prog.steps.append(dict(control=key, from_beat=b1, to_beat=b2, frames=[f0, f1], lift=0.0, slide=True,
                                   distance=round(distance, 3),
                                   note="straight R6 leg slides to its new spot (stance change or pivot)"))
            # The foot slides along the floor on an even ease over the span, wherever the body is
            # (a strike's snap belongs to the body and the fist; inherited by the feet it skates
            # them most of the way in the last frame), the leg over it. Both feet sliding together
            # turn and spread about their midpoint (a pivot keeps the feet apart on arcs). Where
            # its block would dip into the floor (the body lowering faster than the stance
            # spreads) the leg reaches a little further along the slide, never past its spot,
            # instead of the body bobbing over it.
            path = slide_path(b1, b2, p1, p2)
            a2 = tuple(p2["point"])
            way = K.vnorm((a2[0] - p1["point"][0], 0.0, a2[2] - p1["point"][2]))
            t1, t2 = p1.get("turn", 0.0), p2.get("turn", 0.0)
            # A pivot turns the stance with the torso, so its feet keep the torso's pace (on
            # their own even ease they would turn ahead of the hips and cross the shins).
            pace = pivot_pace(b1, b2, f0, f1)
            own, reach = {}, {}
            for f in frames:
                _, pos, _ = body_at(f)
                u = pace(f) if pace else _smooth((f - f0) / (f1 - f0))
                own[f] = (path(u), t1 + (t2 - t1) * u)
                world = _rigid_over(rig, limb, pos[joint], *own[f])
                # Reaching ahead follows the way where it goes (round an arc, not across it), and
                # only out from under the hip: a stance drawing in as the body rises lets the body
                # rise, rather than rushing the feet home to scissor past each other.
                ahead = K.vsub(path(min(1.0, u + 0.1)), own[f][0])
                here = K.vnorm((ahead[0], 0.0, ahead[2])) if math.hypot(ahead[0], ahead[2]) > 1e-4 else way
                outward = K.vdot(here, (own[f][0][0] - pos[joint][0], 0.0, own[f][0][2] - pos[joint][2])) > 0
                room = max(0.0, K.vdot(K.vsub(a2, own[f][0]), here)) if outward else 0.0
                reach[f] = (min(_swing_clear(rig, a, limb, pos[joint], world, here, a.ground_y - SLIDE_GRAZE),
                                _kick_room(rig, limb, pos[joint], own[f][0], here, room)), here)
            # Reaching out quickly, not in a snap: at most SWING_RATE degrees more each frame.
            angle = {f: reach[f][0] for f in reach}
            order = sorted(angle)
            for seq in (order, order[::-1]):
                for prev, f in zip(seq, seq[1:]):
                    angle[f] = min(angle[f], angle[prev] + math.radians(SWING_RATE))
            for f in frames:
                swung.setdefault(f, {})[key] = (limb, reach[f][1], angle[f], own[f])
            continue
        # Planted: the straight leg stands over its spot at every frame (body and leg rotations
        # interpolate apart, so as keyed a torso turning over it would drift the foot). A spot
        # that moves a hair between the poses (a small pivot) eases there rather than snapping
        # at the key.
        a1, a2 = tuple(p1["point"]), tuple(p2["point"])
        t1, t2 = p1.get("turn", 0.0), p2.get("turn", 0.0)
        for f in frames:
            u = _smooth((f - f0) / (f1 - f0))
            aimed.setdefault(f, {})[key] = (limb, K.vlerp(a1, a2, u), t1 + (t2 - t1) * u, None, 0.0)

    def legs_at(f, pos, rot, shift):
        """Each straight leg's world rotation at frame ``f`` with the body moved by ``shift``,
        and how deep the lowest block corner of any of them sinks into the floor."""
        worlds, dip = {}, 0.0
        for key, (limb, point, turn, kick, graze) in aimed.get(f, {}).items():
            hip = K.vadd(pos[limb.joints[0]], shift)
            worlds[key] = (limb, _rigid_over(rig, limb, hip, point, turn, kick), graze)
        for key, limb in as_keyed.get(f, {}).items():
            worlds[key] = (limb, rot[limb.joints[0]], 0.0)
        for key, (limb, way, angle, own) in swung.get(f, {}).items():
            axis = K.vnorm(K.vcross((0.0, -1.0, 0.0), way))
            world = _rigid_over(rig, limb, K.vadd(pos[limb.joints[0]], shift), *own)
            worlds[key] = (limb, K.qnorm(K.qmul(K.q_axis_angle(axis, angle), world)), SLIDE_GRAZE)
        for limb, world, graze in worlds.values():
            joint = limb.joints[0]
            low = _lowest_corner(rig, joint, K.vadd(pos[joint], shift), world)
            if low is not None:
                dip = max(dip, a.ground_y - graze - low)
        return worlds, dip

    def standing(f):
        """Both straight legs' floor points at frame ``f`` when both stand on the floor (planted
        or sliding), else None (a step, a kick lifting off)."""
        legs = aimed.get(f, {})
        if len(legs) != 2 or as_keyed.get(f) or swung.get(f) or any(
                kick is not None or graze for _, _, _, kick, graze in legs.values()):
            return None
        return [(key, limb, (point[0], a.ground_y, point[2]), turn) for key, (limb, point, turn, _, _) in legs.items()]

    spans: dict[tuple, list[int]] = {}
    for f, span in span_of.items():
        spans.setdefault(span, []).append(f)
    shifts: dict[int, K.Vec3] = {}
    floats: dict[tuple, dict[str, float]] = {}
    for (f0, f1, b1, b2), frames in sorted(spans.items()):
        frames.sort()
        floor = [standing(f) for f in frames]
        if all(legs is not None for legs in floor):
            # Both straight legs hold their spots the whole way: at every frame the body rises or
            # settles, as a key pose places it, to the height where both feet stand on them. A
            # torso turning over them swings the hips nearer one spot and further from the other;
            # moving the body sideways as well finds stranger answers (a leg tipped onto its
            # corner) than letting the low foot rest a hair into the floor.
            moved = {}
            for f, legs in zip(frames, floor):
                pose, pos, rot = body_at(f)
                at = root.sample(f)
                solved, _ = _rigid_support_height(rig, a, legs, pose, at, max_shift=0.0)
                shift = K.vsub(solved, at)
                # Where the two feet cannot both reach, the low one rests at most GIVE_SINK into the
                # floor and the other hovers the rest (as a key pose under a small tilt does).
                _, dip = legs_at(f, pos, rot, shift)
                if dip > GIVE_SINK:
                    shift = (shift[0], shift[1] + dip - GIVE_SINK, shift[2])
                moved[f] = shift
            rise = max(abs(v[1]) for v in moved.values())
            shift = max(math.hypot(v[0], v[2]) for v in moved.values())
            if rise <= 0.005 and shift <= 0.005:
                continue
            shifts.update(moved)
            if rise > 0.02:
                top = max(v[1] for v in moved.values())
                prog.steps.append(dict(control="pelvis", from_beat=b1, to_beat=b2, frames=[f0, f1], lift=0.0,
                                       rise=round(top, 3), settle=round(min(v[1] for v in moved.values()), 3),
                                       note=f"the body {'rises' if top >= rise else 'settles'} up to {rise:.2f} studs "
                                            "off the poses' in-betweens so both straight legs stay on their spots"))
            if rise > 0.25:
                prog.warnings.append(
                    f"beat '{b2}': between '{b1}' and '{b2}' the body moves {rise:.2f} studs up or down off the "
                    "poses' in-betweens to keep both straight legs on the floor; an in-between pose would set it")
            continue
        # A slide, a step or a kick in the span: the body only rises where a straight leg would
        # dip (a sliding block's corner may brush the floor: going from flat on its sole to its
        # corner, a tipping block first dips, and the body bobbing over that would show more).
        needed = {}
        for f in frames:
            _, pos, rot = body_at(f)
            lift = 0.0
            for _ in range(4):  # a leg held over a point tilts as the hip rises: settle in a few passes
                _, dip = legs_at(f, pos, rot, (0.0, lift, 0.0))
                if dip <= 1e-3:
                    break
                lift += dip
            needed[f] = lift
        peak = max(needed.values())
        if peak <= 0.003:  # nothing beyond the graze: leave the body be
            continue
        # The rise eases in and out over a few frames, never below what any frame needs, and
        # the easing fades out toward the poses at either end (they stand on their corners).
        for f in frames:
            spread = max(needed[g] * max(0.0, 1.0 - abs(g - f) / (SPREAD + 1)) for g in frames)
            shifts[f] = (0.0, max(needed[f], spread * _smooth(min(1.0, min(f - f0, f1 - f) / (SPREAD + 1)))), 0.0)
        prog.steps.append(dict(control="pelvis", from_beat=b1, to_beat=b2, frames=[f0, f1], lift=0.0,
                               rise=round(peak, 3),
                               note=f"the body rises {peak:.2f} studs between the poses so the straight legs "
                                    "clear the floor"))
        if peak > 0.25:
            prog.warnings.append(
                f"beat '{b2}': the body rises {peak:.2f} studs on the way from '{b1}' so the straight legs clear "
                "the floor (a foot passing under a low hip); give an in-between pose if it should stay low")

    root_keys = {k.frame: k for k in prog.fk_keys if k.joint == rig.root_joint and k.pos is not None}
    for f in sorted(set(aimed) | set(swung)):
        _, pos, rot = body_at(f)
        shift = shifts.get(f, (0.0, 0.0, 0.0))
        worlds, _ = legs_at(f, pos, rot, shift)
        for key, (limb, world, graze) in worlds.items():
            if key not in aimed.get(f, {}) and key not in swung.get(f, {}):
                continue  # left as keyed: the body's move carries it
            joint = limb.joints[0]
            parent = rig.parent(joint)
            local = K.qmul(K.qconj(rot[parent]), world) if parent else world
            added.append(FKKey(joint=joint, frame=f, quat=K.qnorm(local), ease="spline", overshoot=0.0))
            keyed.add((joint, f))
            if key in aimed.get(f, {}) and aimed[f][key][3] is None and not graze and f in span_of:
                # A foot meant to stand on the floor, hanging under a body risen for the other leg.
                low = _lowest_corner(rig, joint, K.vadd(pos[joint], shift), world)
                if low is not None and low - a.ground_y > FLOAT:
                    span = floats.setdefault(span_of[f], {})
                    span[key] = max(span.get(key, 0.0), low - a.ground_y)
    for (f0, f1, b1, b2), feet in sorted(floats.items()):
        for key, height in sorted(feet.items()):
            prog.warnings.append(
                f"beat '{b2}' {key}: the planted straight leg's foot floats up to {height:.2f} studs on the way from "
                f"'{b1}' (the body rises for the other leg, and straight legs cannot both reach); an in-between pose "
                "with the feet placed for it would keep it down")
    for f, shift in shifts.items():
        at = root.sample(f)
        moved = K.vadd(at, shift)
        if f in root_keys:
            root_keys[f].pos = moved
        else:
            added.append(FKKey(joint=rig.root_joint, frame=f, quat=None, ease="spline", overshoot=0.0, pos=moved))
    # Splines read their neighbouring keys: the frame-by-frame keys above would bend the
    # in-betweens of the spans around them (a planted foot held by a lock, a kick in the air).
    # Every other frame of those joints keeps exactly what it had.
    rigid_keys = added[first_rigid_key:]
    joints = {k.joint for k in rigid_keys if k.quat is not None}
    if joints or shifts:
        last = max([k.frame for k in prog.fk_keys] + [k.frame for k in added])
        for joint in sorted(joints):
            have = {k.frame for k in prog.fk_keys if k.joint == joint and k.quat is not None}
            have |= {k.frame for k in added if k.joint == joint and k.quat is not None}
            for f in range(last + 1):
                if f not in have:
                    q = curves[joint].sample(f) if joint in curves else K.IDENTITY
                    added.append(FKKey(joint=joint, frame=f, quat=q, ease="spline", overshoot=0.0))
        if shifts:
            have = {k.frame for k in prog.fk_keys if k.joint == rig.root_joint and k.pos is not None}
            have |= {k.frame for k in added if k.joint == rig.root_joint and k.pos is not None}
            for f in range(last + 1):
                if f not in have:
                    added.append(FKKey(joint=rig.root_joint, frame=f, quat=None, ease="spline", overshoot=0.0,
                                       pos=root.sample(f)))

    prog.fk_keys.extend(added)
    prog.fk_keys.sort(key=lambda kk: (kk.joint, kk.frame))


def _rigid_over(rig, limb, hip, point, turn, kick=None):
    """World rotation of a straight leg standing its foot over ``point`` from ``hip``. A
    planted foot must not slide, so the leg drops to the spot whatever the body's height: the
    foot hovers when the body sits high and sinks when it sits low, which the body's height
    then answers. ``kick`` = (direction, radians, room) swings the leg on from there that far
    toward the direction, up its arc (the way a straight leg lifts a step), but never more than
    ``room`` studs further along it."""
    from .body_pose import _rigid_leg_world, _sole

    offset = _sole(rig, limb)
    length = K.vlen(offset)
    d = math.hypot(point[0] - hip[0], point[2] - hip[2])
    if d < length:
        target = (point[0], hip[1] - math.sqrt(length * length - d * d), point[2])
    else:
        target = K.vadd(hip, K.vscale(K.vnorm((point[0] - hip[0], 0.0, point[2] - hip[2])), length))
    if kick is not None:
        way, angle, room = kick
        axis = K.vnorm(K.vcross((0.0, -1.0, 0.0), way))  # horizontal, across the step
        leg = K.vsub(target, hip)

        def swung(radians):
            return K.vadd(hip, K.qrot(K.q_axis_angle(axis, radians), leg))

        reach = K.vdot(K.vsub(swung(angle), target), way)
        if reach > room:  # the foot would pass its spot: swing only as far as the spot
            lo, hi = 0.0, angle
            for _ in range(20):
                mid = (lo + hi) / 2
                if K.vdot(K.vsub(swung(mid), target), way) > room:
                    hi = mid
                else:
                    lo = mid
            angle = lo
        target = swung(angle)
    return _rigid_leg_world(offset, hip, target, turn)


def _kick_room(rig, limb, hip, point, way, room, most=math.radians(60)):
    """The furthest (radians, up to ``most``) a straight leg standing over ``point`` can swing on
    toward ``way`` before its foot passes ``room`` studs further along it."""
    from .body_pose import _sole

    length = K.vlen(_sole(rig, limb))
    d = math.hypot(point[0] - hip[0], point[2] - hip[2])
    if d >= length:
        return 0.0
    leg = (point[0] - hip[0], -math.sqrt(length * length - d * d), point[2] - hip[2])
    axis = K.vnorm(K.vcross((0.0, -1.0, 0.0), way))

    def advance(angle):
        return K.vdot(K.vsub(K.qrot(K.q_axis_angle(axis, angle), leg), leg), way)

    if advance(most) <= room:
        return most
    lo, hi = 0.0, most
    for _ in range(20):
        mid = (lo + hi) / 2
        if advance(mid) > room:
            hi = mid
        else:
            lo = mid
    return lo


def _swing_clear(rig, a, limb, hip, world, way, floor):
    """How far (radians) a straight leg must swing on along ``way`` (about the hip, up its arc)
    for its block's lowest corner to come up to ``floor``: 0 when it is clear."""
    from .body_pose import _lowest_corner

    joint = limb.joints[0]
    low = _lowest_corner(rig, joint, hip, world)
    if low is None or low >= floor:
        return 0.0
    axis = K.vnorm(K.vcross((0.0, -1.0, 0.0), way))

    def corner(angle):
        return _lowest_corner(rig, joint, hip, K.qnorm(K.qmul(K.q_axis_angle(axis, angle), world)))

    hi = math.radians(60)
    if corner(hi) < floor:
        return hi
    lo = 0.0
    for _ in range(20):
        mid = (lo + hi) / 2
        if corner(mid) < floor:
            lo = mid
        else:
            hi = mid
    return hi


def _turn_lean_tilt(q):
    """The yaw, pitch and roll (radians) that body_pose.body_rotation composes: yaw about the
    vertical, then pitch about the turned side axis, then roll about the leaned forward axis."""
    zx, zy, zz = K.qrot(q, (0.0, 0.0, 1.0))
    pitch = math.asin(max(-1.0, min(1.0, -zy)))
    yaw = math.atan2(zx, zz)
    roll = math.atan2(K.qrot(q, (1.0, 0.0, 0.0))[1], K.qrot(q, (0.0, 1.0, 0.0))[1])
    return yaw, pitch, roll


def _from_turn_lean_tilt(yaw, pitch, roll):
    return K.qnorm(K.qmul(K.qmul(K.q_axis_angle((0.0, 1.0, 0.0), yaw), K.q_axis_angle((1.0, 0.0, 0.0), pitch)),
                          K.q_axis_angle((0.0, 0.0, 1.0), roll)))


def _yawed(v, angle):
    """``v`` turned ``angle`` radians about the vertical (from +X toward +Z)."""
    c, s = math.cos(angle), math.sin(angle)
    return (v[0] * c - v[2] * s, v[1], v[0] * s + v[2] * c)


def _aimed(spec) -> bool:
    """A foot control that places the foot somewhere (as opposed to free or held)."""
    return isinstance(spec, dict) and ("at" in spec or "direction" in spec)


def _sole_offset(rig, limb):
    from .body_pose import _sole

    return _sole(rig, limb)
