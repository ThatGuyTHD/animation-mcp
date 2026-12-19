"""Authoring controls resolved once, in clip frames and in the moving (unfrozen) clock."""
from __future__ import annotations

import json
import math
import re
from .. import kinematics as K
from .model import smooth

PROFILES = {  # balance, inertial response, follow-through, kilograms
    "grounded": (0.72, 0.72, 0.70, 80.0),
    "kinetic": (0.34, 0.42, 0.88, 60.0),
    "free": (0.0, 0.0, 0.0, 60.0),
}


def number(v, label, lo=-1e5, hi=1e5):
    if type(v) not in (float, int) or not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{label} must be a finite number in [{lo}, {hi}]")
    return float(v)


def vector(v, key):
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise ValueError(f"{key} needs three numbers")
    return tuple(number(x, key) for x in v)


def fields(obj, allowed, context):
    if not isinstance(obj, dict) or set(obj) - set(allowed.split()):
        raise ValueError(f"{context} accepts {allowed}")


def frame(sheet, ref):
    """An integer, a pose id, or id+N / id-N. Resolve after layout, including stops."""
    if isinstance(ref, str):
        offsets = {p.id: p.arrive for p in sheet.poses}
        if ref in offsets:
            return offsets[ref]
        m = re.fullmatch(r"(.+?)([+-]\d+)", ref)
        if m and m[1] in offsets:
            ref = offsets[m[1]] + int(m[2])
    if type(ref) is not int or not 0 <= ref < sheet.frames:
        raise ValueError(f"Unknown or out of range time {ref!r}. Use a pose id, id+frames, or 0..{sheet.frames - 1}.")
    return ref


def group(d, key):
    items = d.get(key, [])
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        raise ValueError(f"{key} must be a list of objects")
    return items


def compile_events(sheet, rig, doc):
    hooks = doc.get("hooks") or {}
    if not isinstance(hooks, dict):
        raise ValueError("hooks must map names to joint and offset")
    for name, spec in hooks.items():
        fields(spec, "joint offset rotate", "hook")
        if not isinstance(name, str) or not name or name in rig.joints or spec.get("joint") not in rig.joints:
            raise ValueError(f"Invalid hook {name!r}. Give it a unique name and an existing joint on {rig.name}.")
        for k in ("offset", "rotate"):
            if k in spec:
                vector(spec[k], k)
    result, ids = [], set()
    for i, cue in enumerate(group(doc, "events")):
        fields(cue, "name id at until frames hook data", "event")
        name = cue.get("name")
        ident = cue.get("id", f"e{i + 1}")
        if not all(isinstance(s, str) and 0 < len(s) <= 128 for s in (name, ident)) or ident in ids:
            raise ValueError("Each event needs a name and a unique id if supplied")
        ids.add(ident)
        f = frame(sheet, cue.get("at"))
        end = None
        if "frames" in cue and "until" in cue:
            raise ValueError("Give one of frames and until")
        if "frames" in cue:
            if type(cue["frames"]) is not int:
                raise ValueError("frames needs an integer")
            end = frame(sheet, f + cue["frames"])
        if "until" in cue:
            end = frame(sheet, cue["until"])
        if end is not None and end <= f:
            raise ValueError(f"Empty or inverted event {name}")
        hook = cue.get("hook", rig.root_joint)
        if not isinstance(hook, str) or (hook not in hooks and hook not in rig.joints):
            raise ValueError(f"Event {ident} has unknown hook {hook!r}")
        data = cue.get("data", {})
        if not isinstance(data, dict):
            raise ValueError(f"Event {ident} needs a JSON object in data")
        json.dumps(data, allow_nan=False)
        item = dict(name=name, id=ident, frame=f, hook=hook, data=data)
        if end is not None:
            item["finish"] = end
        result.append(item)
    return sorted(result, key=lambda e: e["frame"])


ZERO = (0., 0., 0.)


def _response(seconds, hz, damping):
    """Underdamped or critically damped unit velocity response, in seconds."""
    w = 2 * math.pi * hz
    k = w * math.sqrt(max(0.0, 1.0 - damping * damping))
    return math.exp(-damping * w * seconds) * (seconds if k < 1e-7 else math.sin(k * seconds) / k)


