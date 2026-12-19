"""The puppet: one frame of body controls put onto a measured humanoid rig.

R6 limbs are single blocks with no elbow or knee. Turning about a fixed socket is all a block can do
if nothing else moves, so it swings like a pendulum: no straight punch, no crouch without the splits,
no hands together. Hand animators solve it by also sliding the block along its socket, which a
Roblox Pose carries as a position beside its rotation. Here an arm or leg always ends exactly at the hand
or foot point it is given: the block lies along the line from its socket and slides in (a chambered fist,
a crouch: the block's far end hides in or behind the torso) or out (a reaching strike). R15 limbs bend
instead, and keep their sockets.
"""

from __future__ import annotations

import math
from typing import Any, NamedTuple, Optional

from .. import kinematics as K

Vec3 = K.Vec3
Quat = K.Quat

UP: Vec3 = (0.0, 1.0, 0.0)
DOWN: Vec3 = (0.0, -1.0, 0.0)
AHEAD: Vec3 = (0.0, 0.0, -1.0)
SIDES = ("r", "l")
SIGN = {"r": 1.0, "l": -1.0}

# How far an R6 limb may slide, as a share of its natural length from the socket.
ARM_MIN, ARM_MAX = 0.12, 1.5
LEG_MIN, LEG_MAX = 0.28, 1.14


def rad(deg: float) -> float:
    return deg * math.pi / 180.0


def ruf(v) -> Vec3:
    """[right, up, forward] as Roblox axes."""
    return (float(v[0]), float(v[1]), -float(v[2]))


def to_ruf(v: Vec3) -> tuple[float, float, float]:
    return (v[0], v[1], -v[2])


def rotvec(x: float, y: float, z: float) -> Quat:
    """A rotation from its axis times its angle in degrees."""
    a = math.sqrt(x * x + y * y + z * z)
    return K.q_axis_angle((x, y, z), rad(a)) if a > 1e-9 else K.IDENTITY


def yaw_q(turn: float) -> Quat:
    """Turned to the right by this many degrees (clockwise from above)."""
    return K.q_axis_angle(UP, rad(-turn))


def smooth(a: float, b: float, x: float) -> float:
    if a == b:
        return 0.0 if x < a else 1.0
    u = min(1.0, max(0.0, (x - a) / (b - a)))
    return u * u * (3.0 - 2.0 * u)


def hips_turn(turn: float) -> float:
    """How far the hips turn under a chest turned this far: the waist takes up to half a right angle."""
    return turn - 0.55 * max(-90.0, min(90.0, turn))


class Torso(NamedTuple):
    """Where the body is on one frame (world axes, y = 0 on the floor)."""

    root_q: Quat          # the way the whole character is turned (facing, flips)
    root_p: Vec3          # where its spot is
    hip_p: Vec3           # between the hips
    hip_q: Quat
    chest_p: Vec3         # R6: the torso's centre; R15: between the shoulders
    chest_q: Quat


class Puppet:
    """What every humanoid puppet offers. floor-relative metres are studs."""

    kind = "?"
    rigid = False
    hip_height = 2.0      # rest height of the hips over the floor
    centre_height = 3.0   # what flips turn about
    arm = 1.5             # socket to fist, arm at its natural length
    leg = 2.0
    shoulder_half = 1.5
    hip_half = 0.5
    chest_height = 3.5
    head_height = 4.5

    def __init__(self, rig):
        self.rig = rig
        self.floor = float(rig.raw.get("ground_y", 0.0))

    # -- placing the body
    def root(self, x, y, z, face, flip, roll) -> tuple[Quat, Vec3]:
        q = yaw_q(face)
        if flip or roll:
            q = K.qmul(q, K.qmul(K.q_axis_angle((1, 0, 0), rad(-flip)), K.q_axis_angle((0, 0, 1), rad(-roll))))
        return q, (x, y, -z)

    def place(self, root_q: Quat, root_p: Vec3, p: Vec3) -> Vec3:
        """A point of the character's own space (floor at its spot, unturned) in the world."""
        pivot = (0.0, self.centre_height, 0.0)
        return K.vadd(K.vadd(root_p, pivot), K.qrot(root_q, K.vsub(p, pivot)))

    def unplace(self, root_q: Quat, root_p: Vec3, p: Vec3) -> Vec3:
        pivot = (0.0, self.centre_height, 0.0)
        return K.vadd(pivot, K.qrot(K.qconj(root_q), K.vsub(K.vsub(p, root_p), pivot)))

    @staticmethod
    def spine(turn, lean, tilt) -> Quat:
        """The chest over the hips: the spine leans and tilts toward the character's own front and
        right, and the chest twists about it."""
        return K.qmul(rotvec(-lean, 0.0, -tilt), yaw_q(turn))

    def joints_of(self) -> set[str]:
        raise NotImplementedError


