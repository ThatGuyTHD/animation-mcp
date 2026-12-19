"""The performance: every frame between and after the poses.

Controls are interpolated, not joints: where the hips are, how far the chest is turned, where the fist and
the foot are. Each frame is then put on the puppet from those. So what a pose asks for is what it gets, a
planted foot stays where it was put whatever the body does, a turn of 720 degrees is two turns, and a
hand can be late without anything else changing.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .. import easing as E
from .. import kinematics as K
from . import fx as FX
from .model import ARM_MAX, ARM_MIN, SIDES, SIGN, rad, ruf, smooth, yaw_q
from .sheet import GROUPS, MOVES, Arm, Leg, Sheet

Vec3 = K.Vec3


# ---------------------------------------------------------------- eases
def _whip(u):
    return u * u * u * (4.0 - 3.0 * u) if u < 1 else 1.0  # late, hard, with the last of it easing in


EASES: dict[str, Callable[[float], float]] = {name: E.get(name) for name in E.names() if name not in ("spline", "back_in", "back_out")}
EASES.update(smooth=lambda u: u * u * (3 - 2 * u), sine=E.sine_in_out, whip=_whip, quart_in=lambda u: u ** 4,
             quint_out=lambda u: 1 - (1 - u) ** 5, back_out=lambda u: E.back_out(u, 0.1), back_in=lambda u: E.back_in(u, 0.1))

def _bezier(x1, y1, x2, y2) -> Callable[[float], float]:
    """CSS's cubic-bezier: how far along at each moment."""

    def at(a, b, t):
        return ((1 - 3 * b + 3 * a) * t + (3 * b - 6 * a)) * t * t + 3 * a * t

    def ease(u):
        if u <= 0 or u >= 1:
            return min(1.0, max(0.0, u))
        lo, hi = 0.0, 1.0
        for _ in range(28):
            t = (lo + hi) / 2
            lo, hi = (t, hi) if at(x1, x2, t) < u else (lo, t)
        return at(y1, y2, (lo + hi) / 2)

    return ease


def curve(name: str) -> Callable[[float], float]:
    """An ease by its name, or drawn: bezier(x1,y1,x2,y2)."""
    if name not in EASES and name.startswith("bezier("):
        if len(EASES) > 400:
            for k in [k for k in EASES if k.startswith("bezier(")]:
                EASES.pop(k)
        EASES[name] = _bezier(*(float(x) for x in name[7:-1].split(",")))
    return EASES[name]


def lerp(a, b, w):
    return [x + (y - x) * w for x, y in zip(a, b)]


def vslerp(a: Vec3, b: Vec3, w: float) -> Vec3:
    """Between two unit vectors (w may run a little past either)."""
    d = max(-1.0, min(1.0, K.vdot(a, b)))
    angle = math.acos(d)
    if angle < 1e-4 or angle > math.pi - 1e-4:
        return K.vnorm(K.vlerp(a, b, w)) if angle < 1e-4 else (a if w < 0.5 else b)
    s = math.sin(angle)
    return K.vnorm(K.vadd(K.vscale(a, math.sin((1 - w) * angle) / s), K.vscale(b, math.sin(w * angle) / s)))


def swing(a: Vec3, b: Vec3, w: float, via: Optional[Vec3] = None, line: bool = False) -> Vec3:
    """A hand or foot on its way from a to b, both measured from its socket: it turns about the socket
    and draws in or reaches out as it goes. via: a direction to pass by."""
    if line:
        return K.vlerp(a, b, w)
    la, lb = K.vlen(a), K.vlen(b)
    if la < 1e-5 or lb < 1e-5:
        return K.vlerp(a, b, w)
    da, db = K.vscale(a, 1 / la), K.vscale(b, 1 / lb)
    length = la + (lb - la) * w
    if via is not None:
        c = K.vnorm(K.vadd(K.vadd(da, db), via))
        d = K.vnorm(vslerp(vslerp(da, c, w), vslerp(c, db, w), w))
    else:
        d = vslerp(da, db, w)
    return K.vscale(d, max(0.05, length))


