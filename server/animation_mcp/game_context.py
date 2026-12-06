"""Game truth for a scene: the game's clock, the root CFrames game code drives and its shot camera.

A game context is captured by running the game's own modules (see
assets/docs/game_context.md). Version 1 of the "animmcp-game-context" format is
the layout the Moonshot capture writes under the tag "moonshot-game-context/1".

Everything here is pure: Roblox CFrame math, a port of the game's TimeMap
(real time <-> story time with slow-motion windows) and time-sampled tracks.
Roblox conventions throughout: +Y up, look vector -Z, CFrame components in
GetComponents order [x, y, z, R00, R01, R02, R10, R11, R12, R20, R21, R22].
"""

from __future__ import annotations

import bisect
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from . import kinematics as K

FORMAT = "animmcp-game-context"
# Format tags read as version 1 of animmcp-game-context.
V1_TAGS = ("animmcp-game-context/1", "moonshot-game-context/1")


# ------------------------------------------------------------------ CFrame
@dataclass(frozen=True)
class CF:
    """A rigid transform: position p and rotation matrix rows r (column vectors are the axes)."""

    p: K.Vec3
    r: tuple[K.Vec3, K.Vec3, K.Vec3]

    @staticmethod
    def identity() -> "CF":
        return CF((0.0, 0.0, 0.0), ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))

    @staticmethod
    def from_components(c: Iterable[float]) -> "CF":
        c = list(c)
        if len(c) != 12 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in c):
            raise ValueError("A CFrame needs 12 finite components [x,y,z,R00..R22]")
        return CF((c[0], c[1], c[2]), ((c[3], c[4], c[5]), (c[6], c[7], c[8]), (c[9], c[10], c[11])))

    @staticmethod
    def from_quat(p: K.Vec3, q: K.Quat) -> "CF":
        m = K.mat_from_quat(q)
        return CF(tuple(p), (tuple(m[0]), tuple(m[1]), tuple(m[2])))

    @staticmethod
    def look_at(eye: K.Vec3, target: K.Vec3, up: K.Vec3 = (0.0, 1.0, 0.0)) -> "CF":
        """Roblox CFrame.lookAt: -Z points from eye to target."""
        look = K.vnorm(K.vsub(target, eye))
        if K.vlen(look) < 1e-9:
            raise ValueError("look_at needs distinct eye and target points")
        right = K.vcross(look, up)
        if K.vlen(right) < 1e-6:
            right = K.vcross(look, (0.0, 0.0, -1.0) if abs(look[1]) > 0.9 else (0.0, 1.0, 0.0))
        right = K.vnorm(right)
        upv = K.vcross(right, look)
        back = K.vscale(look, -1.0)
        return CF(tuple(eye), ((right[0], upv[0], back[0]), (right[1], upv[1], back[1]), (right[2], upv[2], back[2])))

    def components(self) -> list[float]:
        return [*self.p, *self.r[0], *self.r[1], *self.r[2]]

    def quat(self) -> K.Quat:
        return K.quat_from_mat([list(row) for row in self.r])

    def vector(self, v: K.Vec3) -> K.Vec3:
        r = self.r
        return (r[0][0] * v[0] + r[0][1] * v[1] + r[0][2] * v[2],
                r[1][0] * v[0] + r[1][1] * v[1] + r[1][2] * v[2],
                r[2][0] * v[0] + r[2][1] * v[1] + r[2][2] * v[2])

    def vector_to_object(self, v: K.Vec3) -> K.Vec3:
        r = self.r
        return (r[0][0] * v[0] + r[1][0] * v[1] + r[2][0] * v[2],
                r[0][1] * v[0] + r[1][1] * v[1] + r[2][1] * v[2],
                r[0][2] * v[0] + r[1][2] * v[1] + r[2][2] * v[2])

    def point(self, v: K.Vec3) -> K.Vec3:
        return K.vadd(self.p, self.vector(v))

    def point_to_object(self, v: K.Vec3) -> K.Vec3:
        return self.vector_to_object(K.vsub(v, self.p))

    def __mul__(self, other: "CF") -> "CF":
        a, b = self.r, other.r
        rot = tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))
        return CF(self.point(other.p), rot)  # type: ignore[arg-type]

    def inverse(self) -> "CF":
        rt = tuple(tuple(self.r[j][i] for j in range(3)) for i in range(3))
        inv = CF((0.0, 0.0, 0.0), rt)  # type: ignore[arg-type]
        return CF(K.vscale(inv.vector(self.p), -1.0), rt)  # type: ignore[arg-type]

    def column(self, i: int) -> K.Vec3:
        return (self.r[0][i], self.r[1][i], self.r[2][i])

    @property
    def right(self) -> K.Vec3:
        return self.column(0)

    @property
    def up(self) -> K.Vec3:
        return self.column(1)

    @property
    def look(self) -> K.Vec3:
        return K.vscale(self.column(2), -1.0)

    def lerp(self, other: "CF", t: float) -> "CF":
        """Roblox CFrame:Lerp: linear position, spherical rotation."""
        return CF.from_quat(K.vlerp(self.p, other.p, t), K.qslerp(self.quat(), other.quat(), t))


