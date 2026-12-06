"""Cut a clean loop out of a performed clip.

A generated or captured clip never repeats exactly, and never ends where it began. Crossfading the
last few frames into the first (what a seam fix does) only hides a mismatch that is already small;
on a clip that was not cut on its cycle it smears a pop into a wobble. A loop is made in three steps:

  1. find the cycle: the pair of frames, the right distance apart, where the whole body is in the
     same pose AND moving the same way (a walk matches itself one full stride later, not one step
     later, because the step in between is the mirror image);
  2. close it: the small difference left between those two frames is spread evenly over the whole
     cycle, so no frame carries a visible correction and the last frame equals the first exactly;
  3. take the travel out: the root's net movement over the cycle is removed at a constant rate (the
     game moves the character), which leaves the bob and sway and reports the speed the feet
     treadmill at, so the game can match its walk speed to it.

Rigid legs are grounded on the travelling cycle, repeated three times with the middle copy kept, so
contacts that cross the seam are whole and the feet land identically each time round.
"""
from __future__ import annotations

import math

from . import kinematics as K

WEIGHTS = dict(root=2.0, leg=1.5, arm=1.0, other=0.6)


def _joint_weights(rig, joints):
    legs = {j for c in ('leg_l', 'leg_r') if c in rig.chains for j in rig.chains[c]['joints']}
    arms = {j for c in ('arm_l', 'arm_r') if c in rig.chains for j in rig.chains[c]['joints']}
    out = {}
    for j in joints:
        out[j] = WEIGHTS['root'] if j == rig.root_joint else WEIGHTS['leg'] if j in legs else WEIGHTS['arm'] if j in arms else WEIGHTS['other']
    return out


def _angle(a, b):
    return 2.0 * math.acos(min(1.0, abs(K.qdot(a, b))))


def find_cycle(rig, bake, min_seconds, max_seconds, start=None, end=None, step=1, min_travel_speed=0.0):
    """The best (first, last) frame pair to loop between: frame `last` shows the pose frame
    `first` shows, with the body moving the same way. Returns a dict with the pair, its cost in
    degrees (root-mean-square over joints, pose and one-frame motion together) and the runners-up."""
    fps = bake.fps
    joints = list(bake.joints)
    weights = _joint_weights(rig, joints)
    total = sum(weights.values())
    lo = 1 if start is None else max(1, int(round(start * fps)))
    hi = bake.frames - 2 if end is None else min(bake.frames - 2, int(round(end * fps)))
    shortest, longest = max(4, int(round(min_seconds * fps))), int(round(max_seconds * fps))
    if hi - lo < shortest:
        raise ValueError(f'The clip has {(hi - lo) / fps:.2f} s to search and the shortest loop asked for is {min_seconds} s')
    quats = bake.local_quats
    height = [p[1] for p in bake.root_pos]
    # one-frame motion of every joint, as a rotation
    motion = {j: [K.qmul(K.qconj(quats[j][f]), quats[j][f + 1]) for f in range(bake.frames - 1)] for j in joints}

    def cost(i, j):
        pose = sum(weights[n] * _angle(quats[n][i], quats[n][j]) ** 2 for n in joints) / total
        move = sum(weights[n] * _angle(motion[n][i], motion[n][j]) ** 2 for n in joints) / total
        lift = (height[i] - height[j]) ** 2
        # motion is per frame: weigh it so a 1 degree/frame difference counts like 6 degrees of pose
        return math.degrees(math.sqrt(pose + 36.0 * move)) + 20.0 * math.sqrt(lift)

    def speed(i, j):
        a, b = bake.root_pos[i], bake.root_pos[j]
        return math.hypot(b[0] - a[0], b[2] - a[2]) / ((j - i) / fps)

    found = []
    for i in range(lo, hi - shortest + 1, step):
        for j in range(i + shortest, min(hi, i + longest) + 1, step):
            if min_travel_speed and speed(i, j) < min_travel_speed:
                continue
            found.append((cost(i, j), i, j))
    if not found:
        raise ValueError('No frame pair fits the loop length asked for' +
                         (f' while travelling at {min_travel_speed} studs/s or more' if min_travel_speed else ''))
    found.sort()
    best = found[0]
    if step > 1:
        i0, j0 = best[1], best[2]
        fine = [(cost(i, j), i, j) for i in range(max(lo, i0 - step), min(hi, i0 + step) + 1)
                for j in range(max(i + shortest, j0 - step), min(hi, j0 + step) + 1)
                if not min_travel_speed or speed(i, j) >= min_travel_speed]
        best = min(fine + [best])
    others = []
    for c, i, j in found:
        if all(abs(i - o[1]) > 4 or abs(j - o[2]) > 4 for o in others) and (abs(i - best[1]) > 4 or abs(j - best[2]) > 4):
            others.append((c, i, j))
        if len(others) == 4:
            break
    return dict(first=best[1], last=best[2], frames=best[2] - best[1], seconds=round((best[2] - best[1]) / fps, 3),
                mismatch_deg=round(best[0], 2),
                alternatives=[dict(first=i, last=j, seconds=round((j - i) / fps, 3), mismatch_deg=round(c, 2)) for c, i, j in others])