# ---------------------------------------------------------------- when
class Timing:
    """When each part of the body reaches and leaves each pose. Parts do not move together: hips lead a strike,
    loose arms and the head arrive after, a pose may give a part its own time, and a breakdown is a pose that only some parts
    go through. So each part has its own list of poses, and everything here is asked of a part."""

    def __init__(self, sheet: Sheet):
        self.sheet = sheet
        self.n = len(sheet.poses)
        self.last = self.n if sheet.loop and self.n > 1 else self.n - 1
        base_a = [float(p.p_arrive) for p in sheet.poses]
        base_d = [float(p.p_leave) for p in sheet.poses]
        if self.last == self.n:
            base_a.append(float(sheet.p_frames - 1))
            base_d.append(float(sheet.p_frames - 1))
        self.base_a, self.base_d = base_a, base_d
        self.said: list[str] = []                       # what the chart asked for that there was no room for
        self.order: dict[str, list[int]] = {}           # the poses a part goes through
        self.slot: dict[str, dict[int, int]] = {}
        self.arrive: dict[str, list[float]] = {}
        self.depart: dict[str, list[float]] = {}
        for g in GROUPS:
            self.order[g] = [i for i in range(self.last + 1) if i in (0, self.last) or self.pose(i).keys is None or g in self.pose(i).keys]
            self.slot[g] = {i: k for k, i in enumerate(self.order[g])}
            self._lay_out(g)
        f, z = sheet.style["spring"]
        self.omega, self.zeta = 2 * math.pi * f, z
        wd = self.omega * math.sqrt(max(0.05, 1 - z * z))
        peak_t = math.atan2(wd, z * self.omega) / wd
        self.wd, self.peak = wd, math.exp(-z * self.omega * peak_t) * math.sin(wd * peak_t)

    def _lay_out(self, g: str) -> None:
        base_a, base_d, order = self.base_a, self.base_d, self.order[g]
        a, d = [base_a[0]], []
        for k in range(1, len(order)):
            i, before = order[k], order[k - 1]
            room = base_a[i] - base_d[before]
            part = self.part(g, i)
            if part is None:
                start, end = self._shift(g, i, before)
                leave = max(base_d[before] + max(-0.0, min(start, 0.3 * room)), a[-1])
                least = min(1.0, room) if self.part(g, before) is not None else max(min(1.0, room), 0.5 * room)  # told to be late there, it is not late here
                arrive = max(base_a[i] + end, leave + least)
            else:  # its own time, and nothing else's
                late = self._late(g, i, k, a[-1], part.late or 0.0)
                arrive = max(base_a[i] + late, a[-1] + min(1.0, room))
                leave = self._leave(g, i, part, a[-1], arrive, base_d[before] + late)
            d.append(leave)
            a.append(arrive)
        d.append(base_d[-1])
        if self.sheet.loop and self.last == self.n:  # the seam is one moment for every part
            a[-1] = base_a[-1]
            if d[-2] >= a[-1]:
                d[-2] = base_d[order[-2]]
        self.arrive[g], self.depart[g] = a, d

    # -------------------------------------------------------- a part's own time
    def part(self, g: str, i: int):
        """What a pose says about one part's timing, if anything."""
        return self.pose(i).timing.get(g) if 0 < i < self.n else None

    def _tell(self, g: str, text: str) -> None:
        name = {"root": "go", "height": ""}.get(g, g)
        if name:
            self.said.append(text.replace("{part}", name))

    def lands(self, g: str, i: int) -> bool:
        """Is this the part that lands the pose's hit?"""
        hit = self.pose(i).hit
        if g.endswith("_arm"):
            return f"{g[0]}_hand" in hit or "item" in hit and g[0] == "r"
        return g.endswith("_leg") and f"{g[0]}_foot" in hit

    def _late(self, g: str, i: int, k: int, before: float, late: float) -> float:
        """How late a part may be: not past what comes next, nor before it has reached what came first."""
        ident, order = self.pose(i).id, self.order[g]
        if self.lands(g, i):
            if late:
                self._tell(g, f"'{ident}': the {{part}} lands the hit, so it is there on the hit's frame whatever 'late' says; 'in' sets how fast it gets there.")
            return 0.0
        most = max(0.0, self.base_a[order[k + 1]] - self.base_a[i] - 1.0 if k + 1 < len(order) else self.base_d[-1] - self.base_a[i])
        least = min(0.0, before + 1.0 - self.base_a[i])
        if late > most + 1e-6:
            self._tell(g, f"'{ident}': the {{part}} can be at most {most:.0f} frames late (then comes the next pose), not {late:g}.")
        elif late < least - 1e-6:
            self._tell(g, f"'{ident}': the {{part}} can be at most {-least:.0f} frames early, not {-late:g}.")
        return max(least, min(most, late))

    def _leave(self, g: str, i: int, part, before: float, arrive: float, usual: float) -> float:
        """When a part with its own time sets off."""
        leave = usual
        if part.into is not None:
            leave = arrive - part.into
            if leave < before - 1e-6:
                self._tell(g, f"'{self.pose(i).id}': the {{part}} has {arrive - before:.0f} frames to get there at most, not {part.into}.")
        elif part.move and MOVES[part.move]["frames"]:
            leave = max(usual, arrive - MOVES[part.move]["frames"])
        return max(before, min(leave, arrive - min(1.0, arrive - before)))

    def way(self, g: str, i: int) -> dict[str, Any]:
        part = self.part(g, i)
        way = MOVES[part.move] if part is not None and part.move else self.pose(i).way
        # A directed custom timing curve takes precedence over automatic
        # through-key splines on that span, including per-limb timing.
        if self.sheet.direction and (part.ease if part and (part.ease or part.move) else self.pose(i).explicit_ease):
            return {**way, "flow": False}
        return way

    def move(self, g: str, i: int) -> str:
        part = self.part(g, i)
        return part.move if part is not None and part.move else self.pose(i).move

    def ease(self, g: str, i: int) -> Callable[[float], float]:
        part = self.part(g, i)
        if part is not None and (part.ease or part.move):
            return curve(part.ease or MOVES[part.move]["ease"])
        return curve(self.pose(i).ease)

    # -------------------------------------------------------- poses
    def pose(self, i):
        return self.sheet.poses[i % self.n]

    def before(self, g: str, i: int) -> Optional[int]:
        k = self.slot[g][i]
        if k > 0:
            return self.order[g][k - 1]
        return self.order[g][-2] if self.sheet.loop and self.n > 1 else None

    def after(self, g: str, i: int) -> Optional[int]:
        k = self.slot[g][i] + 1
        return self.order[g][k] if k < len(self.order[g]) else None

    def _shift(self, g: str, i: int, before: int) -> tuple[float, float]:
        """How much later a part sets off for a pose, and reaches it, than the pose's own frames."""
        pose, style = self.pose(i), self.sheet.style
        into = self.base_a[i] - self.base_d[before]
        lag = pose.way["lag"] * float(style["lag"])
        nxt = self.after(g, i)
        late = min(lag * 1.6, (self.base_d[i] - self.base_a[i]) + (0.3 * (self.base_a[nxt] - self.base_d[i]) if nxt is not None else 0.0), 0.6 * into)
        if pose.hit:
            lead = pose.lead if pose.lead is not None else min(2.0, 0.34 * into)
            if g[1:] == "_arm":
                return (min(lead, 0.25 * into), 0.0) if self.lands(g, i) else (0.0, late)
            if g[1:] == "_leg":
                return (0.0, 0.0) if self.lands(g, i) else (0.0, -lead)
            return {"root": (0.0, -lead), "body": (0.0, -0.5 * lead), "height": (0.0, -0.5 * lead), "items": (0.0, -0.5 * lead)}.get(g, (0.0, 0.0))
        if lag <= 0 or pose.stop or pose.keys is not None:  # a pose the clip freezes on is there, all of it; so is a breakdown
            return (0.0, 0.0)
        return {"head": (0.0, 0.5 * late), "r_arm": (0.4 * lag, late), "l_arm": (0.6 * lag, 1.3 * late)}.get(g, (0.0, 0.0))

    def spot(self, g: str, p: float):
        """(pose, next pose or None, how far toward it 0..1, frames since the pose was reached)"""
        a, d, order = self.arrive[g], self.depart[g], self.order[g]
        k = max(0, bisect_right(a, p + 1e-9) - 1)
        k = min(k, len(order) - 1)
        if k >= len(order) - 1 or p <= d[k] + 1e-9:
            return order[k], None, 0.0, p - a[k]
        span = a[k + 1] - d[k]
        return order[k], order[k + 1], (p - d[k]) / span if span > 1e-9 else 1.0, p - a[k]

    def passes(self, g: str, i: int) -> bool:
        """Is this a breakdown the part goes through without stopping?"""
        return 0 < i < self.last and self.pose(i).keys is not None and self.pose(i).hold <= 1

    def flows(self, g: str, i: int) -> bool:
        """Is this pose passed through without stopping?"""
        if not (self.sheet.loop or 0 < i < self.last):
            return False
        if i in (0, self.last) and not (self.sheet.loop and self.n > 2):
            return False
        if self.passes(g, i):
            return True
        pose = self.pose(i)
        nxt = self.after(g, i)
        if nxt is None:
            nxt = self.order[g][1]
        return pose.hold <= 1 and not pose.stop and bool(self.way(g, i).get("flow")) and bool(self.way(g, nxt).get("flow"))

    def wobble(self, g: str, i: int, tau: float) -> float:
        """How far past the pose a part still is, as a share of the move that brought it here."""
        pose = self.pose(i)
        if tau < 0 or self.flows(g, i) or (i == 0 and not self.sheet.loop):
            return 0.0
        t = tau / self.sheet.fps
        over = self.way(g, i)["over"] * float(self.sheet.style["over"])
        out = over * math.exp(-self.zeta * self.omega * t) * math.sin(self.wd * t) / self.peak if over else 0.0
        drift = float(self.sheet.style["drift"])
        if drift and pose.hold >= 6:
            out += 0.02 * drift * (1 - math.exp(-t / 0.45))
        return out

    def antic(self, g: str, i: int, p: float) -> float:
        """How far a part has dipped away from the next pose before leaving for it."""
        nxt = self.after(g, i)
        if nxt is None:
            return 0.0
        k = self.slot[g][i]
        size = self.way(g, nxt).get("antic", 0.0) * float(self.sheet.style["antic"])
        still = self.base_d[i] - self.base_a[i] if self.part(g, nxt) is None else self.depart[g][k] - self.arrive[g][k]
        n = min(6.0, still)
        if size <= 0 or n < 2:
            return 0.0
        return size * smooth(self.depart[g][k] - n, self.depart[g][k], p)

    def length(self, g: str, i: int) -> float:
        """Frames a part spends on its way into pose i."""
        k = self.slot[g][i]
        return max(1.0, self.arrive[g][k] - self.depart[g][k - 1])

    def numbers(self, g: str, p: float, of: Callable[[int], list[float]], wobble: float = 1.0) -> list[float]:
        i, j, u, tau = self.spot(g, p)
        here = of(i)
        prev = self.before(g, i)
        held = here
        w = self.wobble(g, i, tau) * wobble
        if prev is not None and abs(w) > 1e-5:
            held = [h + (h - b) * w for h, b in zip(here, of(prev))]
        antic = self.antic(g, i, p) * wobble
        if j is None:
            if antic:
                return lerp(held, of(self.after(g, i)), -antic)
            return held
        there = of(j)
        if self.passes(g, i) or self.passes(g, j):
            return self._through(g, i, j, u, of, held, there)
        if self.way(g, j).get("flow") and (self.flows(g, i) or self.flows(g, j)):
            return self._flow(g, i, j, u, of, held, there)
        e = self.ease(g, j)(u)
        w = -antic + (1 + antic) * e if antic else e
        return lerp(held, there, w)

    def _slope(self, g, i, of):
        """The speed (per frame) a part passes through pose i at, never past a turning point."""
        if not self.flows(g, i):
            return None
        lo = self.before(g, i)
        hi = self.after(g, i)
        if hi is None:
            hi = self.order[g][1]
        here = of(i)
        a, b = of(lo), of(hi)
        n0 = self.length(g, i if i > 0 else self.last)
        n1 = self.length(g, hi)
        out = []
        for x, y, z in zip(a, here, b):
            d0, d1 = (y - x) / n0, (z - y) / n1
            out.append(0.0 if d0 * d1 <= 0 else 2 * d0 * d1 / (d0 + d1))
        return out

    def _flow(self, g, i, j, u, of, held, there):
        n = self.length(g, j)
        m0 = self._slope(g, i, of) or [0.0] * len(held)
        m1 = self._slope(g, j, of) or [0.0] * len(held)
        return hermite(u, n, held, there, m0, m1)

    def _through(self, g, i, j, u, of, held, there):
        """Into or out of a breakdown: through it at speed, and otherwise as the move would start or end."""
        n, e = self.length(g, j), self.ease(g, j)
        apart = [(b - a) / n for a, b in zip(held, there)]
        m0 = self._slope(g, i, of) or [min(3.0, max(0.0, (e(0.02) - e(0.0)) / 0.02)) * d for d in apart]
        m1 = self._slope(g, j, of) or [min(3.0, max(0.0, (e(1.0) - e(0.98)) / 0.02)) * d for d in apart]
        return hermite(u, n, held, there, m0, m1)

    def vectors(self, g: str, p: float, of: Callable[[int], Vec3], via: Callable[[int], tuple[Optional[Vec3], bool]], wobble: float = 1.0) -> tuple[Vec3, int, int, float]:
        """A hand or foot (measured from its socket), and the pose it is between: (vector, from, to, how far)."""
        i, j, u, tau = self.spot(g, p)
        here = of(i)
        prev = self.before(g, i)
        w = self.wobble(g, i, tau) * wobble
        held = here
        if prev is not None and abs(w) > 1e-5:
            held = swing(of(prev), here, 1 + max(-0.2, min(0.25, w)))
        antic = self.antic(g, i, p) * wobble
        if j is None:
            if antic:
                return swing(held, of(self.after(g, i)), -min(0.2, antic)), i, i, 0.0
            return held, i, i, 0.0
        there = of(j)
        if self.passes(g, i) or self.passes(g, j):
            v = self._through(g, i, j, u, lambda k: list(of(k)), list(held), list(there))
            length = self._through(g, i, j, u, lambda k: [K.vlen(of(k))], [K.vlen(held)], [K.vlen(there)])[0]
            v = K.vscale(K.vnorm(tuple(v)), max(0.05, length)) if K.vlen(tuple(v)) > 1e-5 else there
            return v, i, j, min(1.0, max(0.0, self._through(g, i, j, u, lambda k: [float(self.slot[g][k])], [float(self.slot[g][i])], [float(self.slot[g][j])])[0] - self.slot[g][i]))
        if self.way(g, j).get("flow") and (self.flows(g, i) or self.flows(g, j)):
            v = self._flow(g, i, j, u, lambda k: list(of(k)), list(held), list(there))
            # keep the arc: the length is blended on its own so a swing does not cut the corner
            length = K.vlen(held) + (K.vlen(there) - K.vlen(held)) * EASES["smooth"](u)
            v = K.vscale(K.vnorm(tuple(v)), max(0.05, length)) if K.vlen(tuple(v)) > 1e-5 else there
            return v, i, j, EASES["smooth"](u)
        e = self.ease(g, j)(u)
        w = -min(0.2, antic) + (1 + min(0.2, antic)) * e if antic else e
        past, line = via(j)
        return swing(held, there, w, past, line), i, j, min(1.0, max(0.0, e))