def rotation_angle_deg(a: CF, b: CF) -> float:
    """Angle of the rotation taking a's axes onto b's."""
    m = (a.inverse() * b).r
    trace = m[0][0] + m[1][1] + m[2][2]
    return math.degrees(math.acos(max(-1.0, min(1.0, (trace - 1.0) / 2.0))))


# ------------------------------------------------------------------ clock
def _ramp_area(u: float) -> float:
    # integral of smoothstep from 0 to u
    return u * u * u - 0.5 * u * u * u * u


@dataclass(frozen=True)
class Segment:
    r0: float
    r1: float
    s0: float
    s1: float
    a: float
    b: float

    def story(self, r: float) -> float:
        d = self.r1 - self.r0
        if d <= 0:
            return self.s1
        x = min(max(r - self.r0, 0.0), d)
        if self.a == self.b:
            return self.s0 + self.a * x
        return self.s0 + self.a * x + (self.b - self.a) * d * _ramp_area(x / d)

    def scale(self, r: float) -> float:
        d = self.r1 - self.r0
        if d <= 0 or self.a == self.b:
            return self.b
        u = min(max((r - self.r0) / d, 0.0), 1.0)
        return self.a + (self.b - self.a) * (u * u * (3 - 2 * u))


class Clock:
    """Real time r (what the audience watches) <-> story time s (what bodies and clips live in).

    A port of the game's TimeMap: piecewise segments where story speed is a
    constant or a smoothstep ramp; freezes have speed 0. story(r) follows the
    segments; real(s) is the earliest real time at which story reaches s.
    """

    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.segments = [Segment(**{k: float(seg[k]) for k in ("r0", "r1", "s0", "s1", "a", "b")})
                         for seg in data["segments"]]
        if not self.segments:
            raise ValueError("clock needs at least one segment")
        for prev, seg in zip(self.segments, self.segments[1:]):
            if abs(seg.r0 - prev.r1) > 1e-6 or seg.s0 < prev.s1 - 1e-6:
                raise ValueError("clock segments must be contiguous in real time and monotonic in story time")
        self.story_end = float(data.get("story_end", self.segments[-1].s1))
        self.duration = float(data.get("real_duration", self.segments[-1].r1))
        self.windows: list[dict[str, Any]] = sorted(data.get("windows", []), key=lambda w: w["at"])
        self.window_times: dict[str, dict[str, float]] = data.get("window_times", {})
        self.beats: dict[str, float] = data.get("beats", {})
        self.clips: dict[str, dict[str, float]] = data.get("clips", {})
        self._r1 = [seg.r1 for seg in self.segments]

    @staticmethod
    def build(windows: list[dict[str, Any]], story_end: float, beats: Optional[dict[str, float]] = None,
              clips: Optional[dict[str, dict[str, float]]] = None) -> "Clock":
        """Resolve slow-motion windows into segments exactly as the game's TimeMap.new does.

        A window is {name, at (story s), rampIn, freeze, hold, rampOut (real s), scale}: ramp in
        from 1 to scale before `at`, freeze at speed 0, hold at scale, ramp back to 1."""
        ordered = sorted(windows, key=lambda w: w["at"])
        segments: list[dict[str, float]] = []
        info: dict[str, dict[str, float]] = {}
        state = {"r": 0.0, "s": 0.0}

        def push(dur: float, a: float, b: float, s_end: Optional[float] = None) -> None:
            if dur <= 1e-9:
                return
            s1 = s_end if s_end is not None else state["s"] + dur * (a + b) / 2
            segments.append(dict(r0=state["r"], r1=state["r"] + dur, s0=state["s"], s1=s1, a=a, b=b))
            state["r"] += dur
            state["s"] = s1

        for w in ordered:
            k = float(w.get("scale") or 0)
            ramp_in = float(w.get("rampIn") or 0)
            s_start = float(w["at"]) - ramp_in * (1 + k) / 2
            if s_start < state["s"] - 1e-6:
                raise ValueError(f"clock window {w.get('name')} overlaps the previous one")
            push(s_start - state["s"], 1.0, 1.0)
            r_start = state["r"]
            push(ramp_in, 1.0, k, float(w["at"]))
            state["s"] = float(w["at"])
            r_at = state["r"]
            push(float(w.get("freeze") or 0), 0.0, 0.0)
            r_hold = state["r"]
            hold = float(w.get("hold") or 0)
            push(hold, k, k)
            r_hold_end = state["r"]
            ramp_out = float(w.get("rampOut") or 0)
            if hold > 0 or ramp_out > 0:
                push(ramp_out, k if hold > 0 else 0.0, 1.0)
            info[w["name"]] = dict(rStart=r_start, rAt=r_at, rHold=r_hold, rHoldEnd=r_hold_end, rEnd=state["r"],
                                   sAt=float(w["at"]), sEnd=state["s"])
        push(float(story_end) - state["s"], 1.0, 1.0)
        if not segments:
            segments.append(dict(r0=0.0, r1=0.0, s0=0.0, s1=float(story_end), a=1.0, b=1.0))
        return Clock(dict(segments=segments, windows=ordered, window_times=info, beats=dict(beats or {}),
                          clips=dict(clips or {}), story_end=float(story_end), real_duration=state["r"]))

    def _find(self, r: float) -> Segment:
        if r <= self.segments[0].r0:
            return self.segments[0]
        i = bisect.bisect_left(self._r1, r)
        return self.segments[min(i, len(self.segments) - 1)]

    def story(self, r: float) -> float:
        if r <= 0:
            return r  # lead-in before the cast
        if r >= self.duration:
            return self.story_end + (r - self.duration)
        return self._find(r).story(r)

    def scale(self, r: float) -> float:
        if r <= 0 or r >= self.duration:
            return 1.0
        return self._find(r).scale(r)

    def real(self, s: float) -> float:
        if s <= 0:
            return s
        if s >= self.story_end:
            return self.duration + (s - self.story_end)
        for seg in self.segments:
            if seg.s1 >= s and seg.s1 > seg.s0:
                if seg.s0 >= s:
                    return seg.r0
                lo, hi = seg.r0, seg.r1
                for _ in range(48):
                    mid = (lo + hi) / 2
                    if seg.story(mid) < s:
                        lo = mid
                    else:
                        hi = mid
                return hi
        return self.duration

    def window(self, name: str) -> dict[str, float]:
        if name not in self.window_times:
            raise ValueError(f"no clock window '{name}'; windows: {sorted(self.window_times)}")
        return self.window_times[name]

    def events(self) -> list[float]:
        """Real times where the game may cut: every window edge and every beat's real time."""
        if not hasattr(self, "_events"):
            times = {round(w[k], 9) for w in self.window_times.values()
                     for k in ("rStart", "rAt", "rHold", "rHoldEnd", "rEnd") if k in w}
            times |= {round(self.real(float(s)), 9) for s in self.beats.values()}
            self._events = sorted(times)
        return self._events

    def speed_after(self, r: float) -> float:
        """Story speed of the motion that starts at r (right-continuous, unlike scale(r), which follows
        the game's TimeMap and reports the segment that ends at r): a pose at the very start of a
        freeze is held for the whole freeze."""
        if r < 0 or r >= self.duration:
            return 1.0
        i = bisect.bisect_right([seg.r0 for seg in self.segments], r) - 1
        seg = self.segments[max(0, i)]
        return seg.scale(r)

    def window_at(self, r: float) -> Optional[str]:
        """The slow-motion window whose real span (ramp-in to ramp-out) contains r."""
        for name, w in self.window_times.items():
            if w["rStart"] - 1e-9 <= r <= w["rEnd"] + 1e-9 and w["rEnd"] > w["rStart"]:
                return name
        return None

    def held_spans(self, max_speed: float = 0.3) -> list[tuple[float, float]]:
        """Real-time spans where story speed is at most max_speed, freezes included.

        Within a ramp the crossing point is found by bisection on the smoothstep."""
        spans: list[tuple[float, float]] = []

        def add(a: float, b: float) -> None:
            if b - a <= 1e-9:
                return
            if spans and a - spans[-1][1] <= 1e-6:
                spans[-1] = (spans[-1][0], b)
            else:
                spans.append((a, b))

        for seg in self.segments:
            lo_speed, hi_speed = min(seg.a, seg.b), max(seg.a, seg.b)
            if hi_speed <= max_speed + 1e-12:
                add(seg.r0, seg.r1)
            elif lo_speed <= max_speed:
                lo, hi = seg.r0, seg.r1
                rising = seg.b > seg.a
                for _ in range(48):
                    mid = (lo + hi) / 2
                    if (seg.scale(mid) <= max_speed) == rising:
                        lo = mid
                    else:
                        hi = mid
                cut = (lo + hi) / 2
                add(seg.r0, cut) if rising else add(cut, seg.r1)
        return spans