def _twist_free(d: Vec3) -> Quat:
    """A hanging limb (pointing down, its front face ahead) swung to point along d, the way an arm
    raises: forward and over the top in front, out to the side sideways."""
    low = K.q_from_to(DOWN, d)
    w = smooth(0.25, 0.8, d[1])
    if w <= 0.0:
        return low
    high = K.qmul(K.q_from_to(UP, d), K.q_axis_angle((1, 0, 0), math.pi))
    return K.qslerp(low, high, w)


class R6Puppet(Puppet):
    kind = "r6"
    rigid = True

    def __init__(self, rig, anatomy):
        super().__init__(rig)
        self.torso = anatomy.pelvis
        self.head = anatomy.head
        self.limb = {("arm", s): anatomy.limbs[k].joints[0] for s, k in (("r", "right_hand"), ("l", "left_hand"))}
        self.limb.update({("leg", s): anatomy.limbs[k].joints[0] for s, k in (("r", "right_foot"), ("l", "left_foot"))})
        f = (0.0, self.floor, 0.0)
        pivot = {j: K.vsub(rig.pivot(j), f) for j in rig.joints}
        self.pivot = pivot
        self.tail = {j: tuple(rig.chains[anatomy.limbs[k].chain]["effector_offset"])
                     for k in anatomy.limbs for j in anatomy.limbs[k].joints}
        self.rest = pivot[self.torso]
        c = self.rest
        arm, leg = self.limb["arm", "r"], self.limb["leg", "r"]
        self.arm = abs(self.tail[arm][1])
        self.leg = abs(self.tail[leg][1])
        # sockets on the limbs' own centre lines, from the torso's centre
        self.shoulder_at = {s: K.vsub(K.vadd(pivot[self.limb["arm", s]], (self.tail[self.limb["arm", s]][0], 0.0, 0.0)), c)
                            for s in SIDES}
        self.hip_at = {s: K.vsub(K.vadd(pivot[self.limb["leg", s]], (self.tail[self.limb["leg", s]][0], 0.0, 0.0)), c)
                       for s in SIDES}
        self.hip_height = c[1] + self.hip_at["r"][1]
        self.centre_height = c[1]
        self.hips_below = c[1] - self.hip_height
        self.shoulder_half = abs(self.shoulder_at["r"][0])
        self.hip_half = abs(self.hip_at["r"][0])
        self.chest_height = c[1] + self.shoulder_at["r"][1]
        parts = rig.raw.get("parts", {})
        head_part = parts.get(self.head) if self.head else None
        self.head_height = (head_part["center"][1] - self.floor) if head_part else c[1] + 1.5
        self.block = {j: tuple(parts[j]["size"]) if j in parts else (1.0, 2.0, 1.0) for j in self.limb.values()}

    def body(self, root_q, root_p, right, up, forward, turn, lean, tilt) -> Torso:
        hip = (right, self.hip_height + up, -forward)
        q = self.spine(turn, lean, tilt)
        centre = K.vadd(hip, K.qrot(q, (0.0, self.hips_below, 0.0)))
        world_q = K.qmul(root_q, q)
        # the legs hang from hips that twist about half as far as the chest, as a waist would let them
        hip_q = K.qmul(root_q, self.spine(hips_turn(turn), lean, tilt))
        return Torso(root_q, root_p, self.place(root_q, root_p, hip), hip_q,
                     self.place(root_q, root_p, centre), world_q)

    def shoulder(self, t: Torso, side: str) -> Vec3:
        return K.vadd(t.chest_p, K.qrot(t.chest_q, self.shoulder_at[side]))

    def hip(self, t: Torso, side: str) -> Vec3:
        return K.vadd(t.hip_p, K.qrot(t.hip_q, (self.hip_at[side][0], 0.0, 0.0)))

    def settle(self, root_q, root_p, right, forward, turn, lean, tilt, feet, reach: float) -> float:
        """How high the hips can be (0 = standing, below 0 = lower) with each foot's leg at most
        ``reach`` of its length. feet: [(world foot point, how much it holds the body down 0..1)]."""
        q = self.spine(hips_turn(turn), lean, tilt)
        limit = 0.6
        for side, foot, holds in feet:
            if holds <= 0.0:
                continue
            local = self.unplace(root_q, root_p, foot)
            hip = K.vadd((right, self.hip_height, -forward), K.qrot(q, (self.hip_at[side][0], 0.0, 0.0)))
            across = math.hypot(hip[0] - local[0], hip[2] - local[2])
            length = self.leg * reach
            rise = math.sqrt(max(length * length - across * across, (0.35 * self.leg) ** 2))
            limit = min(limit, local[1] + rise - hip[1] + (1.0 - holds) * 3.0)
        return limit

    def pull_in(self, t: Torso, side: str, foot: Vec3, reach: float) -> tuple[Vec3, float]:
        """A standing foot the leg cannot reach drags along the floor toward the body instead of
        hanging in the air or hauling the body down. Returns the foot and how far it came."""
        hip = self.hip(t, side)
        local_hip, local = self.unplace(t.root_q, t.root_p, hip), self.unplace(t.root_q, t.root_p, foot)
        height = local_hip[1] - local[1]
        length = self.leg * reach
        most = math.sqrt(max(length * length - height * height, 0.04))
        dx, dz = local[0] - local_hip[0], local[2] - local_hip[2]
        across = math.hypot(dx, dz)
        if across <= most or across < 1e-6:
            return foot, 0.0
        k = most / across
        moved = (local_hip[0] + dx * k, local[1], local_hip[2] + dz * k)
        return self.place(t.root_q, t.root_p, moved), across - most

    # -- limbs
    def carry(self, t: Torso, side: str, d: Vec3) -> Vec3:
        """How far the shoulder itself comes round: forward when an arm crosses the body (a block pointing
        inward would lie inside the chest), and in when it points out, where it hangs from the side of
        its block and not the middle."""
        local = K.qrot(K.qconj(t.chest_q), d)
        inward = -SIGN[side] * local[0]
        if inward < 0.0:
            out = 0.64 * abs(self.tail[self.limb["arm", side]][0]) * smooth(0.1, 1.0, -inward)
            return K.qrot(t.chest_q, (-SIGN[side] * out, 0.0, 0.0))
        k = smooth(0.1, 0.85, inward)
        if k <= 0.0:
            return (0.0, 0.0, 0.0)
        # raised arms pass in front of the face, so they come further forward
        ahead = -0.85 if local[2] <= 0.35 else 0.75
        return K.qrot(t.chest_q, (-SIGN[side] * 0.35 * k, -0.1 * k, ahead * k * smooth(-1.0, -0.2, -abs(local[1]))
                                  + (-0.55 if ahead < 0 else 0.4) * k * smooth(0.2, 1.0, abs(local[1]))))

    def arm_rotation(self, t: Torso, side: str, d: Vec3, rel: Optional[Quat] = None, roll: float = 0.0) -> Quat:
        """World rotation of an arm block along d. ``rel``: the chest-relative rotation to stay close
        to (the blend of the poses either side), so the block never spins about itself on the way."""
        base = K.qmul(t.chest_q, rel if rel is not None else _twist_free(K.qrot(K.qconj(t.chest_q), d)))
        q = K.qmul(K.q_from_to(K.qrot(base, DOWN), d), base)
        return K.qmul(q, K.q_axis_angle(UP, rad(roll))) if roll else q

    def blade_rotation(self, d: Vec3, blade: Vec3) -> Quat:
        """An arm along d turned so what it holds (which points out of the arm's front) points along blade."""
        return K.quat_from_dir_and_hint(DOWN, d, AHEAD, blade)

    def leg_pose(self, t: Torso, side: str, foot: Vec3, toe: float, planted: float) -> tuple[Quat, Vec3, float]:
        """(world rotation, sole centre, how far past or short of its length) of a leg standing at foot.
        toe: which way the block is turned in the character's own space; planted 0..1."""
        hip0 = self.hip(t, side)
        up_q, size = t.root_q, self.block[self.limb["leg", side]]
        asked = foot
        for step in range(3):
            v = K.vsub(hip0, foot)
            dist = max(1e-6, K.vlen(v))
            tucked = max(0.0, self.leg - dist)
            hip = K.vadd(hip0, K.qrot(t.hip_q, (0.0, 0.5 * tucked, 0.0)))
            u = K.vnorm(K.vsub(hip, foot))
            local = K.qrot(K.qconj(up_q), u)
            q = K.qmul(up_q, K.qmul(K.q_from_to(UP, local), yaw_q(toe)))
            if planted <= 0.0 or step == 2:
                break
            # a leaning block stands on its lower edge, a little sunk so it reads as standing
            m = K.mat_from_quat(q)
            edge = 0.5 * (abs(m[1][0]) * size[0] + abs(m[1][2]) * size[2])
            foot = (asked[0], asked[1] + 0.62 * edge * planted, asked[2])
        dist = K.vlen(K.vsub(hip0, foot))
        # a leg drawn up into the torso stands a hair proud of it: faces lying in one plane flicker in the game
        hidden = smooth(0.02, 0.2, self.leg - dist)
        if hidden > 0.0:
            foot = K.vadd(foot, K.qrot(t.hip_q, (0.02 * SIGN[side] * hidden, 0.0, -0.035 * hidden)))
        over = 0.0
        if dist > self.leg * LEG_MAX:
            over = dist - self.leg * LEG_MAX
            foot = K.vadd(hip0, K.vscale(K.vnorm(K.vsub(foot, hip0)), self.leg * LEG_MAX))
        elif dist < self.leg * LEG_MIN:
            over = dist - self.leg * LEG_MIN
        return q, foot, over

    def solve(self, t: Torso, arms, legs, head_q: Quat, head_push: Vec3 = (0.0, 0.0, 0.0)):
        """arms: side -> (fist point, world rotation); legs: side -> (sole point, world rotation).
        Returns (local rotations, root offset, local slides)."""
        inv = K.qconj(t.chest_q)
        quats = {self.torso: t.chest_q}
        slides: dict[str, Vec3] = {}
        for kind, ends in (("arm", arms), ("leg", legs)):
            for side, (point, q) in ends.items():
                j = self.limb[kind, side]
                socket = K.vadd(t.chest_p, K.qrot(t.chest_q, K.vsub(self.pivot[j], self.rest)))
                at = K.vsub(point, K.qrot(q, self.tail[j]))
                quats[j] = K.qnorm(K.qmul(inv, q))
                slides[j] = K.qrot(inv, K.vsub(at, socket))
        if self.head:
            quats[self.head] = K.qnorm(K.qmul(inv, head_q))
            if any(head_push):
                slides[self.head] = head_push
        return quats, K.vsub(t.chest_p, self.rest), slides

    def joints_of(self):
        return {self.torso, self.head, *self.limb.values()} - {None}


