"""The path a hand or foot takes between two key poses.

Key poses fix where a limb starts and ends; between them every joint takes the
shortest rotation. For a straight R6 arm that is a pendulum: a fist pulled back
at the hip swings down past the hip and up again, like an underhand throw. A
limb control's ``path`` picks the other side of the swing (``over`` the top,
``under``, ``outside`` or ``inside`` the body) and ``via`` names a point the
tip passes; ``direct`` keeps the shortest rotation. When nothing is asked, a
rigid arm striking (a strike or contact beat, an effector tag, or a Hit marker)
whose shortest swing would dip below the waist or pass through the torso goes
over the top on its own.

A route is applied after the keys are sampled, as a re-aimed limb root joint:
the limb keeps the timing and easing of its keys (how far along the swing it
is), only the arc it travels changes.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from . import kinematics as K
from .geometry import world_transforms

ROUTES = ("direct", "over", "under", "outside", "inside")
DIP = 0.15  # fraction of the limb length the tip may sag below its lower end
SAMPLES = 16


def tip_vector(rig, limb) -> K.Vec3:
    """Rest vector from the limb's root pivot to its tip (hand or sole)."""
    from .body_pose import _hand_tip, _sole

    root = rig.pivot(limb.joints[0])
    if limb.kind == "arm":
        return K.vsub(_hand_tip(rig, limb), root)
    if limb.rigid:
        return _sole(rig, limb)
    return K.vsub(K.vadd(rig.pivot(limb.effector), _sole(rig, limb)), root)


def _slerp_dir(a, b, u):
    angle = math.acos(max(-1.0, min(1.0, K.vdot(a, b))))
    if angle < 1e-6:
        return a
    s = math.sin(angle)
    if s < 1e-6:  # opposite: any great circle; route() always chooses one first
        return a
    return K.vadd(K.vscale(a, math.sin((1 - u) * angle) / s), K.vscale(b, math.sin(u * angle) / s))


def _bisector(d0, d1, toward) -> Optional[K.Vec3]:
    """The point on the circle of directions equally far from d0 and d1 that lies
    furthest toward ``toward``: the middle of the swing that passes that side."""
    n = K.vsub(d0, d1)
    if K.vlen(n) < 1e-6:
        return None
    n = K.vnorm(n)
    p = K.vsub(toward, K.vscale(n, K.vdot(toward, n)))
    return K.vnorm(p) if K.vlen(p) > 1e-6 else None


def _inside_box(point, box) -> bool:
    centre, half = box
    return all(abs(point[i] - centre[i]) < half[i] for i in range(3))