def hermite(u, n, a, b, m0, m1):
    """Between two values n frames apart, leaving and arriving at these speeds."""
    h00, h10 = 2 * u ** 3 - 3 * u * u + 1, u ** 3 - 2 * u * u + u
    h01, h11 = -2 * u ** 3 + 3 * u * u, u ** 3 - u * u
    return [h00 * x + h10 * n * s + h01 * y + h11 * n * t for x, y, s, t in zip(a, b, m0, m1)]


def _flight_height(timing, i, j, u):
    """Fit height through each flight key, including nonzero launch and landing speeds.

    Adjacent secant speeds give the tangent of their shared parabola. Limit
    it on irregularly spaced or stylised keys so it cannot cross the floor.
    """
    def height(k):
        return timing.pose(k).state.root[1]

    def segment(a, b):
        span = timing.length("root", b)
        return span, (height(b) - height(a)) / span

    def tangent(left, right):
        dt, v = left
        du, w = right
        if v * w <= 0:
            return 0.0
        return math.copysign(min(abs((v * du + w * dt) / (dt + du)), 3 * min(abs(v), abs(w))), v)

    def edge(v, other):
        speed = 2 * v if other is None else v + (v - other[1]) * span / (span + other[0])
        return math.copysign(min(abs(speed), 3 * abs(v)), v) if speed * v > 0 else 0.0

    a, b = timing.before("root", i), timing.after("root", j)
    here = segment(i, j)
    span, velocity = here
    before = segment(a, i) if a is not None and timing.move("root", i) == "flight" and height(i) > 0 and timing.flows("root", i) else None
    after = segment(j, b) if b is not None and timing.move("root", b) == "flight" and height(j) > 0 and timing.flows("root", j) else None
    start = tangent(before, here) if before else edge(velocity, after) if velocity > 0 else 0.0
    end = tangent(here, after) if after else edge(velocity, before) if velocity < 0 else 0.0
    return hermite(u, span, [height(i)], [height(j)], [start], [end])[0]


