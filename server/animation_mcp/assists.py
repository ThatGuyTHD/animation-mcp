"""Opt-in body assists (M4): reach a hand target by turning or leaning the torso before moving the
root, share a gaze the neck cannot reach with the torso, and find the smallest limb rotation that
clears a self-collision.

Rigid R6 arms only point: the hand lands exactly where asked only at the arm's length from the
shoulder. The reach assist therefore rotates the torso (on R6 the Torso is the pelvis; on R15 the
spine first, then the pelvis) within limits until the target lies at reach, and only then moves the
root for whatever is left. The rotation never folds the chest past MAX_PITCH from upright, and a
caller whose legs carry the body (straight R6 legs planted on the floor) passes ``support``, which
moves the body only where those legs can hold it; what is left over is reported, not forced. Every
addition is reported; nothing is added unless asked.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from . import kinematics as K
from .geometry import world_transforms

# What an assist may add to the authored torso, per stage (degrees).
REACH_LIMITS = {"turn": 45.0, "lean_forward": 30.0, "lean_back": 15.0}
LOOK_LIMITS = {"turn": 90.0, "lean_forward": 30.0, "lean_back": 15.0}
# Degrees from upright an assist may lean the chest to: short of horizontal, so the in-betweens of a
# deep bend do not fold the body over itself (an authored pose already beyond it may only come back up).
MAX_PITCH = 85.0
REACH_TOL = 1e-4
RAYS = 36
SAMPLES = 24


def arm_reach(rig, limb) -> tuple[float, float]:
    """(nearest, farthest) shoulder-to-hand distance the arm can make. A rigid arm has one."""
    from .body_pose import FLEX_LIMIT, _hinge_reach, _hinge_terms, _limb_vectors, _max_reach

    if limb.rigid:
        length = K.vlen(tuple(rig.chains[limb.chain]["effector_offset"]))
        return length, length
    upper, lower, hinge = _limb_vectors(rig, limb)
    terms = _hinge_terms(upper, lower, hinge)
    nearest = min(_hinge_reach(terms, phi) for phi in (0.0, FLEX_LIMIT[limb.kind]))
    return nearest, _max_reach(rig, limb)


def reach_error(rig, limb, pose, root, target) -> tuple[float, K.Vec3, float]:
    """Signed distance from the target to the arm's reach (positive: too far; negative: too
    close), the shoulder and the shoulder-to-target distance."""
    pos, _ = world_transforms(rig, pose, root)
    shoulder = pos[limb.joints[0]]
    distance = K.vdist(target, shoulder)
    nearest, farthest = arm_reach(rig, limb)
    if distance > farthest:
        return distance - farthest, shoulder, distance
    if distance < nearest:
        return distance - nearest, shoulder, distance
    return 0.0, shoulder, distance


def torso_stages(a) -> list[list[str]]:
    """Joints an assist turns, in order: the spine (R15), then the pelvis; on R6 the Torso is both."""
    return [list(a.spine), [a.pelvis]] if a.spine else [[a.pelvis]]


def rotate_stage(rig, pose: dict[str, K.Quat], joints: list[str], turn: float, lean: float) -> dict[str, K.Quat]:
    """A copy of `pose` with `joints` turned (+right) and leaned (+forward) in their parents' frames,
    shared evenly; lean is about the body's right axis after the turn."""
    out = dict(pose)
    if not joints or (abs(turn) < 1e-12 and abs(lean) < 1e-12):
        return out
    _, rot = world_transforms(rig, pose, (0.0, 0.0, 0.0))
    first = joints[0]
    parent = rig.parent(first)
    parent_rot = rot[parent] if parent else K.IDENTITY
    # the stage's facing, in its parent's frame
    forward = K.qrot(K.qconj(parent_rot), K.qrot(rot[first], (0.0, 0.0, -1.0)))
    heading = math.atan2(-forward[0], -forward[2])
    q_turn = K.q_axis_angle((0.0, 1.0, 0.0), math.radians(-turn))
    right = K.qrot(K.q_axis_angle((0.0, 1.0, 0.0), heading - math.radians(turn)), (1.0, 0.0, 0.0))
    q_lean = K.q_axis_angle(right, math.radians(-lean))
    total = K.qmul(q_lean, q_turn)
    share = K.q_scale(total, 1.0 / len(joints))
    for j in joints:
        out[j] = K.qnorm(K.qmul(share, out[j]))
    return out


def _box_limits(limits) -> tuple[float, float, float]:
    return float(limits["turn"]), float(limits["lean_forward"]), float(limits["lean_back"])


