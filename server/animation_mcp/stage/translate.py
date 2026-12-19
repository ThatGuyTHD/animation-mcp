"""An older clip read as a pose chart: where its key poses put the body, in the terms animate is written in.

It is a starting point for doing the clip again, not a copy: the older tools could not slide an R6 limb, so what they
could not reach is not in it, and its timing is only when each pose was reached.
"""

from __future__ import annotations

import math
from typing import Any

from .. import kinematics as K
from ..geometry import world_transforms
from .model import SIDES, puppet_for


def _turns(q: K.Quat) -> tuple[float, float, float]:
    """(turn, lean, tilt) of a chest, undoing model.spine."""
    x, y, z, w = q
    n = math.hypot(y, w)
    twist = (0.0, y / n, 0.0, w / n) if n > 1e-9 else K.IDENTITY
    if twist[3] < 0:
        twist = tuple(-c for c in twist)
    sx, sy, sz, sw = K.qmul(q, K.qconj(twist))
    if sw < 0:
        sx, sy, sz, sw = -sx, -sy, -sz, -sw
    size = math.sqrt(sx * sx + sy * sy + sz * sz)
    angle = math.degrees(2 * math.atan2(size, sw))
    k = angle / size if size > 1e-9 else 0.0
    return math.degrees(-2 * math.atan2(twist[1], twist[3])), -sx * k, -sz * k


def _n(v: float, places: int = 2) -> float:
    v = round(float(v), places)
    return 0.0 if v == 0 else int(v) if v == int(v) else v