# ------------------------------------------------------------------ tracks
def limited_tangent(before: K.Vec3, after: K.Vec3) -> K.Vec3:
    """A position track's tangent at a sample, per axis, from the steps into and out of it: the
    central difference (Catmull-Rom), but 0 where the steps change sign or one is zero, and at most
    3x the smaller step (Fritsch-Carlson), so a body that stops dead or starts from rest does not
    overshoot between samples, while smooth motion keeps the Catmull-Rom curve."""
    out = []
    for a, b in zip(before, after):
        if a * b <= 0:
            out.append(0.0)
            continue
        m = (a + b) / 2
        out.append(math.copysign(min(abs(m), 3 * min(abs(a), abs(b))), m))
    return tuple(out)  # type: ignore[return-value]


class Track:
    """CFrames sampled at a fixed rate of story time from s0.

    Between samples: cubic positions with limited central-difference tangents (Catmull-Rom on smooth
    motion, no overshoot where game code stops a body dead; one-sided at the ends) and spherical
    rotation. Outside: the end sample."""

    def __init__(self, frames: list[CF], fps: float, s0: float = 0.0):
        if not frames:
            raise ValueError("a track needs at least one sample")
        if not (isinstance(fps, (int, float)) and fps > 0):
            raise ValueError("track fps must be positive")
        self.frames = frames
        self.fps = float(fps)
        self.s0 = float(s0)
        self._quats = [f.quat() for f in frames]

    @staticmethod
    def from_components(rows: list[list[float]], fps: float, s0: float = 0.0) -> "Track":
        return Track([CF.from_components(c) for c in rows], fps, s0)

    def __len__(self) -> int:
        return len(self.frames)

    def at(self, s: float) -> CF:
        x = (s - self.s0) * self.fps
        n = len(self.frames)
        if x <= 0 or n == 1:
            return self.frames[0]
        if x >= n - 1:
            return self.frames[-1]
        i = int(math.floor(x))
        u = x - i
        if u < 1e-9:
            return self.frames[i]
        p0 = self.frames[i - 1].p if i > 0 else None
        p1, p2 = self.frames[i].p, self.frames[i + 1].p
        p3 = self.frames[i + 2].p if i + 2 < n else None
        step = K.vsub(p2, p1)
        m1 = limited_tangent(K.vsub(p1, p0), step) if p0 is not None else step
        m2 = limited_tangent(step, K.vsub(p3, p2)) if p3 is not None else step
        u2, u3 = u * u, u * u * u
        h00, h10, h01, h11 = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2
        pos = tuple(h00 * p1[k] + h10 * m1[k] + h01 * p2[k] + h11 * m2[k] for k in range(3))
        return CF.from_quat(pos, K.qslerp(self._quats[i], self._quats[i + 1], u))  # type: ignore[arg-type]