def root_at(timing: Timing, sheet: Sheet, p: float, values: Optional[Callable[[int], list[float]]] = None, wobble: float = 0.35) -> list[float]:
    """Where the character has got to on a performance frame: right, up, forward, face, flip, roll."""
    n = len(sheet.poses)

    def plain(i):
        v = list(sheet.poses[i % n].state.root)
        if i == n and sheet.loop:
            for k in (3, 4, 5):
                v[k] += 360.0 * round((sheet.poses[-1].state.root[k] - v[k]) / 360.0)
        return v

    root = timing.numbers("root", p, values or plain, wobble=wobble)
    i, j, u, _ = timing.spot("root", p)
    if j is not None:
        y0, y1 = sheet.poses[i % n].state.root[1], sheet.poses[j % n].state.root[1]
        if timing.move("root", j) == "flight":
            root[1] = _flight_height(timing, i, j, u)
        elif y0 != y1 and timing.move("root", j) not in ("float", "slow", "drift", "cut") and not (timing.passes("root", i) or timing.passes("root", j)):
            # gravity: slowing on the way up, gathering on the way down
            root[1] = y0 + (y1 - y0) * (E.quad_out(u) if y1 > y0 else E.quad_in(u))
    else:
        root[1] = sheet.poses[i % n].state.root[1]
    if sheet.direction:
        root[1] += sheet.direction.arc(p)
    return root


# ---------------------------------------------------------------- the result
@dataclass
class Performance:
    sheet: Sheet
    quats: list[dict[str, K.Quat]] = field(default_factory=list)
    root: list[Vec3] = field(default_factory=list)
    slides: list[dict[str, Vec3]] = field(default_factory=list)
    hands: list[dict[str, Vec3]] = field(default_factory=list)
    feet: list[dict[str, Vec3]] = field(default_factory=list)
    reach: list[dict[str, float]] = field(default_factory=list)
    short: list[dict[str, float]] = field(default_factory=list)     # how far a planted foot is from its spot
    body: list[dict[str, float]] = field(default_factory=list)
    planted: list[dict[str, float]] = field(default_factory=list)
    said: list[str] = field(default_factory=list)                   # what the chart asked for that there was no room for


def _path(arm: Arm, side: str, t) -> tuple[Optional[Vec3], bool]:
    """The way round a hand goes: (a direction to swing by, or straight)."""
    if not arm.path:
        return None, False
    if arm.path == "line":
        return None, True
    if not isinstance(arm.path, str):
        return K.qrot(t.root_q, K.vscale(K.vnorm(arm.path), 1.8)), False
    out = {"over": (0, 1.8, -0.3), "under": (0, -1.8, -0.3), "out": (1.8 * SIGN[side], 0, 0), "in": (-1.6 * SIGN[side], 0, -0.6),
           "front": (0, 0, -1.8), "back": (0, 0, 1.8)}[arm.path]
    return K.qrot(t.chest_q, out), False