def close_cycle(rows, first, last, rotation):
    """Frames first..last of one channel with the end-to-start difference spread evenly, so the
    result's last frame equals its first. Returns last-first+1 values."""
    n = last - first
    out = []
    if rotation:
        gap = K.qmul(K.qconj(rows[last]), rows[first])   # what turns the end pose into the start pose
        for k in range(n + 1):
            out.append(K.qnorm(K.qmul(rows[first + k], K.qslerp(K.IDENTITY, gap, k / n))))
    else:
        gap = K.vsub(rows[first], rows[last])
        for k in range(n + 1):
            out.append(K.vadd(rows[first + k], K.vscale(gap, k / n)))
    out[-1] = out[0]
    return out


def smooth_seam(values, rotation, width):
    """Ease the change of speed where the loop repeats: a light circular blend, strongest on the
    seam frame and gone `width` frames either side. values[-1] is values[0]."""
    n = len(values) - 1
    if width < 1 or n < 4 * width:
        return values
    mix = K.qslerp if rotation else K.vlerp
    ring = values[:-1]
    for _ in range(2):
        nxt = list(ring)
        for offset in range(-width, width + 1):
            k = offset % n
            strength = 0.5 * (1 - abs(offset) / (width + 1))
            around = mix(ring[(k - 1) % n], ring[(k + 1) % n], 0.5)
            nxt[k] = mix(ring[k], around, strength)
            if rotation:
                nxt[k] = K.qnorm(nxt[k])
        ring = nxt
    return ring + [ring[0]]


def make_cycle(rig, bake, first, last, in_place=True, seam_frames=3):
    """The closed cycle between two frames: {joint: [quat]}, [root], and the travel removed.
    travel is the net root movement per cycle (x, y, z); with in_place it is taken out at a
    constant rate, otherwise only the height is closed and the root keeps travelling."""
    n = last - first
    quats = {j: smooth_seam(close_cycle(bake.local_quats[j], first, last, True), True, seam_frames) for j in bake.joints}
    start, finish = bake.root_pos[first], bake.root_pos[last]
    travel = K.vsub(finish, start)
    roots = []
    for k in range(n + 1):
        p = bake.root_pos[first + k]
        u = k / n
        if in_place:
            roots.append((p[0] - start[0] - travel[0] * u, p[1] - travel[1] * u, p[2] - start[2] - travel[2] * u))
        else:
            roots.append((p[0] - start[0], p[1] - travel[1] * u, p[2] - start[2]))
    if in_place:
        roots = smooth_seam(roots[:-1] + [roots[0]], False, seam_frames)
    return quats, roots, travel


