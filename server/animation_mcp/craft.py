"""Animator's notes: measured observations about the craft of a solved motion.

Mechanical review asks whether the data is valid. This module asks what an
animation lead would ask while scrubbing the shot: is there anticipation before
the fast move, does the body lead the hands into a strike, do parts settle at
different times, does anything freeze, skate, pop, twin or stand off balance?

Every note carries frames, a measurement, why it matters and a concrete edit in
this MCP's own controls. Notes are advisory, never failures: a deliberate style
can break any of them. They complement looking at the renders; they do not
replace it.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from . import kinematics as K
from .geometry import world_transforms

SEVERITY_ORDER = {"consider": 0, "info": 1}


def _ranges(frames: list[int], gap: int = 1) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for f in sorted(frames):
        if out and f - out[-1][1] <= gap:
            out[-1] = (out[-1][0], f)
        else:
            out.append((f, f))
    return out


class _Motion:
    """Per-frame measurements shared by every check."""

    def __init__(self, bake, prog, plan, rig, held=None):
        from .body_pose import anatomy
        from .review_render import trail_landmarks

        self.bake, self.prog, self.plan, self.rig = bake, prog, plan, rig
        self.cameras = None  # per held frame, the game's shot cameras in clip space
        # what the limbs hold: the scene context's anchors, else the pins of scenes playing this clip
        self.anchors = list((prog.context or {}).get("anchors", [])) + list(held or [])
        self.F, self.fps = bake.frames, bake.fps
        self.anatomy = anatomy(rig)
        self.ground = float(rig.raw.get("ground_y", 0.0))
        self.trails = trail_landmarks(rig, bake)
        self.paused = {f for a, b in prog.pauses for f in range(a, b + 1)}
        from .context_checks import world_view
        from .span_tags import GROUNDLESS, frames_with

        # Span tags: authored pops, and (with a scene context) where the game lifts, holds or
        # drives the body. With a context, feet are judged on the game's floor in world space.
        self.snaps = frames_with(prog, "deliberate_snap")
        self.groundless = frames_with(prog, *GROUNDLESS)
        self.world = world_view(prog, rig, bake)
        self.unfloored = set() if self.world is not None else frames_with(prog, *GROUNDLESS, "game_driven_root")
        self.hits = sorted({m.frame for m in prog.markers if m.name == "Hit"})
        # the limb each Hit is on, where the author named it (a guessed limb is not relied on)
        self.hit_limbs = {int(h["frame"]): h["effector"] for h in prog.hits or []
                          if h.get("effector") and not h.get("inferred")}
        self.locked = {}
        for lock in prog.locks:
            self.locked.setdefault(lock.chain, set()).update(range(lock.start, lock.end + 1))
        rest_pos, rest_rot = world_transforms(rig, {}, (0.0, 0.0, 0.0))
        tops = [p[1] for p in rest_pos.values()]
        for j in rig.order:
            tail = rig.leaf_tail(j)
            if tail:
                tops.append(rest_pos[j][1] + tail[1])
        self.height = max(1.0, max(tops) - self.ground)
        self.world_rot = []
        for f in range(self.F):
            rot = {}
            for j in rig.order:
                par = rig.parent(j)
                q = bake.local_quats[j][f]
                rot[j] = K.qmul(rot[par], q) if par else q
            self.world_rot.append(rot)
        self.speed = {k: self._speed(n) for k, n in self.trails.items()}
        self.slip: dict[str, list[float]] = {}  # per frame, how far the material touching the floor moves
        self.contact = {k: self._contact(limb) for k, limb in self.anatomy.limbs.items() if limb.kind == "leg"}

    def _contact(self, limb):
        """Per-frame lowest point of the foot part: where a foot actually meets the
        floor (a tilted rigid R6 leg touches with a corner, not its centre tip)."""
        joint = limb.joints[0] if limb.rigid else limb.effector
        part = self.rig.raw.get("parts", {}).get(joint)
        landmark = self.trails.get(limb.key)
        if not part:
            return self.bake.world_pos[landmark] if landmark else None
        rest = part.get("rest_cframe")
        rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
        offset = K.vsub(tuple(part["center"]), self.rig.pivot(joint))
        sx, sy, sz = part["size"]
        corners = [(dx * sx / 2, dy * sy / 2, dz * sz / 2) for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)]
        out, slip, before = [], [0.0], None
        for f in range(self.F):
            q = self.world_rot[f][joint]
            center = K.vadd(self.bake.world_pos[joint][f], K.qrot(q, offset))
            qq = K.qmul(q, rest_q)
            points = [K.vadd(center, K.qrot(qq, c)) for c in corners]
            low = min(p[1] for p in points)
            # Centre of the contact patch (corners at the lowest level): continuous
            # whether the sole is flat, rolling on its toe edge or tilted.
            touching = [i for i, p in enumerate(points) if p[1] < low + 0.03]
            out.append(K.vscale(tuple(map(sum, zip(*(points[i] for i in touching)))), 1.0 / len(touching)))
            if before is not None:
                # The corners that touched last frame, where they are now: a block rocking from
                # its toe edge onto its heel rolls its contact along without slipping.
                was, idx = before
                slip.append(sum(math.hypot(points[i][0] - was[i][0], points[i][2] - was[i][2]) for i in idx) / len(idx))
            before = (points, touching)
        self.slip[limb.key] = slip
        return out

    def relative(self, key):
        """Per-frame hand/foot position in its body anchor's frame (chest for hands,
        pelvis for feet): what the limb itself does, without travel or torso carry."""
        cache = self.__dict__.setdefault("_relative", {})
        if key not in cache:
            limb = self.anatomy.limbs.get(key)
            anchor = self.anatomy.chest if limb is not None and limb.kind == "arm" else self.anatomy.pelvis
            p, base = self.bake.world_pos[self.trails[key]], self.bake.world_pos[anchor]
            cache[key] = [K.qrot(K.qconj(self.world_rot[f][anchor]), K.vsub(p[f], base[f])) for f in range(self.F)]
        return cache[key]

    def _speed(self, landmark):
        p = self.bake.world_pos[landmark]
        return [0.0] + [K.vdist(p[f], p[f - 1]) * self.fps for f in range(1, self.F)]

    def velocity(self, landmark, f):
        p = self.bake.world_pos[landmark]
        f = max(1, min(self.F - 1, f))
        return K.vscale(K.vsub(p[f], p[f - 1]), self.fps)

    def angular_speed(self, joint, world=True):
        out = [0.0]
        for f in range(1, self.F):
            a = self.world_rot[f - 1][joint] if world else self.bake.local_quats[joint][f - 1]
            b = self.world_rot[f][joint] if world else self.bake.local_quats[joint][f]
            out.append(K.q_angle_deg(a, b) * self.fps)
        return out

    def yaw(self, joint, f):
        fwd = K.qrot(self.world_rot[f][joint], (0.0, 0.0, -1.0))
        return math.degrees(math.atan2(-fwd[0], -fwd[2]))

    def t(self, f):
        return round(f / self.fps, 3)


# ------------------------------------------------------------------ checks
def _yaw_change(m: _Motion, joint, a, b):
    return (m.yaw(joint, b) - m.yaw(joint, a) + 180.0) % 360.0 - 180.0


def _body_coil(m: _Motion, key, lo, hi, strike, direction):
    """The body's wind-up before a strike, in studs: the pelvis drawn back against
    the strike, plus the hips/torso turned away from the way they then turn into
    it (as arc length at the shoulder or hip)."""
    coil = 0.0
    pelvis = m.trails.get("pelvis")
    if pelvis:
        p = m.bake.world_pos[pelvis]
        coil -= sum(min(0.0, K.vdot(K.vsub(p[g], p[g - 1]), direction)) for g in range(lo, hi + 1))
    limb = m.anatomy.limbs.get(key)
    core = m.anatomy.chest if limb is not None and limb.kind == "arm" else m.anatomy.pelvis
    if limb is None or core is None or strike <= lo:
        return coil
    # The most coiled moment before the strike, and the turn from it into the
    # strike (the hips may finish turning a few frames before the hand lands).
    to_strike = [_yaw_change(m, core, g, strike) for g in range(lo, strike)]
    coiled = max(range(len(to_strike)), key=lambda i: abs(to_strike[i]))
    turn_in = to_strike[coiled]
    if abs(turn_in) < 3.0:
        return coil  # no turn into the strike, so no turn to anticipate
    away = sum(max(0.0, -math.copysign(1.0, turn_in) * _yaw_change(m, core, g - 1, g))
               for g in range(lo, lo + coiled + 1))
    lever = K.vsub(m.bake.world_pos[limb.joints[0]][lo], m.bake.world_pos[core][lo])
    return coil + math.radians(away) * math.hypot(lever[0], lever[2])


def _anticipation(m: _Motion, notes, good):
    """Fast limb actions read better after a wind-up: a move away from the strike
    line (a pull-back, or a kick's chamber) or a body coil opposite to it."""
    fast = 2.6 * m.height  # body heights per second
    for key in ("right_hand", "left_hand", "right_foot", "left_foot"):
        if key not in m.trails:
            continue
        rel = m.relative(key)
        sp = [0.0] + [K.vdist(rel[f], rel[f - 1]) * m.fps for f in range(1, m.F)]
        peak_speed = max(sp) if sp else 0
        if peak_speed < fast:
            continue
        contact = m.contact.get(key) or m.bake.world_pos[m.trails[key]]
        peaks = [f for f in range(2, m.F - 1) if sp[f] >= max(fast, 0.6 * peak_speed)
                 and sp[f] >= sp[f - 1] and sp[f] >= sp[f + 1]
                 and (key.endswith("hand") or contact[f][1] > m.ground + 0.06 * m.height)]
        for f in peaks[:4]:
            v = K.vnorm(K.vsub(rel[f], rel[f - 1]))
            world_v = K.vnorm(m.velocity(m.trails[key], f))
            lo = max(1, f - round(0.4 * m.fps))
            hi = max(lo, f - round(0.05 * m.fps))
            wind = 0.0
            for g in range(lo, hi + 1):
                d = K.vsub(rel[g], rel[g - 1])
                n = K.vlen(d)
                if n > 1e-9 and K.vdot(K.vscale(d, 1 / n), v) < 0.5:
                    wind += n
            wind += _body_coil(m, key, lo, hi, f, world_v)
            if wind < 0.04 * m.height:
                notes.append(dict(principle="anticipation", subject=key, severity="consider", frames=[lo, f], time=m.t(f),
                                  metric=round(wind, 3),
                                  observation=f"{key.replace('_', ' ')} hits {sp[f]:.0f} studs/s at f{f} with "
                                              f"almost no wind-up before it ({wind:.2f} studs)",
                                  why="without a counter-move the eye is not prepared and the action pops in",
                                  edit=f"add a beat 4-8 frames earlier that draws the {key.split('_')[1]} back or "
                                       "chambers it and coils the pelvis away from the strike, then release"))
            else:
                good.append(f"anticipation before the {key.replace('_', ' ')} move at f{f} ({wind:.2f} studs wind-up)")


def _spacing(m: _Motion, notes, good):
    """Single-frame jumps and hard starts/stops between holds."""
    snap = 0.2 * m.height * 60 / m.fps  # one-frame travel; elite punches stay well under this
    for key, sp in m.speed.items():
        if key == "pelvis":
            continue
        for f in range(1, m.F):
            step = sp[f] / m.fps
            neighbours = max(sp[f - 1], sp[f + 1] if f + 1 < m.F else 0.0) / m.fps
            if step > snap and step > 2.2 * neighbours and f not in m.paused and f not in m.snaps:
                notes.append(dict(principle="spacing", subject=key, severity="consider", frames=[f - 1, f], time=m.t(f),
                                  metric=round(step, 3),
                                  observation=f"{key.replace('_', ' ')} jumps {step:.2f} studs in one frame at f{f} "
                                              f"(neighbours {neighbours:.2f})",
                                  why="a single-frame jump can read as a teleport or pop rather than a snap",
                                  edit="spread it over 2-3 frames: add an in-between beat, or use ease "
                                       "'expo_out'/'cubic_out' instead of 'snap'; keep it if it is a deliberate smear"))
                break
        moving = [f for f in range(m.F) if sp[f] > 0.06 * m.height * 2]
        for start, end in _ranges(moving, gap=2):
            if end - start < 5:
                continue
            seg = sp[start:end + 1]
            peak = max(seg)
            near_hit = any(abs(end - h) <= 3 for h in m.hits) or any(f in m.paused for f in range(end, end + 3))
            contact = m.contact.get(key)
            # A foot that stops because it lands on the floor is a contact, not a hard stop.
            landed = contact is not None and end + 1 < m.F and contact[end + 1][1] < m.ground + 0.05                 and contact[max(0, end - 3)][1] > m.ground + 0.1
            snapped = end + 1 in m.snaps  # the stop lands inside a deliberate snap
            if end + 1 < m.F and seg[-1] > 0.7 * peak and peak > 1.2 * m.height and not near_hit and not landed \
                    and not snapped:
                notes.append(dict(principle="ease", subject=key, severity="consider", frames=[end - 2, end + 1], time=m.t(end),
                                  metric=round(seg[-1] / peak, 2),
                                  observation=f"{key.replace('_', ' ')} stops from {seg[-1]:.0f} studs/s to rest "
                                              f"at f{end + 1} with no slow-out",
                                  why="hard stops without a hit look mechanical; real motion decelerates or overshoots",
                                  edit="ease into the stop ('cubic_out' or 'spline'), add a small overshoot beat, or "
                                       "raise polish.overlap so extremities settle after the stop"))


def _holds(m: _Motion, notes, good):
    """Frozen stretches read as dead; moving holds keep a character alive."""
    still = []
    for f in range(1, m.F):
        if f in m.paused:
            continue
        rot = max(K.q_angle_deg(m.bake.local_quats[j][f - 1], m.bake.local_quats[j][f]) for j in m.bake.joints)
        move = K.vdist(m.bake.root_pos[f - 1], m.bake.root_pos[f])
        if rot * m.fps < 0.25 and move * m.fps < 0.02:  # truly static, not a slow breath
            still.append(f)
    minimum = round(0.4 * m.fps)
    for start, end in _ranges(still):
        if end - start + 1 < minimum:
            continue
        if not m.plan.loop and end >= m.F - 2 and end - start + 1 < round(1.2 * m.fps):
            continue  # a short final hold is the end pose
        notes.append(dict(principle="holds", subject="body", severity="consider", frames=[start, end], time=m.t(start),
                          metric=round((end - start + 1) / m.fps, 2),
                          observation=f"the whole body is frozen from f{start} to f{end} "
                                      f"({(end - start + 1) / m.fps:.2f}s)",
                          why="a perfectly still pose reads as a dead frame in playback",
                          edit="make it a moving hold: a second, slightly settled pose at the end of the hold, "
                               "or polish.breathing 0.3-0.6 / polish.overlap for settle"))


def _overlap(m: _Motion, notes, good):
    """When everything settles on the same frame the body moves as one block."""
    a = m.anatomy
    groups = {"pelvis": [a.pelvis], "spine": list(a.spine), "head": list(a.neck)}
    arms = [l for l in a.limbs.values() if l.kind == "arm"]
    groups["arms"] = [l.joints[0] for l in arms]
    groups["hands"] = [l.joints[-1] if l.rigid else l.effector for l in arms]
    groups = {k: [j for j in v if j in m.bake.local_quats] for k, v in groups.items() if v}
    speeds = {k: [sum(x) for x in zip(*[m.angular_speed(j) for j in js])] for k, js in groups.items() if js}
    if len(speeds) < 3:
        return
    body = [sum(v[f] for v in speeds.values()) for f in range(m.F)]
    peak_body = max(body) if body else 0
    if peak_body < 90:
        return
    flagged = 0
    reported = set()
    for f in range(2, m.F - 2):
        if body[f] < 0.5 * peak_body or not (body[f] >= body[f - 1] and body[f] >= body[f + 1]):
            continue
        settle = {}
        for k, sp in speeds.items():
            local_peak = max(sp[max(0, f - 3):f + 3])
            if local_peak < 40:
                continue
            g = f
            while g < m.F - 1 and sp[g] > 0.12 * local_peak:
                g += 1
            settle[k] = g
        if len(settle) >= 3 and max(settle.values()) - min(settle.values()) <= 1 and \
                not any(abs(max(settle.values()) - h) <= 2 for h in m.hits) and \
                min(settle.values()) not in reported:
            flagged += 1
            reported.add(min(settle.values()))
            if flagged <= 2:
                stop = min(settle.values())
                notes.append(dict(principle="overlap", subject="body", severity="consider", frames=[f, stop], time=m.t(stop),
                                  metric=max(settle.values()) - min(settle.values()),
                                  observation=f"{', '.join(sorted(settle))} all come to rest on f{stop}",
                                  why="when the core, head and hands stop together the body reads as one rigid "
                                      "block; follow-through settles from the core outward",
                                  edit="set polish.overlap 0.4-0.7, or key the head/hands 2-4 frames after the body"))


def _arcs(m: _Motion, notes, good):
    """Long effector paths in dead-straight lines look mechanical (thrusts excepted)."""
    for key in ("right_hand", "left_hand", "right_foot", "left_foot"):
        if key not in m.trails:
            continue
        p = m.relative(key)
        sp = [0.0] + [K.vdist(p[f], p[f - 1]) * m.fps for f in range(1, m.F)]
        moving = [f for f in range(m.F) if sp[f] > 0.25 * m.height]
        for start, end in _ranges(moving, gap=1):
            if end - start < 4:
                continue
            chord = K.vsub(p[end], p[start - 1 if start else start])
            length = K.vlen(chord)
            if length < 0.35 * m.height:
                continue
            origin = p[start - 1 if start else start]
            axis = K.vnorm(chord)
            deviation = max(K.vlen(K.vsub(K.vsub(p[f], origin), K.vscale(axis, K.vdot(K.vsub(p[f], origin), axis))))
                            for f in range(start, end + 1))
            if any(start - 2 <= h <= end + 2 for h in m.hits):
                continue  # strikes may travel straight on purpose
            if deviation < 0.035 * length:
                notes.append(dict(principle="arcs", subject=key, severity="info", frames=[start, end], time=m.t(start),
                                  metric=round(deviation / length, 3),
                                  observation=f"{key.replace('_', ' ')} travels {length:.2f} studs in a straight "
                                              f"line (f{start}-f{end})",
                                  why="limbs rotate around joints, so natural paths curve; straight lines read robotic",
                                  edit="add an in-between beat that bows the path, or change the elbow/knee pole; "
                                       "ignore for deliberate thrusts"))
            elif deviation > 0.12 * length:
                good.append(f"{key.replace('_', ' ')} moves on a clear arc f{start}-f{end}")


def _twinning(m: _Motion, notes, good):
    """Mirror-perfect left/right motion looks robotic."""
    pairs = [("right_hand", "left_hand")]
    for r, l in pairs:
        right, left = m.anatomy.limbs.get(r), m.anatomy.limbs.get(l)
        if not right or not left or len(right.joints) != len(left.joints):
            continue
        diffs, ranges = [], []
        for jr, jl in zip(right.joints, left.joints):
            qr, ql = m.bake.local_quats[jr], m.bake.local_quats[jl]
            mirror = [(q[0], -q[1], -q[2], q[3]) for q in ql]
            diffs.append(sum(K.q_angle_deg(a, b) for a, b in zip(qr, mirror)) / m.F)
            ranges.append(max(K.q_angle_deg(qr[0], q) for q in qr))
        if max(ranges) > 20 and max(diffs) < 4:
            notes.append(dict(principle="twinning", subject="arms", severity="consider", frames=[0, m.F - 1], time=0.0,
                              metric=round(max(diffs), 2),
                              observation=f"the arms move as exact mirror images "
                                          f"(mean difference {max(diffs):.1f} degrees)",
                              why="perfect symmetry is the classic tell of mechanical animation",
                              edit="offset one side by 2-3 frames, vary its pose, or turn the torso so the "
                                   "two sides read differently"))


def _balance(m: _Motion, notes, good):
    """Static poses whose centre of mass sits outside the feet look like they should fall."""
    parts = m.rig.raw.get("parts", {})
    feet = [l for l in m.anatomy.limbs.values() if l.kind == "leg"]
    if not parts or len(feet) < 2:
        return
    off = []
    worst = (0.0, 0)
    root_joint = m.rig.root_joint
    for f in range(m.F):
        if f in m.groundless:
            continue
        total, mass = (0.0, 0.0, 0.0), 0.0
        rot = m.world_rot[f]
        for j, part in parts.items():
            if j not in rot:
                continue
            v = part["size"][0] * part["size"][1] * part["size"][2]
            c = K.vadd(m.bake.world_pos[j][f], K.qrot(rot[j], K.vsub(tuple(part["center"]), m.rig.pivot(j))))
            total, mass = K.vadd(total, K.vscale(c, v)), mass + v
        if mass <= 0:
            return
        com = K.vscale(total, 1.0 / mass)
        support = []
        for limb in feet:
            joint = limb.joints[0] if limb.rigid else limb.effector
            part = parts.get(joint)
            if not part:
                continue
            q = rot[joint]
            center = K.vadd(m.bake.world_pos[joint][f], K.qrot(q, K.vsub(tuple(part["center"]), m.rig.pivot(joint))))
            sx, sy, sz = part["size"]
            corners = [K.vadd(center, K.qrot(q, (dx * sx / 2, dy * sy / 2, dz * sz / 2)))
                       for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)]
            support += [(c[0], c[2]) for c in corners if c[1] < m.ground + 0.08]
        if len(support) < 3:
            continue  # airborne or a single edge: dynamic by nature
        hull = _hull(support)
        gap = _outside(hull, (com[0], com[2]))
        if m.world is not None and f:
            # the body moves with the root the game drives, not only its clip offset
            here = m.world.point(f, m.bake.world_pos[root_joint][f])
            before = m.world.point(f - 1, m.bake.world_pos[root_joint][f - 1])
            root_speed = K.vdist(here, before) * m.fps
        else:
            root_speed = K.vdist(m.bake.root_pos[f], m.bake.root_pos[f - 1]) * m.fps if f else 0.0
        if gap > 0.12 * m.height / 5 and root_speed < 0.35 * m.height:
            off.append(f)
            if gap > worst[0]:
                worst = (gap, f)
    for start, end in _ranges(off, gap=2):
        if end - start + 1 < round(0.25 * m.fps):
            continue
        notes.append(dict(principle="balance", subject="body", severity="consider", frames=[start, end], time=m.t(start),
                          metric=round(worst[0], 3),
                          observation=f"centre of mass sits up to {worst[0]:.2f} studs outside the planted feet "
                                      f"from f{start} to f{end} while the body is nearly still",
                          why="an unsupported static pose looks like it should topple",
                          edit="shift body.pelvis.offset over the feet, widen the stance, or make it a deliberate "
                               "fall/step"))
        break


