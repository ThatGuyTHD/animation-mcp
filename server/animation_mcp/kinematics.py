"""Pure-python 3D math: vectors, quaternions, FK helpers, two-bone IK, arcs.

Conventions (identical to Roblox world space):
    +X right, +Y up, -Z forward.  Right-handed.
    Quaternions are (x, y, z, w) tuples.
    Eulers in asset files are intrinsic XYZ, degrees:
        R = Rx @ Ry @ Rz  (apply Z, then Y, then X when reading right-to-left
        on column vectors; equivalently "pitch, then yaw, then roll" intrinsics).
    A joint's animated rotation is local: world(child) = world(parent) * q_local,
    with the pivot at the joint position from the rig profile. This matches a
    Roblox Motor6D.Transform / KeyframeSequence Pose.CFrame exactly, so exported
    quaternions go to Roblox unconverted.
"""

from __future__ import annotations

import math
from typing import Sequence

Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]  # x, y, z, w

IDENTITY: Quat = (0.0, 0.0, 0.0, 1.0)


# ----------------------------------------------------------------- vectors
def vadd(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vsub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vscale(a: Vec3, s: float) -> Vec3:
    return (a[0] * s, a[1] * s, a[2] * s)


def vdot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vcross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def vlen(a: Vec3) -> float:
    return math.sqrt(vdot(a, a))


def vnorm(a: Vec3) -> Vec3:
    l = vlen(a)
    if l < 1e-9:
        return (0.0, 0.0, 0.0)
    return (a[0] / l, a[1] / l, a[2] / l)


def vlerp(a: Vec3, b: Vec3, t: float) -> Vec3:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def vdist(a: Vec3, b: Vec3) -> float:
    return vlen(vsub(a, b))


# ------------------------------------------------------------- quaternions
def qmul(a: Quat, b: Quat) -> Quat:
    """Hamilton product. rotate(qmul(a, b), v) == rotate(a, rotate(b, v))."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def qconj(q: Quat) -> Quat:
    return (-q[0], -q[1], -q[2], q[3])


def qnorm(q: Quat) -> Quat:
    l = math.sqrt(sum(c * c for c in q))
    if l < 1e-12:
        return IDENTITY
    return (q[0] / l, q[1] / l, q[2] / l, q[3] / l)


def qrot(q: Quat, v: Vec3) -> Vec3:
    """Rotate vector v by quaternion q."""
    qx, qy, qz, qw = q
    # t = 2 * cross(q.xyz, v)
    tx = 2.0 * (qy * v[2] - qz * v[1])
    ty = 2.0 * (qz * v[0] - qx * v[2])
    tz = 2.0 * (qx * v[1] - qy * v[0])
    # v' = v + w*t + cross(q.xyz, t)
    return (
        v[0] + qw * tx + (qy * tz - qz * ty),
        v[1] + qw * ty + (qz * tx - qx * tz),
        v[2] + qw * tz + (qx * ty - qy * tx),
    )


def q_axis_angle(axis: Vec3, angle_rad: float) -> Quat:
    axis = vnorm(axis)
    s = math.sin(angle_rad / 2.0)
    return (axis[0] * s, axis[1] * s, axis[2] * s, math.cos(angle_rad / 2.0))


def q_from_euler_deg(e: Sequence[float]) -> Quat:
    """Intrinsic XYZ euler (degrees) -> quaternion. q = qx * qy * qz."""
    rx, ry, rz = (math.radians(c) for c in e)
    qx = q_axis_angle((1, 0, 0), rx)
    qy = q_axis_angle((0, 1, 0), ry)
    qz = q_axis_angle((0, 0, 1), rz)
    return qnorm(qmul(qmul(qx, qy), qz))


def euler_deg_from_q(q: Quat) -> tuple[float, float, float]:
    """Quaternion -> intrinsic XYZ euler degrees (for debugging / saving poses)."""
    m = mat_from_quat(q)
    # R = Rx*Ry*Rz; m[r][c]. sy = m[0][2] ... derive:
    # Rx*Ry*Rz row0 = (cy*cz, -cy*sz, sy)
    sy = max(-1.0, min(1.0, m[0][2]))
    y = math.asin(sy)
    if abs(sy) < 0.99999:
        x = math.atan2(-m[1][2], m[2][2])
        z = math.atan2(-m[0][1], m[0][0])
    else:  # gimbal lock
        x = math.atan2(m[2][1], m[1][1])
        z = 0.0
    return (math.degrees(x), math.degrees(y), math.degrees(z))


def qdot(a: Quat, b: Quat) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]


def qslerp(a: Quat, b: Quat, t: float) -> Quat:
    d = qdot(a, b)
    if d < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
        d = -d
    if d > 0.9995:
        return qnorm(tuple(a[i] + (b[i] - a[i]) * t for i in range(4)))  # type: ignore
    theta = math.acos(max(-1.0, min(1.0, d)))
    s = math.sin(theta)
    wa = math.sin((1 - t) * theta) / s
    wb = math.sin(t * theta) / s
    return qnorm(tuple(a[i] * wa + b[i] * wb for i in range(4)))  # type: ignore


def q_angle_deg(a: Quat, b: Quat) -> float:
    """Angular distance between two rotations in degrees."""
    d = abs(qdot(qnorm(a), qnorm(b)))
    return math.degrees(2.0 * math.acos(max(-1.0, min(1.0, d))))


def q_scale(q: Quat, s: float) -> Quat:
    """Scale a rotation (slerp from identity). s may exceed 1 for exaggeration."""
    q = qnorm(q)
    if q[3] < 0:
        q = tuple(-v for v in q)
    w = max(-1.0, min(1.0, q[3]))
    angle = 2.0 * math.acos(w)
    if angle < 1e-6:
        return IDENTITY
    axis = vnorm((q[0], q[1], q[2]))
    return q_axis_angle(axis, angle * s)


def mat_from_quat(q: Quat) -> list[list[float]]:
    x, y, z, w = qnorm(q)
    return [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]


def quat_from_mat(m: list[list[float]]) -> Quat:
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2
        return qnorm(
            ((m[2][1] - m[1][2]) / s, (m[0][2] - m[2][0]) / s, (m[1][0] - m[0][1]) / s, 0.25 * s)
        )
    if m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2
        return qnorm(
            (0.25 * s, (m[0][1] + m[1][0]) / s, (m[0][2] + m[2][0]) / s, (m[2][1] - m[1][2]) / s)
        )
    if m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2
        return qnorm(
            ((m[0][1] + m[1][0]) / s, 0.25 * s, (m[1][2] + m[2][1]) / s, (m[0][2] - m[2][0]) / s)
        )
    s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2
    return qnorm(
        ((m[0][2] + m[2][0]) / s, (m[1][2] + m[2][1]) / s, 0.25 * s, (m[1][0] - m[0][1]) / s)
    )


def q_from_to(a: Vec3, b: Vec3) -> Quat:
    """Shortest rotation taking direction a to direction b."""
    a, b = vnorm(a), vnorm(b)
    d = max(-1.0, min(1.0, vdot(a, b)))
    axis = vcross(a, b)
    sine = vlen(axis)
    if sine > 1e-12:
        # atan2 remains accurate near both parallel and opposite directions.
        # A coarse dot-product cutoff used to discard small rotations, making
        # slow rigid foot contacts stick and then pop at higher sample rates.
        return q_axis_angle(vscale(axis, 1.0/sine), math.atan2(sine, d))
    if d < 0:
        # pick any perpendicular axis
        axis = vcross((1, 0, 0), a)
        if vlen(axis) < 1e-6:
            axis = vcross((0, 1, 0), a)
        return q_axis_angle(axis, math.pi)
    return IDENTITY


def quat_from_dir_and_hint(
    primary_axis: Vec3, primary_dir: Vec3, secondary_axis: Vec3, secondary_hint: Vec3
) -> Quat:
    """Build a world rotation that maps local `primary_axis` onto `primary_dir`
    and orients local `secondary_axis` as close as possible to `secondary_hint`.
    Used to get stable segment orientations (e.g. elbow bend plane) out of IK."""
    primary_dir = vnorm(primary_dir)
    # orthonormalize hint against primary
    h = vsub(secondary_hint, vscale(primary_dir, vdot(secondary_hint, primary_dir)))
    if vlen(h) < 1e-6:
        h = vsub((0.0, 1.0, 0.0), vscale(primary_dir, primary_dir[1]))
        if vlen(h) < 1e-6:
            h = (1.0, 0.0, 0.0)
    h = vnorm(h)
    third = vcross(primary_dir, h)
    # world basis columns for (primary, secondary, third-local) frame
    # build local frame the same way then compose
    p, s = vnorm(primary_axis), vnorm(secondary_axis)
    sl = vsub(s, vscale(p, vdot(s, p)))
    sl = vnorm(sl) if vlen(sl) > 1e-6 else (1.0, 0.0, 0.0)
    tl = vcross(p, sl)
    # world matrix W maps local->world:  W * [p sl tl] = [primary_dir h third]
    a_cols = [primary_dir, h, third]
    b_cols = [p, sl, tl]
    # W = A * B^T  (B orthonormal)
    w = [[sum(a_cols[k][r] * b_cols[k][c] for k in range(3)) for c in range(3)] for r in range(3)]
    return quat_from_mat(w)


# ---------------------------------------------------------------- 2-bone IK
def two_bone_ik(
    root: Vec3,
    target: Vec3,
    l1: float,
    l2: float,
    pole_hint: Vec3,
    rest_dir: Vec3 = (0.0, -1.0, 0.0),
    bend_axis_local: Vec3 = (1.0, 0.0, 0.0),
    bend_hint_world: Vec3 = (1.0, 0.0, 0.0),
    hinge_sign: float = 0.0,
    orientation_hint_world: Vec3 | None = None,
) -> tuple[Quat, Quat, Vec3]:
    """Analytic two-bone IK.

    root: world position of chain root joint (shoulder / hip)
    target: world position the end joint (wrist / ankle) should reach
    l1, l2: segment lengths
    pole_hint: world direction the bend (elbow/knee) should favor
    rest_dir: the direction both segments point at rest (R15 limbs: down)
    bend_hint_world: the anatomical bend axis (character +X rotated by the chain
        parent). Disambiguates the bend-plane normal so elbows read +X flexion,
        knees read -X flexion, and segments never pick up a 180-degree roll.
    hinge_sign: +1 = joint may only flex positive about the hint axis (elbows),
        -1 = only negative (knees), 0 = unconstrained. When the pole-favored
        vertex would bend the hinge backward, the other side is used.
    orientation_hint_world: previous solved bend axis, for temporal roll continuity.
        This chooses segment twist only; the authored pole still chooses the elbow.
    Returns (world_rot_upper, world_rot_lower, mid_world_pos).
    """
    d = vsub(target, root)
    dist = vlen(d)
    max_reach = l1 + l2
    min_reach = abs(l1 - l2)
    dist = max(min_reach, min(max_reach, dist))
    if dist < 1e-12:
        # Equal-length segments can fold exactly onto their root. The cosine
        # formula divides by distance, so choose the elbow from the authored
        # pole and use the retained twist gauge at this singular endpoint.
        upper = vnorm(pole_hint) if vlen(pole_hint)>1e-12 else vnorm(rest_dir)
        normal = orientation_hint_world or bend_hint_world
        return (quat_from_dir_and_hint(rest_dir, upper, bend_axis_local, normal),
                quat_from_dir_and_hint(rest_dir, vscale(upper,-1), bend_axis_local, normal),
                vadd(root,vscale(upper,l1)))
    dhat = vnorm(d) if vlen(d) > 1e-9 else vnorm(pole_hint)

    # bend plane normal
    pole = vsub(pole_hint, vscale(dhat, vdot(pole_hint, dhat)))
    if vlen(pole) < 1e-6:
        pole = vsub((0.0, 0.0, -1.0), vscale(dhat, vdot((0.0, 0.0, -1.0), dhat)))
        if vlen(pole) < 1e-6:
            pole = (1.0, 0.0, 0.0)
    pole = vnorm(pole)

    # law of cosines: angle at root between d and upper segment
    cos_a = (l1 * l1 + dist * dist - l2 * l2) / (2.0 * l1 * dist)
    cos_a = max(-1.0, min(1.0, cos_a))
    a = math.acos(cos_a)

    axis = vnorm(vcross(dhat, pole))  # rotating dhat about this tips it in the bend plane
    end = vadd(root, vscale(dhat, dist))
    candidates = []
    for sgn in (-1.0, 1.0):
        ud = qrot(q_axis_angle(axis, sgn * a), dhat)
        m = vadd(root, vscale(ud, l1))
        ld = vnorm(vsub(end, m))
        candidates.append((ud, m, ld))
    # prefer the pole side...
    candidates.sort(key=lambda c: vdot(vsub(c[1], root), pole), reverse=True)
    upper_dir, mid, lower_dir = candidates[0]
    # ...but never bend a hinge backward: if the chosen vertex flexes the joint
    # against its anatomical direction, take the other side
    if hinge_sign != 0.0:
        bn = vcross(upper_dir, lower_dir)
        if vlen(bn) > 0.14 and vdot(bn, bend_hint_world) * hinge_sign < 0:
            upper_dir, mid, lower_dir = candidates[1]

    # stable segment orientations: keep bend axis perpendicular to bend plane,
    # signed to agree with the anatomical bend axis (no 180-degree rolls).
    bend_normal = vnorm(vcross(upper_dir, lower_dir))
    if vlen(bend_normal) < 1e-6:
        bend_normal = vnorm(orientation_hint_world or bend_hint_world)
    else:
        hint = orientation_hint_world or bend_hint_world
        alignment = vdot(bend_normal, vnorm(hint))
        if abs(alignment) <= 1e-5:
            # A perpendicular hint has no sign information. Roundoff around zero
            # must not select opposite 180-degree rolls on consecutive frames.
            # Choose a deterministic first-frame gauge; callers retain it in time.
            component = max(range(3), key=lambda i: abs(bend_normal[i]))
            alignment = bend_normal[component]
        if alignment < 0:
            bend_normal = vscale(bend_normal, -1.0)
    q_upper = quat_from_dir_and_hint(rest_dir, upper_dir, bend_axis_local, bend_normal)
    q_lower = quat_from_dir_and_hint(rest_dir, lower_dir, bend_axis_local, bend_normal)
    return q_upper, q_lower, mid


# -------------------------------------------------------------------- arcs
def arc_point(
    start: Vec3, end: Vec3, shape: str, bow: float, t: float, up: Vec3 = (0.0, 1.0, 0.0)
) -> Vec3:
    """Sample a quadratic-bezier motion arc between two points.

    shape: straight | arc_up | arc_down | arc_left | arc_right | arc_out
    bow:   bulge as a fraction of the start->end distance (0.0 - 1.0)
    """
    if shape == "straight" or bow <= 1e-4:
        return vlerp(start, end, t)
    span = vsub(end, start)
    dist = vlen(span)
    dhat = vnorm(span)
    side = vnorm(vcross(dhat, up))
    if vlen(side) < 1e-6:
        side = (1.0, 0.0, 0.0)
    lift = vnorm(vcross(side, dhat))  # "up-ish", perpendicular to travel
    normal = {
        "arc_up": lift,
        "arc_down": vscale(lift, -1.0),
        "arc_left": vscale(side, -1.0),
        "arc_right": side,
        "arc_out": vnorm(vadd(lift, side)),
    }.get(shape, lift)
    ctrl = vadd(vlerp(start, end, 0.5), vscale(normal, bow * dist))
    u = 1.0 - t
    return (
        u * u * start[0] + 2 * u * t * ctrl[0] + t * t * end[0],
        u * u * start[1] + 2 * u * t * ctrl[1] + t * t * end[1],
        u * u * start[2] + 2 * u * t * ctrl[2] + t * t * end[2],
    )