class Swing:
    """One limb's swing between two keys, in its parent's frame at mid-swing."""

    def __init__(self, rig, a, limb, before, after):
        (pose0, root0), (pose1, root1) = before, after
        joint = limb.joints[0]
        parent = rig.parent(joint)
        pos0, rot0 = world_transforms(rig, pose0, root0)
        pos1, rot1 = world_transforms(rig, pose1, root1)
        self.limb, self.joint = limb, joint
        self.q0, self.q1 = pose0[joint], pose1[joint]
        # The parent turns during the swing too (a torso whipping into a punch).
        self.parent0 = rot0[parent] if parent else K.IDENTITY
        self.parent1 = rot1[parent] if parent else K.IDENTITY
        self.parent_mid = K.qslerp(self.parent0, self.parent1, 0.5)
        self.shoulder0, self.shoulder1 = pos0[joint], pos1[joint]
        self.shoulder = K.vlerp(pos0[joint], pos1[joint], 0.5)
        self.vector = tip_vector(rig, limb)
        self.length = K.vlen(self.vector)
        self.d0 = K.vnorm(K.qrot(self.q0, self.vector))
        self.d1 = K.vnorm(K.qrot(self.q1, self.vector))
        inv = K.qconj(self.parent_mid)
        self.up = K.qrot(inv, (0.0, 1.0, 0.0))
        self.out = (limb.side, 0.0, 0.0)
        # The waist: the hips' height through the swing.
        legs = [leg for leg in a.limbs.values() if leg.kind == "leg"]
        if legs:
            self.hips0 = sum(pos0[leg.joints[0]][1] for leg in legs) / len(legs)
            self.hips1 = sum(pos1[leg.joints[0]][1] for leg in legs) / len(legs)
        else:
            self.hips0, self.hips1 = pos0[joint][1] - 1.5, pos1[joint][1] - 1.5
        # The torso part the tip must not pass through, in the parent's frame.
        self.torso = None
        part = rig.raw.get("parts", {}).get(a.chest)
        if part and parent == a.chest:
            centre = K.vsub(tuple(part["center"]), rig.pivot(joint))
            self.torso = (centre, tuple(s / 2 - 0.05 for s in part["size"]))

    def tips(self, directions):
        return [K.vscale(d, self.length) for d in directions]

    def direct(self):
        """The tip's path as the engine plays it: the joint's own rotation slerped."""
        return [K.vnorm(K.qrot(K.qslerp(self.q0, self.q1, i / SAMPLES), self.vector)) for i in range(SAMPLES + 1)]

    def faults(self, directions) -> list[str]:
        """Why a swing reads wrong: the tip sags below the waist, or crosses the torso.
        ``directions`` are evenly spaced in time, in the parent's frame."""
        out = []
        n = len(directions) - 1
        heights, waists = [], []
        for i, d in enumerate(directions):
            u = i / n
            world = K.qrot(K.qslerp(self.parent0, self.parent1, u), d)
            shoulder = K.vlerp(self.shoulder0, self.shoulder1, u)
            heights.append(shoulder[1] + world[1] * self.length)
            waists.append(self.hips0 + (self.hips1 - self.hips0) * u)
        low = min(heights[0], heights[-1])
        sag = low - min(heights)
        lowest = heights.index(min(heights))
        if sag > DIP * self.length and heights[lowest] < waists[lowest] + 0.25:
            out.append(f"dips {sag:.2f} studs below its start and end, under the waist")
        if self.torso and any(_inside_box(t, self.torso) for t in self.tips(directions[1:-1])):
            out.append("passes through the torso")
        return out

    def middle(self, path: str, via=None) -> Optional[K.Vec3]:
        if via is not None:
            toward = K.qrot(K.qconj(self.parent_mid), K.vsub(tuple(via), self.shoulder))
            return K.vnorm(toward) if K.vlen(toward) > 1e-6 else None
        # Over the top passes up and a little outside, clear of the head.
        over = K.vnorm(K.vadd(self.up, K.vscale(self.out, 0.5)))
        toward = {"over": over, "under": K.vscale(self.up, -1), "outside": self.out,
                  "inside": K.vscale(self.out, -1)}.get(path)
        return _bisector(self.d0, self.d1, toward) if toward else None

    def routed(self, mid) -> list[K.Vec3]:
        """The tip's path through ``mid`` as apply_routes plays it."""
        qv = self.via_quat(mid)
        a1, a2 = K.q_angle_deg(self.q0, qv), K.q_angle_deg(qv, self.q1)
        out = []
        for i in range(SAMPLES + 1):
            s = i / SAMPLES * (a1 + a2)
            q = (K.qslerp(self.q0, qv, s / a1 if a1 > 1e-6 else 1.0) if s <= a1
                 else K.qslerp(qv, self.q1, (s - a1) / a2 if a2 > 1e-6 else 1.0))
            out.append(K.vnorm(K.qrot(q, self.vector)))
        return out

    def via_quat(self, mid) -> K.Quat:
        q_mid = K.qslerp(self.q0, self.q1, 0.5)
        return K.qnorm(K.qmul(K.q_from_to(K.qrot(q_mid, self.vector), mid), q_mid))