class BendCurve:
    """Distance along a measured hinge's extension arc, including socket offsets."""

    def __init__(self, upper, lower, axis, limit):
        from ..body_pose import _hinge_terms

        base, c0, c1, c2 = _hinge_terms(upper, lower, axis)
        self.base = base + 2.0 * c0
        self.span = 2.0 * math.hypot(c1, c2)
        self.phase = math.atan2(c2, c1)
        self.limit = limit

    def angle(self, length):
        c = (length * length - self.base) / max(self.span, 1e-9)
        return min(self.limit, max(0.0, self.phase + math.acos(min(1.0, max(-1.0, c)))))

    def length(self, a, b, w):
        a, b = self.angle(a), self.angle(b)
        flex = a + (b - a) * w
        return math.sqrt(max(0.0, self.base + self.span * math.cos(flex - self.phase)))


class R15Puppet(Puppet):
    kind = "r15"
    rigid = False

    def __init__(self, rig, anatomy):
        super().__init__(rig)
        from ..body_pose import FLEX_LIMIT, _limb_vectors, _max_reach, _sole

        self.a = anatomy
        self.pelvis, self.chest, self.head = anatomy.pelvis, anatomy.chest, anatomy.head
        self.spine_joints = list(anatomy.spine)
        self.neck = list(anatomy.neck)
        f = (0.0, self.floor, 0.0)
        self.pivot = {j: K.vsub(rig.pivot(j), f) for j in rig.joints}
        self.limbs = {("arm", s): anatomy.limbs[k] for s, k in (("r", "right_hand"), ("l", "left_hand"))}
        self.limbs.update({("leg", s): anatomy.limbs[k] for s, k in (("r", "right_foot"), ("l", "left_foot"))})
        self.vectors = {key: _limb_vectors(rig, limb) for key, limb in self.limbs.items()}
        self.flex = FLEX_LIMIT
        self.sole = {s: _sole(rig, self.limbs["leg", s]) for s in SIDES}
        self.shins = {}
        self.toe_depth = {}
        for side in SIDES:
            limb = self.limbs["leg", side]
            joint = limb.joints[1]
            parts = rig.raw.get("parts", {})
            shin, foot = parts.get(joint, {}), parts.get(limb.effector, {})
            self.toe_depth[side] = 0.5 * foot.get("size", (0, 0, 0.9))[2]
            if shin.get("center") and shin.get("size") and self.toe_depth[side] > 1e-5:
                rest = shin.get("rest_cframe")
                rotation = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
                offset = K.vsub(tuple(shin["center"]), rig.pivot(joint))
                self.shins[side] = (offset, rotation, K.vscale(tuple(shin["size"]), 0.5))
        self.point = K.q_axis_angle((1, 0, 0), rad(-18.0))
        self.extended = {}
        self.bend = {}
        for (kind, side), (upper, lower, hinge) in self.vectors.items():
            if kind == "leg":
                lower = K.vadd(lower, K.qrot(self.point, self.sole[side]))
                self.extended[side] = lower
            self.bend[kind, side] = BendCurve(upper, lower, hinge, self.flex[kind])
        self.arm = _max_reach(rig, self.limbs["arm", "r"])
        self.thigh_shin = _max_reach(rig, self.limbs["leg", "r"])
        hips = [self.pivot[self.limbs["leg", s].joints[0]] for s in SIDES]
        shoulders = [self.pivot[self.limbs["arm", s].joints[0]] for s in SIDES]
        self.hip_height = (hips[0][1] + hips[1][1]) / 2
        self.leg = self.hip_height
        self.hip_half = abs(hips[0][0] - hips[1][0]) / 2
        self.shoulder_half = abs(shoulders[0][0] - shoulders[1][0]) / 2
        self.chest_height = (shoulders[0][1] + shoulders[1][1]) / 2
        self.centre_height = (self.hip_height + self.chest_height) / 2
        parts = rig.raw.get("parts", {})
        head_part = parts.get(self.head) if self.head else None
        self.head_height = (head_part["center"][1] - self.floor) if head_part else self.chest_height + 0.8
        # other joints above the hips (a floor-level Root) carry the pelvis without turning
        self.above = []
        j = rig.parent(self.pelvis)
        while j:
            self.above.insert(0, j)
            j = rig.parent(j)

    def body(self, root_q, root_p, right, up, forward, turn, lean, tilt) -> Torso:
        hip = (right, self.hip_height + up, -forward)
        one_piece = self.chest == self.pelvis
        hip_q = self.spine(turn, lean, tilt) if one_piece else self.spine(hips_turn(turn), lean * 0.4, tilt * 0.45)
        chest_q = self.spine(turn, lean, tilt)
        hip_w, chest_w = K.qmul(root_q, hip_q), K.qmul(root_q, chest_q)
        hip_p = self.place(root_q, root_p, hip)
        # walk up the spine, sharing the bend
        p = K.vsub(hip_p, K.qrot(hip_w, K.vsub((0.0, self.hip_height, 0.0), self.pivot[self.pelvis])))
        prev, q = self.pelvis, hip_w
        n = len(self.spine_joints)
        for i, j in enumerate(self.spine_joints):
            p = K.vadd(p, K.qrot(q, K.vsub(self.pivot[j], self.pivot[prev])))
            q = K.qslerp(hip_w, chest_w, (i + 1) / n)
            prev = j
        chest_mid = K.vadd(p, K.qrot(q, K.vsub((0.0, self.chest_height, 0.0), self.pivot[prev])))
        return Torso(root_q, root_p, hip_p, hip_w, chest_mid, q)

    def shoulder(self, t: Torso, side: str) -> Vec3:
        j = self.limbs["arm", side].joints[0]
        return K.vadd(t.chest_p, K.qrot(t.chest_q, K.vsub(self.pivot[j], (0.0, self.chest_height, 0.0))))

    def hip(self, t: Torso, side: str) -> Vec3:
        j = self.limbs["leg", side].joints[0]
        return K.vadd(t.hip_p, K.qrot(t.hip_q, K.vsub(self.pivot[j], (0.0, self.hip_height, 0.0))))

    def settle(self, root_q, root_p, right, forward, turn, lean, tilt, feet, reach: float) -> float:
        q = self.spine(hips_turn(turn), lean * 0.4, tilt * 0.45)
        limit = 0.6
        for side, foot, holds in feet:
            if holds <= 0.0:
                continue
            local = self.unplace(root_q, root_p, foot)
            ankle = K.vsub(local, self.sole[side])
            off = K.vsub(self.pivot[self.limbs["leg", side].joints[0]], (0.0, self.hip_height, 0.0))
            hip = K.vadd((right, self.hip_height, -forward), K.qrot(q, off))
            across = math.hypot(hip[0] - ankle[0], hip[2] - ankle[2])
            length = self.thigh_shin * min(0.995, reach)
            rise = math.sqrt(max(length * length - across * across, (0.35 * self.leg) ** 2))
            # Release the support height gradually. Even a few percent
            # release used to add enough height to snap the knee straight.
            support = ankle[1] + rise - hip[1]
            limit = min(limit, support * holds + 0.6 * (1.0 - holds) ** 2)
        return limit

    def pull_in(self, t, side, foot, reach):
        return foot, 0.0

    def carry(self, t, side, d):
        return (0.0, 0.0, 0.0)

    def arm_rotation(self, t, side, d, rel=None, roll=0.0):
        return roll  # bendable arms are aimed by their elbow; only the wrist's roll is free

    def blade_rotation(self, d, blade):
        return blade

    def leg_pose(self, t: Torso, side: str, foot: Vec3, toe: float, planted: float):
        return toe, foot, 0.0

    def _elbow(self, t: Torso, side: str, d: Vec3, hint) -> Vec3:
        """Where a bent elbow points: down and out for a reaching arm, back for a hanging one."""
        sign = SIGN[side]
        if hint is not None:
            return K.qrot(t.chest_q, (hint[0] * sign, hint[1], -hint[2]))
        local = K.qrot(K.qconj(t.chest_q), d)
        # Transport a rest bend plane with the reach. A fixed elbow hint goes
        # singular as the hand swings through it on a backswing.
        neutral = (0.42 * sign, -0.56, -0.72)
        pole = (0.68 * sign, -0.74, 0.97)
        return K.qrot(t.chest_q, K.qrot(K.q_from_to(neutral, local), pole))

    @staticmethod
    def _knee(turn: Quat, side: str, delta: Vec3, folded: float) -> Vec3:
        """Transport the knee plane from standing through a high kick.

        Projecting 'ahead' onto the plane normal to a leg vanishes at
        waist height, then reverses. Swinging the plane *with* the leg
        takes the knee from forward to up as the foot passes horizontal.
        Start the swing slightly forward of vertical so its antipode is
        behind the head, outside a normal leg's range even for an axe kick.
        """
        d = K.qrot(K.qconj(turn), K.vnorm(delta))
        tip = 0.5 * smooth(-0.55, 0.0, d[1])
        neutral = (0.0, -math.sqrt(1.0 - tip * tip), -tip)
        front = K.qrot(K.q_from_to(neutral, d), (0.0, tip, neutral[1]))
        # A high bent knee clears the ribcage on its own side.
        out = 0.12 + 0.50 * folded * smooth(-0.85, -0.12, d[1])
        return K.qrot(turn, K.vadd(front, K.vscale(K.vcross(front, d), -SIGN[side] * out)))

    def _leg(self, t: Torso, side: str, foot: Vec3, toe: float):
        from ..body_pose import _hinge_limb

        upper, lower, hinge = self.vectors["leg", side]
        hip, sole = self.hip(t, side), self.sole[side]
        turn = K.qmul(t.root_q, yaw_q(toe))
        delta = K.vsub(foot, hip)
        folded = 1.0 - smooth(0.58, 0.94, K.vlen(delta) / self.leg)
        pole = self._knee(turn, side, delta, folded)
        # In flight the foot follows the shin. Treat the pointed sole as
        # part of the lower link and solve once, without feeding a guessed
        # ankle orientation back into the IK on each iteration.
        clearance = smooth(0.015, self.leg * (2.0 / 3.0), foot[1])
        air = max(clearance, 1.0 - smooth(0.55, 0.98, K.qrot(t.root_q, UP)[1]))
        if air > 0.0:
            world, bend, *_ = _hinge_limb(hip, foot, upper, self.extended[side], hinge, pole, self.flex["leg"])
            if air >= 1.0:
                return world, bend, self.point
            airborne = K.qmul(K.qmul(world, bend), self.point)
        # Roll about the measured front edge if the ankle would overreach
        # or a blocky shin would cut through the floor on a deep landing.
        ankle = K.vsub(foot, K.qrot(turn, sole))
        far = K.vdist(ankle, hip) - self.thigh_shin
        depth = self.toe_depth[side]
        edge = (0.0, 0.0, -depth)

        def plant(lift):
            foot_q = K.qmul(turn, K.q_axis_angle((1, 0, 0), -lift))
            contact = K.vadd(foot, K.vsub(K.qrot(turn, edge), K.qrot(foot_q, edge)))
            if air > 0.0:
                foot_q = K.qslerp(foot_q, airborne, air)
            target = K.vsub(contact, K.qrot(foot_q, sole))
            world, bend, *_ = _hinge_limb(hip, target, upper, lower, hinge, pole, self.flex["leg"])
            shin = K.qmul(world, bend)
            return world, bend, K.qnorm(K.qmul(K.qconj(shin), foot_q))

        pose = plant(min(rad(55), max(0.0, 1.3 * far)))
        if side in self.shins and far <= 0 and foot[1] < depth and air < 0.5:
            offset, rotation, half = self.shins[side]
            shin = K.qmul(pose[0], pose[1])
            centre_y = hip[1] + K.qrot(pose[0], upper)[1] + K.qrot(shin, offset)[1]
            vertical = K.mat_from_quat(K.qmul(shin, rotation))[1]
            low = centre_y - sum(abs(x) * h for x, h in zip(vertical, half))
            if low < 0:
                arc = -low / depth
                # The ankle rises on a circular arc and the shin tilts
                # further as it rises. Ease out as the knee straightens.
                lift = min(rad(60), arc * (1.35 + 0.3 * arc))
                pose = plant(lift * smooth(0.0, 0.04 * self.leg, -far) * (1 - smooth(0.0, 0.5, air)))
        return pose

    def solve(self, t: Torso, arms, legs, head_q: Quat, head_push: Vec3 = (0.0, 0.0, 0.0)):
        from ..body_pose import _hinge_limb

        quats: dict[str, Quat] = {j: K.IDENTITY for j in self.above}
        quats[self.pelvis] = t.hip_q
        prev = t.hip_q
        n = len(self.spine_joints)
        for i, j in enumerate(self.spine_joints):
            q = K.qslerp(t.hip_q, t.chest_q, (i + 1) / n)
            quats[j] = K.qnorm(K.qmul(K.qconj(prev), q))
            prev = q
        for side, spec in arms.items():
            point, roll, hint = (*spec, None)[:3]
            limb = self.limbs["arm", side]
            upper, lower, hinge = self.vectors["arm", side]
            shoulder = self.shoulder(t, side)
            d = K.vnorm(K.vsub(point, shoulder))
            world, hinge_q, *_ = _hinge_limb(shoulder, point, upper, lower, hinge, self._elbow(t, side, d, hint), self.flex["arm"])
            quats[limb.joints[0]] = K.qnorm(K.qmul(K.qconj(t.chest_q), world))
            quats[limb.joints[1]] = hinge_q
            wrist = K.IDENTITY
            if isinstance(roll, (int, float)) and roll:
                wrist = K.q_axis_angle(UP, rad(roll))
            elif isinstance(roll, tuple):  # a blade direction
                fore = K.qmul(world, hinge_q)
                want = K.qrot(K.qconj(fore), roll)
                flat = (want[0], 0.0, want[2])
                if K.vlen(flat) > 1e-4:
                    wrist = K.q_from_to(AHEAD, K.vnorm(flat))
            quats[limb.effector] = wrist
        for side, (foot, toe) in legs.items():
            limb = self.limbs["leg", side]
            world, hinge_q, ankle_q = self._leg(t, side, foot, toe)
            quats[limb.joints[0]] = K.qnorm(K.qmul(K.qconj(t.hip_q), world))
            quats[limb.joints[1]] = hinge_q
            quats[limb.effector] = ankle_q
        if self.neck:
            rest = K.qnorm(K.qmul(K.qconj(t.chest_q), head_q))
            share = 1.0 / len(self.neck)
            for j in self.neck:
                quats[j] = K.q_scale(rest, share)
        pelvis_rest = self.pivot[self.pelvis]
        pelvis_at = K.vsub(t.hip_p, K.qrot(t.hip_q, K.vsub((0.0, self.hip_height, 0.0), pelvis_rest)))
        return quats, K.vsub(pelvis_at, pelvis_rest), {}

    def joints_of(self):
        out = {self.pelvis, *self.spine_joints, *self.neck, *self.above}
        for limb in self.limbs.values():
            out.update((*limb.joints, limb.effector))
        return out


def puppet_for(rig) -> Any:
    """The puppet for a rig, or a clear reason there is none."""
    from ..body_pose import anatomy

    a = anatomy(rig)
    missing = [k for k in ("right_hand", "left_hand", "right_foot", "left_foot") if k not in a.limbs]
    if missing:
        raise ValueError(f"rig '{rig.name}' is not a humanoid this tool can pose: it has no {', '.join(missing)} chain. "
                         "Use author_poses with explicit joints, or the Blender tools, for other creatures.")
    if all(limb.rigid for limb in a.limbs.values()) and a.chest == a.pelvis:
        return R6Puppet(rig, a)
    if any(limb.rigid for limb in a.limbs.values()):
        raise ValueError(f"rig '{rig.name}' mixes straight and bending limbs; use author_poses for it")
    return R15Puppet(rig, a)
