"""Effects and expressions: motion laid over the poses.

A pose chart says where the body goes. What makes it alive between and on top of the poses (trembling while
charging, the jolt of a hit, hovering, breathing, a spin, a laugh, a walk) is the same few kinds of motion
every time, so each is one line here instead of twenty poses. Where none fits, "math" adds any formula to
any control.

An effect's offsets are added to the controls they name:
    root.right/up/forward/face/flip/roll   body.right/up/forward/turn/lean/tilt/drop   head.turn/nod/tilt
    r_hand., l_hand. right/up/forward/reach   r_foot., l_foot. right/up/forward
"""

from __future__ import annotations

import ast
import difflib
import math
from typing import Any, Callable, Optional

TAU = math.pi * 2

CHANNELS = {
    "root.right", "root.up", "root.forward", "root.face", "root.flip", "root.roll",
    "body.right", "body.up", "body.forward", "body.turn", "body.lean", "body.tilt", "body.drop",
    "head.turn", "head.nod", "head.tilt",
    *(f"{limb}.{k}" for limb in ("r_hand", "l_hand") for k in ("right", "up", "forward", "reach")),
    *(f"{limb}.{k}" for limb in ("r_foot", "l_foot") for k in ("right", "up", "forward")),
}


class FxError(ValueError):
    pass