def perform(sheet: Sheet, puppet) -> Performance:
    timing = Timing(sheet)
    steps, effects = FX.place(sheet)
    early = [e for e in effects if not e.post]
    late = [e for e in effects if e.post]
    states = [p.state for p in sheet.poses]
    n = len(states)
    P = sheet.p_frames
    first: dict[int, int] = {}
    for f, p in enumerate(sheet.clock):
        first.setdefault(int(p), f)

    def st(i):
        return states[i % n]

    def unwrapped(i, values, angles):
        """Pose values; where a loop closes, angles count on so a spin does not run backward."""
        v = list(values(st(i)))
        if i == n and sheet.loop:
            for k in angles:
                v[k] += 360.0 * round((values(states[-1])[k] - v[k]) / 360.0)
        return v

    def total(group, frame):
        out: dict[str, float] = {}
        for e in group:
            o = e.offsets(frame)
            if o:
                for k, v in o.items():
                    out[k] = out.get(k, 0.0) + v
        return out

    # fixed facts of each pose
    key_root = [puppet.root(*s.root) for s in states]
    grounded = [abs(s.root[1]) < 0.05 and _upright(s.root, 1) for s in states]
    key_foot = {side: [puppet.place(*key_root[i], s.leg[side].v) if s.leg[side].kind == "plant" else None for i, s in enumerate(states)]
                for side in SIDES}
    key_arm_q: dict[str, list[Any]] = {}
    arm_directions = {side: [] for side in SIDES}
    for side in SIDES:
        key_arm_q[side] = []
        for i, s in enumerate(states):
            q, p = key_root[i]
            t = puppet.body(q, p, s.body["right"], s.body["up"] or 0.0, s.body["forward"], s.body["turn"], s.body["lean"], s.body["tilt"])
            arm = s.arm[side]
            d = K.vnorm(_arm_vector(puppet, t, arm, side, None))
            if not puppet.rigid:
                arm_directions[side].append(K.qrot(K.qconj(t.chest_q), d))
                key_arm_q[side].append((arm.roll, K.qrot(q, arm.blade) if arm.blade else None))
                continue
            world = puppet.blade_rotation(d, K.qrot(q, arm.blade)) if arm.blade and not _item_joint(puppet, side) \
                else puppet.arm_rotation(t, side, d, roll=arm.roll)
            key_arm_q[side].append(K.qmul(K.qconj(t.chest_q), world))

    # ------------------------------------------------ pass 1: the controls on every performance frame
    ctl: list[dict[str, Any]] = []
    for p in range(P):
        off = total(early, first.get(p, p))
        root = root_at(timing, sheet, p)
        for k, key in enumerate(("right", "up", "forward", "face", "flip", "roll")):
            root[k] += off.get("root." + key, 0.0)
        root_q, root_p = puppet.root(*root)
        b = timing.numbers("body", p, lambda i: unwrapped(i, lambda s: [s.body["right"], s.body["forward"], s.body["turn"], s.body["lean"], s.body["tilt"]], (2,)))
        b += timing.numbers("height", p, lambda i: [st(i).body["drop"] + st(i).drop, st(i).body["up"] or 0.0, 0.0 if st(i).body["up"] is None else 1.0])
        right = b[0] + off.get("body.right", 0.0)
        forward = b[1] + off.get("body.forward", 0.0)
        turn, lean, tilt = b[2] + off.get("body.turn", 0.0), b[3] + off.get("body.lean", 0.0), b[4] + off.get("body.tilt", 0.0)
        drop = b[5] + off.get("body.drop", 0.0) - off.get("body.up", 0.0)
        told = min(1.0, max(0.0, b[7]))

        # feet: where each would be if the hips were at standing height
        trial = puppet.body(root_q, root_p, right, 0.0, forward, turn, lean, tilt)
        feet = {side: _foot(puppet, timing, side, p, trial, root_q, root_p, st, key_foot[side], grounded, n) for side in SIDES}
        for side in SIDES:
            shift = (off.get(f"{side}_foot.right", 0.0), off.get(f"{side}_foot.up", 0.0), off.get(f"{side}_foot.forward", 0.0))
            if any(shift):
                point, toe, hold = feet[side]
                feet[side] = (K.vadd(point, K.qrot(root_q, ruf(shift))), toe, hold)
        holds = [(side, feet[side][0], feet[side][2]) for side in SIDES]
        natural = max(-0.42 if puppet.rigid else -2.0,
                      min(0.0, puppet.settle(root_q, root_p, right, forward, turn, lean, tilt, holds, 1.012 if puppet.rigid else 0.985)))
        most = max(natural, puppet.settle(root_q, root_p, right, forward, turn, lean, tilt, holds, 1.1 if puppet.rigid else 0.999))
        up = natural * (1 - told) + b[6] - drop
        capped = max(0.0, up - most)
        up = max(min(up, most), -(puppet.hip_height - 0.5))
        t = puppet.body(root_q, root_p, right, up, forward, turn, lean, tilt)
        if any(h < 0.999 for _, _, h in holds):  # raised legs hang from where the hips really are
            for side in SIDES:
                if feet[side][2] < 0.999:
                    shift = (off.get(f"{side}_foot.right", 0.0), off.get(f"{side}_foot.up", 0.0), off.get(f"{side}_foot.forward", 0.0))
                    point, toe, hold = _foot(puppet, timing, side, p, t, root_q, root_p, st, key_foot[side], grounded, n)
                    feet[side] = (K.vadd(point, K.qrot(root_q, ruf(shift))) if any(shift) else point, toe, hold)
        pulled = {}
        for side in SIDES:
            point, toe, hold = feet[side]
            pulled[side] = 0.0
            if hold > 0.0:
                near, far = puppet.pull_in(t, side, point, 1.09)
                feet[side] = (K.vlerp(point, near, hold), toe, hold)
                pulled[side] = far * hold

        # hands
        arms: dict[str, dict[str, Any]] = {}
        for side in SIDES:
            other = arms.get("r", {}).get("point") if side == "l" else None
            g = f"{side}_arm"

            def of(i, side=side, other=other):
                return _arm_vector(puppet, t, st(i).arm[side], side, other)

            def via(i, side=side):
                return _path(st(i).arm[side], side, t)

            def route(k, side=side, g=g):
                # Choose a path from the two keyed directions. Rechecking the
                # angle in the turning torso's space on each sample can switch
                # from a curved to a direct path halfway through one swing.
                direction = of if puppet.rigid else lambda index: arm_directions[side][index % n]
                return _route(direction, via, k, timing.before(g, k) if k > 0 else None, side, t)

            v, a, z, w = timing.vectors(g, p, of, route)
            la, lz = st(a).arm[side], st(z).arm[side]
            # When a limb straightens, a linear change in its length can
            # make the hinge snap. Space the in-betweens in bend angle.
            if not puppet.rigid and a != z and la.kind == lz.kind == "aim" and not via(z)[1]:
                start, end = of(a), of(z)
                radius = puppet.arm * 0.999
                start_len, end_len = min(radius, K.vlen(start)), min(radius, K.vlen(end))
                if timing.way(g, z).get("flow") and (timing.flows(g, a) or timing.flows(g, z)) and not (timing.passes(g, a) or timing.passes(g, z)):
                    # A short chamber and a fully extended reach have very
                    # different radii. Do not let the longer one steer both.
                    if timing.flows(g, a) and timing.flows(g, z):
                        w = 0.5 * (w + timing.spot(g, p)[2])
                    through, _ = route(z)
                    if through is not None or abs(start_len - end_len) > 0.3 * radius:
                        v = swing(start, end, w, through)
                length = puppet.bend["arm", side].length(start_len, end_len, w)
                v = K.vscale(K.vnorm(v), length)
            shift = K.vlerp(st(a).arm[side].shift, st(z).arm[side].shift, w) if puppet.rigid else (0.0, 0.0, 0.0)
            socket = K.vadd(puppet.shoulder(t, side), K.qrot(t.chest_q, shift))
            point = K.vadd(socket, v)
            struck = timing.pose(z).hit if z != a else []
            stretch = float(sheet.style["smear"])
            if stretch and (f"{side}_hand" in struck) and 0 < w < 1:
                point = K.vadd(socket, K.vscale(v, 1 + 0.15 * stretch * math.sin(math.pi * w)))
            reach = 1 + off.get(f"{side}_hand.reach", 0.0)
            push = (off.get(f"{side}_hand.right", 0.0), off.get(f"{side}_hand.up", 0.0), off.get(f"{side}_hand.forward", 0.0))
            if reach != 1 or any(push):
                point = K.vadd(K.vadd(socket, K.vscale(K.vsub(point, socket), reach)), K.qrot(root_q, ruf(push)))
            qa, qz = key_arm_q[side][a % n], key_arm_q[side][z % n]
            if puppet.rigid:
                rel = K.qslerp(qa, qz, w)
            else:
                blade = qz[1] if w > 0.5 else qa[1]
                rel = blade if blade is not None else qa[0] + (qz[0] - qa[0]) * w
            elbow = lz.elbow if w > 0.5 else la.elbow
            fixed = (1 - w) * (la.space in ("world",)) + w * (lz.space in ("world",))
            arms[side] = dict(point=point, rel=rel, elbow=elbow, loose=(la.loose + (lz.loose - la.loose) * w) * (1 - fixed), fixed=fixed, shift=shift)
        h = timing.numbers("head", p, lambda i: [st(i).head["turn"], st(i).head["nod"], st(i).head["tilt"], st(i).head["follow"]], wobble=0.7)
        a, z, w, _ = timing.spot("head", p)
        look = _look(puppet, root_q, root_p, t, st(a).head["at"])
        if z is not None:
            look = vslerp(look, _look(puppet, root_q, root_p, t, st(z).head["at"]), EASES["smooth"](w))
        head = [h[0] + off.get("head.turn", 0.0), h[1] + off.get("head.nod", 0.0), h[2] + off.get("head.tilt", 0.0), h[3]]
        ctl.append(dict(root=root, body=(right, up, forward, turn, lean, tilt), t=t, feet=feet, arms=arms, head=head, look=look, capped=capped, pulled=pulled,
                        near=_near(puppet, root, feet)))

    _drag(sheet, ctl, puppet, timing)
    if sheet.direction:
        sheet.direction.shape(puppet, ctl)
    items = _items(puppet, states)

    # ------------------------------------------------ pass 2: put every clip frame on the puppet
    perf = Performance(sheet, said=timing.said)
    for f in range(sheet.frames):
        c = ctl[min(P - 1, int(sheet.clock[f]))]
        off = total(late, f)
        root = list(c["root"])
        for k, key in enumerate(("right", "up", "forward", "face", "flip", "roll")):
            root[k] += off.get("root." + key, 0.0)
        root_q, root_p = puppet.root(*root)
        right, up, forward, turn, lean, tilt = c["body"]
        t = puppet.body(root_q, root_p, right + off.get("body.right", 0.0), up + off.get("body.up", 0.0) - off.get("body.drop", 0.0),
                        forward + off.get("body.forward", 0.0), turn + off.get("body.turn", 0.0), lean + off.get("body.lean", 0.0),
                        tilt + off.get("body.tilt", 0.0))
        hands, reaches, arms = {}, {}, {}
        for side in SIDES:
            arm = c["arms"][side]
            carried = K.vadd(t.chest_p, K.qrot(t.chest_q, K.qrot(K.qconj(c["t"].chest_q), K.vsub(arm["point"], c["t"].chest_p))))
            point = K.vlerp(carried, arm["point"], arm["fixed"])
            shift = (off.get(f"{side}_hand.right", 0.0), off.get(f"{side}_hand.up", 0.0), off.get(f"{side}_hand.forward", 0.0))
            if any(shift):
                point = K.vadd(point, K.qrot(root_q, ruf(shift)))
            socket = K.vadd(puppet.shoulder(t, side), K.qrot(t.chest_q, arm["shift"]))
            d0 = K.vnorm(K.vsub(point, socket)) if K.vdist(point, socket) > 1e-4 else (0.0, -1.0, 0.0)
            base = K.vadd(socket, puppet.carry(t, side, d0))
            v = K.vsub(point, base)
            dist = K.vlen(v)
            d = K.vscale(v, 1 / dist) if dist > 1e-4 else d0
            lo, hi = (ARM_MIN, ARM_MAX) if puppet.rigid else (0.05, 0.999)
            held = min(puppet.arm * hi, max(puppet.arm * lo, dist))
            point = K.vadd(base, K.vscale(d, held))
            rot = puppet.arm_rotation(t, side, d, arm["rel"]) if puppet.rigid else arm["rel"]
            arms[side] = (point, rot) if puppet.rigid else (point, rot, arm["elbow"])
            hands[side], reaches[side] = point, dist / puppet.arm
        feet, shorts, legs, planted = {}, {}, {}, {}
        for side in SIDES:
            point, toe, hold = c["feet"][side]
            if any(k.startswith(f"{side}_foot.") for k in off):
                point = K.vadd(point, K.qrot(root_q, ruf((off.get(f"{side}_foot.right", 0.0), off.get(f"{side}_foot.up", 0.0), off.get(f"{side}_foot.forward", 0.0)))))
            on = hold * c["near"][side]
            rot, where, over = puppet.leg_pose(t, side, point, toe, on)
            legs[side] = (where, rot)
            feet[side], planted[side] = where, on
            shorts[side] = (over if on > 0.5 else 0.0) + c["pulled"][side]
        head_q = _head(puppet, t, root_q, c["look"], [c["head"][0] + off.get("head.turn", 0.0), c["head"][1] + off.get("head.nod", 0.0),
                                                      c["head"][2] + off.get("head.tilt", 0.0), c["head"][3]])
        quats, offset, slides = puppet.solve(t, arms, legs, head_q)
        _place_items(puppet, items, timing, min(P - 1, int(sheet.clock[f])), t, quats, root_q, n)
        if sheet.direction:
            offset = sheet.direction.override(int(sheet.clock[f]), quats, slides, offset, puppet)
        perf.quats.append(quats)
        perf.root.append(offset)
        perf.slides.append(slides)
        perf.hands.append(hands)
        perf.feet.append(feet)
        perf.reach.append(reaches)
        perf.short.append(shorts)
        perf.planted.append(planted)
        perf.body.append(dict(right=right, up=up, forward=forward, turn=turn, lean=lean, tilt=tilt, capped=c["capped"],
                              x=root[0], y=root[1], z=root[2], face=root[3]))
    for e in steps:
        _stepped(sheet, perf, e)
    if sheet.direction:
        for f, (_, held) in sheet.frozen.items():
            if held:
                for rows in (perf.quats, perf.root, perf.slides, perf.hands, perf.feet, perf.planted, perf.reach, perf.body, perf.short):
                    rows[f] = rows[f - held]
        if sheet.direction.pins:
            sheet.direction.contact_pass(puppet, perf)
    return perf