def plan_route(rig, a, limb, spec: dict, before, after, striking: bool) -> Optional[dict[str, Any]]:
    """The route for one limb into a key pose, or None to keep the shortest swing.
    ``before``/``after`` are (local rotations, root offset) at the two keys."""
    path, via = spec.get("path"), spec.get("via")
    if path == "direct" and via is None:
        return None
    swing = Swing(rig, a, limb, before, after)
    turned = math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(swing.d0, swing.d1)))))
    reason = ""
    if via is None and path is None:
        if not (limb.rigid and limb.kind == "arm" and striking) or turned < 20:
            return None
        if K.qrot(swing.parent1, swing.d1)[1] > 0.5:
            # A rising strike (an uppercut) comes up from below by design; only a half turn,
            # which has no shortest side, is told to scoop under rather than loop back over.
            if turned < 150:
                return None
            path, reason = "under", "a rising strike scoops up from below"
        else:
            faults = swing.faults(swing.direct())
            if not faults and turned < 170:
                return None
            path = "over"
            reason = ("the shortest swing " + " and ".join(faults) if faults
                      else "the swing is a half turn with no shortest side")
    mid = swing.middle(path, via)
    if mid is None:
        return None
    straight = K.vnorm(K.vadd(swing.d0, swing.d1)) if K.vlen(K.vadd(swing.d0, swing.d1)) > 1e-6 else None
    if via is None and straight is not None and K.vdot(mid, straight) > math.cos(math.radians(4)):
        return None  # the shortest swing already passes that side
    faults = swing.faults(swing.routed(mid))
    if path == "under":  # asked to scoop under: dipping is the point
        faults = [f for f in faults if not f.startswith("dips")]
    return dict(joint=swing.joint, control=limb.key, path="via" if via is not None else path,
                via_quat=list(swing.via_quat(mid)), tip=list(swing.vector), reason=reason,
                **({"still": faults} if faults else {}))


def rerouted(samples, qv, tip=None) -> list[K.Quat]:
    """A joint's sampled rotations from one key to the next (both included), re-aimed through
    ``qv``: each frame keeps how far along its keys it is (eases, snaps and overshoot included),
    laid out on the route's two arcs instead of the shortest one. With the limb's rest ``tip``
    vector, 'how far' is the share of the distance its tip has travelled, which only grows, so the
    route plays the authored speed profile over its longer arc; measured as the angle from the
    first key, a swing that curves off the shortest arc stalls, then leaps in its last frame."""
    q0, q1 = samples[0], samples[-1]
    total = K.q_angle_deg(q0, q1)
    if total < 1e-3:
        return list(samples)
    a1, a2 = K.q_angle_deg(q0, qv), K.q_angle_deg(qv, q1)
    progress = None
    if tip is not None:
        points = [K.qrot(q, tuple(tip)) for q in samples]
        travel = [0.0]
        for p, r in zip(points, points[1:]):
            travel.append(travel[-1] + K.vdist(p, r))
        if travel[-1] > 1e-9:
            progress = [d / travel[-1] for d in travel]
    if progress is None:
        progress = [K.q_angle_deg(q0, q) / total for q in samples]
    out = [q0]
    for u in progress[1:-1]:
        s = u * (a1 + a2)
        if s <= a1:
            out.append(K.qnorm(K.qslerp(q0, qv, s / a1 if a1 > 1e-6 else 1.0)))
        else:
            out.append(K.qnorm(K.qslerp(qv, q1, (s - a1) / a2 if a2 > 1e-6 else 1.0)))
    out.append(q1)
    return out


def apply_routes(routes, locals_f) -> None:
    """Re-aim each routed joint along its route, keeping its sampled progress."""
    for route in routes:
        j, start, end = route["joint"], route["start"], route["end"]
        if end - start < 2 or end >= len(locals_f):
            continue
        routed = rerouted([locals_f[f][j] for f in range(start, end + 1)], tuple(route["via_quat"]), route.get("tip"))
        for f in range(start + 1, end):
            locals_f[f][j] = routed[f - start]