def ground_cycle(rig, quats, roots, travel, performance, first, last, style=None, in_place=True):
    """Ground a closed cycle's rigid legs so the loop's feet land the same every time round.
    performance: the kept performance of the source clip (legs, pelvis, contacts). The travelling
    cycle is laid out three times, grounded, and the middle copy kept; then the travel is taken
    out again, so standing feet treadmill at the travel's speed. Returns (quats, roots, report,
    performance for the loop) or None when the rig has no rigid legs to ground."""
    from . import leg_grounding as G
    legs = G.rigid_legs(rig)
    if not legs or not performance:
        return None
    data = G.unpack_performance(performance)
    n = last - first
    if data['frames'] <= last:
        return None
    leg_joints = [leg.joint for leg in legs]
    # the performed legs and pelvis over the cycle, closed the same way as the rest of the body
    performed_legs = {j: close_cycle(data['legs'][j], first, last, True) for j in leg_joints}
    p_start, p_finish = data['pelvis'][first], data['pelvis'][last]
    p_travel = K.vsub(p_finish, p_start)
    pelvis = []
    for k in range(n + 1):
        p = data['pelvis'][first + k]
        u = k / n
        # closed in height; horizontal travel kept (the feet are planted on the travelling floor)
        pelvis.append((p[0] - p_start[0], p[1] - p_travel[1] * u, p[2] - p_start[2]))
    contacts = {side: data['contacts'][side][first:last] for side in data['contacts']}
    drift = (p_travel[0], 0.0, p_travel[2])
    poses3, roots3, masks3 = [], [], {side: [] for side in contacts}
    for copy in range(3):
        for k in range(n):
            pose = {j: quats[j][k] for j in quats}
            for j in leg_joints:
                pose[j] = performed_legs[j][k]
            poses3.append(pose)
            u = copy + k / n
            roots3.append((pelvis[k][0] - (p_travel[0] * (k / n)) + drift[0] * u,
                           pelvis[k][1],
                           pelvis[k][2] - (p_travel[2] * (k / n)) + drift[2] * u))
        for side in contacts:
            masks3[side].extend(contacts[side])
    merged = dict(data['style']); merged.update(style or {})
    out_poses, out_roots, report = G.ground(rig, poses3, roots3, masks3, 0, merged)
    if not report.get('grounded'):
        return None
    new_quats = {j: [tuple(out_poses[n + k][j]) for k in range(n)] for j in quats}
    for j in new_quats:
        new_quats[j].append(new_quats[j][0])
    new_roots = []
    for k in range(n):
        r = out_roots[n + k]
        u = 1 + k / n
        if in_place:
            new_roots.append((r[0] - drift[0] * u, r[1], r[2] - drift[2] * u))
        else:
            new_roots.append((r[0] - drift[0], r[1], r[2] - drift[2]))
    new_roots.append(new_roots[0] if in_place else (new_roots[0][0] + drift[0], new_roots[0][1], new_roots[0][2] + drift[2]))
    # how well the middle copy closes: the grounded legs at its two ends
    seam_gap = max(_angle(tuple(out_poses[n][j]), tuple(out_poses[2 * n][j])) for j in leg_joints)
    report = dict(report, loop_leg_gap_deg=round(math.degrees(seam_gap), 2))
    kept_poses = [dict({j: performed_legs[j][k] for j in leg_joints}) for k in range(n)] + [{j: performed_legs[j][0] for j in leg_joints}]
    # the loop's own performance: the performed pelvis with the travel taken out the same way
    kept_pelvis = [(roots3[k][0] - (drift[0] * k / n if in_place else 0.0), roots3[k][1],
                    roots3[k][2] - (drift[2] * k / n if in_place else 0.0)) for k in range(n)]
    kept_pelvis.append(kept_pelvis[0] if in_place else (kept_pelvis[0][0] + drift[0], kept_pelvis[0][1], kept_pelvis[0][2] + drift[2]))
    kept = G.pack_performance(kept_poses, kept_pelvis,
                              {side: list(contacts[side]) + [contacts[side][0]] for side in contacts}, leg_joints, merged)
    return new_quats, new_roots, report, kept