# ---------------------------------------------------------------- parts of a frame
def _chest(puppet, t) -> Vec3:
    """Between the shoulders."""
    if puppet.rigid:
        return K.vadd(t.chest_p, K.qrot(t.chest_q, (0.0, puppet.chest_height - puppet.centre_height, 0.0)))
    return t.chest_p


def _arm_vector(puppet, t, arm: Arm, side: str, other: Optional[Vec3]) -> Vec3:
    """Where an arm's pose puts the fist on this frame, measured from the arm's own root (the shoulder,
    or where the pose has moved it to)."""
    socket = puppet.shoulder(t, side)
    if puppet.rigid and any(arm.shift):
        socket = K.vadd(socket, K.qrot(t.chest_q, arm.shift))
    if arm.kind == "aim":
        v = K.vscale(arm.v, puppet.arm)
        v = K.qrot(t.chest_q if arm.space in ("chest", "hips", "head") else t.root_q, v)
        return K.vadd(v, puppet.carry(t, side, K.vnorm(v)))
    scale = puppet.chest_height / 3.5
    if arm.space == "chest":
        at = K.vadd(_chest(puppet, t), K.qrot(t.chest_q, K.vscale(arm.v, scale)))
    elif arm.space == "hips":
        at = K.vadd(t.hip_p, K.qrot(t.chest_q, K.vscale(arm.v, scale)))
    elif arm.space == "head":
        at = K.vadd(K.vadd(_chest(puppet, t), K.qrot(t.chest_q, (0.0, puppet.head_height - puppet.chest_height, 0.0))), K.qrot(t.chest_q, arm.v))
    elif arm.space == "other" and other is not None:
        at = K.vadd(other, K.qrot(t.chest_q, arm.v))
    elif arm.space == "world":
        at = arm.v
    else:
        at = puppet.place(t.root_q, t.root_p, arm.v)
    return K.vsub(at, socket)


def _route(of, via, k, before, side, t):
    """The way a hand goes: the path asked for; otherwise round the front when it has to go a long way."""
    past, line = via(k)
    if past is not None or line:
        return past, line
    if before is None:
        return None, False
    a, b = K.vnorm(of(before)), K.vnorm(of(k))
    if K.vdot(a, b) < -0.35:
        return K.qrot(t.chest_q, (0.7 * SIGN[side], 0.0, -0.8)), False
    return None, False