class CameraTrack:
    """The shot camera sampled on the real clock: CFrame, vertical FOV (degrees) and shot name."""

    def __init__(self, data: dict[str, Any]):
        self.fps = float(data.get("fps", 60))
        if self.fps <= 0:
            raise ValueError("camera fps must be positive")
        # Stored times are rounded for size; samples sit exactly on the fps grid.
        r0 = float(data["r"][0]) if data.get("r") else 0.0
        self.r = [r0 + i / self.fps for i in range(len(data["r"]))]
        if any(abs(a - float(b)) > 0.5 / self.fps for a, b in zip(self.r, data["r"])):
            raise ValueError("camera.r must be sampled at camera.fps")
        self.s = [float(v) for v in data["s"]]
        self.frames = [CF.from_components(c) for c in data["cframe"]]
        self.fov = [float(v) for v in data["fov"]]
        self.shot = list(data["shot"])
        if not (len(self.r) == len(self.s) == len(self.frames) == len(self.fov) == len(self.shot)) or not self.r:
            raise ValueError("camera arrays must be equally long and nonempty")
        self._quats = [f.quat() for f in self.frames]

    def shots(self) -> list[dict[str, Any]]:
        """Shots in order with their real-time spans."""
        out: list[dict[str, Any]] = []
        for i, name in enumerate(self.shot):
            if out and out[-1]["name"] == name:
                out[-1]["r1"] = self.r[i]
            else:
                out.append(dict(name=name, r0=self.r[i], r1=self.r[i]))
        return out

    def is_cut(self, i: int) -> bool:
        """Whether the camera jumps between samples i and i+1: a shot change whose step is far larger
        than the camera's own motion on either side. A shot that blends in moves continuously."""
        if self.shot[i] == self.shot[i + 1]:
            return False

        def step(j):
            if j < 0 or j + 1 >= len(self.frames):
                return 0.0, 0.0
            a, b = self.frames[j], self.frames[j + 1]
            return K.vdist(a.p, b.p), rotation_angle_deg(a, b)

        jump, turn = step(i)
        before, after = step(i - 1), step(i + 1)
        return (jump > 3 * max(before[0], after[0]) + 0.25
                or turn > 3 * max(before[1], after[1]) + 3.0)

    def at(self, r: float, events: Iterable[float] = ()) -> tuple[CF, float, str]:
        """The camera at real time r. Within a shot, and across a shot that blends in, samples
        interpolate. Across a hard cut nothing is blended: the frame holds the outgoing or the
        incoming sample, switching at the clock event (a window edge or beat, from `events`) that
        falls between the two samples, or at the incoming sample when there is none."""
        x = (r - self.r[0]) * self.fps
        n = len(self.frames)
        if x <= 0:
            return self.frames[0], self.fov[0], self.shot[0]
        if x >= n - 1:
            return self.frames[-1], self.fov[-1], self.shot[-1]
        i = int(math.floor(x))
        u = x - i
        if u < 1e-6:
            return self.frames[i], self.fov[i], self.shot[i]
        if 1 - u < 1e-6:
            return self.frames[i + 1], self.fov[i + 1], self.shot[i + 1]
        if self.is_cut(i):
            r0, r1 = self.r[i], self.r[i + 1]
            inside = [e for e in events if r0 + 1e-9 < e <= r1 + 1e-9]
            cut = inside[0] if len(inside) == 1 else r1
            k = i if r < cut - 1e-9 else i + 1
            return self.frames[k], self.fov[k], self.shot[k]
        a, b = self.frames[i], self.frames[i + 1]
        frame = CF.from_quat(K.vlerp(a.p, b.p, u), K.qslerp(self._quats[i], self._quats[i + 1], u))
        name = self.shot[i] if u < 0.5 else self.shot[i + 1]
        return frame, self.fov[i] + (self.fov[i + 1] - self.fov[i]) * u, name

    def shot_span(self, name: str) -> tuple[float, float]:
        spans = [s for s in self.shots() if s["name"] == name]
        if not spans:
            raise ValueError(f"no shot '{name}'; shots: {sorted({s['name'] for s in self.shots()})}")
        return spans[0]["r0"], spans[0]["r1"]


