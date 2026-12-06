"""World-space feet: what the feet do on the game's floor while game code moves and turns the root.

A clip is authored in place; the game drives the HumanoidRootPart. Feet that hold still in the
clip then skate across the world floor as the root turns. With a scene context the solve knows
the root track, so it can:
  - report world-space foot slide (critique), and
  - plant a foot in WORLD space over a span: the contact point and its heading stay fixed on the
    floor while the body turns above it. A rigid R6 leg cannot bend, so it tilts to keep its
    bottom centre exactly over the planted point, and the Torso height puts the box's lowest
    corner on the floor (a tilted box rests on an edge). Once the leg's twist under the turning
    pelvis would pass a limit (default 45 deg), or the spot drifts out of the rigid leg's reach,
    the foot steps to a spot ahead of the turn, so the twist stays within the limit. Feet take
    turns: a foot steps early when the other will need its turn soon, may lift off as the other
    lands, and one in the air makes the other wait unless waiting would pass a limit. A step lands
    on a line out from the leg's column (where its foot hangs at rest), never toward the other
    foot: through where the clip would stand it, or ahead along the way the body carries the leg
    when that is under the hip (a walk lands ahead), at the distance that touches the floor with
    the body where the other foot holds it, so landing neither lifts nor drops the body.
    A step lifts the foot: a rigid leg cannot shorten, so it swings out about the hip until its
    lowest corner clears the floor by STEP_LIFT at the step's middle. The foot travels round the
    point it hangs over at rest (its column), only through the outer half (forward, back or out,
    never toward the other leg), by a sweep fixed when the step starts, so a foot crossing under
    its hip never flips to the other side. A step shorter than SHUFFLE (feet standing under the
    hips while the body turns in place) shuffles along the floor instead: lifting a rigid leg would
    swing its foot out further than the step goes. The plant reports shuffles and their travel.
    The Torso height stands every planted foot on the floor (a rigid leg the turn has pulled in
    hovers rather than the other sinking) and moves at most BODY_SPEED.
    A plant eases its foot onto the floor over its first BLEND_SECONDS (where the clip has it a
    little off the floor), and after its span releases the leg (and the Torso height, from where it
    stands) back to the clip over BLEND_SECONDS; a plant that runs to the clip's last frame has no
    release. A plant that follows another of the same foot too closely to let go in between takes
    the foot from where that one left it (stepping to its own spot if that is elsewhere).
    A leg the plants do not hold (a free or releasing leg) that the body's new height would put
    through the floor swings out about its hip by the least angle that clears it, eased in and out.
The reports measure what an animator would see: slide, height off the floor and twist; frames with
both feet off the floor (a run of HOP_FRAMES fails: a hop), feet that cross or rigid legs passing
into each other (past LEG_OVERLAP fails), and steps faster than a foot can follow (a warning).
Only the Torso (the clip's root joint) and the legs change, never the HumanoidRootPart.
"""

from __future__ import annotations

import math
from typing import Any

from . import kinematics as K

TWIST_LIMIT_DEG = 45.0
STEP_LIFT = 0.2  # studs the stepping foot's lowest corner clears the floor by, mid-step
PIVOT = 0.05     # studs: a step shorter than this (onto the same spot) pivots the foot in place
# studs: a shorter step shuffles along the floor; a rigid leg would have to swing its foot out
# about a stud to clear the floor, further than such a step goes
SHUFFLE = 0.75
ON_FLOOR = 0.02  # studs: a lowest corner this close to the floor touches it
# Horizontal hip-to-spot distance, in leg lengths, beyond which a planted rigid leg steps; a wider
# authored stance (a low coil, a lunge) keeps its own reach, with this much more allowed.
REACH_LIMIT = 0.55
REACH_SLACK = 0.12
SMALL_RADIUS = 0.2  # studs: a foot this close under its hip gives a step no direction of its own
BLEND_SECONDS = 0.1  # a plant eases onto the floor, and releases back to the clip, over this long
BODY_SPEED = 3.0  # studs per second: the fastest the planting moves the Torso up or down
LONG_AXIS = (0.0, 1.0, 0.0)  # a leg part's own long axis in its rest frame
HOP_FRAMES = 4  # both feet off the floor this many frames in a row is a hop, not alternating steps
# studs: rigid legs passing further into each other fail; two R6 legs standing together overlap up to
# about 0.45 when both twist 45 deg under a turning pelvis
LEG_OVERLAP = 0.5
FAST_STEP = 60.0  # studs per second: a step moving the foot faster than this is reported as a flick
FAST_TURN_DEG = 45.0  # degrees: a step turning the leg further than this in one frame is reported too
TRAVEL_MIN = 0.3  # studs per second: a leg's column moving slower than this gives a landing no direction
# studs: a landing whose foot would touch within this of the height the other foot holds the body at
# stays where it is (a tilted rigid leg's corner dips, so near its column the match would need a long step)
MATCH = 0.05
# studs: a shuffling foot higher off the floor than this floats rather than skims (a foot sliding under
# its hip, its rigid leg straight, cannot reach the floor the other foot's tilted leg holds the body over)
SHUFFLE_HOVER = 0.15
# degrees a leg the plants do not hold may swing out from the clip's pose to clear the floor; a leg the
# floor cuts deeper keeps the clip's pose that far and its dip is reported (a bigger swing reads as a
# different pose: a video-drafted leg would leave the video's)
FREE_SWING_LIMIT = 15.0
FIELDS = {"foot", "from_beat", "to_beat", "start", "end", "twist_limit_deg", "step_frames", "free_leg_swing_deg"}


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_world_plants(entries: Any, beats: set[str], has_context: bool) -> list[str]:
    if not isinstance(entries, list):
        return ["world_plants is a list of {foot, from_beat, to_beat} or {foot, start, end}"]
    problems = []  # without a scene context (has_context false) plants stand in the clip's own space
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            problems.append(f"world_plants[{i}] must be an object")
            continue
        if set(e) - FIELDS:
            problems.append(f"world_plants[{i}]: unknown fields {sorted(set(e) - FIELDS)}")
        if e.get("foot") not in ("left", "right"):
            problems.append(f"world_plants[{i}]: foot is left or right")
        if "from_beat" in e or "to_beat" in e:
            if e.get("from_beat") not in beats or e.get("to_beat") not in beats:
                problems.append(f"world_plants[{i}]: from_beat and to_beat must name beats")
        elif not (_num(e.get("start")) and _num(e.get("end")) and 0 <= e["start"] < e["end"]):
            problems.append(f"world_plants[{i}]: start/end are clip seconds with 0 <= start < end")
        if "twist_limit_deg" in e and not (_num(e["twist_limit_deg"]) and 10 <= e["twist_limit_deg"] <= 90):
            problems.append(f"world_plants[{i}]: twist_limit_deg is 10..90")
        if "step_frames" in e and (type(e["step_frames"]) is not int or not 2 <= e["step_frames"] <= 60):
            problems.append(f"world_plants[{i}]: step_frames is a whole number 2..60 (omit it to follow the turn rate)")
        if "free_leg_swing_deg" in e and not (_num(e["free_leg_swing_deg"]) and 0 <= e["free_leg_swing_deg"] <= 45):
            problems.append(f"world_plants[{i}]: free_leg_swing_deg is 0..45")
    return problems