def _hull(points):
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _outside(hull, p):
    """Distance from p to a convex polygon (0 when inside)."""
    if len(hull) < 3:
        return 0.0
    inside = all((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= -1e-9
                 for a, b in zip(hull, hull[1:] + hull[:1]))
    if inside:
        return 0.0
    best = float("inf")
    for a, b in zip(hull, hull[1:] + hull[:1]):
        ab = (b[0] - a[0], b[1] - a[1])
        t = max(0.0, min(1.0, ((p[0] - a[0]) * ab[0] + (p[1] - a[1]) * ab[1]) / max(1e-12, ab[0] ** 2 + ab[1] ** 2)))
        best = min(best, math.hypot(p[0] - a[0] - t * ab[0], p[1] - a[1] - t * ab[1]))
    return best


def _skating(m: _Motion, notes, good):
    """Feet near the floor that slide without a lock (on the game's floor with a scene context)."""
    if m.world is None and m.plan.metadata.get("locomotion", {}).get("mode") == "in_place":
        return  # treadmill feet are intended for in-place cycles
    for key in ("right_foot", "left_foot"):
        limb = m.anatomy.limbs.get(key)
        if not limb or key not in m.trails:
            continue
        p = m.contact.get(key) or m.bake.world_pos[m.trails[key]]
        slip = m.slip.get(key)  # the touching material's own travel (a rolling block does not skate)
        ground = m.ground
        low = [q[1] for q in p]
        if m.world is not None:
            # On the game's floor: the foot's planted point (a rigid leg's bottom centre) and
            # whether its lowest corner touches, both through the root the game drives.
            from .context_checks import foot_tracks

            tracks = m.__dict__.setdefault("_world_feet", None) or foot_tracks(m.rig, m.bake, m.world)
            m._world_feet = tracks
            if key not in tracks:
                continue
            p, low = tracks[key]
            ground = m.world.floor
            slip = None
        from .context_checks import world_shuffles, world_steps

        swings = m.prog.swings(key)
        # A straight R6 leg sliding into a new stance or a pivot is declared, not skating.
        declared = {f for a, b in m.prog.slides(key) for f in range(a + 1, b + 1)}
        stepping = world_steps(m.bake, key)
        shuffling = {f for a, b in world_shuffles(m.bake, key) for f in range(a + 1, b + 1)}
        sliding = []
        for f in range(1, m.F):
            if f in m.paused or f in m.unfloored or f in shuffling or f in declared or \
                    (max(low[f], low[f - 1]) > ground + 0.02 and any(a < f <= b for a, b in [*swings, *stepping])):
                continue  # a step's foot (declared, or a world plant's) is skipped only while it is actually up
            horizontal = (slip[f] if slip else math.hypot(p[f][0] - p[f - 1][0], p[f][2] - p[f - 1][2])) * m.fps
            touching = (max(low[f], low[f - 1]) if m.world is not None else min(low[f], low[f - 1])) < ground + 0.1
            if touching and horizontal > 0.25 * m.height / 5 * 4:
                sliding.append(f)
        for start, end in _ranges(sliding, gap=1):
            if end - start + 1 < 4:
                continue
            dist = sum(slip[f] if slip else math.hypot(p[f][0] - p[f - 1][0], p[f][2] - p[f - 1][2])
                       for f in range(start, end + 1))
            on_game_floor = m.world is not None
            floor_name = "game's floor (world space)" if on_game_floor else "floor"
            notes.append(dict(principle="contact", subject=key, severity="consider", frames=[start, end], time=m.t(start),
                              metric=round(dist, 3),
                              observation=f"{key.replace('_', ' ')} slides {dist:.2f} studs along the {floor_name} "
                                          f"(f{start}-f{end}) without a plant",
                              why="skating feet are the most visible sign of weightless animation",
                              edit=(f"plant it on the game's floor: plant_feet_world for {key.split('_')[0]} over "
                                    f"f{start}-f{end} (it steps when the turn needs it)")
                              if on_game_floor else
                              (f"plant it: body.{key} {{planted: true}} on the surrounding beats, or lock_feet "
                               "for that span; lift it clear of the floor if it is meant to step")
                              if limb.chain not in m.locked else
                              ("this foot is locked but its part still moves on the floor; on rigid R6 legs fast "
                               "pelvis turns pivot the leg box - slow the turn, turn the feet with it "
                               "(body.*_foot turn) or step")))
            break


def _power(m: _Motion, notes, good):
    """Strikes gain weight when hips lead the shoulders and the hand arrives last."""
    a = m.anatomy
    if not m.hits or a.pelvis is None:
        return
    window = round(0.3 * m.fps)
    for index, h in enumerate(m.hits[:6]):
        previous = m.hits[index - 1] if index else -1
        candidates = [k for k in ("right_hand", "left_hand", "right_foot", "left_foot") if k in m.trails]
        if not candidates:
            return
        key = max(candidates, key=lambda k: max(m.speed[k][max(0, h - 6):h + 1] or [0]))
        limb = a.limbs[key]
        chain = [("pelvis", a.pelvis)]
        if a.spine and limb.kind == "arm":
            chain.append(("chest", a.spine[-1]))
        chain.append(("shoulder" if limb.kind == "arm" else "hip", limb.joints[0]))
        if not limb.rigid:
            chain.append(("elbow" if limb.kind == "arm" else "knee", limb.joints[1]))
        # Each strike's chain starts after the previous hit, so a combo's earlier
        # strike (and the guard arm carried by it) is not read as this one's chain.
        lo = max(1, h - window, previous + 2)
        peaks = {}
        for name, joint in chain:
            # The pelvis turns in the world; every later link is judged by its own
            # articulation, so an arm carried by the torso does not count as firing.
            sp = m.angular_speed(joint, world=(name == "pelvis"))
            seg = sp[lo:h + 2]
            if not seg or max(seg) < 30:
                continue
            peaks[name] = lo + seg.index(max(seg))
        turn = abs(((m.yaw(a.chest, h) - m.yaw(a.chest, lo)) + 180) % 360 - 180) if a.chest else 0.0
        if limb.kind == "arm" and turn < 6:
            notes.append(dict(principle="power", check="arm_only", subject=key, severity="consider", frames=[lo, h],
                              time=m.t(h), metric=round(turn, 1),
                              observation=f"the {key.replace('_', ' ')} strike at f{h} turns the chest only "
                                          f"{turn:.0f} degrees",
                              why="arm-only strikes look weightless; the torso and hips drive real punches",
                              edit="rotate body.pelvis/spine 15-35 degrees into the strike between wind-up and hit"))
        order = [name for name, _ in chain if name in peaks]
        frames_in_order = [peaks[n] for n in order]
        if len(order) >= 3 and frames_in_order != sorted(frames_in_order):
            late = [order[i] for i in range(1, len(order)) if frames_in_order[i] < frames_in_order[i - 1]]
            notes.append(dict(principle="power", check="chain_order", subject=key, severity="consider",
                              frames=sorted(frames_in_order), time=m.t(h),
                              metric={n: peaks[n] for n in order},
                              observation=f"before the hit at f{h} the " + ", ".join(
                                  f"{n} peaks at f{peaks[n]}" for n in order),
                              why="power flows hips -> chest -> shoulder -> elbow -> hand; here "
                                  f"{', '.join(late)} fire{'s' if len(late) == 1 else ''} before the joint feeding it",
                              edit="start the pelvis/spine turn 2-4 frames before the arm extends (an extra beat "
                                   "with the hips already rotating), and let the hand arrive last"))
        elif len(order) >= 3:
            good.append(f"strike at f{h}: power flows {' -> '.join(order)} in order")


def _impact(m: _Motion, notes, good):
    """The striking point should be at speed into Hit and stop on contact."""
    for h in m.hits[:6]:
        keys = [k for k in ("right_hand", "left_hand", "right_foot", "left_foot") if k in m.trails]
        if not keys:
            return
        # the limb the author put the Hit on; otherwise whichever hand or foot is fastest into it
        key = m.hit_limbs.get(h) if m.hit_limbs.get(h) in keys else \
            max(keys, key=lambda k: max(m.speed[k][max(0, h - 6):h + 1] or [0]))
        sp = m.speed[key]
        before = max(sp[max(0, h - 6):h + 1] or [0])
        peak_frame = max(range(max(0, h - 6), h + 1), key=lambda f: sp[f])
        after = sp[h + 2:h + 6]
        if before > 0 and h - peak_frame > 3 and sp[h] < 0.3 * before:
            notes.append(dict(principle="impact", check="late", subject=key, severity="consider", frames=[peak_frame, h],
                              time=m.t(h),
                              metric=round(sp[h] / before, 2),
                              observation=f"{key.replace('_', ' ')} peaks at f{peak_frame} but Hit fires at f{h} "
                                          "after it has already slowed",
                              why="hit reactions, VFX and sound should land on the fastest, most extended frame",
                              edit=f"move the Hit marker to the strike's contact beat (offset {-(h - peak_frame) / m.fps:.3f}s) "
                                   "or keep speed into contact"))
        elif after and before > 1.5 * m.height and min(after) > 0.7 * before and not any(f in m.paused for f in range(h, h + 4)):
            notes.append(dict(principle="impact", check="no_stop", subject=key, severity="consider", frames=[h, h + 5],
                              time=m.t(h),
                              metric=round(min(after) / before, 2),
                              observation=f"after Hit at f{h} the {key.replace('_', ' ')} keeps flying at "
                                          f"{min(after):.0f}+ studs/s",
                              why="contact should read: a stop, a hit-stop or a visible deceleration",
                              edit="add_hit_pause 2-4 frames on the strike beat, or decelerate into a contact beat"))
        elif before > 1.5 * m.height:
            good.append(f"impact at f{h} lands on the {key.replace('_', ' ')}'s fast frame")


def _hyperextension(m: _Motion, notes, good):
    """Elbows and knees bending backward past straight, at keys or in between."""
    from .body_pose import flexion, hinges
    axes = hinges(m.rig)
    for key, limb in m.anatomy.limbs.items():
        if limb.rigid:
            continue
        lower = limb.joints[1]
        axis = axes[lower][0]
        bad, worst = [], 0.0
        for f, q in enumerate(m.bake.local_quats[lower]):
            angle = math.degrees(flexion(q, axis))
            if angle < -5:
                bad.append(f)
                worst = min(worst, angle)
        if bad:
            joint = "elbow" if limb.kind == "arm" else "knee"
            notes.append(dict(principle="anatomy", subject=key, severity="consider", frames=[bad[0], bad[-1]], time=m.t(bad[0]),
                              metric=round(worst, 1),
                              observation=f"{key.split('_')[0]} {joint} bends {-worst:.0f} degrees backward "
                                          f"(f{bad[0]}-f{bad[-1]})",
                              why="a hinge joint bending past straight reads as broken",
                              edit=f"check the keys around it: an explicit {lower} angle, an unreachable target or a "
                                   "fast ease; use body controls (hinge-safe) or add an in-between pose"))


_BOX_FILL = 0.85  # measured part boxes are bounds; the mesh inside them is leaner
_PENETRATION = 0.07  # body heights of box overlap that read as a limb inside the body
SHIN_OVERLAP = 0.1  # studs two straight (R6) legs' shins may pass into each other before it shows (scissoring past each other, swung blocks clip ~0.08 by construction)


def _box_depth(a, b):
    """Penetration depth of two oriented boxes (centre, unit axes, half extents): the smallest
    projected overlap over the 15 separating axes; when apart (<= 0), minus the widest gap any of
    them shows, the closest bound on how far apart they are."""
    t = K.vsub(b[0], a[0])
    best = float("inf")
    axes = [*a[1], *b[1]] + [K.vcross(u, v) for u in a[1] for v in b[1]]
    for i, axis in enumerate(axes):
        if i >= 6:
            n = K.vlen(axis)
            if n < 1e-6:
                continue  # parallel edges: covered by the face axes
            axis = K.vscale(axis, 1.0 / n)
        reach = sum(h * abs(K.vdot(u, axis)) for h, u in zip(a[2], a[1])) + \
            sum(h * abs(K.vdot(u, axis)) for h, u in zip(b[2], b[1]))
        best = min(best, reach - abs(K.vdot(t, axis)))
    return best


def _part_role(m, joint):
    """'right_hand'-style limb key for limb parts, 'head' or 'body' otherwise."""
    for key, limb in m.anatomy.limbs.items():
        if joint in limb.joints or joint == limb.effector:
            return key
    return "head" if joint == m.anatomy.head else "body"


def _part_boxes(m):
    """The measured part boxes the self-collision test uses: (parts, rigid limbs, boxes, box(j, pos, rot))."""
    parts = {j: p for j, p in m.rig.raw.get("parts", {}).items() if j in m.bake.world_pos and j in m.world_rot[0]}
    rigid = {limb.joints[0] for limb in m.anatomy.limbs.values() if limb.rigid}
    boxes = {}
    for j, part in parts.items():
        rest = part.get("rest_cframe")
        rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
        half = [_BOX_FILL * s / 2 for s in part["size"]]
        offset = K.vsub(tuple(part["center"]), m.rig.pivot(j))
        if j in rigid:
            k = max(range(3), key=lambda i: half[i])
            axis = K.qrot(rest_q, tuple(float(i == k) for i in range(3)))
            offset = K.vadd(offset, K.vscale(axis, math.copysign(part["size"][k] / 4, K.vdot(offset, axis))))
            half[k] /= 2
        boxes[j] = (offset, rest_q, tuple(half), K.vlen(half))

    def box(j, pos, rot):
        offset, rest_q, half, _ = boxes[j]
        mat = K.mat_from_quat(K.qmul(rot, rest_q))
        return K.vadd(pos, K.qrot(rot, offset)), [(mat[0][i], mat[1][i], mat[2][i]) for i in range(3)], half

    return parts, rigid, boxes, box


CLEARANCE = 0.05  # studs a self-collision fix leaves between the parts
GRAZE = 0.05      # studs: shallower than this the shapes graze (R6 blocks touch by design); deeper, they sink in


def _visible_solids(m):
    """The parts as the character shows them, for clearing a self-collision: (limb, other), each
    solid(j, pos, rot) -> boxes that all hold the part, so a box clear of any one is clear of the part.
    On an R6 character the limb being turned counts at its full block (by its distal half, as in the
    collision test: the proximal half sits in the shoulder or hip), the head as the classic cylinder
    (held by two boxes 45 deg apart), not its 2 x 1 x 1 part box, and other parts at their full
    blocks too (the clearance is to what shows; where blocks touch at rest, the fix asks for no
    more than that). Other rigs keep the collision test's boxes throughout (their meshes sit inside
    the measured bounds)."""
    from .raycast import HEAD_HALF_HEIGHT, HEAD_RADIUS

    parts, rigid, boxes, box = _part_boxes(m)
    if m.rig.raw.get("rig_type") != "R6":
        same = lambda j, pos, rot: [box(j, pos, rot)]  # noqa: E731
        return same, same
    full = {}
    arms = {limb.joints[0] for limb in m.anatomy.limbs.values() if limb.kind == "arm" and limb.rigid}
    for j, part in parts.items():
        rest = part.get("rest_cframe")
        rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
        half = [s / 2 for s in part["size"]]
        offset = K.vsub(tuple(part["center"]), m.rig.pivot(j))
        if j in arms:
            offset, half = _arm_span(m.rig, j)  # as the arm check measures it
        elif j in rigid:
            k = max(range(3), key=lambda i: half[i])
            axis = K.qrot(rest_q, tuple(float(i == k) for i in range(3)))
            offset = K.vadd(offset, K.vscale(axis, math.copysign(part["size"][k] / 4, K.vdot(offset, axis))))
            half[k] /= 2
        full[j] = (offset, rest_q, tuple(half))
    head = m.anatomy.head

    def frames_of(j, pos, rot, extent, yaws):
        offset, rest_q, _ = full[j]
        centre = K.vadd(pos, K.qrot(rot, offset))
        out = []
        for yaw in yaws:
            mat = K.mat_from_quat(K.qmul(K.qmul(rot, rest_q), K.q_axis_angle((0.0, 1.0, 0.0), math.radians(yaw))))
            out.append((centre, [(mat[0][i], mat[1][i], mat[2][i]) for i in range(3)], extent))
        return out

    def limb(j, pos, rot):
        return frames_of(j, pos, rot, full[j][2], (0.0,))

    def other(j, pos, rot):
        if j == head:
            return frames_of(j, pos, rot, (HEAD_RADIUS, HEAD_HALF_HEIGHT, HEAD_RADIUS), (0.0, 45.0))
        return frames_of(j, pos, rot, full[j][2], (0.0,))

    return limb, other


def _solid_depth(a: list, b: list) -> float:
    """How far one solid sits inside another (<= 0: apart by that much), each given as boxes that all
    hold it: being clear of any one box clears the solid, so the shallowest pair decides."""
    return min(_box_depth(x, y) for x in a for y in b)


def _held_limb(m, limb, frames: list[int]) -> str:
    """Why turning this limb over these frames would break something it holds, or ''."""
    name = limb.key.replace("_", " ")

    def where(hit):
        hit = sorted(hit)
        return f"f{hit[0]}" if hit[0] == hit[-1] else f"f{hit[0]}-f{hit[-1]}"
    locked = m.locked.get(limb.chain, set()) & set(frames)
    if locked:
        return f"the {name} is locked at {where(locked)}; turning it would break the lock"
    for anchor in m.anchors:
        held = {f for f in frames if any(a <= f <= b for a, b in anchor["frames"])}
        if anchor["joint"] in limb.joints and held:
            scene = f" in scene {anchor['scene']}" if anchor.get("scene") else ""
            return (f"the {name} holds pin '{anchor['id']}' ({anchor['holds']}){scene} at {where(held)}, where a fix "
                    "would turn it; turning it would move what it holds")
    if limb.kind == "leg":
        track = m.contact.get(limb.key) or (m.bake.world_pos[m.trails[limb.key]] if limb.key in m.trails else None)
        low, ground = ([q[1] for q in track] if track else []), m.ground
        if m.world is not None:
            from .context_checks import foot_tracks

            tracks = m.__dict__.setdefault("_world_feet", None) or foot_tracks(m.rig, m.bake, m.world)
            m._world_feet = tracks
            low, ground = (tracks[limb.key][1] if limb.key in tracks else []), m.world.floor
        grounded = {f for f in frames if f < len(low) and low[f] < ground + 0.1}
        if grounded:
            return f"the {name} is on the floor at {where(grounded)}; turning the leg would lift or slide it"
    return ""


def _clearing_fix(m, part: str, other: str, frames: list[int]):
    """The smallest rotation of the limb carrying `part` about its proximal pivot (shoulder or hip)
    that leaves `part` CLEARANCE studs clear of `other`, as the character shows them (or as clear as
    the two sit at rest, when that is less), at every frame one sinks into the other (the note's
    frames and the frames around them deeper than a GRAZE), as a fix that repair_animation applies:
    an additive pose layer on the limb's root joint, keyed at every frame of that span and eased in
    and out beyond it, without the ease sinking them back in. Returns (fix, '') or (None, why not)."""
    from .assists import clearing_rotation

    role = _part_role(m, part)
    limb = m.anatomy.limbs.get(role)
    if limb is None:
        return None, ""
    joint = limb.joints[0]
    parent = m.rig.parent(joint)
    parts, rigid, boxes, box = _part_boxes(m)
    if part not in boxes or other not in boxes:
        return None, ""
    shown = _visible_solids(m)

    def parent_rot(f):
        return m.world_rot[f][parent] if parent else K.IDENTITY

    def depth(f, axis, angle):
        pivot = m.bake.world_pos[joint][f]
        turn = K.qmul(K.qmul(parent_rot(f), K.q_axis_angle(axis, math.radians(angle))), K.qconj(parent_rot(f)))
        moved = K.vadd(pivot, K.qrot(turn, K.vsub(m.bake.world_pos[part][f], pivot)))
        return _solid_depth(shown[0](part, moved, K.qmul(turn, m.world_rot[f][part])),
                            shown[1](other, m.bake.world_pos[other][f], m.world_rot[f][other]))

    def sinks(f):  # the collision test's own measure (its leaner boxes): where one sinks into the other
        return _box_depth(box(part, m.bake.world_pos[part][f], m.world_rot[f][part]),
                          box(other, m.bake.world_pos[other][f], m.world_rot[f][other]))

    need = _required_clearance(m, shown, part, other)
    aim = need + 0.01  # a centimetre over, so the re-solve (polish reacting to the turn) keeps the clearance
    ramp = max(1, round(0.1 * m.fps))
    # the span to clear: the note's frames, widened to every neighbouring frame where one sinks into the
    # other; over it the limb clears the other as the character shows it (full blocks, the head's cylinder)
    first, last = frames[0], frames[-1]
    while first > 0 and sinks(first - 1) > GRAZE:
        first -= 1
    while last < m.F - 1 and sinks(last + 1) > GRAZE:
        last += 1
    held = _held_limb(m, limb, list(range(max(0, first - ramp), min(m.F - 1, last + ramp) + 1)))
    if held:
        return None, held
    worst = max(frames, key=lambda f: depth(f, (1.0, 0.0, 0.0), 0.0))
    pivot = m.bake.world_pos[joint][worst]
    centre = box(part, m.bake.world_pos[part][worst], m.world_rot[worst][part])[0]
    away = K.vsub(centre, box(other, m.bake.world_pos[other][worst], m.world_rot[worst][other])[0])
    along = K.vnorm(K.vsub(centre, pivot))
    push = K.vsub(away, K.vscale(along, K.vdot(away, along)))
    # Only rotations about axes across the limb move it: the direction straight away from the other
    # part first, then 24 directions around the limb (in the parent's frame, so they follow the body).
    side = K.vnorm(K.vcross(along, (0.0, 1.0, 0.0) if abs(along[1]) < 0.9 else (1.0, 0.0, 0.0)))
    other_side = K.vcross(along, side)
    around = [K.vadd(K.vscale(side, math.cos(2 * math.pi * k / 24)), K.vscale(other_side, math.sin(2 * math.pi * k / 24)))
              for k in range(24)]
    if K.vlen(push) > 1e-6:
        around.insert(0, K.vnorm(K.vcross(along, K.vnorm(push))))
    axes = [K.qrot(K.qconj(parent_rot(worst)), axis) for axis in around]
    def eases(f, angle):  # the turn's share on a frame of the ease in or out (an even ramp)
        if f < first:
            start = max(0, first - ramp)
            return angle * (f - start) / max(1, first - start)
        end = min(m.F - 1, last + ramp)
        return angle * (end - f) / max(1, end - last)
    found = None
    for _ in range(4):
        span = list(range(first, last + 1))
        # search on a sample, then make every frame of the span pass: frames that miss join the sample
        sample = span if len(span) <= 20 else [span[round(i * (len(span) - 1) / 19)] for i in range(20)]
        for _ in range(5):
            found = clearing_rotation(depth, axes, sample, aim)
            if found is None:
                break
            missed = [f for f in span if depth(f, found[0], found[1]) > -aim + 1e-9]
            if not missed:
                break
            sample = sorted(set(sample) | set(missed[:10]))
            found = None
        if found is None:
            break
        # the ease must not sink them back in: a frame where it does joins the span
        outside = [f for f in range(max(0, first - ramp), min(m.F - 1, last + ramp) + 1) if not first <= f <= last]
        worse = [f for f in outside if depth(f, found[0], eases(f, found[1])) > max(GRAZE, depth(f, found[0], 0.0))]
        if not worse:
            break
        first, last = min(first, *worse), max(last, *worse)
        found = None
    if found is None or found[1] <= 0.0:
        return None, f"no single turn of the {joint} up to 90 deg clears it at every frame of f{first}-f{last}"
    axis, angle = found
    span = list(range(first, last + 1))
    held = _held_limb(m, limb, list(range(max(0, first - ramp), min(m.F - 1, last + ramp) + 1)))
    if held:  # the ease may have widened the span onto something the limb holds
        return None, held
    turn_parent = K.q_axis_angle(axis, math.radians(angle))
    # how far the turn carries the limb's end (the hand or the foot), in studs
    end_joint = limb.effector if limb.effector in m.bake.world_pos else part
    tail = m.rig.leaf_tail(end_joint) or (0.0, 0.0, 0.0)
    moves = 0.0
    for f in span:
        pivot = m.bake.world_pos[joint][f]
        tip = K.vadd(m.bake.world_pos[end_joint][f], K.qrot(m.world_rot[f][end_joint], tuple(tail)))
        turn = K.qmul(K.qmul(parent_rot(f), turn_parent), K.qconj(parent_rot(f)))
        moves = max(moves, K.vdist(tip, K.vadd(pivot, K.qrot(turn, K.vsub(tip, pivot)))))
    keys = []
    if first > 0:  # ease in over up to `ramp` frames before the span (fewer near the clip's start)
        keys.append(dict(time=round(max(0, first - ramp) / m.fps, 6), joint_quaternions={joint: [0.0, 0.0, 0.0, 1.0]}))
    for f in span:
        local = m.bake.local_quats[joint][f]
        delta = K.qnorm(K.qmul(K.qmul(K.qconj(local), turn_parent), local))
        keys.append(dict(time=round(f / m.fps, 6), joint_quaternions={joint: [round(v, 7) for v in delta]}))
    if last < m.F - 1:
        keys.append(dict(time=round(min(m.F - 1, last + ramp) / m.fps, 6), joint_quaternions={joint: [0.0, 0.0, 0.0, 1.0]}))
    layer_id = ("clear_" + joint + "_" + other).replace(" ", "_")
    return dict(id="clear_self_collision", args=dict(
        joint=joint, part=part, other=other, frames=[first, last], angle_deg=round(angle, 2),
        axis=[round(v, 5) for v in axis], clearance=round(need, 4), end_moves=round(moves, 3),
        layer=dict(id=layer_id, mode="additive", keys=keys))), ""


def _required_clearance(m, shown, part: str, other: str) -> float:
    """CLEARANCE, or the gap the two parts keep at rest when that is less (never below 0)."""
    pos, rot = world_transforms(m.rig, {}, (0.0, 0.0, 0.0))
    gap = -_solid_depth(shown[0](part, pos[part], rot[part]), shown[1](other, pos[other], rot[other]))
    return max(0.0, min(CLEARANCE, gap))


def held_fix(bake, prog, plan, rig, fix: dict, held=None) -> str:
    """Why a clear_self_collision fix must not be applied to this solve (it would turn a limb that
    holds a pin, is locked or stands on the floor over its frames), or ''."""
    m = _Motion(bake, prog, plan, rig, held)
    args = fix.get("args") or {}
    limb = next((lb for lb in m.anatomy.limbs.values() if lb.joints and lb.joints[0] == args.get("joint")), None)
    frames = args.get("frames") or []
    if limb is None or len(frames) != 2:
        return ""
    ramp = max(1, round(0.1 * m.fps))
    lo, hi = frames[0] - ramp, frames[1] + ramp
    keys = ((args.get("layer") or {}).get("keys") or [])  # what the layer turns, whatever frames the fix names
    times = [k["time"] for k in keys if isinstance(k, dict) and isinstance(k.get("time"), (int, float))]
    if times:
        lo, hi = min(lo, int(math.floor(min(times) * m.fps))), max(hi, int(math.ceil(max(times) * m.fps)))
    return _held_limb(m, limb, list(range(max(0, lo), min(m.F - 1, hi) + 1)))


def visible_clearance(bake, prog, plan, rig, part: str, other: str, frames: list[int]) -> Optional[dict]:
    """How clear `part` stays of `other` as the character shows them over frames [first, last]:
    the least clearance in studs (negative: that far inside) and the frame where it is least."""
    m = _Motion(bake, prog, plan, rig)
    shown = _visible_solids(m)
    rows = [(-_solid_depth(shown[0](part, m.bake.world_pos[part][f], m.world_rot[f][part]),
                           shown[1](other, m.bake.world_pos[other][f], m.world_rot[f][other])), f)
            for f in range(max(0, frames[0]), min(m.F - 1, frames[-1]) + 1)]
    if not rows:
        return None
    least, at = min(rows)
    return dict(clearance=round(least, 3), frame=at, required=round(_required_clearance(m, shown, part, other), 3))


def _interpenetration(m, step: int = 0):
    """Per non-adjacent part pair, the frames where the measured part boxes pass
    into each other: {(a, b): {frame: depth}}. Parent/child parts, the two arms
    (claps, crossed guards and two-handed grips touch on purpose) and pairs that
    already overlap at rest are skipped. A rigid limb (an R6 arm or leg) is
    tested by its distal half, the hand or the foot and shin: its proximal half
    sits in the shoulder or hip by construction. Swept bounding spheres over
    windows of ``step`` frames cull far pairs before the per-frame box test."""
    parts, rigid, boxes, box = _part_boxes(m)
    if len(parts) < 3:
        return {}

    role = {j: _part_role(m, j) for j in parts}
    rest_pos, rest_rot = world_transforms(m.rig, {}, (0.0, 0.0, 0.0))
    rest_box = {j: box(j, rest_pos[j], rest_rot[j]) for j in parts}
    names = sorted(parts)
    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if (m.rig.parent(a) == b and a not in rigid) or (m.rig.parent(b) == a and b not in rigid) \
                    or role[a] == role[b]:
                continue
            if {role[a], role[b]} == {"right_hand", "left_hand"} or {role[a], role[b]} <= {"body", "head"}:
                continue
            if _box_depth(rest_box[a], rest_box[b]) > 0.0:
                continue  # touching by construction (a shoulder against the torso, blocky arms)
            pairs.append((a, b))
    if not pairs:
        return {}
    centers = {j: [K.vadd(m.bake.world_pos[j][f], K.qrot(m.world_rot[f][j], boxes[j][0])) for f in range(m.F)]
               for j in parts}
    step = step or max(1, round(m.fps / 15))
    windows = []
    for start in range(0, m.F, step):
        frames = range(start, min(m.F, start + step))
        reach = {j: boxes[j][3] + max(K.vdist(centers[j][f], centers[j][start]) for f in frames) for j in parts}
        windows.append((start, frames, reach))
    found: dict[tuple[str, str], dict[int, float]] = {}
    for a, b in pairs:
        ca, cb = centers[a], centers[b]
        for start, frames, reach in windows:
            if K.vdist(ca[start], cb[start]) >= reach[a] + reach[b]:
                continue
            for f in frames:
                if K.vdist(ca[f], cb[f]) >= boxes[a][3] + boxes[b][3]:
                    continue
                depth = _box_depth(box(a, m.bake.world_pos[a][f], m.world_rot[f][a]),
                                   box(b, m.bake.world_pos[b][f], m.world_rot[f][b]))
                if depth > 0.0:
                    found.setdefault((a, b), {})[f] = depth
    return found


def _straight_shins(m: _Motion) -> dict:
    """Two straight (R6) legs' shins passing into each other, per frame: {(a, b): {frame: depth}}.
    R6 legs are their blocks, so the full-size lower halves are measured (the upper halves hang
    side by side from the hips and touch by construction)."""
    from .body_pose import _leg_block

    legs = [limb for limb in m.anatomy.limbs.values() if limb.kind == "leg" and limb.rigid]
    if len(legs) != 2:
        return {}
    a, b = sorted(limb.joints[0] for limb in legs)
    depths = {}
    for f in range(m.F):
        blocks = [_leg_block(m.rig, j, m.bake.world_pos[j][f], m.world_rot[f][j]) for j in (a, b)]
        if None in blocks:
            return {}
        depth = _box_depth(*blocks)
        if depth > 0.0:
            depths[f] = depth
    return {(a, b): depths} if depths else {}


# Studs a straight (R6) arm block may pass into the torso or head: a quarter of its width is an arm
# through the body; shallower is the chest-corner contact every fists-up R6 guard has (the shoulder
# pivot sits on the arm's inner face, so any inward angle sinks its near end in a little).
ARM_OVERLAP = 0.25
# Studs below the shoulder pivot where an R6 arm block starts being tested: its distal half (the
# shoulder end turns beside the torso by construction). Engine checks that start 0.2 below the
# pivot read guards up to ~0.15 deeper; both flag an arm driven into the chest.
SHOULDER_SPAN = 0.5


def _arm_span(rig, joint) -> tuple[K.Vec3, list[float]]:
    """A straight arm's block from the hand up to SHOULDER_SPAN short of its pivot, at full
    width: (centre offset from the pivot in rest axes, half sizes in the part's axes)."""
    part = rig.raw["parts"][joint]
    rest = part.get("rest_cframe")
    rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    offset = K.vsub(tuple(part["center"]), rig.pivot(joint))
    k = max(range(3), key=lambda i: part["size"][i])
    axis = K.qrot(rest_q, tuple(float(i == k) for i in range(3)))
    pivot_at = -K.vdot(offset, axis)  # the pivot's place along the long axis, from the centre
    near = pivot_at - math.copysign(SHOULDER_SPAN, pivot_at)
    far = -math.copysign(part["size"][k] / 2, pivot_at)
    half = [s / 2 for s in part["size"]]
    half[k] = abs(far - near) / 2
    return K.vadd(offset, K.vscale(axis, (near + far) / 2)), half


def _straight_arms(m: _Motion) -> dict:
    """Straight (R6) arm blocks passing into the torso or the head, per frame:
    {(a, b): {frame: depth}}. R6 parts are their blocks and their meshes, so the arm is measured at
    full width from the hand up to SHOULDER_SPAN below its pivot (as the automatic fix clears it),
    the torso as its block and the head as it shows (the classic cylinder, held by two boxes 45
    degrees apart). The leaner boxes of the general test miss an arm angled into the chest until it
    is a third of a stud deep."""
    from .raycast import HEAD_HALF_HEIGHT, HEAD_RADIUS

    parts = m.rig.raw.get("parts", {})
    arms = [limb for limb in m.anatomy.limbs.values() if limb.kind == "arm" and limb.rigid and limb.joints[0] in parts]
    body = [j for j in (m.anatomy.chest, m.anatomy.head) if j and j in parts and j in m.bake.world_pos]
    if not arms or not body:
        return {}

    def frame(j):
        part = parts[j]
        rest = part.get("rest_cframe")
        rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
        return part, rest_q, K.vsub(tuple(part["center"]), m.rig.pivot(j))

    shapes = {}
    for limb in arms:
        j = limb.joints[0]
        offset, half = _arm_span(m.rig, j)
        shapes[j] = [(offset, frame(j)[1], tuple(half), 0.0)]
    for j in body:
        part, rest_q, offset = frame(j)
        if j == m.anatomy.head and m.rig.raw.get("rig_type") == "R6":
            shapes[j] = [(offset, rest_q, (HEAD_RADIUS, HEAD_HALF_HEIGHT, HEAD_RADIUS), yaw) for yaw in (0.0, 45.0)]
        else:
            shapes[j] = [(offset, rest_q, tuple(s / 2 for s in part["size"]), 0.0)]

    def solid(j, f):
        pos, rot = m.bake.world_pos[j][f], m.world_rot[f][j]
        out = []
        for offset, rest_q, half, yaw in shapes[j]:
            mat = K.mat_from_quat(K.qmul(K.qmul(rot, rest_q), K.q_axis_angle((0.0, 1.0, 0.0), math.radians(yaw))))
            out.append((K.vadd(pos, K.qrot(rot, offset)), [(mat[0][i], mat[1][i], mat[2][i]) for i in range(3)], half))
        return out

    found = {}
    for limb in arms:
        for other in body:
            pair = tuple(sorted((limb.joints[0], other)))
            depths = {}
            for f in range(m.F):
                depth = _solid_depth(solid(limb.joints[0], f), solid(other, f))
                if depth > 0.0:
                    depths[f] = depth
            if depths:
                found[pair] = depths
    return found


def _self_collision(m: _Motion, notes, good):
    """A hand, forearm or foot driven through the torso, head or the other leg."""
    found = []
    shins = _straight_shins(m)
    arms = _straight_arms(m)
    overlaps = {pair: depths for pair, depths in _interpenetration(m).items() if pair not in shins and pair not in arms}
    for (a, b), depths in [*overlaps.items(), *shins.items(), *arms.items()]:
        # Straight (R6) shins merging by a tenth of a stud already show, and so does an R6 arm block
        # inside the chest or head; mesh limbs sit well inside their measured boxes and keep the
        # body-wide limit.
        limit = SHIN_OVERLAP if (a, b) in shins else ARM_OVERLAP if (a, b) in arms else _PENETRATION * m.height
        deep = [f for f, d in depths.items() if d > limit]
        if not deep:
            continue
        worst = max(deep, key=depths.get)
        found.append((depths[worst], worst, a, b, _ranges(deep, gap=2)))
    found.sort(key=lambda row: -row[0])
    reported = set()
    for depth, worst, a, b, spans in found:
        ra = _part_role(m, a)
        limb, other = (a, b) if ra not in ("body", "head") else (b, a)
        key, target = _part_role(m, limb), _part_role(m, other)
        if (key, target) in reported or len(reported) >= 3:
            continue
        reported.add((key, target))
        side, kind = key.split("_")
        if target in ("body", "head") and kind == "hand" and m.anatomy.limbs[key].rigid:
            edit = (f"aim body.{key} direction further out to the {side} or further ahead of the "
                    f"{'face' if target == 'head' else 'chest'} (a straight R6 arm is one block: its whole length "
                    f"has to clear the {'head' if target == 'head' else 'torso'}, not only the fist), or turn the "
                    "torso so the arm crosses in front of it")
        elif target in ("body", "head") and kind == "hand":
            edit = (f"move body.{key} at forward and out from the {'face' if target == 'head' else 'chest'} "
                    f"(more -z, x further to the {side}) or aim it past the {'head' if target == 'head' else 'body'}; "
                    f"use elbow 'out' so the forearm clears it, or turn the spine/pelvis so the strike line "
                    f"runs in front of the body")
        elif target in ("body", "head"):
            edit = (f"move body.{key} at away from the body, use knee 'out', or lean the pelvis/spine back "
                    "so the leg clears the torso")
        elif kind == "foot" and target.endswith("foot") and m.anatomy.limbs[key].rigid:
            edit = ("the straight legs cross (on R6 the hips are the torso): turn the stance with the pelvis turn "
                    "(feet placed on a pivoted stance, or not held by lock_feet), turn the pelvis less between "
                    f"these poses, or move body.{key} at further to the {side}")
        elif kind == "foot" and target.endswith("foot"):
            edit = (f"widen the stance: move body.{key} at further to the {side} (x) or give the passing leg "
                    f"knee 'out' and lift it clear of the other leg on an in-between beat")
        else:
            edit = (f"move body.{key} at clear of the {target.replace('_', ' ')} side, or add an in-between beat "
                    "that routes it around instead of through")
        span_text = ", ".join(f"f{s}" if s == e else f"f{s}-f{e}" for s, e in spans[:4])
        note = dict(principle="self_collision", severity="consider", frames=[spans[0][0], spans[-1][1]],
                    spans=[[s, e] for s, e in spans], time=m.t(worst), metric=round(depth, 3), parts=[limb, other],
                    observation=f"{limb} passes {depth:.2f} studs into {other} at f{worst} ({span_text})",
                    why="a limb inside the torso, head or the other leg breaks the solid body; it reads "
                        "as a glitch in playback, worst on the camera side",
                    edit=edit)
        deep = sorted(f for s, e in spans for f in range(s, e + 1))
        fix, why_not = _clearing_fix(m, limb, other, deep)
        if fix is not None:
            note["fix"] = fix
            first, last = fix["args"]["frames"]
            note["edit"] += (f"; or repair_animation with fixes=[this note's fix] (clear_self_collision): turns "
                             f"{fix['args']['joint']} {fix['args']['angle_deg']:.1f} deg about its pivot over "
                             f"f{first}-f{last}, moving its {_part_role(m, limb).split('_')[-1]} up to "
                             f"{fix['args']['end_moves']:.2f} studs")
        elif why_not:
            note["edit"] += f"; no automatic fix: {why_not}"
        notes.append(note)


def _stilts(m: _Motion, notes, good):
    """Legs that keep one unchanging stance while the arms and torso fight read as stilts."""
    from .limb_paths import tip_vector

    legs = [limb for limb in m.anatomy.limbs.values() if limb.kind == "leg"]
    arms = [key for key, limb in m.anatomy.limbs.items() if limb.kind == "arm" and key in m.trails]
    if len(legs) < 2 or not arms:
        return
    dirs = {limb.key: [K.vnorm(K.qrot(m.world_rot[f][limb.joints[0]], tip_vector(m.rig, limb)))
                       for f in range(m.F)] for limb in legs}
    height = [m.bake.world_pos[m.rig.root_joint][f][1] for f in range(m.F)]
    travel = [0.0] * m.F  # how far the hands move in the chest's frame each frame
    for key in arms:
        rel = m.relative(key)
        for f in range(1, m.F):
            travel[f] += K.vdist(rel[f], rel[f - 1])

    def angle(u, v):
        return math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(u, v)))))

    spans, start = [], 0
    for f in range(1, m.F + 1):
        if f == m.F or f in m.groundless or abs(height[f] - height[start]) > 0.06 or any(
                angle(d[start], d[f]) > 4.0 for d in dirs.values()):
            spans.append((start, f - 1))
            start = f
    rigid = all(limb.rigid for limb in legs)
    for a, b in spans:
        seconds = (b - a + 1) / m.fps
        moved = sum(travel[a + 1:b + 1])
        hits = [h for h in m.hits if a <= h <= b]
        if seconds < 1.0 or (moved < 2.0 and len(hits) < 2):
            continue
        # Stilts are upright legs: a held lunge or wide stance is a stance, not stilts.
        rest = {limb.key: K.vnorm(tip_vector(m.rig, limb)) for limb in legs}
        tilt = max(math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(dirs[k][(a + b) // 2], rest[k])))))
                   for k in dirs)
        if tilt > 15.0:
            continue
        notes.append(dict(principle="weight", check="stilts", subject="legs", severity="consider",
                          frames=[a, b], time=m.t(a), metric=round(seconds, 2),
                          observation=f"the legs keep one stance for {seconds:.1f}s (f{a}-f{b}) while the hands "
                                      f"travel {moved:.1f} studs" + (f" through {len(hits)} hits" if hits else ""),
                          why="legs that never load, shift or step read as stilts; weight moves through the "
                              "legs into and out of every strike",
                          edit=("lower the body with pelvis.offset (straight R6 legs then split front to back), "
                                "shift weight with pelvis.offset x and pelvis.tilt, turn the hips into strikes "
                                "with pelvis.turn, or step a foot to a new at" if rigid else
                                "bend the knees with a lower pelvis.offset, shift weight between the feet, or "
                                "step into strikes with a new foot at")))


def _reads(m: _Motion, notes, good):
    """Held poses seen from several angles (and the game's cameras): T-pose, salute, mirror arms."""
    from .pose_reads import EDITS, reads

    found = reads(m.rig, m.bake, m.prog, cameras=m.cameras)
    by_read: dict[str, list[dict]] = {}
    for r in found:
        by_read.setdefault(r["read"], []).append(r)
    for read, items in by_read.items():
        views = sorted({v for r in items for v in r["views"]})
        frames = sorted({r["frame"] for r in items})
        first = items[0]
        notes.append(dict(principle="readability", check=read, subject=first.get("hand", "body"),
                          severity="consider", frames=frames[:8], time=m.t(frames[0]), metric=len(frames),
                          views=views,
                          observation=f"held pose at f{frames[0]}" + (f" (and {len(frames) - 1} more)" if len(frames) > 1
                                                                       else "") + f": {first['message']}",
                          why="a held pose is read as a silhouette, and straight limbs change meaning with the "
                              "camera; this is what the audience sees from those angles",
                          edit=EDITS[read]))
    if not found:
        good.append("held poses read cleanly from 8 angles" + (" and the game's cameras" if m.cameras else ""))


CHECKS = (_anticipation, _spacing, _holds, _overlap, _arcs, _twinning, _balance, _stilts, _skating, _power, _impact,
          _hyperextension, _self_collision, _reads)


def craft_review(bake, prog, plan, rig, limit: Optional[int] = 10, held=None, cameras=None) -> dict[str, Any]:
    """Run every applicable check and return the most useful notes first (limit=None: all). held: pins
    that scenes hang on this clip's limbs when it has no scene context of its own (scene_anchors)."""
    try:
        m = _Motion(bake, prog, plan, rig, held)
        m.cameras = cameras  # per held frame, the game's shot cameras in clip space (scene context)
    except (KeyError, ValueError, ZeroDivisionError) as exc:
        return dict(applicable=False, reason=f"craft review needs a solved humanoid-like rig: {exc}", notes=[])
    notes: list[dict[str, Any]] = []
    good: list[str] = []
    skipped = []
    for check in CHECKS:
        try:
            check(m, notes, good)
        except (KeyError, IndexError, ValueError) as exc:
            skipped.append(dict(check=check.__name__.strip("_"), reason=str(exc)[:120]))
    notes.sort(key=lambda n: (SEVERITY_ORDER.get(n["severity"], 9), n["frames"][0] if n["frames"] else 0))
    principles: dict[str, int] = {}
    for n in notes:
        principles[n["principle"]] = principles.get(n["principle"], 0) + 1
    summary = ("no craft notes" if not notes else
               "; ".join(f"{count} {name}" for name, count in sorted(principles.items(), key=lambda kv: -kv[1])))
    shown = notes if limit is None else notes[:limit]
    return dict(applicable=True, summary=summary, notes=shown, more=len(notes) - len(shown),
                working=good[:6], skipped=skipped,
                scope="advisory animator notes measured from solved samples; judge them against the "
                      "intended style and the rendered playback")