def chart(rig, prog, bake, name: str) -> dict[str, Any]:
    puppet = puppet_for(rig)
    from ..body_pose import anatomy

    a = anatomy(rig)
    ends = {}
    for key, limb in a.limbs.items():
        j = limb.joints[0] if limb.rigid else limb.effector
        ends[(limb.kind, "r" if limb.side > 0 else "l")] = (j, tuple(rig.chains[limb.chain].get("effector_offset") or rig.leaf_tail(j) or (0.0, 0.0, 0.0)))
    beats = sorted(prog.beat_frames.items(), key=lambda kv: kv[1])
    last = bake.frames - 1
    if not beats or len(beats) > 24:  # keyed on every frame, or captured: a pose every third of a second
        step = max(6, round(bake.fps / 3), math.ceil(bake.frames / 24))
        beats = [(f"f{f}", f) for f in [*range(0, last, step), last]]
    hits = {h["frame"]: {"right_hand": "r_hand", "left_hand": "l_hand", "right_foot": "r_foot", "left_foot": "l_foot"}.get(h.get("effector")) for h in prog.hits}
    hits.update({m.frame: hits.get(m.frame) or "r_hand" for m in prog.markers if m.name == "Hit"})
    stops = dict(prog.pauses)
    poses: list[dict[str, Any]] = []
    before, frozen, facing = 0, 0, 0.0
    lift = (0.0, -puppet.floor, 0.0)
    for ident, f in beats:
        f = min(last, f)
        pos, rot = world_transforms(rig, bake.pose(f), bake.root_pos[f])
        at = {k: K.vadd(K.vadd(pos[j], K.qrot(rot[j], off)), lift) for k, (j, off) in ends.items()}
        chest_q = rot[a.chest or a.pelvis]
        turn, lean, tilt = _turns(chest_q)
        turn += 360.0 * round((facing - turn) / 360.0)
        if abs(turn - facing) > 100:  # the whole character has come round, not its waist
            facing = round(turn / 45.0) * 45.0
        turn -= facing
        pelvis = K.vadd(pos[a.pelvis], lift)
        hip = K.vsub(pelvis, K.qrot(rot[a.pelvis], (0.0, pelvis_height(puppet), 0.0)))
        feet = {s: at["leg", s] for s in SIDES}
        standing = [s for s in SIDES if feet[s][1] < 0.45]
        spot = [(feet["r"][i] + feet["l"][i]) / 2 for i in (0, 2)] if len(standing) == 2 else [hip[0], hip[2]]
        go = [spot[0] if abs(spot[0]) > 0.35 else 0.0, -spot[1] if abs(spot[1]) > 0.35 else 0.0]
        up = 0.0 if standing else max(0.0, min(p[1] for p in feet.values()))
        root_q, root_p = puppet.root(go[0], up, go[1], facing, 0.0, 0.0)

        def own(p):
            """A world point in the character's own [right, up, forward]."""
            v = puppet.unplace(root_q, root_p, p)
            return v[0], v[1], -v[2]

        right, height, forward = own(hip)
        body = dict(turn=turn, lean=lean, tilt=tilt, right=right, forward=forward, up=height - puppet.hip_height)
        t = puppet.body(root_q, root_p, right, body["up"], forward, turn, lean, tilt)
        pose: dict[str, Any] = dict(id=ident)
        if poses:
            pose["in"] = max(1, f - before - frozen)
            pose["move"] = "strike" if f in hits and pose["in"] <= 8 else "slow" if pose["in"] >= 28 else "ease"
        frozen = max(0, stops.get(f, f) - f)
        if frozen:
            pose["stop"] = frozen
        if f in hits:
            pose["hit"] = hits[f]
        if up > 0.3:
            pose["go"] = [_n(go[0]), _n(up), _n(go[1])]
        elif any(go) or poses and "go" in poses[-1]:
            pose["go"] = [_n(v) for v in go]
        if facing or poses and "face" in poses[-1]:
            pose["face"] = _n(facing)
        pose["body"] = {k: _n(v, 0 if k in ("turn", "lean", "tilt") else 2) for k, v in body.items() if abs(v) > (1.5 if k in ("turn", "lean", "tilt") else 0.04)}
        for s in SIDES:
            v = K.vsub(at["arm", s], puppet.shoulder(t, s))
            size = max(1e-6, K.vlen(v))
            d = K.qrot(K.qconj(root_q), K.vscale(v, 1 / size))
            pose[f"{s}_arm"] = {"aim": [_n(d[0]), _n(d[1]), _n(-d[2])], "reach": _n(min(1.5, max(0.15, size / puppet.arm)))}
        for s in SIDES:
            x, y, z = own(feet[s])
            if y < 0.45 and not up:
                pose[f"{s}_foot"] = [_n(x), _n(z)]
            else:
                v = K.qrot(K.qconj(root_q), K.vsub(feet[s], puppet.hip(t, s)))
                pose[f"{s}_leg"] = {"aim": [_n(c) for c in (v[0] / puppet.leg, v[1] / puppet.leg, -v[2] / puppet.leg)], "reach": _n(min(1.4, max(0.3, K.vlen(v) / puppet.leg)))}
        if a.head:
            look = K.qrot(K.qconj(root_q), K.qrot(rot[a.head], (0.0, 0.0, -1.0)))
            yaw = math.degrees(math.atan2(look[0], -look[2])) if abs(look[0]) + abs(look[2]) > 1e-4 else 0.0
            nod = -math.degrees(math.asin(max(-1.0, min(1.0, look[1]))))
            head = {k: _n(v, 0) for k, v in (("turn", yaw), ("nod", nod)) if abs(v) > 6}
            if head:
                pose["head"] = head
            elif poses and any("head" in p for p in poses):
                pose["head"] = "front"
        marks = [m.name + (f":{m.value}" if m.value else "") for m in prog.markers if m.frame == f and m.name not in ("Hit", "Start", "End")]
        if marks:
            pose["marks"] = marks
        poses.append(pose)
        before = f
    doc: dict[str, Any] = dict(name=name, fps=bake.fps, poses=poses)
    if prog.loop:
        doc["loop"] = True
        if len(poses) > 1:
            poses.pop()  # the loop runs back into the first pose by itself
            poses[0]["in"] = max(1, beats[-1][1] - beats[-2][1])
    return doc


def pelvis_height(puppet) -> float:
    """How far a rig's pelvis joint is above its hips."""
    if puppet.rigid:
        return puppet.hips_below
    return puppet.pivot[puppet.pelvis][1] - puppet.hip_height