def resolve_world_plants(entries: list[dict[str, Any]], beat_meta: dict[str, dict[str, Any]], prog) -> list[dict[str, Any]]:
    """Plants as frame spans, refusing spans the game holds off the floor, that a foot lock owns,
    or that overlap another plant of the same foot."""
    out = []
    held = {f for a, b in (prog.tags or {}).get("held_by_partner", []) for f in range(a, b + 1)}
    for e in entries:
        if "from_beat" in e:
            start = min(beat_meta[e["from_beat"]]["start"], beat_meta[e["to_beat"]]["start"])
            end = max(beat_meta[e["from_beat"]]["end"], beat_meta[e["to_beat"]]["end"])
        else:
            start, end = int(round(e["start"] * prog.fps)), int(round(e["end"] * prog.fps))
        start, end = max(0, start), min(prog.frames - 1, end)
        if end <= start:
            raise ValueError(f"world plant ({e['foot']} foot) covers no frames of this clip")
        chain = "leg_r" if e["foot"] == "right" else "leg_l"
        if any(lock.chain == chain and lock.start <= end and start <= lock.end for lock in prog.locks):
            raise ValueError(f"world plant ({e['foot']} foot, frames {start}-{end}) overlaps a foot lock on the "
                             "same leg; remove the lock or the plant")
        if any(f in held for f in range(start, end + 1)):
            raise ValueError(f"world plant ({e['foot']} foot, frames {start}-{end}) overlaps frames where a partner "
                             "holds the body (held_by_partner): there is no floor under it")
        for other in out:
            if other["foot"] == e["foot"] and other["start"] <= end and start <= other["end"]:
                raise ValueError(f"world plants of the {e['foot']} foot overlap (frames {other['start']}-{other['end']} "
                                 f"and {start}-{end}); join them into one plant")
        out.append(dict(foot=e["foot"], start=start, end=end,
                        twist_limit_deg=float(e.get("twist_limit_deg", TWIST_LIMIT_DEG)),
                        step_frames=int(e["step_frames"]) if "step_frames" in e else None,
                        free_leg_swing_deg=float(e.get("free_leg_swing_deg", FREE_SWING_LIMIT))))
    return out


def _wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def _yaw(q: K.Quat) -> float:
    f = K.qrot(q, (0.0, 0.0, -1.0))
    return math.atan2(-f[0], -f[2])


def _leg_rotation(pivot: K.Vec3, target: K.Vec3, tip_local: K.Vec3, heading: float,
                  exact_height: bool = False) -> K.Quat:
    """Canonical world rotation for a rigid leg whose tip lies exactly over/under the target
    (horizontal contact exact; the height is left to the body), twisted about its own axis so
    the foot faces `heading` (yaw, radians) as nearly as the leg's direction allows."""
    length = K.vlen(tip_local)
    if exact_height:
        want = K.vsub(target, pivot)
    else:
        dx, dz = target[0] - pivot[0], target[2] - pivot[2]
        horizontal = min(math.hypot(dx, dz), 0.98 * length)
        scale = horizontal / max(1e-9, math.hypot(dx, dz))
        want = (dx * scale, -math.sqrt(max(0.0, length * length - horizontal * horizontal)), dz * scale)
    swing = K.q_from_to(tip_local, want)
    axis = K.vnorm(want)
    forward = K.qrot(swing, (0.0, 0.0, -1.0))
    desired = (-math.sin(heading), 0.0, -math.cos(heading))

    def flat(v):
        return K.vsub(v, K.vscale(axis, K.vdot(v, axis)))

    a, b = flat(forward), flat(desired)
    if K.vlen(a) < 1e-6 or K.vlen(b) < 1e-6:
        return K.qnorm(swing)
    angle = math.atan2(K.vdot(axis, K.vcross(a, b)), K.vdot(a, b))
    return K.qnorm(K.qmul(K.q_axis_angle(axis, angle), swing))


def _smooth(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return u * u * (3 - 2 * u)


def lowest_corner(rig, joint: str, pos, rot) -> K.Vec3:
    """The lowest corner of a joint's measured part box (canonical): where a tilted rigid leg
    actually meets the floor. Falls back to the leaf tip when the part is not measured."""
    part = rig.raw.get("parts", {}).get(joint)
    if not part:
        return K.vadd(pos[joint], K.qrot(rot[joint], tuple(rig.leaf_tail(joint))))
    rest = part.get("rest_cframe")
    rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    centre = K.vadd(pos[joint], K.qrot(rot[joint], K.vsub(tuple(part["center"]), rig.pivot(joint))))
    q = K.qmul(rot[joint], rest_q)
    sx, sy, sz = part["size"]
    corners = [K.vadd(centre, K.qrot(q, (dx * sx / 2, dy * sy / 2, dz * sz / 2)))
               for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)]
    return min(corners, key=lambda c: c[1])


def step_length(limit: float, rate: float, fps: int) -> int:
    """Frames for one step at this turn rate (radians of twist per frame): half the time the
    other foot takes to reach its limit, so feet can alternate, from 2 frames to 0.2 s."""
    longest = max(2, round(0.2 * fps))
    if abs(rate) < 1e-9:
        return longest
    return int(min(longest, max(2, round(0.5 * limit / abs(rate)))))


def twist_about(q: K.Quat, axis: K.Vec3) -> float:
    """Signed angle (radians) of q's twist about axis (swing-twist decomposition)."""
    proj = K.vdot((q[0], q[1], q[2]), axis)
    return 2.0 * math.atan2(proj, q[3])


class _Scene:
    """What every plant shares: the rig, the frames being solved (edited in place), the authored
    frames they started from, and the game's root track and floor."""

    def __init__(self, rig, prog, locals_f, root_off, roots):
        from .body_pose import anatomy

        ctx = prog.context or {}
        self.rig, self.fps, self.anatomy = rig, prog.fps, anatomy(rig)
        self.hrp = tuple(ctx.get("hrp_offset") or rig.pivot(rig.root_joint))
        self.floor = float(ctx.get("floor_y", 0.0))
        self.locals_f, self.root_off, self.roots = locals_f, root_off, roots
        self.authored = [dict(frame) for frame in locals_f]
        self.authored_root = list(root_off)
        self.F = len(locals_f)
        self.blend = max(2, round(BLEND_SECONDS * prog.fps))
        self.slope_held: set[int] = set()  # planted frames where BODY_SPEED holds the body up
        self.free_swing = FREE_SWING_LIMIT  # degrees a leg no plant holds may swing to clear the floor

    def pose(self, f, authored=False):
        from .geometry import world_transforms

        if authored:
            return world_transforms(self.rig, self.authored[f], self.authored_root[f])
        return world_transforms(self.rig, self.locals_f[f], self.root_off[f])

    def world(self, f, p):
        return self.roots[f].point(K.vsub(p, self.hrp))

    def canonical(self, f, w):
        return K.vadd(self.roots[f].point_to_object(w), self.hrp)

    def corner(self, f, leg) -> float:
        """World height of the leg box's lowest corner in the pose being solved."""
        pos, rot = self.pose(f)
        return self.world(f, lowest_corner(self.rig, leg, pos, rot))[1]

    def lift_offset(self, f, dy):
        self.root_off[f] = (self.root_off[f][0], self.root_off[f][1] + dy, self.root_off[f][2])


