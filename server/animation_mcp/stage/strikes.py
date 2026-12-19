"""Every hit of a clip in the terms game code is written in: where it lands from the HumanoidRootPart, which way it
is going, and the plane it swings in. So the slash effect, the hitbox and the knockback go the way the animation does.
Works on any solved clip of a person."""

from __future__ import annotations

import math
from typing import Any, Optional

from .. import kinematics as K
from ..body_pose import anatomy
from ..geometry import world_transforms
from .model import yaw_q

LIMB = {"r_hand": "right_hand", "l_hand": "left_hand", "r_foot": "right_foot", "l_foot": "left_foot"}
SHORT = {v: k for k, v in LIMB.items()}


def origin(rig) -> K.Vec3:
    """The middle of the HumanoidRootPart, where the rig's own numbers have it."""
    joint = rig.joints[rig.root_joint]
    at = joint.get("parent_attachment") if isinstance(joint, dict) else None
    return K.vsub(rig.pivot(rig.root_joint), tuple(at[:3])) if at else rig.pivot(rig.root_joint)


def _weapon(rig, limbs, side: str, item: Optional[dict[str, Any]]):
    """(joint, the far end of the weapon in that hand, from the joint), or None."""
    limb = limbs["right_hand" if side == "r" else "left_hand"]
    hand = limb.joints[0] if limb.rigid else limb.effector
    body = {j for x in limbs.values() for j in (*x.joints, x.effector)}
    best = None
    for j in rig.order:
        above, up = rig.parent(j), j
        while above is not None and above != hand:
            up, above = above, rig.parent(above)
        part = rig.raw.get("parts", {}).get(j)
        if above != hand or j in body or not part:
            continue
        rest = part.get("rest_cframe")
        q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
        size = part["size"]
        k = max(range(3), key=lambda i: size[i])
        half = K.qrot(q, tuple(size[k] / 2 if i == k else 0.0 for i in range(3)))
        middle = K.vsub(tuple(part["center"]), rig.pivot(j))
        for end in (K.vadd(middle, half), K.vsub(middle, half)):
            far = K.vdist(K.vadd(rig.pivot(j), end), rig.pivot(hand))
            if best is None or far > best[0]:
                best = (far, j, end)
    if best:
        return best[1:]
    if item and item.get("hand", "r") == side:  # only drawn: it lies along the fist's front
        tail = tuple(rig.chains[limb.chain].get("effector_offset") or (0.0, -0.3, 0.0))
        return hand, K.vadd(tail, (0.0, 0.25, 0.45 - float(item.get("length", 4.0))))
    return None


