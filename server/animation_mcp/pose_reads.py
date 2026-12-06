"""How held poses read from where they are seen.

A pose the audience stares at is judged by its silhouette, and a straight-limbed
(R6) pose changes meaning with the viewing angle: one arm forward and one back is
a T-pose from a low camera 50 degrees to the side; a straight arm raised beside
the head (standing in for an open palm the rig cannot make) is a salute; two arms
placed as mirror images read stiff from the front. Each held pose is projected
from several angles around the character (and through the game's shot cameras
when a scene context gives them) and the known bad reads are named with the
views that show them.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from . import kinematics as K

# Where the camera sits relative to the character (its facing; -Z is forward), level unless named.
VIEWS = {
    "front": (0.0, 0.0, -1.0),
    "back": (0.0, 0.0, 1.0),
    "right side": (1.0, 0.0, 0.0),
    "left side": (-1.0, 0.0, 0.0),
    "front right": (0.71, 0.0, -0.71),
    "front left": (-0.71, 0.0, -0.71),
    "low 50 deg right": (0.74, -0.26, -0.62),
    "low 50 deg left": (-0.74, -0.26, -0.62),
}
HOLD_SECONDS = 0.1  # a key held at least this long, or a still stretch this long, is a held pose
STILL_DEG_PER_S = 25.0
MAX_FRAMES = 24


def held_frames(prog, bake) -> list[int]:
    """Frames of the poses an audience stares at: held keys and still stretches."""
    fps = bake.fps
    holds = [(m["frame"], m["end"]) for m in prog.beat_meta.values()
             if m["end"] - m["frame"] >= HOLD_SECONDS * fps and m["frame"] < bake.frames]
    frames = {h for h, _ in holds}
    still = []
    for f in range(1, bake.frames):
        fast = max(K.q_angle_deg(bake.local_quats[j][f - 1], bake.local_quats[j][f]) for j in bake.joints) * fps
        still.append(fast < STILL_DEG_PER_S)
    start = None
    for f, s in enumerate(still + [False], start=1):
        if s and start is None:
            start = f
        elif not s and start is not None:
            middle = (start + f - 1) // 2
            if f - start >= HOLD_SECONDS * fps and not any(a <= middle <= b for a, b in holds):
                frames.add(middle)  # a still stretch of its own, not a held key read twice
            start = None
    out = sorted(frames)
    if len(out) > MAX_FRAMES:
        step = (len(out) - 1) / (MAX_FRAMES - 1)
        out = [out[round(i * step)] for i in range(MAX_FRAMES)]
    return out


def _screen(view_from: K.Vec3):
    look = K.vnorm(K.vscale(view_from, -1.0))
    right = K.vcross(look, (0.0, 1.0, 0.0))
    if K.vlen(right) < 1e-6:
        right = (1.0, 0.0, 0.0)
    right = K.vnorm(right)
    return right, K.vcross(right, look)


def _flat(v, right, up):
    return (K.vdot(v, right), K.vdot(v, up))


class _Pose:
    """One frame's measured points: shoulders, hand tips, head and chest. Each arm is (shoulder,
    hand tip, its line at rest, its line now): a straight (R6) arm reads along its block, which is
    what the audience sees (its fist sits off the block's axis); a bending arm along shoulder-hand."""

    def __init__(self, rig, a, bake, world_rot, f):
        from .body_pose import _block_axis, _hand_tip

        self.ok = all(k in a.limbs for k in ("right_hand", "left_hand")) and a.head is not None
        if not self.ok:
            return
        self.arms = {}
        for key in ("right_hand", "left_hand"):
            limb = a.limbs[key]
            joint = limb.joints[0]
            shoulder = bake.world_pos[joint][f]
            end = limb.joints[0] if limb.rigid else limb.effector
            offset = K.vsub(_hand_tip(rig, limb), rig.pivot(end))
            tip = K.vadd(bake.world_pos[end][f], K.qrot(world_rot[end], offset))
            rest = K.vsub(_hand_tip(rig, limb), rig.pivot(joint))
            line = K.vsub(tip, shoulder)
            axis = _block_axis(rig, limb) if limb.rigid else None
            if axis is not None:
                rest = K.vscale(axis, K.vlen(rest))
                line = K.qrot(world_rot[joint], rest)
            self.arms[key] = (shoulder, tip, rest, line)
        part = rig.raw.get("parts", {}).get(a.head)
        self.head = bake.world_pos[a.head][f]
        self.head_half = 0.6
        if part:
            self.head = K.vadd(self.head, K.qrot(world_rot[a.head], K.vsub(tuple(part["center"]), rig.pivot(a.head))))
            self.head_half = max(part["size"][0], part["size"][2]) / 2
        self.chest_rot = world_rot[a.chest]
        self.facing = world_rot[rig.root_joint]


def reads(rig, bake, prog, frames=None, cameras: Optional[dict[int, list[tuple[str, K.Vec3]]]] = None
          ) -> list[dict[str, Any]]:
    """Known bad reads of held poses: [{frame, read, hand?, views, message}]. ``cameras`` adds, per
    frame, named camera positions in the clip's character space (the game's shot cameras)."""
    from .body_pose import anatomy

    a = anatomy(rig)
    out = []
    for f in (held_frames(prog, bake) if frames is None else frames):
        world_rot = {}
        for j in rig.order:
            par = rig.parent(j)
            q = bake.local_quats[j][f]
            world_rot[j] = K.qmul(world_rot[par], q) if par else q
        pose = _Pose(rig, a, bake, world_rot, f)
        if not pose.ok:
            return []
        # The views around the character's own facing (yaw only), and the game's cameras.
        fwd = K.qrot(pose.facing, (0.0, 0.0, -1.0))
        yaw = math.atan2(fwd[0], -fwd[2])
        turn = K.q_axis_angle((0.0, 1.0, 0.0), -yaw)
        chest = K.vscale(K.vadd(pose.arms["right_hand"][0], pose.arms["left_hand"][0]), 0.5)
        views = [(name, K.qrot(turn, d)) for name, d in VIEWS.items()]
        for name, position in (cameras or {}).get(f, []):
            views.append((name, K.vnorm(K.vsub(position, chest))))
        out += _t_pose(f, pose, views) + _salute(f, pose, views) + _mirrored(f, pose)
    return out


def _t_pose(f, pose, views):
    shown = []
    for name, view_from in views:
        right, up = _screen(view_from)
        flat = {}
        for key, (_, _, _, v) in pose.arms.items():
            x, y = _flat(v, right, up)
            length = math.hypot(x, y)
            if length < 0.7 * K.vlen(v) or abs(math.degrees(math.atan2(y, abs(x)))) > 22:
                break
            flat[key] = (x / length, y / length)
        else:
            (rx, ry), (lx, ly) = flat["right_hand"], flat["left_hand"]
            if rx * lx + ry * ly <= -0.75:
                shown.append(name)
    if not shown:
        return []
    return [dict(frame=f, read="t_pose", views=shown,
                 message=f"both straight arms project level and opposite: a T-pose from {_list(shown)}")]


def _salute(f, pose, views):
    out = []
    raised = {}
    for key, (shoulder, tip, _, _) in pose.arms.items():
        across = math.hypot(tip[0] - pose.head[0], tip[2] - pose.head[2])
        raised[key] = tip[1] - shoulder[1] >= 0.3 and tip[1] >= pose.head[1] - 0.6 and \
            across <= pose.head_half + 0.7
    for key, up in raised.items():
        other = "left_hand" if key == "right_hand" else "right_hand"
        if not up or raised[other]:
            continue  # both hands up is a different pose (a block, a cheer)
        tip = pose.arms[key][1]
        shown = []
        for name, view_from in views:
            right, upv = _screen(view_from)
            d = _flat(K.vsub(tip, pose.head), right, upv)
            if math.hypot(*d) <= pose.head_half + 0.45:
                shown.append(name)
        if shown:
            out.append(dict(frame=f, read="salute", hand=key, views=shown,
                            message=f"the raised {key.replace('_', ' ')} beside the head reads as a salute "
                                    f"from {_list(shown)}"))
    return out


def _mirrored(f, pose):
    inv = K.qconj(pose.chest_rot)
    (_, rt, rr, rl), (_, lt, lr, ll) = pose.arms["right_hand"], pose.arms["left_hand"]
    r = K.vnorm(K.qrot(inv, rl))
    left = K.vnorm(K.qrot(inv, ll))
    mirror = (-left[0], left[1], left[2])
    off = math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(r, mirror)))))
    away = [math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(d, K.vnorm(rest))))))
            for d, rest in ((r, rr), (left, lr))]
    apart = K.vdist(rt, lt)  # hands together (a guard, a two-handed grip) are symmetric by nature
    if off <= 5.0 and min(away) >= 25.0 and apart > 1.2:
        return [dict(frame=f, read="mirror_arms", views=["front", "back"],
                     message=f"both arms are mirror images ({off:.0f} degrees apart from a perfect mirror): "
                             "stiff from the front")]
    return []


def _list(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


EDITS = {
    "t_pose": ("break the line: drop the back arm to the hip (pose r6_hip_chamber_r on R6) or angle the front "
               "arm up or down 25 degrees, then look again from that camera (render_preview views low_side)"),
    "salute": ("move the raised hand off the head, forward and out, or lower it to the shoulder; R6 has no open "
               "palm, so a fist forward or a guard reads better than a flat raised arm"),
    "mirror_arms": "offset one arm 10-20 degrees in height or angle, or turn the torso so the arms differ",
}