class _Plant:
    """One world plant of one rigid leg: its spot, its steps, its ease onto the floor and its
    release back to the clip."""

    def __init__(self, scene: _Scene, index: int, plant: dict[str, Any]):
        key = "right_foot" if plant["foot"] == "right" else "left_foot"
        limb = scene.anatomy.limbs.get(key)
        if limb is None or not limb.rigid:
            raise ValueError(f"world planting supports rigid legs (R6); {key} is not a rigid leg on this rig")
        self.s = scene
        self.foot = plant["foot"]
        self.leg = limb.joints[0]
        self.parent = scene.rig.parent(self.leg)
        self.tip_local = tuple(scene.rig.leaf_tail(self.leg))
        self.length = K.vlen(self.tip_local)
        self.start, self.end = int(plant["start"]), min(int(plant["end"]), scene.F - 1)
        self.limit = math.radians(float(plant.get("twist_limit_deg", TWIST_LIMIT_DEG)))
        explicit = plant.get("step_frames")
        self.swing = max(2, int(explicit)) if explicit else None
        self.ease = min(scene.blend, max(0, (self.end - self.start) // 2))
        self.release = 0  # set once every plant is known
        self.twist0 = 0.0  # radians about the pivot-to-tip line matching the authored leg at the start
        self.touch0 = None  # the foot's height where the plant starts; it eases to the floor from there
        self.W = self.H = self.step = None
        self.previous = self.previous_reach = 0.0
        self.continues = None  # the same foot's plant this one takes the foot over from (too close to let go)
        self.bridge = None  # {f0, f1, to}: a step through the gap before the same foot's next plant, onto its spot
        self.pending_move = False  # taken over away from its own spot: it steps there first
        self.rep = dict(id=f"world_plant_{self.foot}_{index}", kind="world_plant", source="world_feet",
                        foot=self.foot, start=self.start, end=self.end, steps=[],
                        twist_limit_deg=math.degrees(self.limit), tolerance=0.1)

    # --- the clip's own foot -----------------------------------------------------------------
    def authored_reach(self, f) -> float:
        """How far out the clip itself puts this foot (horizontal, in leg lengths)."""
        pos, rot = self.s.pose(f, authored=True)
        tip = K.vadd(pos[self.leg], K.qrot(rot[self.leg], self.tip_local))
        return math.hypot(tip[0] - pos[self.leg][0], tip[2] - pos[self.leg][2]) / self.length

    def authored_spot(self, f, ahead=0.0) -> K.Vec3:
        """Where the clip stands this foot (turned `ahead` about the pelvis): its bottom centre
        horizontally, at the height its lowest corner touches; pulled in only as far as the
        authored stance (or the comfortable reach, when that is wider)."""
        s = self.s
        pos, rot = s.pose(f, authored=True)
        tip = K.vadd(pos[self.leg], K.qrot(rot[self.leg], self.tip_local))
        touch = s.world(f, lowest_corner(s.rig, self.leg, pos, rot))[1]
        if ahead:
            centre = pos[s.anatomy.pelvis]
            tip = K.vadd(centre, K.qrot(K.q_axis_angle((0.0, 1.0, 0.0), ahead), K.vsub(tip, centre)))
        w = s.world(f, tip)
        hip = s.world(f, pos[self.leg])
        dx, dz = w[0] - hip[0], w[2] - hip[2]
        far = math.hypot(dx, dz)
        room = max(0.8 * REACH_LIMIT, self.authored_reach(f)) * self.length
        if far > room:
            w = (hip[0] + dx * room / far, w[1], hip[2] + dz * room / far)
        return (w[0], touch, w[2])

    def authored_heading(self, f, ahead=0.0) -> float:
        _, rot = self.s.pose(f, authored=True)
        return _yaw(K.qmul(self.s.roots[f].quat(), rot[self.leg])) + ahead

    # --- solving the leg -----------------------------------------------------------------------
    def aim(self, pivot, target, heading, exact_height=False):
        world_rot = _leg_rotation(pivot, target, self.tip_local, heading, exact_height=exact_height)
        if self.twist0:
            line = K.vnorm(K.qrot(world_rot, self.tip_local))
            world_rot = K.qnorm(K.qmul(K.q_axis_angle(line, self.twist0), world_rot))
        return world_rot

    def added(self, f, local) -> float:
        """The twist planting adds to the leg about its own long axis, against the clip's leg."""
        return _wrap(twist_about(local, LONG_AXIS) - twist_about(self.s.authored[f][self.leg], LONG_AXIS))

    def planted(self, f, W, H):
        """(local rotation, added twist, reach in leg lengths) for the leg planted over W, facing H."""
        s = self.s
        pos, rot = s.pose(f)
        target = s.canonical(f, W)
        world_rot = self.aim(pos[self.leg], target, H - _yaw(s.roots[f].quat()))
        local = K.qnorm(K.qmul(K.qconj(rot[self.parent]), world_rot))
        reach = math.hypot(target[0] - pos[self.leg][0], target[2] - pos[self.leg][2]) / self.length
        return local, self.added(f, local), reach

    def lifted(self, f, H, direction, lift):
        """The leg swung out about the hip, its foot out from where it hangs at rest (column) toward
        `direction` (world yaw, atan2(x, z)), until its lowest corner stands `lift` above the floor,
        facing H. Along the foot's own line forward or back this is the R6 pendulum."""
        s = self.s
        pos, rot = s.pose(f)
        heading = H - _yaw(s.roots[f].quat())
        hip = s.world(f, pos[self.leg])
        col = self.column(f)
        dx, dz = math.sin(direction), math.cos(direction)
        ox, oz = col[0] - hip[0], col[2] - hip[2]  # the column's offset from the hip joint
        b, c = dx * ox + dz * oz, ox * ox + oz * oz
        want = s.floor + lift
        y, world_rot = want + 0.25, rot[self.leg]
        for _ in range(8):
            drop = max(-self.length, min(hip[1] - y, self.length))
            rho = math.sqrt(max(0.0, self.length * self.length - drop * drop))
            # how far out along the ray from the column the tip meets the leg's sphere (the far side)
            r = -b + math.sqrt(max(0.0, b * b - c + rho * rho))
            tip = (col[0] + dx * r, hip[1] - drop, col[2] + dz * r)
            world_rot = self.aim(pos[self.leg], s.canonical(f, tip), heading, exact_height=True)
            trial = dict(rot)
            trial[self.leg] = world_rot
            low = s.world(f, lowest_corner(s.rig, self.leg, pos, trial))[1]
            if abs(low - want) < 1e-3:
                break
            y += want - low
        return K.qnorm(K.qmul(K.qconj(rot[self.parent]), world_rot))

    def calibrate(self, f, W, H):
        """The heading builds a tilted leg's twist its own way: start from the authored twist instead."""
        self.twist0 = 0.0
        for _ in range(6):
            added = self.planted(f, W, H)[1]
            if abs(added) < 1e-5:
                break
            self.twist0 += added  # about the pivot-to-tip line, which points the other way along the leg

    def hip(self, f) -> K.Vec3:
        pos, _ = self.s.pose(f)
        return self.s.world(f, pos[self.leg])

    def column(self, f) -> K.Vec3:
        """Where this leg's foot hangs with the leg at rest under the pelvis (world): the centre a
        step swings round. On R6 it sits half a stud inside the hip joint."""
        pos, rot = self.s.pose(f)
        return self.s.world(f, K.vadd(pos[self.leg], K.qrot(rot[self.parent], self.tip_local)))

    def plan_arc(self, f0, W0, f1, W1) -> tuple[float, float]:
        """The step's path round the leg's column (where its foot hangs at rest): the foot's
        starting yaw about it and the signed sweep, fixed for the whole step. The foot swings only
        through the outer half round its column (forward, back or out, never toward the other leg),
        so a foot crossing under its hip goes round the outside instead of flipping through it; a
        foot that starts or ends at its column swings toward (or back from) the other end."""
        s = self.s
        c0, c1 = self.column(f0), self.column(f1)
        v0, v1 = (W0[0] - c0[0], W0[2] - c0[2]), (W1[0] - c1[0], W1[2] - c1[2])
        r0, r1 = math.hypot(*v0), math.hypot(*v1)
        fm = (f0 + f1) // 2
        pos, _ = s.pose(fm)
        col, centre = self.column(fm), s.world(fm, pos[s.anatomy.pelvis])
        inward = math.atan2(centre[0] - col[0], centre[2] - col[2])
        t0 = math.atan2(*v0) if r0 >= SMALL_RADIUS else None
        t1 = math.atan2(*v1) if r1 >= SMALL_RADIUS else None
        if t0 is None:
            t0 = t1 if t1 is not None else inward + math.pi
        if t1 is None:
            t1 = t0

        def outside(t):  # the nearest yaw at least a quarter turn from the other leg
            off = _wrap(t - inward)
            return t if abs(off) >= math.pi / 2 else inward + math.copysign(math.pi / 2, off or 1.0)

        t0, t1 = outside(t0), outside(t1)
        short = _wrap(t1 - t0)
        if abs(short) < 1e-9:
            return t0, 0.0
        # of the two ways round, the one that does not pass the other leg's side
        ahead = (inward - t0) % (2 * math.pi) if short > 0 else (t0 - inward) % (2 * math.pi)
        sweep = short if ahead >= abs(short) else short - math.copysign(2 * math.pi, short)
        return t0, sweep

    def comfortable(self, f) -> float:
        """The reach (leg lengths) past which this planted foot steps: REACH_LIMIT, or the clip's
        own stance there with REACH_SLACK more."""
        return max(REACH_LIMIT, self.authored_reach(f) + REACH_SLACK)

    def need(self, g, W, H) -> float:
        """How far the body must rise above the clip's height at frame g for this leg, planted over
        W facing H, to put its lowest corner on the floor (a planted leg's direction does not
        depend on the body's height, so this is one measurement)."""
        from .geometry import world_transforms

        s = self.s
        frame = dict(s.authored[g])
        frame[self.leg] = self.planted(g, W, H)[0]
        pos, rot = world_transforms(s.rig, frame, s.authored_root[g])
        return s.floor - s.world(g, lowest_corner(s.rig, self.leg, pos, rot))[1]

    def _matched_from_hip(self, g, W, H, rise, ux, uz) -> K.Vec3:
        """W moved along its line out from the hip joint (see matched)."""
        hip = self.hip(g)

        def at(r):
            return (hip[0] + ux * r, self.s.floor, hip[2] + uz * r)

        lo, hi = 0.3 * self.length, self.comfortable(g) * self.length
        if hi <= lo:
            return W
        # the need falls as the leg tilts out; find where it equals the body's rise (or come as
        # close as the stance allows: the nearer foot then hovers least)
        if self.need(g, at(lo), H) <= rise:
            return at(lo)
        if self.need(g, at(hi), H) >= rise:
            return at(hi)
        for _ in range(24):
            mid = 0.5 * (lo + hi)
            if self.need(g, at(mid), H) > rise:
                lo = mid
            else:
                hi = mid
        return at(0.5 * (lo + hi))

    def inward(self, g):
        """The level unit direction from this leg's column toward the pelvis centre: the other leg's side."""
        s = self.s
        pos, _ = s.pose(g)
        col, centre = self.column(g), s.world(g, pos[s.anatomy.pelvis])
        dx, dz = centre[0] - col[0], centre[2] - col[2]
        n = math.hypot(dx, dz)
        return (dx / n, dz / n) if n > 1e-6 else None

    def travel(self, g):
        """The level unit direction the body carries this leg's column at frame g (its walk or its
        turn), or None while it moves slower than TRAVEL_MIN."""
        s = self.s
        a, b = max(0, g - 1), min(s.F - 1, g + 1)
        if b <= a:
            return None
        ca, cb = self.column(a), self.column(b)
        dx, dz = cb[0] - ca[0], cb[2] - ca[2]
        n = math.hypot(dx, dz)
        if n * s.fps / (b - a) < TRAVEL_MIN:
            return None
        return (dx / n, dz / n)

    def matched(self, g, W, H, rise) -> K.Vec3:
        """W moved until the foot touches the floor with the body `rise` above the clip's height (the
        other planted foot's need), so the landing neither lifts nor drops the body; within the
        comfortable reach, never toward the other foot. A W out from the hip joint (a wide stance)
        moves along its line from the hip, never nearer than 0.3 leg lengths (closer in, a tilted
        box's corner dips as fast as the leg rises). A W under or inside the hip would move along that
        line toward the other leg (on R6 the hip joint sits half a stud outside the foot's column), so
        it moves on a line out from the column instead: through W with any part toward the other leg
        taken out, or, under the hip, ahead along the way the body carries the leg (a walk lands its
        step ahead). Of the distances that touch, the one nearest W's own (near the column the need is
        not monotonic); a foot that would only hover moves a short way or stays."""
        hip = self.hip(g)
        dx, dz = W[0] - hip[0], W[2] - hip[2]
        far = math.hypot(dx, dz)
        inward = self.inward(g)
        if far >= SMALL_RADIUS and (inward is None or dx * inward[0] + dz * inward[1] <= 0.0):
            return self._matched_from_hip(g, W, H, rise, dx / far, dz / far)
        s = self.s
        col = self.column(g)
        vx, vz = W[0] - col[0], W[2] - col[2]
        inward = self.inward(g)
        if inward is not None:
            into = vx * inward[0] + vz * inward[1]
            if into > 0:
                vx, vz = vx - into * inward[0], vz - into * inward[1]
        r0 = math.hypot(vx, vz)
        here = (col[0] + vx, s.floor, col[2] + vz) if r0 >= SMALL_RADIUS else W
        short = self.need(g, here, H) - rise  # below zero: the other foot holds the body higher, so it hovers
        if abs(short) <= MATCH:
            return here  # it touches (or nearly) where it is
        if r0 >= SMALL_RADIUS:
            ux, uz = vx / r0, vz / r0
        else:
            ahead = self.travel(g)
            if ahead is None:
                return W  # under the hip with the body still: no direction of its own
            (ux, uz), r0 = ahead, 0.0
        hip = self.hip(g)
        ox, oz = col[0] - hip[0], col[2] - hip[2]
        b = ux * ox + uz * oz
        reach = self.comfortable(g) * self.length
        disc = b * b - (ox * ox + oz * oz) + reach * reach
        if disc <= 0.0:
            return W
        hi = -b + math.sqrt(disc)  # the comfortable reach, from the hip, along the line
        if hi <= 0.0:
            return W

        def at(r):
            return (col[0] + ux * r, s.floor, col[2] + uz * r)

        n = max(4, int(math.ceil(hi / 0.1)))
        rs = [hi * i / n for i in range(n + 1)]
        needs = [self.need(g, at(r), H) - rise for r in rs]
        best = None
        for i in range(n):
            a, c = needs[i], needs[i + 1]
            if a == 0.0 or (a > 0.0) != (c > 0.0):
                lo, up = rs[i], rs[i + 1]
                for _ in range(20):
                    mid = 0.5 * (lo + up)
                    if (self.need(g, at(mid), H) - rise > 0.0) == (a > 0.0):
                        lo = mid
                    else:
                        up = mid
                r = 0.5 * (lo + up)
                if best is None or abs(r - r0) < abs(best - r0):
                    best = r
        if short < 0.0:
            # a foot that would hover only meets a body held higher where its tilted corner dips (near the
            # column): worth a short move, not a long step; otherwise it hovers, and the body comes down
            # when the other foot lifts
            return at(best) if best is not None and abs(best - r0) <= SHUFFLE / 2 else here
        if best is None:  # no distance touches with the body there: the one that comes nearest
            best = rs[min(range(n + 1), key=lambda i: (abs(needs[i]), abs(rs[i] - r0)))]
        return at(best)

    # --- a leg the plants do not hold ------------------------------------------------------------
    def swing_axis(self, f) -> K.Vec3:
        """The level axis (canonical) a free leg swings out about: toward where it already leans from
        its column, or forward when it hangs straight down."""
        s = self.s
        pos, rot = s.pose(f)
        tip = s.world(f, K.vadd(pos[self.leg], K.qrot(rot[self.leg], self.tip_local)))
        col = self.column(f)
        v = (tip[0] - col[0], tip[2] - col[2])
        r = math.hypot(*v)
        if r < SMALL_RADIUS:
            pelvis = s.anatomy.pelvis
            ahead = s.world(f, K.vadd(pos[pelvis], K.qrot(rot[pelvis], (0.0, 0.0, -1.0))))
            centre = s.world(f, pos[pelvis])
            fwd = (ahead[0] - centre[0], ahead[2] - centre[2])
            weight = 2.0 * (SMALL_RADIUS - r) / max(1e-9, math.hypot(*fwd))
            v = (v[0] + fwd[0] * weight, v[1] + fwd[1] * weight)
        n = math.hypot(*v) or 1.0
        world_axis = K.vnorm(K.vcross((v[0] / n, 0.0, v[1] / n), (0.0, 1.0, 0.0)))  # + swings the tip out and up
        return K.qrot(K.qconj(s.roots[f].quat()), world_axis)

    def lowest_with(self, f, world_rot) -> float:
        """World height of the leg box's lowest corner with the leg at this (canonical) rotation."""
        s = self.s
        pos, rot = s.pose(f)
        trial = dict(rot)
        trial[self.leg] = world_rot
        return s.world(f, lowest_corner(s.rig, self.leg, pos, trial))[1]

    def clearing_angle(self, f, axis) -> float:
        """The least swing about `axis` (radians) that brings the leg's lowest corner up to the floor, or
        FREE_SWING_LIMIT when that is not enough."""
        _, rot = self.s.pose(f)
        base = rot[self.leg]
        top = math.radians(self.s.free_swing)

        def low(a):
            return self.lowest_with(f, K.qnorm(K.qmul(K.q_axis_angle(axis, a), base)))

        lo = 0.0
        for step in range(1, 31):  # a tilted box first dips its corner, so walk out before refining
            hi = top * step / 30
            if low(hi) >= self.s.floor:
                for _ in range(14):
                    mid = 0.5 * (lo + hi)
                    if low(mid) >= self.s.floor:
                        hi = mid
                    else:
                        lo = mid
                return hi
            lo = hi
        return top

    def swing_out(self, f, axis, angle) -> None:
        s = self.s
        _, rot = s.pose(f)
        world_rot = K.qnorm(K.qmul(K.q_axis_angle(axis, angle), rot[self.leg]))
        s.locals_f[f][self.leg] = K.qnorm(K.qmul(K.qconj(rot[self.parent]), world_rot))

    def target_height(self, f) -> float:
        """The planted foot's lowest corner: eased from where the plant found it onto the floor."""
        floor = self.s.floor
        if self.touch0 is None or not self.ease or f >= self.start + self.ease:
            return floor
        return floor + (self.touch0 - floor) * (1.0 - _smooth((f - self.start) / self.ease))


def _schedule(scene: _Scene, feet: list[_Plant]) -> dict[int, dict[str, tuple]]:
    """Frame by frame: when each foot steps and where it lands. Returns, per frame and leg, what
    the leg does: ("planted", plant, W, H), ("step", plant, step, u) or ("release", plant, b)."""
    wanted: dict[int, dict[str, tuple]] = {}
    lo = min(ft.start for ft in feet)
    hi = max(ft.end + ft.release for ft in feet)
    for f in range(lo, hi + 1):
        active = [ft for ft in feet if ft.start <= f <= ft.end]
        for ft in active:
            if f == ft.start:
                spot = ft.authored_spot(f)
                W, H = (spot[0], scene.floor, spot[2]), ft.authored_heading(f)
                before = ft.continues
                if before is not None and before.W is not None:
                    # taken over from the plant just before: the foot is where that one left it, and
                    # steps to this plant's own spot first when that is elsewhere
                    ft.pending_move = math.hypot(W[0] - before.W[0], W[2] - before.W[2]) >= PIVOT
                    W, H = before.W, before.H
                ft.W, ft.H = W, H
                ft.calibrate(f, ft.W, ft.H)
                ft.previous, ft.previous_reach = 0.0, ft.planted(f, ft.W, ft.H)[2]
        # how long each planted foot can still wait before its twist (or reach) passes its limit
        waiting = {}
        for ft in active:
            if ft.step is not None:
                continue
            _, added, reach = ft.planted(f, ft.W, ft.H)
            if f > ft.start:
                rate, reach_rate = added - ft.previous, reach - ft.previous_reach
            elif f < ft.end:  # the plant's first frame: how it changes into the next
                _, ahead_twist, ahead_reach = ft.planted(f + 1, ft.W, ft.H)
                rate, reach_rate = ahead_twist - added, ahead_reach - reach
            else:
                rate = reach_rate = 0.0
            ft.previous, ft.previous_reach = added, reach
            comfortable = ft.comfortable(f)
            twist_slack = reach_slack = math.inf
            if rate > 1e-9:
                twist_slack = (ft.limit - added) / rate
            elif rate < -1e-9:
                twist_slack = (ft.limit + added) / -rate
            if reach > comfortable:
                reach_slack = 0.0
            elif reach_rate > 1e-9:
                reach_slack = (comfortable - reach) / reach_rate
            swing = ft.swing or step_length(ft.limit, rate, scene.fps)
            limits = min(twist_slack, reach_slack)
            # away from its own spot: due now (but not worth both feet in the air)
            waiting[ft] = (0.0 if ft.pending_move else limits, twist_slack, rate, swing, limits)
        for ft in active:  # a step through the gap before the same foot's next plant, onto that plant's spot
            bridge = ft.bridge
            if bridge is None or f != bridge["f0"] or ft.step is not None:
                continue
            nxt, land = bridge["to"], bridge["f1"]
            spot = nxt.authored_spot(nxt.start)
            W1, H1 = (spot[0], scene.floor, spot[2]), nxt.authored_heading(nxt.start)
            holding = [o for o in active if o is not ft and o.step is None]
            if holding:
                W1 = ft.matched(land, W1, H1, max(o.need(land, o.W, o.H) for o in holding))
            theta0, sweep = ft.plan_arc(f, ft.W, land, W1)
            far = math.hypot(W1[0] - ft.W[0], W1[2] - ft.W[2])
            ft.step = dict(f0=f, f1=land, W0=ft.W, W1=W1, H0=ft.H, H1=H1, theta0=theta0, sweep=sweep,
                           kind="lifted" if far >= SHUFFLE else "shuffle" if far >= PIVOT else "pivot")
            if ft.step["kind"] == "shuffle":
                ft.rep.setdefault("shuffles", []).append([f, land])
            ft.rep["steps"].append([f, land])
            ft.bridge = None
        airborne = [ft for ft in active if ft.step is not None and ft.step["f1"] > f]  # one landing now is down
        # a step must land inside the plant, so a foot whose plant ends within two frames stays
        urgent = sorted((ft for ft in waiting if f + 2 <= ft.end), key=lambda ft: waiting[ft][:2])
        for ft in urgent:
            slack, twist_slack, rate, swing, limits = waiting[ft]
            # the last frame a whole step still lands inside the plant: a foot that would pass its
            # limits before the plant ends steps now, rather than a squeezed step later (or none)
            last_chance = slack < ft.end - f and f + swing >= ft.end
            if airborne:
                # when waiting for the other to land would pass its limits; or, for its last chance to step
                # before the plant ends, when the other lands soon enough that both are up only briefly
                # (quick alternating steps on a fast spin, not a hop: a long step makes this one wait)
                landing = min(o.step["f1"] for o in airborne)
                go = limits <= 1.0 or (last_chance and limits < ft.end - f - 1 and landing - f <= HOP_FRAMES - 2)
            elif ft is urgent[0]:
                # due, or early so the next most urgent foot can step once this one lands
                go = slack <= 1.5 or last_chance or any(waiting[o][0] <= swing + 2 for o in urgent[1:])
            else:
                go = last_chance  # otherwise the most urgent foot goes first
            if not go:
                continue
            holding = [o for o in active if o is not ft and o.step is None]
            # quick enough that a planted foot waiting for its turn need not pass its limits
            room = min((waiting[o][4] for o in holding if o in waiting), default=math.inf)
            if not ft.swing and room < math.inf:
                swing = max(2, min(swing, int(room) - 1))
            land = min(ft.end, f + swing)
            # ahead of the turn by half the limit, so the next plant can absorb 1.5x the limit, at the
            # distance from the hip that touches the floor with the body where the other planted foot
            # holds it then (alone, where its own spot held it): landing neither lifts nor drops it
            ahead = 0.0 if abs(rate) < 1e-9 or ft.pending_move else (-1.0 if rate > 0 else 1.0) * ft.limit / 2
            ft.pending_move = False
            spot = ft.authored_spot(land, ahead)
            W1, H1 = (spot[0], scene.floor, spot[2]), ft.authored_heading(land, ahead)
            rise = max((o.need(land, o.W, o.H) for o in holding), default=ft.need(f, ft.W, ft.H))
            W1 = ft.matched(land, W1, H1, rise)
            theta0, sweep = ft.plan_arc(f, ft.W, land, W1)
            far = math.hypot(W1[0] - ft.W[0], W1[2] - ft.W[2])
            ft.step = dict(f0=f, f1=land, W0=ft.W, W1=W1, H0=ft.H, H1=H1, theta0=theta0, sweep=sweep,
                           kind="lifted" if far >= SHUFFLE else "shuffle" if far >= PIVOT else "pivot")
            if ft.step["kind"] == "shuffle":
                ft.rep.setdefault("shuffles", []).append([f, land])
            ft.rep["steps"].append([f, land])
            airborne.append(ft)
        row = {}
        for ft in active:
            st = ft.step
            if st is None:
                row[ft.leg] = ("planted", ft, ft.W, ft.H)
                continue
            u = (f - st["f0"]) / max(1, st["f1"] - st["f0"])
            if f >= st["f1"]:  # lands
                ft.W, ft.H, ft.step = st["W1"], st["H1"], None
                _, ft.previous, ft.previous_reach = ft.planted(f, ft.W, ft.H)
                row[ft.leg] = ("planted", ft, ft.W, ft.H)
            elif st["kind"] != "lifted":  # a pivot turns the foot on its spot; a shuffle slides it on the floor
                W = K.vlerp(st["W0"], st["W1"], _smooth(u))
                row[ft.leg] = ("planted" if st["kind"] == "pivot" else "shuffle", ft, W,
                               st["H0"] + _wrap(st["H1"] - st["H0"]) * _smooth(u))
            elif f == st["f0"]:  # lifting off: still over its spot, but no longer holding the body
                row[ft.leg] = ("lifting", ft, st["W0"], st["H0"])
            else:
                row[ft.leg] = ("step", ft, st, u)
        for ft in feet:
            if ft.end < f <= ft.end + ft.release:
                row[ft.leg] = ("release", ft, _smooth((f - ft.end) / (ft.release + 1)))
        if row:  # frames between plants (and their releases) stay the clip's own
            wanted[f] = row
    return wanted


def _solve_leg(scene: _Scene, f: int, entry: tuple) -> None:
    kind, ft = entry[0], entry[1]
    if kind in ("planted", "lifting", "shuffle"):
        scene.locals_f[f][ft.leg] = ft.planted(f, entry[2], entry[3])[0]
    elif kind == "step":
        st, u = entry[2], entry[3]
        H = st["H0"] + _wrap(st["H1"] - st["H0"]) * _smooth(u)
        lift = STEP_LIFT * math.sin(math.pi * min(1.0, max(0.0, u)))
        scene.locals_f[f][ft.leg] = ft.lifted(f, H, st["theta0"] + st["sweep"] * u, lift)
    else:  # release: from the leg as the plant left it back to the clip's leg
        scene.locals_f[f][ft.leg] = K.qslerp(scene.locals_f[ft.end][ft.leg], scene.authored[f][ft.leg], entry[2])


def _place_body(scene: _Scene, wanted: dict[int, dict[str, tuple]]) -> None:
    """The Torso height per frame, as an offset from the clip's. Planted feet stand on their floor
    (a body high enough for every planted foot: a rigid leg the turn has pulled in hovers rather
    than the other sinking), and the offset never climbs or drops faster than BODY_SPEED (it rises
    early and settles late around a jump in what the planted feet need, so they hover a little
    there instead of the whole body jolting). Frames with no planted foot (both stepping, or
    releasing) carry the offset over from the planted frames around them, easing it back to the
    clip's own height after the last. Each run of frames the plants touch starts and ends at the
    clip's height."""
    frames = sorted(wanted)
    runs: list[list[int]] = []
    for f in frames:
        if runs and f == runs[-1][-1] + 1:
            runs[-1].append(f)
        else:
            runs.append([f])
    for run in runs:
        offsets: dict[int, float] = {}
        carried = 0.0
        for f in run:
            row = wanted[f]
            for entry in row.values():
                ft = entry[1]
                if entry[0] == "planted" and f == ft.start and ft.touch0 is None:
                    # where the plant finds the foot, with the body as the frames before left it (inside a
                    # run, those frames kept a free leg out of the floor, so it starts no lower than that)
                    scene.lift_offset(f, carried)
                    _solve_leg(scene, f, entry)
                    ft.touch0 = scene.corner(f, ft.leg)
                    if f != run[0]:
                        ft.touch0 = max(ft.touch0, scene.floor)
                    scene.root_off[f] = scene.authored_root[f]
            planted = [(leg, e) for leg, e in row.items() if e[0] == "planted"]
            if not planted:  # a foot shuffling with no other planted carries the body itself
                planted = [(leg, e) for leg, e in row.items() if e[0] == "shuffle"]
            if not planted:
                continue
            lifting = [(leg, e) for leg, e in row.items() if e[0] in ("lifting", "shuffle") and (leg, e) not in planted]
            scene.lift_offset(f, carried)
            for _ in range(6):
                for e in row.values():
                    _solve_leg(scene, f, e)
                # a lifting or shuffling foot may rise with the body but must not sink into the floor
                dy = max([e[1].target_height(f) - scene.corner(f, leg) for leg, e in planted] +
                         [scene.floor - scene.corner(f, leg) for leg, e in lifting])
                scene.lift_offset(f, dy)
                if abs(dy) < 1e-6:
                    break
            offsets[f] = carried = scene.root_off[f][1] - scene.authored_root[f][1]
        known = sorted(offsets)
        curve: dict[int, float] = {f: 0.0 for f in run}
        if known:
            for f in run:
                if known[0] <= f <= known[-1]:
                    a = max(k for k in known if k <= f)
                    b = min(k for k in known if k >= f)
                    curve[f] = offsets[a] if a == b else offsets[a] + (offsets[b] - offsets[a]) * _smooth((f - a) / (b - a))
            speed = BODY_SPEED / scene.fps
            planted_span = [f for f in run if known[0] <= f <= known[-1]]
            for f in planted_span[1:]:
                curve[f] = max(curve[f], curve[f - 1] - speed)
            for f in reversed(planted_span[:-1]):
                curve[f] = max(curve[f], curve[f + 1] - speed)
            for f in planted_span:  # where the limit holds the body above what the planted feet need
                if f in offsets and curve[f] > offsets[f] + 1e-4:
                    scene.slope_held.add(f)
            # before the first planted frame the body stands where that frame puts it; after the last it
            # eases back to the clip's height from where the limit left it (not from the unclamped
            # offset, which would jolt it by the difference)
            a, b = known[-1], run[-1] + 1
            for f in run:
                if f < known[0]:
                    curve[f] = curve[known[0]]
                elif f > a:
                    curve[f] = curve[a] * (1.0 - _smooth((f - a) / (b - a)))
        for f in run:
            scene.root_off[f] = (scene.root_off[f][0], scene.authored_root[f][1] + curve[f], scene.root_off[f][2])
            if f in offsets:
                continue
            for _ in range(4):
                for e in wanted[f].values():
                    _solve_leg(scene, f, e)
                # no foot stands here, so nothing hovers if the body rises for a lifting or shuffling foot (a
                # releasing leg swings clear of the floor instead: _clear_free_legs)
                sinking = [scene.floor - scene.corner(f, leg) for leg, e in wanted[f].items()
                           if e[0] in ("lifting", "shuffle")]
                dy = max([0.0] + sinking)
                if dy < 1e-6:
                    break
                scene.lift_offset(f, dy)
    for f in frames:  # every leg solved for its final body height
        for e in wanted[f].values():
            _solve_leg(scene, f, e)


def _clear_free_legs(scene: _Scene, wanted: dict[int, dict[str, tuple]]) -> dict[str, list[int]]:
    """While plants hold the body, a rigid leg that is not planted (a free leg, or one releasing back to
    the clip) is not put through the floor. A leg whose lowest corner the body's new height sinks more
    than ON_FLOOR / 2 swings out about its hip, toward where it already leans (forward, when it hangs
    straight down), by the least angle that puts that corner on the floor; the swing eases in and out
    over BLEND_SECONDS around the frames that need it, so the leg never pops. Returns the frames each
    leg was swung on."""
    legs = {}
    for key, side in (("right_foot", "right"), ("left_foot", "left")):
        limb = scene.anatomy.limbs.get(key)
        if limb is not None and limb.rigid:
            legs[side] = _Plant(scene, -1, dict(foot=side, start=0, end=0))

    def free(f, leg):
        entry = wanted.get(f, {}).get(leg.leg)
        return f in wanted and (entry is None or entry[0] == "release")  # not planted, lifting or stepping

    swung: dict[str, list[int]] = {}
    span = scene.blend
    if scene.free_swing <= 0.0:  # the plants keep other legs as the clip has them
        return swung
    for side, leg in legs.items():
        needed = {f: leg.clearing_angle(f, leg.swing_axis(f)) for f in sorted(wanted)
                  if free(f, leg) and scene.corner(f, leg.leg) < scene.floor - ON_FLOOR / 2}
        angles: dict[int, float] = {}
        for f, a in needed.items():
            for d in range(-span, span + 1):
                if free(f + d, leg):
                    w = _smooth(1.0 - abs(d) / (span + 1))
                    angles[f + d] = max(angles.get(f + d, 0.0), a * w)
        for g in sorted(angles):
            if angles[g] > 1e-6:
                leg.swing_out(g, leg.swing_axis(g), angles[g])
                swung.setdefault(side, []).append(g)
    return swung


def _report(scene: _Scene, feet: list[_Plant], wanted: dict[int, dict[str, tuple]]) -> list[dict[str, Any]]:
    last_step: dict[str, tuple] = {}
    for f in sorted(wanted):
        pos, rot = scene.pose(f)
        for leg, entry in wanted[f].items():
            kind, ft = entry[0], entry[1]
            if kind == "release":
                continue
            rep = ft.rep
            tip = scene.world(f, K.vadd(pos[leg], K.qrot(rot[leg], ft.tip_local)))
            low = scene.world(f, lowest_corner(scene.rig, leg, pos, rot))[1]
            if kind == "planted":
                rep["max_twist_deg"] = max(rep.get("max_twist_deg", 0.0),
                                           abs(math.degrees(ft.added(f, scene.locals_f[f][leg]))))
                W = entry[2]
                slide = math.hypot(tip[0] - W[0], tip[2] - W[2])
                if slide > rep.get("max_slide", 0.0):
                    rep["max_slide"], rep["worst_frame"] = slide, f
                # measured against the floor (eased in over the plant's first frames), never a spot's own height
                off = abs(low - ft.target_height(f))
                rep["max_vertical_error"] = max(rep.get("max_vertical_error", 0.0), off)
                if slide > rep["tolerance"] or off > rep["tolerance"]:
                    rep.setdefault("failed_frames", []).append(f)
                if off > rep["tolerance"]:
                    rep.setdefault("_hover", []).append(f)
                last = last_step.pop(leg, None)
                if last is not None and last[0] == f - 1 and last[3] == "shuffle":  # a shuffle's last slide in
                    rep["shuffle_travel"] = rep.get("shuffle_travel", 0.0) + math.hypot(tip[0] - last[1][0],
                                                                                        tip[2] - last[1][2])
            else:  # a step: how far the foot moves while it is still on the floor (a slide, not a step)
                last = last_step.get(leg)
                if last is not None and last[0] == f - 1:
                    moved = math.hypot(tip[0] - last[1][0], tip[2] - last[1][2])
                    if kind == "shuffle":  # a short step that slides by design
                        rep["shuffle_travel"] = rep.get("shuffle_travel", 0.0) + moved
                    elif max(low, last[2]) < scene.floor + ON_FLOOR:
                        rep["step_floor_travel"] = rep.get("step_floor_travel", 0.0) + moved
                last_step[leg] = (f, tip, low, kind)
                if kind == "shuffle":  # it slides along the floor: off it, it floats
                    rep["max_shuffle_hover"] = max(rep.get("max_shuffle_hover", 0.0), low - scene.floor)
                else:
                    rep["max_step_lift"] = max(rep.get("max_step_lift", 0.0), low - scene.floor)
            rep["max_root_adjustment"] = max(rep.get("max_root_adjustment", 0.0),
                                             abs(scene.root_off[f][1] - scene.authored_root[f][1]))
    together = _legs_together(scene, wanted)
    reports = []
    for ft in feet:
        rep = ft.rep
        for key in ("max_slide", "max_twist_deg", "max_vertical_error", "max_root_adjustment"):
            rep.setdefault(key, 0.0)  # a plant that never slides (or twists) still reports it
        rep["max_error"] = rep["max_slide"]
        rep["max_orientation_error_deg"] = max(0.0, rep.get("max_twist_deg", 0.0) - rep["twist_limit_deg"])
        rep.setdefault("failed_frames", [])
        rep["failed_frames_count"] = len(rep["failed_frames"])
        rep["failed_frames"] = rep["failed_frames"][:24]
        if ft.touch0 is not None and ft.ease and abs(ft.touch0 - scene.floor) > ON_FLOOR:
            rep["eases_onto_floor"] = dict(frames=[ft.start, ft.start + ft.ease],
                                           from_height=round(ft.touch0 - scene.floor, 5))
        if ft.release:
            rep["release_frames"] = [ft.end + 1, ft.end + ft.release]
        why, warnings = [], []
        if rep["max_error"] > rep["tolerance"]:
            why.append(f"a planted foot slides {rep['max_error']:.2f} studs")
        hover = rep.pop("_hover", [])
        if rep.get("max_vertical_error", 0.0) > rep["tolerance"]:
            if hover and 2 * sum(1 for f in hover if f in scene.slope_held) >= len(hover):
                why.append(f"a planted foot stands {rep['max_vertical_error']:.2f} studs off the floor where the body "
                           f"moves down no faster than {BODY_SPEED:g} studs a second (it eases rather than jolts)")
            else:
                why.append(f"a planted foot stands {rep['max_vertical_error']:.2f} studs off the floor "
                           "(rigid legs cannot both touch while the body turns over them)")
        if rep.get("max_twist_deg", 0.0) > rep["twist_limit_deg"] + 1e-6:
            why.append(f"the leg twists {rep['max_twist_deg']:.0f} deg, past the limit")
        if rep.get("max_shuffle_hover", 0.0) > SHUFFLE_HOVER:
            why.append(f"a shuffling foot rises {rep['max_shuffle_hover']:.2f} studs off the floor")
        span = range(ft.start, ft.end + 1)
        up = _runs([f for f in span if f in together["both_up"]])
        if up:
            rep["both_feet_up"] = up
            longest = max(up, key=lambda r: r[1] - r[0])
            if longest[1] - longest[0] + 1 >= HOP_FRAMES:
                why.append(f"both feet leave the floor for {longest[1] - longest[0] + 1} frames (f{longest[0]}-"
                           f"{longest[1]}): a hop, not alternating steps")
        crossed = _runs([f for f in span if f in together["crossed"]])
        if crossed:
            rep["feet_crossed"] = crossed
            why.append(f"the feet cross (f{crossed[0][0]}-{crossed[0][1]}): the legs swap sides")
        overlaps = [(together["overlap"][f], f) for f in span if f in together["overlap"]]
        if overlaps:
            depth, worst = max(overlaps)
            rep["max_leg_overlap"] = max(0.0, depth)
            if depth > LEG_OVERLAP and not crossed:
                why.append(f"the legs pass {depth:.2f} studs into each other (f{worst})")
        moves = together["steps"].get(ft.leg, {})
        fast = [(moves[f], f) for f in span if f in moves]
        if fast:
            speed, at = max((m[0], f) for m, f in fast)
            turn, turn_at = max((m[1], f) for m, f in fast)
            rep["max_step_speed"], rep["max_step_turn_deg"] = speed, turn
            if speed > FAST_STEP or turn > FAST_TURN_DEG:
                warnings.append(f"a step moves the foot at {speed:.0f} studs/s (f{at}) and turns the leg {turn:.0f} deg "
                                f"in a frame (f{turn_at}): faster than a foot can follow the turn")
        rep["status"] = "failed" if why else "passed"
        if why:
            rep["failed_because"] = why
        if warnings:
            rep["warnings"] = warnings
        for key in ("max_twist_deg", "max_slide", "max_vertical_error", "max_root_adjustment", "max_error",
                    "max_orientation_error_deg", "step_floor_travel", "max_step_lift", "shuffle_travel",
                    "max_shuffle_hover", "max_leg_overlap", "max_step_speed", "max_step_turn_deg"):
            if key in rep:
                rep[key] = round(rep[key], 5)
        reports.append(rep)
    return reports


def _runs(frames: list[int]) -> list[list[int]]:
    """Consecutive frames as [first, last] runs."""
    out: list[list[int]] = []
    for f in frames:
        if out and f == out[-1][1] + 1:
            out[-1][1] = f
        else:
            out.append([f, f])
    return out


def _leg_box(scene: _Scene, leg: str, pos, rot):
    """A leg's measured part box (centre, unit axes, half extents), canonical, or None unmeasured."""
    part = scene.rig.raw.get("parts", {}).get(leg)
    if not part:
        return None
    rest = part.get("rest_cframe")
    rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    centre = K.vadd(pos[leg], K.qrot(rot[leg], K.vsub(tuple(part["center"]), scene.rig.pivot(leg))))
    q = K.qmul(rot[leg], rest_q)
    return centre, [K.qrot(q, a) for a in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))], \
        [s / 2 for s in part["size"]]