def _foot(puppet, timing: Timing, side, p, t, root_q, root_p, st, spots, grounded, n):
    """(world point of the sole, toe degrees in the character's own space, how much it stands 0..1)"""
    g = f"{side}_leg"
    i, j, u, tau = timing.spot(g, p)
    leg: Leg = st(i).leg[side]
    hip = puppet.hip(t, side)

    def target(k) -> Vec3:
        one = st(k).leg[side]
        if one.kind == "plant":
            # Release into a jump from the stance offset, and acquire the
            # landing in that same moving space. Mixing a world floor point
            # with an airborne hip can demand a leg twice its actual length.
            if not puppet.rigid and j is not None and not (grounded[i % n] and grounded[j % n]):
                return puppet.place(root_q, root_p, one.v)
            return spots[k % n] if grounded[k % n] else puppet.place(root_q, root_p, one.v)
        return K.vadd(hip, K.qrot(t.chest_q if one.space == "chest" else root_q, K.vscale(one.v, puppet.leg)))

    toe_i = leg.toe + st(i).root[3]
    if j is None:
        point = target(i)
        hold = 1.0 if leg.kind == "plant" else 0.0
        if leg.kind == "aim":  # a raised leg swings past its pose and settles
            prev = timing.before(g, i)
            w = timing.wobble(g, i, tau)
            if prev is not None and abs(w) > 1e-4:
                point = K.vadd(hip, swing(K.vsub(target(prev), hip), K.vsub(point, hip), 1 + max(-0.2, min(0.2, w))))
        toe = toe_i
    else:
        nxt: Leg = st(j).leg[side]
        a, b = target(i), target(j)
        toe_j = nxt.toe + st(j).root[3] + (360.0 * round((st(n - 1).root[3] - st(j).root[3]) / 360.0) if j == n else 0.0)
        move, ease = timing.move(g, j), timing.ease(g, j)
        if leg.kind == "plant" and nxt.kind == "plant":
            far = math.hypot(b[0] - a[0], b[2] - a[2])
            r0, r1 = st(i).root, st(j).root
            carried = math.hypot(r1[0] - r0[0], r1[2] - r0[2])
            if carried > 0.5 or not (grounded[i % n] and grounded[j % n]):
                w = ease(u)              # going somewhere: the feet keep with the body
            elif move in ("strike", "snap", "slam", "whip", "pop"):
                w = E.cubic_out(u)       # in place: the foot lands before the blow does
            else:
                w = EASES["constant" if move == "cut" else "smooth"](u)
            point = K.vlerp(a, b, w)
            if grounded[i % n] and grounded[j % n] and far > 0.1:
                lift = nxt.lift
                if lift is None:
                    lift = min(0.5, 0.1 + 0.2 * far) * (0.45 if timing.length(g, j) < 5 else 1.0)
                point = (point[0], point[1] + lift * 4 * w * (1 - w), point[2])
            hold = 1.0
        else:
            e = ease(u)
            if not puppet.rigid and leg.kind != nxt.kind and move in ("drift", "flight"):
                e = EASES["smooth"](u)  # arrive flat and push off gradually
            if timing.passes(g, i) or timing.passes(g, j):  # on its way through a breakdown: an arc, not a stop
                point = K.vadd(hip, timing.vectors(g, p, lambda k: K.vsub(target(k), hip), lambda k: (None, False), wobble=0.0)[0])
            elif not puppet.rigid and leg.kind == nxt.kind == "aim":
                start, end = K.vsub(a, hip), K.vsub(b, hip)
                # Keep carrying speed through drifting poses, easing the
                # reversal without parking the leg at every passing key.
                w = 0.75 * u + 0.25 * EASES["smooth"](u) if timing.flows(g, i) and timing.flows(g, j) else e
                length = puppet.bend["leg", side].length(K.vlen(start), K.vlen(end), w)
                via = K.qrot(root_q, (0.24 * SIGN[side], -1.0, 0.0)) if K.vdot(K.vnorm(start), K.vnorm(end)) < -0.9 else None
                point = K.vadd(hip, K.vscale(K.vnorm(swing(start, end, w, via)), length))
            else:
                point = K.vadd(hip, swing(K.vsub(a, hip), K.vsub(b, hip), e))
            hold = (1 - e) if leg.kind == "plant" else e if nxt.kind == "plant" else 0.0
            hold = smooth(0.0, 1.0, hold)
        toe = toe_i + (toe_j - toe_i) * EASES["smooth"](u)
    # A raised foot turns with the character. Interpolating the two world
    # yaws on a different clock from the hips adds a spurious counter-spin.
    twist = 0.3 * _turn(t) * (1.0 if puppet.rigid else 1.0 - hold)
    if not puppet.rigid and (leg.kind == "aim" or (j is not None and st(j).leg[side].kind == "aim")):
        toe = leg.toe if j is None else leg.toe + (st(j).leg[side].toe - leg.toe) * EASES["smooth"](u)
        return point, toe + twist, hold
    root_face = _face(timing, p, st, n)
    return point, toe - root_face + twist, hold


def _face(timing, p, st, n):
    def values(i):
        v = st(i).root[3]
        if i == n and timing.sheet.loop:
            v += 360.0 * round((st(n - 1).root[3] - v) / 360.0)
        return [v]

    return timing.numbers("root", p, values, wobble=0.35)[0]


def _turn(t) -> float:
    """How far the chest is twisted on the hips' own front, in degrees (within half a turn)."""
    q = K.qmul(K.qconj(t.root_q), t.chest_q)
    x, _, z = K.qrot(q, (0.0, 0.0, -1.0))
    return max(-80.0, min(80.0, math.degrees(math.atan2(x, -z)))) if abs(x) + abs(z) > 0.2 else 0.0


def _upright(root, tolerance):
    return all(abs(math.remainder(angle, 360)) < tolerance for angle in root[4:6])


def _near(puppet, root, feet):
    """How close to standing on the floor each foot is, 0..1."""
    upright = _upright(root, 8)
    return {side: (1 - smooth(0.02, 0.4, feet[side][0][1])) if upright else 0.0 for side in SIDES}


def _look(puppet, root_q, root_p, t, at) -> Vec3:
    if at is None:
        return K.qrot(root_q, (0.0, 0.0, -1.0))
    eyes = K.vadd(_chest(puppet, t), K.qrot(t.chest_q, (0.0, puppet.head_height - puppet.chest_height, 0.0)))
    d = K.vsub(puppet.place(root_q, root_p, at), eyes)
    return K.vnorm(d) if K.vlen(d) > 0.05 else K.qrot(root_q, (0.0, 0.0, -1.0))


def _head(puppet, t, root_q, look: Vec3, h) -> K.Quat:
    local = K.qrot(K.qconj(root_q), look)
    yaw = math.degrees(math.atan2(local[0], -local[2])) if abs(local[0]) + abs(local[2]) > 1e-4 else 0.0
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, local[1]))))
    aimed = K.qmul(root_q, K.qmul(yaw_q(yaw + h[0]), K.qmul(K.q_axis_angle((1, 0, 0), rad(pitch - h[1])), K.q_axis_angle((0, 0, 1), rad(-h[2])))))
    carried = K.qmul(t.chest_q, K.qmul(yaw_q(h[0]), K.qmul(K.q_axis_angle((1, 0, 0), rad(-h[1])), K.q_axis_angle((0, 0, 1), rad(-h[2])))))
    q = K.qslerp(aimed, carried, min(1.0, max(0.0, 0.14 + 0.86 * h[3])))
    # a neck: no further round than over the shoulder
    rel = K.qmul(K.qconj(t.chest_q), q)
    x, y, z = K.qrot(rel, (0.0, 0.0, -1.0))
    side = math.degrees(math.atan2(x, -z))
    if abs(side) > 86.0 or abs(y) > 0.86:
        clamp = max(-86.0, min(86.0, side))
        lift = max(-58.0, min(58.0, math.degrees(math.asin(max(-1.0, min(1.0, y))))))
        want = K.qmul(yaw_q(clamp), K.q_axis_angle((1, 0, 0), rad(lift)))
        ahead = K.qrot(want, (0.0, 0.0, -1.0))
        rel = K.qmul(K.q_from_to((x, y, z), ahead), rel)
    return K.qmul(t.chest_q, rel)