# A route is a longer arc on the same eased progress, so it is faster all along; it makes a jump when
# its sharpest frame-to-frame change of speed is JUMP_JERK times what the shortest swing's would be
# at the route's length, and at least JUMP_STUDS studs per frame more.
JUMP_JERK = 1.6
JUMP_STUDS = 0.4


def route_jump(routed_tips, direct_tips) -> Optional[tuple[float, float]]:
    """Whether a route makes a one-frame jump the shortest swing does not have: with an ease that
    bunches its progress (cubic_in) the route's extra distance can land in one frame - the fist
    crawls, then leaps. The tips are the limb tip's world positions from the route's start key to
    its end key, routed and not. Returns (studs the tip covers in the route's fastest frame, in the
    shortest swing's) when it jumps, else None."""
    def steps(track):
        return [K.vdist(a, b) for a, b in zip(track, track[1:])]

    def sharpest(seq):
        return max(abs(b - a) for a, b in zip(seq, seq[1:]))

    if len(direct_tips) < 4:
        return None
    routed, direct = steps(routed_tips), steps(direct_tips)
    if sum(direct) < 1e-6:
        return None
    expected = sharpest(direct) * sum(routed) / sum(direct)
    if sharpest(routed) > JUMP_JERK * expected and sharpest(routed) - expected >= JUMP_STUDS:
        return max(routed), max(direct)
    return None


def strike_limb(rig, a, before, after) -> Optional[str]:
    """The hand or foot that drove furthest into a key pose: the striking limb of a beat with
    a Hit marker but no effector tag. A strike drives forward (or up, as an uppercut or a
    kick, or out to its own side, or down for a hand: a spike); the other hand pulling back
    travels as far but away, so only travel along those directions counts, and a hand's travel
    back toward the body counts against it (the lead hand dropping back to its guard as the
    torso turns into a cross falls and swings out to its side as far as the cross reaches).
    Tips are measured from the body's position (a turning torso must not make planted feet
    look as if they moved), and a foot standing on the floor at the hit is not the strike."""
    from .body_pose import _hand_tip, _sole

    tips = []
    for pose, root in (before, after):
        pos, rot = world_transforms(rig, pose, root)
        base = pos[rig.root_joint]
        here = {}
        for key, limb in a.limbs.items():
            joint = limb.joints[0] if limb.rigid else limb.effector
            offset = K.vsub(_hand_tip(rig, limb), rig.pivot(joint)) if limb.kind == "arm" else _sole(rig, limb)
            point = K.vadd(pos[joint], K.qrot(rot[joint], offset))
            here[key] = (K.vsub(point, base), point)
        tips.append(here)
        facing = K.qrot(rot[rig.root_joint], (0.0, 0.0, -1.0))
    ahead = K.vnorm((facing[0], 0.0, facing[2])) if math.hypot(facing[0], facing[2]) > 1e-3 else (0.0, 0.0, -1.0)
    right = (-ahead[2], 0.0, ahead[0])
    best, far = None, 0.0
    for key, limb in a.limbs.items():
        (rel0, _), (rel1, end) = tips[0][key], tips[1][key]
        if limb.kind == "leg" and end[1] < a.ground_y + 0.25:
            continue  # standing on the floor at the hit
        move = K.vsub(rel1, rel0)
        # Forward, up (an uppercut, a kick) or out to its own side; a hand also strikes down (a
        # spike, a hammer fist), which a foot coming down to land does not.
        drive = (max(0.0, K.vdot(move, ahead)) + 0.7 * max(0.0, move[1])
                 + 0.5 * max(0.0, K.vdot(move, right) * limb.side)
                 + (0.6 * max(0.0, -move[1]) - max(0.0, -K.vdot(move, ahead)) if limb.kind == "arm" else 0.0))
        # Hands strike more often than feet that merely swing for balance (an aerial spike).
        d = drive * (1.0 if limb.kind == "arm" else 0.8)
        if d > far:
            best, far = key, d
    return best if far > 0.3 else None