def _ray_end(alpha: float, limits) -> float:
    """How far a ray (turn = r cos a, lean = r sin a) can go inside the limit box."""
    turn_max, fwd, back = _box_limits(limits)
    c, s = math.cos(alpha), math.sin(alpha)
    ends = []
    if abs(c) > 1e-9:
        ends.append(turn_max / abs(c))
    if s > 1e-9:
        ends.append(fwd / s)
    elif s < -1e-9:
        ends.append(back / -s)
    return min(ends) if ends else 0.0


def chest_tilt(rig, pose, chest) -> float:
    """Degrees the chest's up axis leans from upright (forward, back or sideways)."""
    _, rot = world_transforms(rig, pose, (0.0, 0.0, 0.0))
    up = K.qrot(rot[chest], (0.0, 1.0, 0.0))
    return math.degrees(math.acos(max(-1.0, min(1.0, up[1]))))


def search_stage(rig, limb, pose, root, target, joints, limits=REACH_LIMITS, chest=None, allows=None):
    """The smallest (turn, lean) on this stage that brings the target to the arm's reach, found
    along RAYS directions; when none does within the limits, the one that comes closest. With a
    ``chest`` joint, no candidate leans it past MAX_PITCH from upright (or past where the pose
    already has it); ``allows(pose)`` can rule out more (straight legs a turn would cross).
    Returns (turn, lean, signed error, the limits that cut the search: {'pitch', 'legs'})."""
    def error(turn, lean):
        return reach_error(rig, limb, rotate_stage(rig, pose, joints, turn, lean), root, target)[0]

    cap = None if chest is None else max(MAX_PITCH, chest_tilt(rig, pose, chest)) + 1e-6

    def stops(turn, lean):  # the limits this candidate breaks
        turned = rotate_stage(rig, pose, joints, turn, lean)
        return ({"pitch"} if cap is not None and chest_tilt(rig, turned, chest) > cap else set()) | \
            ({"legs"} if allows is not None and not allows(turned) else set())

    base = error(0.0, 0.0)
    if abs(base) < REACH_TOL:
        return 0.0, 0.0, base, set()
    best_hit: Optional[tuple[float, float, float, float]] = None  # (radius, turn, lean, error)
    closest = (abs(base), 0.0, 0.0, base)
    cut: set[str] = set()
    for k in range(RAYS):
        alpha = 2 * math.pi * k / RAYS
        c, s = math.cos(alpha), math.sin(alpha)
        end = _ray_end(alpha, limits)
        broken = stops(end * c, end * s)
        if broken:
            # The ray breaks a limit at its end: search it only as far as it keeps them all.
            lo, hi = 0.0, end
            for _ in range(24):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if not stops(mid * c, mid * s) else (lo, mid)
            end = lo
            cut |= broken
        if best_hit is not None and best_hit[0] <= 0:
            break
        previous_r, previous_e = 0.0, base
        for i in range(1, SAMPLES + 1):
            r = end * i / SAMPLES
            if best_hit is not None and r >= best_hit[0]:
                break
            e = error(r * c, r * s)
            if abs(e) < closest[0]:
                closest = (abs(e), r * c, r * s, e)
            if abs(e) < REACH_TOL or (e > 0) != (previous_e > 0):
                lo, hi, elo = previous_r, r, previous_e
                for _ in range(40):  # bisect to the crossing (or to the band's edge)
                    mid = (lo + hi) / 2
                    em = error(mid * c, mid * s)
                    if abs(em) < REACH_TOL or (em > 0) != (elo > 0):
                        hi = mid
                    else:
                        lo, elo = mid, em
                    if hi - lo < 1e-7:
                        break
                eh = error(hi * c, hi * s)
                if abs(eh) < 1e-3 and (best_hit is None or hi < best_hit[0]):
                    best_hit = (hi, hi * c, hi * s, eh)
                break
            previous_r, previous_e = r, e
    if best_hit is not None:
        return best_hit[1], best_hit[2], best_hit[3], cut
    return closest[1], closest[2], closest[3], cut