def strikes(rig, prog, bake, item: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """Every Hit marker: {frame, time, index, limb, part, point, direction, speed, swing}. Points and directions are
    in the HumanoidRootPart's own space (+X right, +Y up, -Z ahead, studs)."""
    try:
        body = anatomy(rig)
    except (KeyError, ValueError, AttributeError):
        return []
    limbs = body.limbs
    if not all(k in limbs for k in SHORT):
        return []
    frames = sorted({m.frame for m in prog.markers if m.name == "Hit"})
    if not frames:
        return []
    base = origin(rig)
    tips, roots, parts = {}, {}, {}
    for key, limb in limbs.items():
        j = limb.joints[0] if limb.rigid else limb.effector
        tips[SHORT[key]] = (j, tuple(rig.chains[limb.chain].get("effector_offset") or rig.leaf_tail(j) or (0.0, 0.0, 0.0)))
        roots[SHORT[key]], parts[SHORT[key]] = limb.joints[0], limb.effector
    for name, j, off in (("body", body.chest, (0.0, 0.0, -0.5)), ("head", body.head, (0.0, 0.5, -0.6))):
        if j:
            tips[name], roots[name], parts[name] = (j, off), j, j
    swords = {s: _weapon(rig, limbs, s, item) for s in "rl"}
    seen: dict[int, tuple] = {}

    def fk(f):
        if f not in seen:
            seen[f] = world_transforms(rig, bake.pose(f), bake.root_pos[f])
        return seen[f]

    def tip(name, f):
        j, off = swords[name[0]] if name.endswith("hand") and swords[name[0]] else tips[name]
        pos, rot = fk(f)
        return K.vsub(K.vadd(pos[j], K.qrot(rot[j], off)), base)

    carry = None
    if prog.sheet and prog.sheet.get("travel") == "game":
        from .bridge import path, performance

        carry = path(performance(rig, prog.sheet)[0])

    def seen_from(f, g, p):
        """A point of frame g as the root part has it on frame f, if the game has moved it since."""
        if carry is None or f == g:
            return p
        (x0, z0, t0), (x1, z1, t1) = carry[g], carry[f]
        world = K.vadd(K.qrot(yaw_q(t0), p), (x0, 0.0, -z0))
        return K.qrot(yaw_q(-t1), K.vsub(world, (x1, 0.0, -z1)))

    still = {f for a, b in prog.pauses for f in range(a + 1, b + 1)}
    moving = [f for f in range(bake.frames) if f not in still]  # the frames the body is not frozen on
    named = {h["frame"]: SHORT.get(h.get("effector")) for h in prog.hits}
    if prog.sheet:
        from .bridge import performance

        for pose in performance(rig, prog.sheet)[0].poses:
            if pose.hit:
                named[pose.arrive] = next((h for h in pose.hit if h in tips), "l_hand" if not swords["r"] and swords["l"] else "r_hand")
    out = []
    for n, f in enumerate(frames):
        at = max(i for i, g in enumerate(moving) if g <= f)
        before = moving[max(0, at - 2)]
        name = named.get(f) or max(LIMB, key=lambda k: K.vdist(tip(k, f), tip(k, before)))
        armed = name.endswith("hand") and bool(swords[name[0]])
        kind = "item" if armed else name[2:] if name in LIMB else name
        rows = [(seen_from(f, g, K.vsub(fk(g)[0][roots[name]], base)), seen_from(f, g, tip(name, g)), g) for g in moving[max(0, at - 14): at + 10]]
        way, speed, swing = _blow(rows, f, kind)
        out.append(dict(frame=f, time=round(f / bake.fps, 4), index=n + 1, limb="item" if armed else name, part=parts[name],
                        point=swing["through"] if swing else tip(name, f), direction=way, speed=speed * bake.fps, swing=swing))
    return out


def _blow(rows, hit: int, kind: str) -> tuple[K.Vec3, float, Optional[dict[str, Any]]]:
    """(which way a blow goes, how far in a frame, the swing it is part of). rows: (where the limb hangs from, its end, the frame)
    around the hit. A punch, a stab or a straight kick goes one way; a cut, a chop or a round kick sweeps a plane."""
    at = next((i for i, r in enumerate(rows) if r[2] >= hit), len(rows) - 1)
    step = [0.0] + [K.vdist(b[1], a[1]) for a, b in zip(rows, rows[1:])]
    top = max(range(max(0, at - 5), min(len(rows), at + 2)), key=lambda i: step[i])  # the fastest it goes about then
    peak = step[top]
    lo = hi = top
    while lo > 0 and step[lo] > 0.22 * peak:
        lo -= 1
    while hi + 1 < len(rows) and step[hi + 1] > 0.22 * peak:
        hi += 1
    lo, hi = min(lo, at), max(hi, at)
    arm = K.vsub(rows[at][1], rows[at][0])
    went = K.vsub(rows[at][1], rows[lo][1])
    ahead = K.vnorm(arm) if K.vlen(arm) > 1e-4 else (0.0, 0.0, -1.0)
    if peak < 0.05 or K.vlen(went) < 1e-3:
        return ahead, step[at], None
    way = K.vnorm(went)
    if kind not in ("item", "hand", "foot") or peak < 0.15 or K.vdist(rows[lo][1], rows[hi][1]) > 0.93 * sum(step[lo + 1: hi + 1]):
        return way, step[at], None
    if kind == "hand" and K.vdot(way, ahead) > 0.6:  # thrown out along the arm, however the body turned to throw it
        return way, step[at], None
    swing = _plane(rows[lo: hi + 1], rows[at][0], at - lo)
    if swing is None or abs(swing["end"] - swing["start"]) < (60 if kind == "foot" else 38):
        return way, step[at], None
    # what a cut hits is what it passes in front, wherever it ends
    sign = 1.0 if swing["end"] > swing["start"] else -1.0
    out = [K.qrot(K.q_axis_angle(swing["up"], -math.radians(swing["start"] + (swing["end"] - swing["start"]) * i / 48)), swing["look"]) for i in range(49)]
    front = max(out, key=lambda d: -d[2])
    swing["through"] = K.vadd(swing["centre"], K.vscale(front, swing["radius"] * (0.8 if kind == "item" else 1.0)))
    return K.vnorm(K.vscale(K.vcross(front, swing["up"]), sign)), peak, swing


def _plane(rows, socket: K.Vec3, at: int) -> Optional[dict[str, Any]]:
    """The plane a limb sweeps, and how much of it: where it starts and ends in degrees to the right of its middle."""
    arms = [K.vsub(r[1], r[0]) for r in rows]
    if len(arms) < 3 or min(K.vlen(a) for a in arms) < 1e-3:
        return None
    normal = (0.0, 0.0, 0.0)
    for a, b in zip(arms, arms[1:]):
        normal = K.vadd(normal, K.vcross(a, b))
    if K.vlen(normal) < 1e-4:
        return None
    n = K.vnorm(normal)
    if n[1] < -1e-3 or abs(n[1]) <= 1e-3 and n[0] < 0:
        n = K.vscale(n, -1.0)
    flat = [K.vsub(a, K.vscale(n, K.vdot(a, n))) for a in arms]
    angle = [0.0]
    for a, b in zip(flat, flat[1:]):
        angle.append(angle[-1] - math.degrees(math.atan2(K.vdot(n, K.vcross(a, b)), K.vdot(a, b))))
    keep = [i for i, d in enumerate(angle) if abs(d - angle[at]) <= (220 if i <= at else 90)]  # of a spin that goes on and on, this hit's share
    lo, hi = min(keep), max(keep)
    if hi - lo >= 2:
        rows, arms, flat, angle, at = rows[lo: hi + 1], arms[lo: hi + 1], flat[lo: hi + 1], angle[lo: hi + 1], at - lo
    middle = (angle[0] + angle[-1]) / 2
    k = min(range(len(angle)), key=lambda i: abs(angle[i] - middle))
    look = K.vnorm(K.qrot(K.q_axis_angle(n, -math.radians(middle - angle[k])), flat[k]))
    return dict(centre=socket, look=look, up=n, start=angle[0] - middle, end=angle[-1] - middle, radius=max(K.vlen(a) for a in arms[max(0, at - 2):]),
                first=K.vadd(socket, arms[0]), last=K.vadd(socket, arms[-1]), frames=(rows[0][2], rows[-1][2]))


# ---------------------------------------------------------------- in words and in code
def _toward(v: K.Vec3) -> str:
    """A direction as a person says it."""
    x, y, z = K.vnorm(v)
    named = sorted(((abs(a), w) for a, w in ((-z, "ahead" if z < 0 else "back"), (x, "right" if x > 0 else "left"), (y, "up" if y > 0 else "down"))), reverse=True)
    big = [w for a, w in named if a > 0.5]
    small = [w for a, w in named if 0.2 < a <= 0.5]
    return " and ".join(big or [named[0][1]]) + (f", a little {' and '.join(small)}" if small else "")


def _corner(p: K.Vec3, centre: K.Vec3) -> str:
    x, y = p[0] - centre[0], p[1] - centre[1]
    size = max(1e-6, math.hypot(x, y, p[2] - centre[2]))
    rows = ["upper" if y > 0 else "lower"] if abs(y) > 0.3 * size else []
    rows += ["right" if x > 0 else "left"] if abs(x) > 0.3 * size else []
    return " ".join(rows) or ("in front" if p[2] < centre[2] else "behind")


def _vector(v) -> str:
    return "Vector3.new(" + ", ".join(f"{round(x, 2) + 0.0:g}" for x in v) + ")"


def text(rig, prog, bake, item=None) -> str:
    """The hits as someone writing the move's effects and hitboxes needs them."""
    rows = strikes(rig, prog, bake, item)
    if not rows:
        return "no hits: give the pose that lands something to land (hit: \"r_hand\")"
    out = ["hits, from the HumanoidRootPart (root). Put effects and hitboxes where these say and they go the way the animation does:"]
    for r in rows:
        x, y, z = r["point"]
        where = f"{abs(z):.1f} {'ahead' if z < 0 else 'behind'}, {abs(x):.1f} {'right' if x >= 0 else 'left'}, {abs(y):.1f} {'up' if y >= 0 else 'down'}"
        s = r["swing"]
        out.append(f"{r['index']}. f{r['frame']}, {r['time']:.2f} s: the {r['limb']} {'sweeps past' if s else 'lands'} {where}, going {_toward(r['direction'])} at {r['speed']:.0f} studs/s")
        out.append(f"   impact  root.CFrame * CFrame.lookAlong({_vector(r['point'])}, {_vector(r['direction'])})")
        if s:
            out.append(f"   slash   root.CFrame * CFrame.lookAlong({_vector(s['centre'])}, {_vector(s['look'])}, {_vector(s['up'])})   "
                       f"from {_corner(s['first'], s['centre'])} to {_corner(s['last'], s['centre'])} over f{s['frames'][0]}-{s['frames'][1]}: {s['start']:.0f} to {s['end']:.0f} degrees "
                       f"(+ is its right), {s['radius']:.1f} studs out")
    out.append("impact looks along the blow: hitbox, sparks, knockback (its LookVector)."
               + (" slash lies in the swing: a flat crescent modelled in its XZ plane with its middle toward -Z goes straight on it." if any(r["swing"] for r in rows) else ""))
    out.append("Start them on the clip's Hit marker (its value counts the hits): track:GetMarkerReachedSignal(\"Hit\"). In a game pack, anims:onHit(name, function(hit) ... end) gives "
               "hit.cframe" + (", hit.slash" if any(r["swing"] for r in rows) else "") + " and hit.direction in the world.")
    return "\n".join(out)


def for_pack(rig, prog, bake, item=None) -> list[dict[str, Any]]:
    """The same as plain numbers, for the pack's manifest."""

    def v(p):
        return [round(x, 3) + 0.0 for x in p]

    out = []
    for r in strikes(rig, prog, bake, item):
        row = dict(time=r["time"], part=r["part"], point=v(r["point"]), direction=v(r["direction"]))
        s = r["swing"]
        if s:
            row["slash"] = dict(center=v(s["centre"]), look=v(s["look"]), up=v(s["up"]), sweep=[round(s["start"], 1), round(s["end"], 1)], radius=round(s["radius"], 2),
                                time=[round(f / bake.fps, 4) for f in s["frames"]])
        out.append(row)
    return out