# ------------------------------------------------------------------ the context file
@dataclass
class GameContext:
    """A parsed game-context file. Large arrays stay as plain lists until a scene stores them."""

    format: str
    clock: dict[str, Any]
    story: dict[str, Any]
    camera: dict[str, Any]
    cast: dict[str, Any]
    notes: dict[str, Any]
    raw_sha256: str = ""
    path: str = ""

    @staticmethod
    def load(path: str | Path) -> "GameContext":
        import hashlib

        path = Path(path)
        if not path.is_file():
            raise ValueError(f"game context file not found: {path}")
        raw = path.read_bytes()
        ctx = GameContext.from_dict(json.loads(raw.decode("utf-8")))
        ctx.raw_sha256 = hashlib.sha256(raw).hexdigest()
        ctx.path = str(path.resolve())
        return ctx

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "GameContext":
        tag = data.get("format")
        if tag not in V1_TAGS:
            raise ValueError(f"unsupported game context format {tag!r}; supported: {list(V1_TAGS)}")
        for key in ("clock", "story", "camera"):
            if not isinstance(data.get(key), dict):
                raise ValueError(f"game context is missing '{key}'")
        story = data["story"]
        fps = story.get("fps")
        if not isinstance(fps, (int, float)) or fps <= 0:
            raise ValueError("story.fps must be positive")
        frames = len(story.get("s", []))
        actors = [k for k, v in story.items() if isinstance(v, dict) and "root" in v]
        if not actors:
            raise ValueError("story needs at least one actor with a root track")
        for actor in actors:
            if len(story[actor]["root"]) != frames:
                raise ValueError(f"story.{actor}.root must have one CFrame per story sample")
            for part, rows in story[actor].get("parts", {}).items():
                if len(rows) != frames:
                    raise ValueError(f"story.{actor}.parts.{part} must have one CFrame per story sample")
        Clock(data["clock"])  # validates
        CameraTrack(data["camera"])
        return GameContext(format=tag, clock=data["clock"], story=story, camera=data["camera"],
                           cast=data.get("cast", {}), notes=data.get("notes", {}))

    @property
    def fps(self) -> float:
        return float(self.story["fps"])

    @property
    def actors(self) -> list[str]:
        return [k for k, v in self.story.items() if isinstance(v, dict) and "root" in v]

    def clip_sources(self) -> dict[str, dict[str, Any]]:
        return dict(self.notes.get("clip_sources", {}))