class Direction:
    """Controls carry no temporal state. A seek gives exactly the same sampled pose."""
    def __init__(self, s, puppet, spec, hooks=None):
        fields(spec, "profile mass balance inertia follow arcs locks pins forces tracks blend", "direction")
        profile = spec.get("profile", "free")
        if profile not in PROFILES:
            raise ValueError("Choose grounded, kinetic or free")
        bal, lag, follow, mass = PROFILES[profile]
        self.balance = number(spec.get("balance", bal), "balance", 0, 2)
        self.inertia = number(spec.get("inertia", lag), "inertia", 0, 3)
        self.follow = number(spec.get("follow", follow), "follow", 0, 3)
        self.mass = number(spec.get("mass", mass), "mass", .001)
        self.fps = s.fps
        self.profile = profile
        self.blend, self.arcs, self.locks, self.forces, self.tracks = [], [], [], [], []
        self.loop = s.loop
        self.accents_at = {pose.p_arrive for pose in s.poses if pose.hit or pose.stop}

        def time(ref):
            return int(s.clock[frame(s, ref)])

        def interval(entry):
            a, b = time(entry.get("from")), time(entry.get("to"))
            if b <= a:
                raise ValueError("The end of a span must follow its start in moving frames")
            return a, b

        for e in group(spec, "blend"):
            fields(e, "at weight", "blend")
            self.blend.append((time(e.get("at")), number(e.get("weight"), "weight", 0, 2)))
        self.blend.sort()
        if len(set(t for t, _ in self.blend)) != len(self.blend):
            raise ValueError("Use one blend weight per moving frame")
        for e in group(spec, "arcs"):
            fields(e, "from to height gravity hang apex", "arc")
            a, b = interval(e)
            if any(a < stop and b > start for start, stop, *_ in self.arcs):
                raise ValueError("Flight arcs overlap")
            if "gravity" in e and "height" in e:
                raise ValueError("Use gravity or height for a flight arc")
            apex = number(e.get("apex", .5), "apex", .02, .98)
            hang = number(e.get("hang", 0), "hang", 0, .98)
            h = number(e["height"], "height") if "height" in e else number(e.get("gravity", 196.2), "gravity") * ((b - a) / s.fps * (1 - hang)) ** 2 / 8
            self.arcs.append((a, b, h, apex, hang))
        for e in group(spec, "locks"):
            fields(e, "from to side", "lock")
            a, b = interval(e)
            side = e.get("side")
            if side not in ("l", "r", "both"):
                raise ValueError("Lock side is l, r, or both")
            for limb in "rl" if side == "both" else side:
                if any(limb == k and a < end and b > begin for begin, end, k in self.locks):
                    raise ValueError(f"Overlapping locks on {limb} foot")
                self.locks.append((a, b, limb))
        self.pins = []
        for e in group(spec, "pins"):
            fields(e, "from to hook floor blend limit", "pin")
            a, b = interval(e)
            name = e.get("hook")
            if not hooks or not isinstance(name, str) or name not in hooks:
                raise ValueError("Pin a named hook")
            hook = hooks[name]
            joint = hook["joint"]
            if not puppet.rig.parent(joint) or s.parts != "all":
                raise ValueError("Pin a child joint on a full-body clip")
            blend = number(e.get("blend", 3), "blend", 0, 7200)
            if any(joint == j and a - blend <= stop + pad and b + blend >= start - pad
                   for j, start, stop, pad, *_ in self.pins):
                raise ValueError("Pins and their blends cannot overlap on one joint")
            if type(e.get("floor", False)) is not bool:
                raise ValueError("Pin floor must be true or false")
            self.pins.append((joint, a, b, blend, name, hook.get("offset", ZERO), e.get("floor", False),
                              number(e.get("limit", .2), "limit", 0)))
        self.pins.sort(key=lambda pin: puppet.rig.order.index(pin[0]))
        for e in group(spec, "forces"):
            fields(e, "at impulse torque frequency damping duration", "force")
            start = time(e.get("at"))
            impulse = K.vscale(vector(e.get("impulse", ZERO), "impulse"), 1 / self.mass)
            self.forces.append((start, impulse, vector(e.get("torque", ZERO), "torque"),
                                number(e.get("frequency", 3.0), "frequency", .1, 60),
                                number(e.get("damping", .64), "damping", 0, 1),
                                number(e.get("duration", round(.6 * s.fps)), "duration", 1, 7200)))
        for e in group(spec, "tracks"):
            fields(e, "joint mode keys", "track")
            joint, mode = e.get("joint"), e.get("mode", "add")
            if joint not in puppet.rig.joints or mode not in ("set", "add"):
                raise ValueError(f"Unknown joint or track mode {joint!r} / {mode!r}")
            keys = []
            for key in group(e, "keys"):
                fields(key, "at rotate offset weight ease", "track key")
                p = time(key.get("at"))
                if keys and p <= keys[-1][0]:
                    raise ValueError("Track keys must increase on the unfrozen clock")
                ease = key.get("ease", "smooth")
                if ease not in ("linear", "smooth", "hold"):
                    raise ValueError("Track ease is linear, smooth or hold")
                keys.append((p, vector(key.get("rotate", ZERO), "rotate"), vector(key.get("offset", ZERO), "offset"),
                             number(key.get("weight", 1), "weight", 0, 1), ease))
            if not keys:
                raise ValueError("Give a track at least one key")
            self.tracks.append((joint, mode, keys, any("rotate" in k for k in e["keys"]), any("offset" in k for k in e["keys"])))

    def contact_pass(self, puppet, perf):
        """Pin a named contact point after FK. Correct short residuals only.

        Convert the world correction through each parent rotation. Fade the
        endpoint corrections outside contact without dragging the approach.
        """
        from ..geometry import Pose, world_transforms
        rig = puppet.rig
        for joint, a, b, pad, name, offset, floor, limit in self.pins:
            parent = rig.parent(joint)
            residuals, rotations = {}, {}
            for f, t in enumerate(perf.sheet.clock):
                if t < a - pad or t > b + pad:
                    continue
                pos, rot = world_transforms(rig, Pose(perf.quats[f], perf.slides[f]), perf.root[f])
                rotations[f] = rot[parent]
                if a <= t <= b:
                    point = K.vadd(pos[joint], K.qrot(rot[joint], offset))
                    if t == a:
                        target = (point[0], puppet.floor if floor else point[1], point[2])
                    delta = K.vsub(target, point)
                    if K.vlen(delta) > limit + 1e-6:
                        raise ValueError(f"Pin {name} needs {K.vlen(delta):.3f} studs at frame {f}. "
                                         "Move the pose closer to contact or adjust the pin limit.")
                    residuals[t] = delta
            for f, q in rotations.items():
                t = perf.sheet.clock[f]
                at = min(b, max(a, t))
                w = 1 - smooth(0, pad, abs(t - at)) if pad else 1
                local = K.qrot(K.qconj(q), K.vscale(residuals[at], w))
                row = perf.slides[f]
                perf.slides[f] = {**row, joint: K.vadd(row.get(joint, ZERO), local)}

    def weight(self, p):
        if not self.blend:
            return 1.0
        a, w = self.blend[0]
        for b, v in self.blend[1:]:
            if p <= b:
                return w + (v - w) * smooth(a, b, p)
            a, w = b, v
        return w

    def arc(self, p):
        for a, b, h, apex, hang in self.arcs:
            if a <= p <= b:
                u = (p - a) / (b - a)
                r = min(1.0, u / (apex * (1 - hang)), (1 - u) / ((1 - apex) * (1 - hang)))
                return h * r * (2 - r)
        return 0.0

    def accents(self, p):
        move, rot = ZERO, ZERO
        for a, impulse, torque, hz, damping, duration in self.forces:
            age = p - a
            if 0 < age < duration:
                gain = _response(age / self.fps, hz, damping) * (1 - smooth(.68, 1, age / duration))
                move = K.vadd(move, K.vscale(impulse, gain))
                rot = K.vadd(rot, K.vscale(torque, gain))
        return move, rot

    def override(self, p, q, slides, root, puppet):
        for j, mode, keys, spin, shift in self.tracks:
            if p < keys[0][0] or p > keys[-1][0]:
                continue
            a = b = keys[0]
            for b in keys[1:]:
                if p <= b[0]:
                    break
                a = b
            u = (p - a[0]) / max(1, b[0] - a[0])
            if b[4] == "hold":
                u = float(u >= 1)
            elif b[4] == "smooth":
                u = smooth(0, 1, u)
            weight = a[3] + (b[3] - a[3]) * u
            if spin:
                before = q.get(j, K.IDENTITY)
                target = K.q_from_euler_deg(K.vlerp(a[1], b[1], u))
                q[j] = K.qslerp(before, K.qmul(before, target) if mode == "add" else target, weight)
            if shift:
                base = root if j == puppet.rig.root_joint else slides.get(j, ZERO)
                target = K.vlerp(a[2], b[2], u)
                value = K.vlerp(base, K.vadd(base, target) if mode == "add" else target, weight)
                if j == puppet.rig.root_joint:
                    root = value
                else:
                    slides[j] = value
        return root

    def shape(self, puppet, controls):
        """Support projection and a causal second-order lag on the unfrozen clock.

        Forces displace the hips before IK. Planted feet stay on the stage and
        raised feet follow the hips. Shoulder lag is applied to wrist targets.
        """
        for a, b, side in self.locks:
            pose = controls[a]
            spot, toe, hold = pose["feet"][side]
            if hold < .98 or abs(spot[1]) > .05:
                raise ValueError(f"{side} foot needs a grounded plant at the start of a lock")
            facing = pose["root"][3] + toe
            for c in controls[a:b + 1]:
                c["feet"][side] = (spot, facing - c["root"][3], 1.0)
                c["near"][side] = 1.0
        if not (self.inertia or self.balance or self.follow or self.forces):
            return
        # Exact integration of a critically damped spring with piecewise
        # constant targets. Multiple sample rates use the same time units.
        states = {}
        def lag(key, target, hz):
            x, v = states.get(key, (target, ZERO))
            w = math.tau * hz
            decay = math.exp(-w / self.fps)
            d = K.vsub(x, target)
            z = K.vadd(v, K.vscale(d, w))
            dx = K.vscale(K.vadd(d, K.vscale(z, 1 / self.fps)), decay)
            states[key] = (K.vadd(target, dx), K.vscale(K.vsub(v, K.vscale(z, w / self.fps)), decay))
            return dx

        for p, c in enumerate(controls):
            t, feet = c["t"], c["feet"]
            x, y, z, twist, lean, tilt = c["body"]
            w = self.weight(p)
            # Dissipate secondary motion by a closed end pose.
            if self.loop:
                w *= smooth(0, .1 * self.fps, min(p, len(controls) - 1 - p))
            auto = self.inertia * w
            move, spin = self.accents(p)
            dv = lag("hips", t.hip_p, 6.5)
            da = lag("chest", (twist, lean, tilt), 5.6)
            local = K.qrot(K.qconj(t.root_q), dv)
            support = [(feet[s][0], feet[s][2] * c["near"][s]) for s in "rl"]
            total = sum(v for _, v in support)
            correction = ZERO
            if self.balance and total > .02:
                # Estimate horizontal centre of mass from pelvis, torso and
                # reach. Allow a dead zone so a staggered stance can load.
                mass = K.vlerp(t.hip_p, t.chest_p, .47)
                for side in "rl":
                    mass = K.vadd(mass, K.vscale(K.vsub(c["arms"][side]["point"], t.chest_p), .055))
                a, b = (v for v, _ in support)
                line = (b[0] - a[0], 0, b[2] - a[2])
                u = K.vdot(K.vsub(mass, a), line) / max(.0001, K.vdot(line, line))
                u = max(1 - support[0][1], min(support[1][1], u))
                diff = K.vsub(K.vadd(a, K.vscale(line, u)), mass)
                diff = (diff[0], 0, diff[2])
                length = K.vlen(diff)
                gain = min(.28, max(0., length - .12 * puppet.leg)) / max(length, 1e-6)
                correction = K.qrot(K.qconj(t.root_q), K.vscale(diff, gain * self.balance * w * min(1, total)))
            x += correction[0] + move[0] + .26 * auto * local[0]
            z += -correction[2] + move[2] - .26 * auto * local[2]
            y += move[1] + .20 * auto * local[1]
            twist += spin[0] + .30 * auto * da[0]
            lean += spin[1] + auto * (.36 * da[1] - 10 * local[2])
            tilt += spin[2] + auto * (.36 * da[2] + 10 * local[0])
            if total > .02 and w > 0 and self.profile != "free":
                limit = puppet.settle(t.root_q, t.root_p, x, z, twist, lean, tilt,
                                      [(side, *support[k]) for k, side in enumerate("rl")], .999 if not puppet.rigid else 1.1)
                y -= max(0., y - limit) * min(1., w * total)
            c["body"] = (x, y, z, twist, lean, tilt)
            shifted = puppet.body(t.root_q, t.root_p, x, y, z, twist, lean, tilt)
            for side in "rl":
                at, toe, hold = feet[side]
                delta = K.vsub(puppet.hip(shifted, side), puppet.hip(t, side))
                feet[side] = (K.vadd(at, K.vscale(delta, 1 - hold)), toe, hold)
                arm = c["arms"][side]
                wrist = arm["point"]
                lagged = lag(side, wrist, 6)
                # Fixed hand targets and contact poses have priority.
                gain = .37 * w * self.follow * arm["loose"] * (1 - arm["fixed"])
                if p in self.accents_at:
                    gain = 0.
                arm["point"] = K.vadd(wrist, K.vscale(lagged, gain))