def _legs_together(scene: _Scene, wanted: dict[int, dict[str, tuple]]) -> dict[str, Any]:
    """Over the plants' frames: frames with both feet off the floor, frames where the plants cross the
    feet (the right foot left of the left across the pelvis, where the clip has them uncrossed), how far
    the leg boxes pass into each other beyond the clip's own overlap, and per stepping leg each frame's
    foot speed (studs/s) and leg turn (deg)."""
    from .craft import _box_depth

    legs = []
    for key in ("right_foot", "left_foot"):
        limb = scene.anatomy.limbs.get(key)
        if limb is not None and limb.rigid:
            legs.append(limb.joints[0])
    out: dict[str, Any] = dict(both_up=set(), crossed=set(), overlap={}, steps={})
    if len(legs) != 2:
        return out
    pelvis = scene.anatomy.pelvis
    previous: dict[str, tuple] = {}

    def apart(pos, rot):
        tips = [K.vadd(pos[leg], K.qrot(rot[leg], tuple(scene.rig.leaf_tail(leg)))) for leg in legs]
        return K.vdot(K.vsub(tips[0], tips[1]), K.qrot(rot[pelvis], (1.0, 0.0, 0.0)))

    def depth(pos, rot):
        boxes = [_leg_box(scene, leg, pos, rot) for leg in legs]
        return _box_depth(*boxes) if all(boxes) else None

    for f in sorted(wanted):
        pos, rot = scene.pose(f)
        pos_a, rot_a = scene.pose(f, authored=True)
        row = wanted[f]
        down = []
        for leg in legs:
            entry = row.get(leg)
            kind = entry[0] if entry else None
            if kind in ("planted", "shuffle", "lifting"):
                down.append(True)
            elif kind == "step":
                down.append(False)
            else:  # free or releasing: where the leg is
                down.append(scene.world(f, lowest_corner(scene.rig, leg, pos, rot))[1] <= scene.floor + 0.05)
            tip = scene.world(f, K.vadd(pos[leg], K.qrot(rot[leg], tuple(scene.rig.leaf_tail(leg)))))
            world_rot = K.qmul(scene.roots[f].quat(), rot[leg])
            last = previous.get(leg)
            if kind in ("step", "shuffle") and last is not None and last[0] == f - 1:
                out["steps"].setdefault(leg, {})[f] = (math.hypot(tip[0] - last[1][0], tip[2] - last[1][2]) * scene.fps,
                                                       K.q_angle_deg(last[2], world_rot))
            previous[leg] = (f, tip, world_rot)
        if not any(down):
            out["both_up"].add(f)
        if apart(pos, rot) < 0.0 <= apart(pos_a, rot_a):
            out["crossed"].add(f)
        now, authored = depth(pos, rot), depth(pos_a, rot_a)
        if now is not None:
            out["overlap"][f] = now - max(0.0, authored or 0.0)
    return out