# ---------------------------------------------------------------- noise
def _hash(n: int, seed: int) -> float:
    x = (n * 374761393 + seed * 668265263) & 0xFFFFFFFF
    x = ((x ^ (x >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((x ^ (x >> 16)) & 0xFFFFFFFF) / 0x7FFFFFFF - 1.0


def noise(x: float, seed: int = 0, period: int = 0) -> float:
    """Smooth wandering between -1 and 1; with a period it repeats exactly."""
    i = math.floor(x)
    u = x - i
    u = u * u * u * (u * (u * 6 - 15) + 10)
    a, b = (i, i + 1) if not period else (i % period, (i + 1) % period)
    return _hash(a, seed) * (1 - u) + _hash(b, seed) * u


def _smooth(a, b, x):
    u = min(1.0, max(0.0, (x - a) / (b - a))) if a != b else float(x >= a)
    return u * u * (3 - 2 * u)


# ---------------------------------------------------------------- formulas
_NAMES: dict[str, Any] = {
    "pi": math.pi, "tau": TAU, "sin": math.sin, "cos": math.cos, "tan": math.tan, "abs": abs, "min": min, "max": max,
    "sqrt": lambda x: math.sqrt(max(0.0, x)), "exp": lambda x: math.exp(min(50.0, x)), "floor": math.floor, "ceil": math.ceil,
    "sign": lambda x: (x > 0) - (x < 0), "noise": lambda x, seed=0: noise(x, int(seed)), "rand": lambda n, seed=0: _hash(int(n), int(seed)),
    "wave": lambda x: math.sin(x * TAU), "saw": lambda x: x - math.floor(x), "tri": lambda x: 1 - abs(2 * (x - math.floor(x)) - 1),
    "pulse": lambda x, width=0.1: math.exp(-((x / max(1e-6, width)) ** 2)), "smooth": _smooth, "lerp": lambda a, b, x: a + (b - a) * x,
    "clamp": lambda x, a=0.0, b=1.0: min(b, max(a, x)), "ease_in": lambda x: max(0.0, x) ** 3, "ease_out": lambda x: 1 - (1 - min(1.0, x)) ** 3,
    "spring": lambda x, f=3.0, z=0.4: math.exp(-z * f * TAU * max(0.0, x)) * math.sin(f * TAU * max(0.0, x)),
    "bounce": lambda x: abs(math.sin(x * math.pi)), "pow": lambda a, b: math.copysign(abs(a) ** min(8.0, b), a),
}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Load, ast.Constant, ast.Add, ast.Sub, ast.Mult, ast.Div,
            ast.Mod, ast.Pow, ast.FloorDiv, ast.USub, ast.UAdd, ast.IfExp, ast.Compare, ast.Lt, ast.Gt, ast.LtE, ast.GtE, ast.Eq,
            ast.NotEq, ast.BoolOp, ast.And, ast.Or, ast.Not, ast.keyword)


def formula(text: str, where: str = "math") -> Callable[[dict[str, float]], float]:
    """A formula in t (seconds into the effect), u (0 to 1 through it), T (seconds into the clip) and f
    (frames into the effect), checked so it can only calculate."""
    if not isinstance(text, str) or len(text) > 600:
        raise FxError(f"{where}: write the formula as text, e.g. \"12*sin(t*6)\"")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as error:
        raise FxError(f"{where}: {text!r} is not a formula ({error.msg})") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise FxError(f"{where}: {type(node).__name__} is not allowed in a formula")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise FxError(f"{where}: only numbers in a formula")
        if isinstance(node, ast.Name) and node.id not in _NAMES and node.id not in ("t", "u", "T", "f"):
            near = difflib.get_close_matches(node.id, [*_NAMES, "t", "u", "T", "f"], n=2)
            raise FxError(f"{where}: no '{node.id}' in formulas{' (closest: ' + ', '.join(near) + ')' if near else ''}; "
                          f"there are t, u, T, f and {', '.join(sorted(_NAMES))}")
        if isinstance(node, ast.Call) and not isinstance(node.func, ast.Name):
            raise FxError(f"{where}: call functions by name")
    code = compile(tree, "<formula>", "eval")

    def run(values: dict[str, float]) -> float:
        try:
            v = float(eval(code, {"__builtins__": {}}, {**_NAMES, **values}))  # noqa: S307 (checked above: arithmetic only)
        except (ZeroDivisionError, OverflowError, ValueError):
            return 0.0
        except TypeError as error:
            raise FxError(f"{where}: {text!r}: {error}") from None
        return v if math.isfinite(v) else 0.0

    for probe in (0.0, 0.37, 1.0):  # fail now, not halfway through a clip
        run(dict(t=probe, u=probe, T=probe, f=probe * 60))
    return run


# ---------------------------------------------------------------- the effects
class Moment:
    """One frame of an effect's life."""

    __slots__ = ("t", "u", "T", "f", "amount", "args", "seed", "rate", "cycle", "length", "loop")

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)

    def n(self, key: int, speed: float = 1.0) -> float:
        """Wandering noise for this effect; repeats over a loop."""
        if self.loop:
            cycles = max(1, round(self.rate * speed * self.length))
            return noise(self.u * cycles, self.seed + key, cycles)
        return noise(self.t * self.rate * speed, self.seed + key)

    def wave(self, phase: float = 0.0, times: float = 1.0) -> float:
        """A sine at the effect's rate; a whole number of them fits a loop."""
        return math.sin(TAU * (self.cycle * times + phase))


def _shake(m):
    a = m.amount * (m.u if m.args.get("grow") else 1.0)
    return {"body.right": 0.05 * a * m.n(1), "body.up": 0.04 * a * m.n(2), "body.forward": 0.05 * a * m.n(3), "body.turn": 1.6 * a * m.n(4),
            "body.tilt": 1.3 * a * m.n(5), "head.turn": 2.4 * a * m.n(6), "head.nod": 1.8 * a * m.n(7),
            "r_hand.up": 0.08 * a * m.n(8), "r_hand.right": 0.07 * a * m.n(9), "l_hand.up": 0.08 * a * m.n(10), "l_hand.right": 0.07 * a * m.n(11)}


def _impact(m):
    a = m.amount * math.exp(-m.t / 0.085)
    w = math.cos(TAU * m.rate * m.t)
    r, up, fw = m.args.get("toward", (0.0, -0.35, 0.6))
    return {"body.right": 0.17 * a * w * r, "body.up": 0.17 * a * w * up, "body.forward": 0.17 * a * w * fw, "body.lean": 4.0 * a * w,
            "body.tilt": 2.4 * a * math.sin(TAU * m.rate * 0.8 * m.t), "head.nod": 7.0 * a * w, "head.tilt": 4.0 * a * math.sin(TAU * m.rate * m.t),
            "r_hand.up": 0.1 * a * w, "l_hand.up": -0.1 * a * w}


def _recoil(m):
    x = m.t / max(0.05, m.length)
    a = m.amount * (x / 0.16 if x < 0.16 else max(0.0, 1 - (x - 0.16) / 0.84) ** 2)
    return {"body.forward": -0.45 * a, "body.lean": -13.0 * a, "body.drop": 0.08 * a, "head.nod": -8.0 * a, "r_hand.forward": -0.25 * a,
            "l_hand.forward": -0.2 * a, "r_hand.up": 0.22 * a}


def _breathe(m):
    w = m.wave()
    late = m.wave(-0.12)
    a = m.amount
    return {"body.drop": -0.032 * a * w, "body.lean": -1.3 * a * w, "head.nod": 1.0 * a * late, "r_hand.up": 0.035 * a * late,
            "l_hand.up": 0.035 * a * m.wave(-0.17), "r_hand.right": 0.02 * a * w, "l_hand.right": -0.02 * a * w}


def _pant(m):
    w = 0.5 - 0.5 * m.wave(0.25)
    a = m.amount
    return {"body.drop": 0.09 * a * w, "body.lean": 5.0 * a * w, "head.nod": -5.0 * a * w + 2 * a, "r_hand.up": -0.06 * a * w,
            "l_hand.up": -0.06 * a * w}


def _sway(m):
    a = m.amount
    return {"body.right": 0.17 * a * m.wave(), "body.tilt": 4.5 * a * m.wave(0.04), "body.turn": 5.0 * a * m.wave(0.2), "head.tilt": -3.5 * a * m.wave(-0.08),
            "head.turn": -4.0 * a * m.wave(0.1), "r_hand.right": 0.14 * a * m.wave(-0.18), "l_hand.right": 0.14 * a * m.wave(-0.22)}


def _hover(m):
    a = m.amount
    return {"root.up": 0.26 * a * m.wave(), "body.lean": 2.4 * a * m.wave(0.22), "body.tilt": 1.6 * a * m.wave(0.4, 0.5 if not m.loop else 1.0),
            "r_foot.forward": 0.14 * a * m.wave(-0.22), "l_foot.forward": 0.12 * a * m.wave(-0.3), "r_foot.up": -0.1 * a * m.wave(-0.2),
            "l_foot.up": -0.1 * a * m.wave(-0.28), "r_hand.up": -0.16 * a * m.wave(-0.2), "l_hand.up": -0.16 * a * m.wave(-0.26)}


def _bob(m):
    w = abs(m.wave(0.0, 0.5))
    a = m.amount
    return {"body.drop": 0.13 * a * w, "head.nod": 2.0 * a * w, "r_hand.up": 0.06 * a * w, "l_hand.up": 0.06 * a * w}


def _spin(m):
    turns = float(m.args.get("turns", 1.0)) * m.amount
    how = m.args.get("ease", "smooth")
    u = m.u
    w = u * u * (3 - 2 * u) if how == "smooth" else u if how == "linear" else 1 - (1 - u) ** 3 if how == "out" else u ** 3
    return {f"root.{m.args.get('axis', 'face')}": 360.0 * turns * w}


def _jump(m):
    return {"root.up": float(m.args.get("height", 3.0)) * m.amount * 4 * m.u * (1 - m.u)}


def _laugh(m):
    w = abs(m.wave(0.0, 0.5))
    swell = 0.65 + 0.35 * math.sin(m.t * 2.1)
    a = m.amount * swell
    return {"body.lean": -7.0 * a + 5.0 * a * w, "body.up": 0.07 * a * w, "head.nod": -14.0 * a + 6.0 * a * w, "r_hand.up": 0.12 * a * w,
            "l_hand.up": 0.12 * a * w, "body.tilt": 2.0 * a * math.sin(m.t * 3.0)}


def _nod(m):
    return {"head.nod": 15.0 * m.amount * (0.5 - 0.5 * math.cos(TAU * m.cycle)), "body.lean": 2.0 * m.amount * (0.5 - 0.5 * math.cos(TAU * m.cycle))}


def _headshake(m):
    return {"head.turn": 24.0 * m.amount * m.wave(), "body.turn": -2.5 * m.amount * m.wave(-0.1)}


def _twitch(m):
    out: dict[str, float] = {}
    for k, (name, size) in enumerate((("head.turn", 20), ("head.tilt", 14), ("body.turn", 7), ("body.tilt", 5), ("r_hand.up", 0.3), ("l_hand.up", 0.3))):
        slot = math.floor(m.t * m.rate + k * 0.37)
        if _hash(slot, m.seed + k) > 0.35:
            x = (m.t * m.rate + k * 0.37 - slot)
            out[name] = m.amount * size * _hash(slot, m.seed + k + 50) * math.exp(-((x - 0.12) / 0.09) ** 2)
    return out


def _flail(m):
    a = m.amount
    out = {}
    for k, limb in enumerate(("r_hand", "l_hand")):
        out.update({f"{limb}.up": 0.95 * a * m.n(10 + k), f"{limb}.forward": 0.95 * a * m.n(20 + k), f"{limb}.right": 0.6 * a * m.n(30 + k)})
    for k, limb in enumerate(("r_foot", "l_foot")):
        out.update({f"{limb}.forward": 0.7 * a * m.n(40 + k), f"{limb}.up": 0.35 * a * m.n(50 + k)})
    out.update({"body.tilt": 10 * a * m.n(60), "body.turn": 14 * a * m.n(61), "head.turn": 18 * a * m.n(62), "head.nod": 14 * a * m.n(63)})
    return out


def _stagger(m):
    a = m.amount
    return {"body.right": 0.4 * a * m.n(1), "body.forward": 0.3 * a * m.n(2), "body.tilt": 10 * a * m.n(1, 0.9), "body.lean": 8 * a * m.n(4),
            "body.drop": 0.14 * a * abs(m.n(5)), "head.tilt": 12 * a * m.n(6), "head.nod": 9 * a * (0.4 + 0.6 * m.n(7)),
            "r_hand.right": 0.4 * a * m.n(8), "l_hand.right": 0.4 * a * m.n(9), "r_hand.up": 0.3 * a * m.n(10), "l_hand.up": 0.3 * a * m.n(11)}


def _glitch(m):
    slot = math.floor(m.t * m.rate)
    if _hash(slot, m.seed) < 0.1:
        return {}
    a = m.amount
    h = lambda k: _hash(slot, m.seed + k)  # noqa: E731
    return {"root.right": 0.5 * a * h(1), "root.forward": 0.3 * a * h(2), "body.turn": 30 * a * h(3), "body.tilt": 16 * a * h(4), "head.turn": 40 * a * h(5),
            "r_hand.up": 0.8 * a * h(6), "l_hand.up": 0.8 * a * h(7), "r_hand.forward": 0.6 * a * h(8), "l_hand.forward": 0.6 * a * h(9)}


def _circle(m):
    r = float(m.args.get("radius", 0.5)) * m.amount
    c, s = math.cos(TAU * m.cycle), math.sin(TAU * m.cycle)
    plane = m.args.get("plane", "front")
    out: dict[str, float] = {}
    limbs = m.args.get("limb", "r_hand")
    for k, limb in enumerate(limbs if isinstance(limbs, list) else [limbs]):
        sgn = -1.0 if k % 2 and m.args.get("opposite", True) else 1.0
        a, b = {"front": ("right", "up"), "side": ("forward", "up"), "top": ("right", "forward")}.get(plane, ("right", "up"))
        out[f"{limb}.{a}"], out[f"{limb}.{b}"] = r * c * sgn, r * s
    return out


def _stride(m):
    """A walk, run or march in place: feet, the body's rise and fall, and arms swinging against the legs."""
    a = m.amount
    reach = float(m.args.get("length", 1.0)) * a      # how far ahead and behind each foot goes
    lift = float(m.args.get("lift", 0.45)) * a
    run = min(1.0, max(0.0, float(m.args.get("run", 0.0))))
    arms = float(m.args.get("arms", 1.0)) * a
    out: dict[str, float] = {}
    for limb, phase, hand, sign in (("r_foot", 0.0, "l_hand", -1.0), ("l_foot", 0.5, "r_hand", 1.0)):
        c = (m.cycle + phase) % 1.0
        stand = 0.60 - 0.24 * run
        if c < stand:  # on the floor, carried straight back
            x = c / stand
            out[f"{limb}.forward"], out[f"{limb}.up"] = reach * (1 - 2 * x), 0.0
        else:
            x = (c - stand) / (1 - stand)
            e = x * x * (3 - 2 * x)
            out[f"{limb}.forward"] = reach * (-1 + 2 * e)
            out[f"{limb}.up"] = lift * (1.0 + 0.7 * run) * math.sin(math.pi * x) ** 1.2 * (1.25 if x < 0.55 else 1.0)
        swing = math.cos(TAU * (m.cycle + phase))
        out[f"{hand}.forward"] = arms * (0.55 + 0.5 * run) * swing * min(1.4, reach)
        out[f"{hand}.up"] = arms * (0.10 + 0.22 * run) * abs(swing)
        out[f"{hand}.right"] = -sign * arms * (0.06 + 0.12 * run) * max(0.0, swing)
    step = math.cos(TAU * 2 * m.cycle)
    out["body.drop"] = (0.05 + 0.07 * run) * a * step * (1.0 if not run else 1.1)
    out["root.up"] = max(0.0, -math.cos(TAU * 2 * (m.cycle + 0.06))) * 0.34 * run * a
    out["body.turn"] = -(5.0 + 7.0 * run) * a * math.cos(TAU * m.cycle)
    out["body.tilt"] = (2.2 - 0.8 * run) * a * math.sin(TAU * m.cycle)
    out["body.right"] = 0.08 * (1 - 0.6 * run) * a * math.sin(TAU * m.cycle)
    out["head.turn"] = (2.0 + 3.0 * run) * a * math.cos(TAU * m.cycle)
    out["body.lean"] = 7.0 * run * a + 1.5 * a * step
    return out


def _math(m):
    on = m.args["on"]
    values = dict(t=m.t, u=m.u, T=m.T, f=m.f)
    return {name: m.amount * m.args["_run"](values) for name in (on if isinstance(on, list) else [on])}


# name: (function, rate in Hz, added after the body is solved?, how long it lasts on a pose, fade frames, what it does, extra arguments)
EFFECTS: dict[str, dict[str, Any]] = {
    "shake": dict(run=_shake, rate=17.0, post=True, fade=3, say="trembling with effort, rage or cold; grow: true builds it up", args={"grow"}),
    "impact": dict(run=_impact, rate=13.0, post=True, seconds=0.4, fade=0, say="the jolt of a hit or a landing", args={"toward"}),
    "recoil": dict(run=_recoil, rate=1.0, seconds=0.4, fade=0, say="kicked back by a shot or a blast, then recovering", args=set()),
    "breathe": dict(run=_breathe, rate=0.32, fade=12, say="breathing", args=set()),
    "pant": dict(run=_pant, rate=1.5, fade=8, say="out of breath, shoulders heaving", args=set()),
    "sway": dict(run=_sway, rate=0.42, fade=12, say="weight rocking side to side", args=set()),
    "hover": dict(run=_hover, rate=0.45, fade=14, say="floating, legs trailing (raise it with go: up)", args=set()),
    "bob": dict(run=_bob, rate=2.2, fade=6, say="bouncing on the balls of the feet", args=set()),
    "stride": dict(run=_stride, rate=1.9, fade=8, say="walking or running in place: length, lift, run 0..1, arms", args={"length", "lift", "run", "arms"}),
    "spin": dict(run=_spin, rate=1.0, fade=0, keep=True, say="turning right round: turns, axis face|flip|roll, ease smooth|linear|out|in",
                 args={"turns", "axis", "ease"}),
    "jump": dict(run=_jump, rate=1.0, fade=0, say="a leap through the air and back: height", args={"height"}),
    "circle": dict(run=_circle, rate=1.5, fade=5, say="a hand or foot going round: limb, radius, plane front|side|top", args={"limb", "radius", "plane", "opposite"}),
    "flail": dict(run=_flail, rate=2.6, fade=6, say="limbs thrashing: falling, drowning, panic", args=set()),
    "stagger": dict(run=_stagger, rate=1.1, fade=8, say="dazed, drunk, barely standing", args=set()),
    "laugh": dict(run=_laugh, rate=4.6, fade=8, say="laughing, chest bouncing", args=set()),
    "nod": dict(run=_nod, rate=2.2, seconds=0.9, fade=3, say="nodding", args=set()),
    "headshake": dict(run=_headshake, rate=1.8, seconds=1.1, fade=6, say="shaking the head", args=set()),
    "twitch": dict(run=_twitch, rate=1.6, post=True, fade=4, say="sudden jerks: beasts, the possessed", args=set()),
    "glitch": dict(run=_glitch, rate=14.0, post=True, fade=0, say="body breaking up and jumping", args=set()),
    "math": dict(run=_math, rate=1.0, fade=3, say="any formula on any control: on, add", args={"on", "add"}),
    "stepped": dict(run=None, rate=12.0, fade=0, say="held drawings, like hand-drawn anime: rate = drawings a second", args=set()),
}
COMMON = {"fx", "from", "to", "at", "length_frames", "for", "amount", "rate", "fade", "seed"}


class Effect:
    """One effect placed on the clip's frames."""

    def __init__(self, name, start, end, amount=1.0, rate=None, fade=None, seed=0, args=None, fps=60, loop=False):
        spec = EFFECTS[name]
        self.name, self.start, self.end = name, start, max(start + 1, end)
        self.amount = amount
        self.rate = spec["rate"] if rate is None else rate
        self.fade = spec["fade"] if fade is None else fade
        self.run, self.post, self.keep = spec["run"], spec.get("post", False), spec.get("keep", False)
        self.args = dict(args or {})
        self.seed = seed
        self.fps = fps
        self.length = (self.end - self.start) / fps
        self.loop = loop  # covers the whole of a looping clip
        if loop:
            self.rate = max(1, round(self.rate * self.length)) / self.length

    def offsets(self, frame: float) -> Optional[dict[str, float]]:
        if frame < self.start or (frame > self.end and not self.keep) or self.run is None:
            return None
        x = min(frame, self.end) - self.start
        t = x / self.fps
        u = x / (self.end - self.start)
        amount = self.amount
        if self.fade and not self.loop:
            edge = min(self.fade, (self.end - self.start) / 2)
            if edge > 0:
                amount *= _smooth(0, edge, x) * _smooth(0, edge, self.end - frame)
        cycle = t * self.rate
        m = Moment(t=t, u=u, T=frame / self.fps, f=x, amount=amount, args=self.args, seed=self.seed, rate=self.rate, cycle=cycle,
                   length=self.length, loop=self.loop)
        return self.run(m)


def place(sheet) -> tuple[list[Effect], list[Effect]]:
    """Every effect of the clip, on its frames: (stepped spans, the rest). Adds the style's own (breathing,
    the jolt of a hit)."""
    fps, last = sheet.fps, sheet.frames - 1
    out: list[Effect] = []
    steps: list[Effect] = []

    def frame_of(value, where, end=False):
        if isinstance(value, str):
            from .sheet import SheetError

            try:
                i = sheet.at(value)
            except SheetError as error:
                raise FxError(f"{where}: {error}") from None
            pose = sheet.poses[i]
            return pose.leave if end == "leave" else pose.arrive
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
        raise FxError(f"{where} is a pose's id or a frame number")

    def add(item, pose=None, where="fx"):
        if isinstance(item, str):
            item = {"fx": item}
        if not isinstance(item, dict):
            raise FxError(f"{where}: an effect is a name or {{\"fx\": name, \"from\", \"to\", \"amount\", ...}}")
        item = dict(item)
        if "fx" not in item:  # {"shake": 0.5}
            named = [k for k in item if k in EFFECTS]
            if len(named) == 1:
                value = item.pop(named[0])
                item["fx"] = named[0]
                if isinstance(value, dict):
                    item.update(value)
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    item["amount"] = value
        name = str(item.get("fx", "")).lower()
        if name not in EFFECTS:
            near = difflib.get_close_matches(name, list(EFFECTS), n=3, cutoff=0.4)
            raise FxError(f"{where}: no effect '{name}'{' (closest: ' + ', '.join(near) + ')' if near else ''}; there are {', '.join(EFFECTS)}")
        spec = EFFECTS[name]
        bad = set(item) - COMMON - spec["args"]
        if bad:
            raise FxError(f"{where}: {name} has no '{sorted(bad)[0]}'; it takes from, to, for, amount, rate, fade"
                          + (", " + ", ".join(sorted(spec["args"])) if spec["args"] else ""))
        natural = round(spec.get("seconds", 0) * fps)
        if pose is not None:
            start = pose.arrive
            end = start + natural if natural else max(pose.leave, pose.arrive + 6)
        else:
            start, end = 0, last
        if "at" in item:
            start = frame_of(item["at"], f"{where}.at")
            end = start + (natural or fps // 2)
        if "from" in item:
            start = frame_of(item["from"], f"{where}.from")
            if "to" not in item and "for" not in item and natural:
                end = start + natural
        if "to" in item:
            end = frame_of(item["to"], f"{where}.to")
        if "for" in item or "length_frames" in item:
            from .sheet import frames

            end = start + frames(item.get("for", item.get("length_frames")), fps, None, f"{where}.for")
        if end <= start:
            raise FxError(f"{where}: {name} would end (frame {end}) before it starts (frame {start})")
        for key in ("amount", "rate", "fade", "seed"):
            if key in item and (not isinstance(item[key], (int, float)) or isinstance(item[key], bool) or not math.isfinite(item[key])):
                raise FxError(f"{where}: {name}.{key} is a number")
        args = {k: v for k, v in item.items() if k in spec["args"]}
        if name == "math":
            on = args.get("on")
            for c in on if isinstance(on, list) else [on]:
                if c not in CHANNELS:
                    near = difflib.get_close_matches(str(c), sorted(CHANNELS), n=3)
                    raise FxError(f"{where}: math's 'on' is a control{' (closest: ' + ', '.join(near) + ')' if near else ''}: {', '.join(sorted(CHANNELS))}")
            args["_run"] = formula(args.get("add", ""), where)
        if name == "spin" and args.get("axis", "face") not in ("face", "flip", "roll"):
            raise FxError(f"{where}: spin's axis is face, flip or roll")
        if name == "circle":
            limbs = args.get("limb", "r_hand")
            if any(x not in ("r_hand", "l_hand", "r_foot", "l_foot") for x in (limbs if isinstance(limbs, list) else [limbs])):
                raise FxError(f"{where}: circle's limb is r_hand, l_hand, r_foot or l_foot")
        if name == "impact" and "toward" in args and not (isinstance(args["toward"], (list, tuple)) and len(args["toward"]) == 3):
            raise FxError(f"{where}: impact's toward is [right, up, forward]")
        whole = sheet.loop and start <= 0 and end >= last
        e = Effect(name, start, end, float(item.get("amount", 1.0)), item.get("rate"), item.get("fade"), int(item.get("seed", len(out) * 7 + 3)),
                   args, fps, whole)
        (steps if name == "stepped" else out).append(e)

    for k, item in enumerate(sheet.fx):
        add(item, where=f"fx[{k}]")
    style = sheet.style
    given = {e.name for e in out}
    for pose in sheet.poses:
        own = set()
        for item in pose.fx:
            add(item, pose, f"pose '{pose.id}' fx")
            own.add(out[-1].name if out else "")
        if pose.hit and style["impact"] > 0 and "impact" not in own:
            toward = (0.0, -0.3, 0.7)
            if pose.move == "slam":
                toward = (0.0, -1.0, 0.1)
            out.append(Effect("impact", pose.arrive, pose.arrive + max(14, round(0.36 * fps)), 0.75 * float(style["impact"]), seed=pose.arrive,
                              args={"toward": toward}, fps=fps))
    if style["breathe"] > 0 and "breathe" not in given and "pant" not in given:
        out.append(Effect("breathe", 0, last, float(style["breathe"]), fade=6, seed=1, fps=fps, loop=sheet.loop))
    if style.get("twitch"):
        out.append(Effect("twitch", 0, last, float(style["twitch"]), seed=5, fps=fps, loop=sheet.loop))
    if style.get("drawings"):
        steps.append(Effect("stepped", 0, last, rate=float(style["drawings"]), fps=fps))
    return steps, out


def listing() -> str:
    lines = ['effects: {"fx": name, "from": pose, "to": pose, "amount": 1} on the clip, or "fx": [name] on a pose']
    lines += [f"  {name:10} {spec['say']}" for name, spec in EFFECTS.items()]
    lines.append('  math: {"fx": "math", "on": "body.turn", "add": "12*sin(t*6)", "from": ..., "to": ...}; t seconds, u 0..1, T, f; '
                 + ", ".join(sorted(_NAMES)))
    lines.append("  controls: " + ", ".join(sorted(CHANNELS)))
    return "\n".join(lines)