# ---------------------------------------------------------------- arms trailing the body
def _drag(sheet: Sheet, ctl, puppet, timing) -> None:
    amount = float(sheet.style["drag"])
    if amount <= 0 or len(ctl) < 4:
        return
    P, fps = len(ctl), sheet.fps
    omega, zeta, feed = 2 * math.pi * 4.6, 0.46, 0.72
    limit = 0.62 * puppet.arm
    for side in SIDES:
        g = f"{side}_arm"
        pins = [p.p_arrive for p in sheet.poses if f"{side}_hand" in p.hit or ("item" in p.hit and side == "r") or (p.stop and not p.hit)]
        pins += [timing.arrive[g][k] for k, i in enumerate(timing.order[g]) if timing.part(g, i) is not None]
        xs = []
        for c in ctl:
            r = c["root"]
            spot = (0.65 * r[0], 0.65 * r[1], -0.65 * r[2])
            xs.append(K.vsub(c["arms"][side]["point"], spot))
        q, v = list(xs[0]), [0.0, 0.0, 0.0]
        rounds = 2 if sheet.loop else 1
        out = [None] * P
        for _ in range(rounds):
            for p in range(P):
                x, before = xs[p], xs[p - 1] if p else (xs[-2] if sheet.loop else xs[0])
                vel = [(a - b) * fps for a, b in zip(x, before)]
                out[p] = tuple(q)
                h = 0.5 / fps
                for _ in range(2):
                    for k in range(3):
                        acc = omega * omega * (x[k] - q[k]) + 2 * zeta * omega * (feed * vel[k] - v[k])
                        v[k] += acc * h
                        q[k] += v[k] * h
        for p in range(P):
            arm = ctl[p]["arms"][side]
            weight = amount * arm["loose"]
            for pin in pins:
                weight *= 1 - (math.exp(-((p - pin) / 3.0) ** 2) if p <= pin else math.exp(-((p - pin) / 5.0) ** 2))
            if weight <= 0.004:
                continue
            d = K.vscale(K.vsub(out[p], xs[p]), weight)
            size = K.vlen(d)
            if size > limit:
                d = K.vscale(d, limit / size)
            socket = K.vadd(puppet.shoulder(ctl[p]["t"], side), K.qrot(ctl[p]["t"].chest_q, arm["shift"]))
            moved = K.vadd(arm["point"], d)
            # swing rather than stretch: keep the arm's length
            length = K.vdist(arm["point"], socket)
            v2 = K.vsub(moved, socket)
            if K.vlen(v2) > 1e-4:
                arm["point"] = K.vadd(socket, K.vscale(K.vnorm(v2), length * 0.75 + min(K.vlen(v2), length * 1.25) * 0.25))


# ---------------------------------------------------------------- things it holds
def _item_joint(puppet, side: str) -> Optional[str]:
    """The joint of a weapon the rig carries in this hand."""
    if not puppet.rigid:
        hand = puppet.limbs["arm", side].effector
    else:
        hand = puppet.limb["arm", side]
    own = puppet.joints_of()
    return next((j for j in puppet.rig.order if puppet.rig.parent(j) == hand and j not in own), None)


def _items(puppet, states) -> dict[str, dict[str, Any]]:
    """Every joint that is not the body's, and what each pose says about it."""
    rig = puppet.rig
    out = {}
    for j in rig.order:
        if j in puppet.joints_of():
            continue
        part = rig.raw.get("parts", {}).get(j)
        axis = (0.0, 0.0, -1.0)
        if part:
            off = K.vsub(tuple(part["center"]), rig.pivot(j))
            size = part["size"]
            rest = part.get("rest_cframe")
            q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
            k = max(range(3), key=lambda i: size[i])
            axis = K.qrot(q, tuple(float(i == k) for i in range(3)))
            if K.vlen(off) > 0.2 and K.vdot(axis, off) < 0:
                axis = K.vscale(axis, -1.0)
        side = next((s for s in SIDES if _item_joint(puppet, s) == j), None)
        keys = []
        for s in states:
            spec: dict[str, Any] = {}
            if j in s.joints:
                spec["euler"] = s.joints[j]
            d = s.items.get(j)
            blade = None
            if isinstance(d, dict) and isinstance(d.get("blade"), (list, tuple)):
                blade = ruf(d["blade"])
            elif side and s.arm[side].blade:
                blade = s.arm[side].blade
            if blade:
                spec["blade"] = blade
            keys.append(spec)
        out[j] = dict(axis=axis, side=side, keys=keys)
    return out


def _place_items(puppet, items, timing, p, t, quats, root_q, n) -> None:
    if not items:
        return
    rig = puppet.rig
    world: dict[str, K.Quat] = {}

    def rot(j):
        if j is None:
            return K.IDENTITY
        if j not in world:
            par = rig.parent(j)
            world[j] = K.qmul(rot(par), quats.get(j, K.IDENTITY))
        return world[j]

    for j, spec in items.items():
        parent = rot(rig.parent(j))

        def local(i):
            key = spec["keys"][i % n]
            if "blade" in key:
                want = K.vnorm(K.qrot(root_q, key["blade"]))
                have = K.qrot(parent, spec["axis"])
                return K.qmul(K.qconj(parent), K.qmul(K.q_from_to(have, want), parent))
            if "euler" in key:
                return K.q_from_euler_deg(key["euler"])
            return K.IDENTITY

        g = f"{spec['side']}_arm" if spec["side"] else "items"
        i, k, u, _ = timing.spot(g, p)
        q = local(i)
        if k is not None:
            q = K.qslerp(q, local(k), min(1.0, max(0.0, timing.ease(g, k)(u))))
        quats[j] = K.qnorm(q)


# ---------------------------------------------------------------- held drawings
def _stepped(sheet: Sheet, perf: Performance, e) -> None:
    """Show held drawings over a span: so many a second, with every pose's own frame a drawing."""
    step = max(1.0, sheet.fps / max(1.0, e.rate))
    keys = sorted({p.arrive for p in sheet.poses} | {p.leave for p in sheet.poses})
    shown, at = {}, None
    nxt = float(e.start)
    for f in range(max(0, e.start), min(sheet.frames, e.end + 1)):
        if at is None or f in keys or f >= nxt - 1e-6:
            at = f
            nxt = f + step
        shown[f] = at
    for name in ("quats", "root", "slides", "hands", "feet"):
        rows = getattr(perf, name)
        source = list(rows)
        for f, g in shown.items():
            rows[f] = source[g]