def plant_world_feet(rig, prog, locals_f: list[dict[str, K.Quat]], root_off: list[K.Vec3], roots) -> list[dict[str, Any]]:
    """Solve prog.world_plants in place (legs and Torso height) and return one report per plant.
    roots: the HumanoidRootPart per frame (scene_context.world_roots); without a scene context the
    clip's own space (the HumanoidRootPart left in place).

    Planting adds twist to the leg (about its own long axis, relative to the pelvis) as the body
    turns over a still foot; that added twist is what the limit bounds. A step lands the foot
    rotated ahead of the turn by half the limit, so the next plant can absorb 1.5x the limit.
    Feet are scheduled together, frame by frame: with two feet planted, the more urgent one steps
    when due, or early when the other will need its turn before this one could land; a foot in
    the air makes the other wait unless waiting would pass its own limit. So a turn reads as
    alternating steps, not a hop."""
    plants = prog.world_plants or []
    if not plants:
        return []
    ctx = prog.context or {}
    if roots is None and not ctx:
        from .game_context import CF

        roots = [CF.from_quat(tuple(ctx.get("hrp_offset") or rig.pivot(rig.root_joint)), K.IDENTITY)] * len(locals_f)
    if roots is None or len(roots) != len(locals_f):
        raise ValueError("world planting needs the scene context's root track for every frame")
    scene = _Scene(rig, prog, locals_f, root_off, roots)
    scene.free_swing = min(float(p.get("free_leg_swing_deg", FREE_SWING_LIMIT)) for p in plants)
    feet = [_Plant(scene, index, plant) for index, plant in enumerate(plants)]
    for ft in sorted(feet, key=lambda p: p.start):
        nxt = min((o for o in feet if o.leg == ft.leg and o.start > ft.end), key=lambda o: o.start, default=None)
        if nxt is not None and nxt.start - ft.end - 1 < scene.blend:
            # too close to let the foot go back to the clip and return: through the gap it steps onto the next
            # plant's spot, landing as that plant begins (a single frame's gap: it holds), and the next plant
            # takes the foot from there
            gap = nxt.start - ft.end - 1
            if gap >= 2:
                ft.bridge = dict(f0=ft.end, f1=nxt.start - 1, to=nxt)
                ft.rep["steps_through"] = [ft.end + 1, nxt.start - 1]
            elif gap == 1:
                ft.rep["held_through"] = [ft.end + 1, nxt.start - 1]
            ft.end, ft.release, nxt.continues = nxt.start - 1, 0, ft
        else:
            # back to the clip after the span; none at the clip's end
            following = nxt.start if nxt is not None else scene.F
            ft.release = max(0, min(scene.blend, following - ft.end - 1, scene.F - 1 - ft.end))
    wanted = _schedule(scene, feet)
    _place_body(scene, wanted)
    swung = _clear_free_legs(scene, wanted)
    reports = _report(scene, feet, wanted)
    legs = {side: scene.anatomy.limbs.get(f"{side}_foot") for side in ("right", "left")}
    for rep in reports:  # say where the plants kept the other leg out of the floor, and where they could not
        other = "left" if rep["foot"] == "right" else "right"
        frames = [f for f in swung.get(other, []) if rep["start"] <= f <= rep["end"]]
        if frames:
            rep["other_leg_kept_off_floor"] = [frames[0], frames[-1]]
        limb = legs[other]
        if limb is None or not limb.rigid:
            continue
        dips = [(scene.floor - scene.corner(f, limb.joints[0]), f) for f in range(rep["start"], rep["end"] + 1)
                if f in wanted and (wanted[f].get(limb.joints[0]) is None or wanted[f][limb.joints[0]][0] == "release")]
        depth, at = max(dips, default=(0.0, None))
        if depth > ON_FLOOR:
            rep["other_leg_dips"] = round(depth, 5)
            rep.setdefault("warnings", []).append(
                f"the {other} leg, which no plant holds, dips {depth:.2f} studs under the floor (f{at}): clearing it "
                f"would swing it more than {scene.free_swing:g} deg from the clip's pose")
    return reports