def solve_reach(rig, a, limb, pose, root, target, translate: bool = True, skip: frozenset = frozenset(),
                limits=REACH_LIMITS, support=None, allows=None):
    """Rotate before translate: the smallest torso rotation, stage by stage (never folding the chest
    past MAX_PITCH, nor breaking ``allows(pose)``: straight legs a turn would cross), then (if
    allowed) the root translation that brings the target to the arm's reach. ``support(pose,
    wanted_root) -> (root, held)`` is where the legs can hold the body nearest a wanted place
    (straight legs planted on the floor); with it, the body goes only there, even with
    translate=False (the turned torso moves the hips the legs stand on), and ``held`` is returned
    in the report under '_held' for the caller to apply. Returns (pose, root, report); report is
    None when the target was already in reach."""
    error, shoulder, distance = reach_error(rig, limb, pose, root, target)
    if abs(error) < REACH_TOL:
        return pose, root, None
    report: dict[str, Any] = dict(before=round(error, 4), stages=[])
    for joints in torso_stages(a):
        if any(j in skip for j in joints):
            report["stages"].append(dict(joints=joints, skipped="keyed explicitly at this beat"))
            continue
        turn, lean, error, cut = search_stage(rig, limb, pose, root, target, joints, limits, chest=a.chest,
                                              allows=allows)
        if abs(turn) > 1e-6 or abs(lean) > 1e-6:
            pose = rotate_stage(rig, pose, joints, turn, lean)
            report["stages"].append(dict(joints=joints, turn=round(turn, 3), lean=round(lean, 3)))
        if abs(error) >= 1e-3:
            if "pitch" in cut:
                report["pitch_limited"] = round(chest_tilt(rig, pose, a.chest), 1)
            if "legs" in cut:
                report["legs_limited"] = True
        if abs(error) < 1e-3:
            break
    error, shoulder, distance = reach_error(rig, limb, pose, root, target)
    wanted = tuple(root)
    if translate and abs(error) >= REACH_TOL and distance > 1e-9:
        wanted = K.vadd(tuple(root), K.vscale(K.vnorm(K.vsub(target, shoulder)), error))
    if support is not None:
        held_root, held = support(pose, wanted)
        moved = K.vsub(held_root, tuple(root))
        report["_held"] = held
        if translate and K.vdist(wanted, tuple(root)) > 1e-9:
            report["root"] = [round(v, 4) for v in moved]
            if K.vdist(held_root, wanted) > 1e-3:
                report["root_wanted"] = [round(v, 4) for v in K.vsub(wanted, tuple(root))]
        elif K.vlen(moved) > 1e-4:
            report["legs_moved_body"] = [round(v, 4) for v in moved]  # the turned hips, back over the feet
        root = held_root
    elif translate and K.vdist(wanted, tuple(root)) > 1e-12:
        report["root"] = [round(v, 4) for v in K.vsub(wanted, tuple(root))]
        root = wanted
    report["after"] = round(reach_error(rig, limb, pose, root, target)[0], 4)
    return pose, root, report


def query_reach(rig, limb_key: str, pose, root, target) -> dict[str, Any]:
    """What a hand can reach from a solved pose, and the assist that would reach a target."""
    from .body_pose import anatomy

    a = anatomy(rig)
    if limb_key not in a.limbs or a.limbs[limb_key].kind != "arm":
        raise ValueError(f"hand must be one of {[k for k, l in a.limbs.items() if l.kind == 'arm']}")
    limb = a.limbs[limb_key]
    error, shoulder, distance = reach_error(rig, limb, pose, root, target)
    nearest, farthest = arm_reach(rig, limb)
    out: dict[str, Any] = dict(hand=limb_key, rigid=limb.rigid, shoulder=[round(v, 4) for v in shoulder],
                               arm_length=round(farthest, 4) if limb.rigid else
                               dict(nearest=round(nearest, 4), farthest=round(farthest, 4)),
                               distance=round(distance, 4), shortfall=round(error, 4),
                               reachable=abs(error) < 1e-3)
    if not out["reachable"]:
        _, _, rotated = solve_reach(rig, a, limb, pose, root, target, translate=False)
        _, _, full = solve_reach(rig, a, limb, pose, root, target, translate=True)
        out["rotation_only"] = dict(stages=rotated["stages"], shortfall_after=rotated["after"])
        out["assist"] = full
    return out


# ------------------------------------------------------------------ self-collision fix
def clearing_rotation(depth_fn, axes: list[K.Vec3], frames: list[int], clearance: float = 0.05,
                      max_deg: float = 90.0) -> Optional[tuple[K.Vec3, float]]:
    """The smallest rotation (axis from `axes`, angle in degrees) for which depth_fn(f, axis, angle)
    <= -clearance at every frame; None when no candidate clears within max_deg."""
    best: Optional[tuple[K.Vec3, float]] = None
    for axis in axes:
        def worst(angle):
            return max(depth_fn(f, axis, angle) for f in frames)
        if worst(0.0) <= -clearance:
            return axis, 0.0
        previous = 0.0
        found = None
        step = 2.0
        angle = step
        while angle <= max_deg + 1e-9:
            if best is not None and angle >= best[1]:
                break
            if worst(angle) <= -clearance:
                lo, hi = previous, angle
                for _ in range(30):
                    mid = (lo + hi) / 2
                    if worst(mid) <= -clearance:
                        hi = mid
                    else:
                        lo = mid
                found = hi
                break
            previous = angle
            angle += step
        if found is not None and (best is None or found < best[1]):
            best = (axis, found)
    return best
