"""The clip as written: a timing chart of poses.

A pose says how many frames it takes to get there (in), how it gets there (move), and how long it stays
(stop = frozen on a hit, hold = alive). Counting each pose's own frames, instead of giving every pose a
time on the clock, is how animators and fighting games write timing, and lengthening one hold moves
everything after it without rewriting it.
"""

from __future__ import annotations

import copy
import difflib
import math
import random
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .. import kinematics as K
from . import words as W
from .model import SIDES, SIGN, ruf

# ---------------------------------------------------------------- how a pose is arrived at
# frames: how long it takes unless "in" says. ease: its shape. over: how far it swings past the pose before
# settling (a share of the whole move). antic: how far it dips the other way first. flow: passes
# through a pose without stopping when nothing holds there. lag: how late the loose parts arrive.
MOVES: dict[str, dict[str, Any]] = {
    "ease": dict(frames=14, ease="smooth", over=0.025, flow=True, lag=1.0, say="natural: eases out of one pose and into the next"),
    "slow": dict(frames=34, ease="sine", over=0.0, flow=True, lag=1.2, say="a slow, deliberate build"),
    "drift": dict(frames=30, ease="linear", over=0.0, flow=True, lag=0.6, say="an even creep, for a tense hold that keeps moving"),
    "flight": dict(frames=10, ease="linear", over=0.0, flow=True, lag=0.5, say="carry speed along a jump arc, from push-off through touchdown"),
    "float": dict(frames=30, ease="sine", over=0.0, flow=True, lag=2.0, say="weightless, limbs trailing"),
    "settle": dict(frames=24, ease="quart_out", over=0.03, lag=1.6, say="fast out, long soft landing: recoveries"),
    "pop": dict(frames=7, ease="cubic_out", over=0.16, lag=0.8, say="springs there and wobbles: surprises, taunts"),
    "whip": dict(frames=9, ease="whip", over=0.12, antic=0.06, lag=1.6, say="body first, arms whipping after: swings and throws"),
    "strike": dict(frames=5, ease="cubic_in", over=0.07, antic=0.07, lag=0.5, say="accelerates into the hit: punches, kicks, slashes"),
    "snap": dict(frames=2, ease="quad_in", over=0.09, lag=0.4, say="there in two frames: anime speed"),
    "slam": dict(frames=6, ease="quart_in", over=-0.03, antic=0.06, lag=0.4, say="falls into it and stops dead: ground hits"),
    "leap": dict(frames=16, ease="quad_out", over=0.02, lag=1.4, say="fast off the floor, slowing to the top"),
    "fall": dict(frames=14, ease="quad_in", over=0.03, lag=1.2, say="gathering speed on the way down"),
    "cut": dict(frames=0, ease="constant", over=0.0, lag=0.0, say="no in-between at all: teleports, glitches"),
}

# ---------------------------------------------------------------- how the whole clip is played
# over/lag/antic scale the moves' own; drift: how far a hold keeps creeping; breathe; drag: arms trailing
# the body; smear: striking limbs stretching; impact: jolt on a hit; stop: frames a hit freezes unless it says;
# spring: wobbles per second and how fast they die; drawings: held drawings per second (0 = smooth).
STYLES: dict[str, dict[str, Any]] = {
    "anime": dict(over=1.0, lag=1.0, antic=1.0, drift=1.0, breathe=0.6, drag=0.65, smear=0.7, impact=0.7, stop=4,
                  spring=(3.6, 0.40), drawings=0, say="snap and hold, hits that freeze (the default)"),
    "battleground": dict(over=1.15, lag=0.9, antic=0.8, drift=0.8, breathe=0.5, drag=0.55, smear=1.0, impact=1.0, stop=5,
                         spring=(4.0, 0.42), drawings=0, say="anime, harder: for fighting games"),
    "natural": dict(over=0.7, lag=1.2, antic=0.8, drift=0.7, breathe=1.0, drag=0.8, smear=0.0, impact=0.35, stop=0,
                    spring=(2.8, 0.5), drawings=0, say="people moving: idles, talking, walking"),
    "heavy": dict(over=0.6, lag=1.5, antic=1.6, drift=0.6, breathe=0.9, drag=0.6, smear=0.3, impact=1.3, stop=7,
                  spring=(2.2, 0.5), drawings=0, say="huge, slow to start and hard to stop"),
    "snappy": dict(over=1.2, lag=0.6, antic=0.6, drift=0.4, breathe=0.4, drag=0.45, smear=0.8, impact=0.6, stop=2,
                   spring=(5.0, 0.5), drawings=0, say="quick and crisp: fast combos, UI characters"),
    "cartoon": dict(over=2.2, lag=1.5, antic=2.4, drift=1.2, breathe=1.0, drag=1.0, smear=1.4, impact=1.2, stop=4,
                    spring=(3.0, 0.26), drawings=0, say="big wind-ups, big wobbles"),
    "floaty": dict(over=0.6, lag=2.4, antic=0.4, drift=1.6, breathe=1.4, drag=1.0, smear=0.0, impact=0.2, stop=0,
                   spring=(1.5, 0.5), drawings=0, say="ghosts, gods and mages: everything trails"),
    "feral": dict(over=1.3, lag=0.5, antic=0.5, drift=2.0, breathe=1.8, drag=0.5, smear=0.9, impact=1.0, stop=3,
                  spring=(5.5, 0.34), drawings=0, twitch=0.5, say="beasts: twitchy, breathing hard"),
    "stepped": dict(over=0.8, lag=0.5, antic=0.8, drift=0.8, breathe=0.5, drag=0.4, smear=0.8, impact=0.8, stop=5,
                    spring=(3.6, 0.45), drawings=12, say="held drawings, 12 a second, like hand-drawn anime"),
    "robot": dict(over=0.0, lag=0.0, antic=0.0, drift=0.0, breathe=0.0, drag=0.0, smear=0.0, impact=0.0, stop=0,
                  spring=(8.0, 0.6), drawings=0, machine=True, say="mechanical, dead stops"),
    "exact": dict(over=0.0, lag=0.0, antic=0.0, drift=0.0, breathe=0.0, drag=0.0, smear=0.0, impact=0.0, stop=0,
                  spring=(4.0, 0.5), drawings=0, say="only what the poses say, nothing added"),
}
STYLE_KEYS = {"over", "lag", "antic", "drift", "breathe", "drag", "smear", "impact", "stop", "spring", "drawings", "twitch",
              "machine"}

LIMBS = ("r_hand", "l_hand", "r_foot", "l_foot")
LIMB_LONG = {"r_hand": "right_hand", "l_hand": "left_hand", "r_foot": "right_foot", "l_foot": "left_foot"}

SYNONYMS = {
    "right_arm": "r_arm", "left_arm": "l_arm", "right_hand": "r_arm", "left_hand": "l_arm", "r_hand": "r_arm", "l_hand": "l_arm",
    "right_leg": "r_leg", "left_leg": "l_leg", "right_foot": "r_foot", "left_foot": "l_foot", "torso": "body", "pelvis": "body",
    "stance": "legs", "feet": "legs", "frames": "in", "into": "in", "ease_in": "in", "transition": "move", "freeze": "stop",
    "hitstop": "stop", "hit_stop": "stop", "hit_pause": "stop", "markers": "marks", "marker": "marks", "facing": "face",
    "travel": "go", "effects": "fx", "name": "id", "look": "head", "note": "why", "hands": "arms", "gaze": "head",
    "offsets": "timing", "offset": "timing", "late": "timing", "passing": "breakdown", "between": "breakdown", "only": "breakdown",
}
POSE_FIELDS = {"id", "in", "hold", "stop", "move", "ease", "hit", "marks", "fx", "why", "body", "head", "arms", "r_arm", "l_arm",
               "legs", "r_leg", "l_leg", "r_foot", "l_foot", "go", "face", "flip", "roll", "jump", "joints", "items", "lead", "like",
               "timing", "breakdown"}
GROUP_FIELDS = {"repeat", "poses", "mirror", "faster", "vary", "id"}

# The parts of the body that are timed on their own, and what a chart calls them.
GROUPS = ("root", "body", "height", "head", "r_arm", "l_arm", "r_leg", "l_leg", "items")
PARTS: dict[str, tuple[str, ...]] = {"go": ("root",), "body": ("body", "height"), "head": ("head",), "arms": ("r_arm", "l_arm"), "r_arm": ("r_arm",),
                                     "l_arm": ("l_arm",), "legs": ("r_leg", "l_leg"), "r_leg": ("r_leg",), "l_leg": ("l_leg",), "items": ("items",)}
PART_NAMES = {"root": "go", "face": "go", "flip": "go", "roll": "go", "jump": "go", "travel": "go", "hips": "body", "torso": "body", "pelvis": "body",
              "chest": "body", "spine": "body", "waist": "body", "neck": "head", "look": "head", "gaze": "head", "hands": "arms", "feet": "legs", "stance": "legs",
              "joints": "items", "right_arm": "r_arm", "right_hand": "r_arm", "r_hand": "r_arm", "left_arm": "l_arm", "left_hand": "l_arm", "l_hand": "l_arm",
              "right_leg": "r_leg", "right_foot": "r_leg", "r_foot": "r_leg", "left_leg": "l_leg", "left_foot": "l_leg", "l_foot": "l_leg"}
# what each field of a pose moves
MOVED_BY = {**{k: PARTS["go"] for k in ("go", "face", "flip", "roll", "jump")}, "body": PARTS["body"], "head": PARTS["head"], "arms": PARTS["arms"],
            "r_arm": PARTS["r_arm"], "l_arm": PARTS["l_arm"], "legs": (*PARTS["legs"], "height"), "r_leg": PARTS["r_leg"], "r_foot": PARTS["r_leg"],
            "l_leg": PARTS["l_leg"], "l_foot": PARTS["l_leg"], "joints": PARTS["items"], "items": PARTS["items"],
            "like": ("body", "height", "head", "r_arm", "l_arm", "r_leg", "l_leg", "items")}


# How much of the body a clip moves in a game. The rest is left to whatever else is playing (walking, running, an idle).
COVERS = {"all": "the whole body", "upper": "arms, head and the body's turn and lean", "arms": "both arms and the head", "r_arm": "the right arm", "l_arm": "the left arm"}


class SheetError(ValueError):
    pass


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _vec(v, n=3) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == n and all(_num(x) for x in v)


def _closest(word, known) -> str:
    near = difflib.get_close_matches(str(word), [str(k) for k in known], n=3, cutoff=0.5)
    return f" (closest: {', '.join(near)})" if near else f" (one of {', '.join(sorted(str(k) for k in known))})"


def frames(value, fps: int, bpm: Optional[float], where: str) -> int:
    """A length in frames: 12, "12f", "0.2s" or "1.5b" (beats, with the clip's bpm)."""
    if _num(value):
        n = value
    elif isinstance(value, str) and re.fullmatch(r"\s*\d*\.?\d+\s*[fsb]?\s*", value):
        text = value.strip()
        unit, number = (text[-1], float(text[:-1])) if text[-1] in "fsb" else ("f", float(text))
        if unit == "b" and not bpm:
            raise SheetError(f"{where}: '{value}' counts beats; give the clip a bpm")
        n = number * (fps if unit == "s" else 60.0 * fps / bpm if unit == "b" else 1.0)
    else:
        raise SheetError(f"{where} is a number of frames ({fps} a second), or '0.2s', or '1b' with a bpm; not {value!r}")
    if n < 0 or n > 3600:
        raise SheetError(f"{where}: {value!r} frames is out of range")
    return int(round(n))


def part_groups(name, where) -> tuple[str, ...]:
    """The parts of the body a name stands for."""
    key = str(name).strip().lower().replace(" ", "_")
    key = PART_NAMES.get(key, key)
    if key not in PARTS:
        raise SheetError(f"{where} names a part of the body: {', '.join(PARTS)}; not '{name}'{_closest(key, [*PARTS, *PART_NAMES]) if len(key) > 2 else ''}")
    return PARTS[key]


def part_name(group: str) -> str:
    """What a chart calls a part of the body."""
    return {"root": "go", "height": "body"}.get(group, group)


def part_names(groups) -> list[str]:
    names = list(dict.fromkeys(part_name(g) for g in GROUPS if g in groups))
    for both, (r, l) in (("arms", PARTS["arms"]), ("legs", PARTS["legs"])):
        if r in names and l in names:
            names[names.index(r)] = both
            names.remove(l)
    return names


def read_ease(value, where) -> str:
    """The name of an ease: one of the named ones, or a curve drawn with four numbers, as in CSS."""
    if not value:
        return ""
    if isinstance(value, str):
        m = re.fullmatch(r"\s*(?:cubic-)?bezier\(([^)]*)\)\s*", value, re.I)
        if m:
            try:
                value = [float(x) for x in m.group(1).split(",")]
            except ValueError:
                value = []
    if isinstance(value, (list, tuple)):
        if not _vec(value, 4) or not (0 <= value[0] <= 1 and 0 <= value[2] <= 1) or not all(-1 <= value[k] <= 2 for k in (1, 3)):
            raise SheetError(f"{where}: a drawn ease is [x1, y1, x2, y2] as in CSS cubic-bezier (x from 0 to 1, y from -1 to 2)")
        return "bezier(" + ",".join(f"{float(x):g}" for x in value) + ")"
    from .motion import EASES

    name = str(value).strip().lower()
    if name not in EASES:
        raise SheetError(f"{where}: no ease '{value}'{_closest(name, [e for e in EASES if not e.startswith('bezier')])}; or draw one: [x1, y1, x2, y2] as in CSS cubic-bezier")
    return name


def read_timing(value, fps: int, bpm, where) -> dict[str, Part]:
    """{"l_arm": 3, "body": -2, "r_arm": {"in": 3, "move": "snap"}}: the parts that keep their own time into a pose."""
    if not isinstance(value, dict):
        raise SheetError(f"{where} gives parts their own time: {{\"l_arm\": 4 (frames late), \"body\": -2 (early), \"r_arm\": {{\"in\": 3, \"move\": \"snap\"}}}}")
    out: dict[str, Part] = {}
    for name in sorted(value, key=lambda k: len(PARTS.get(PART_NAMES.get(str(k), str(k)), ())), reverse=True):  # both arms before the right one
        spec, at = value[name], f"{where}.{name}"
        if _num(spec) or isinstance(spec, str) and re.fullmatch(r"\s*-?\d*\.?\d+\s*[fsb]?\s*", spec):
            spec = {"late": spec}
        if not isinstance(spec, dict):
            raise SheetError(f"{at} is frames late (negative: early), or {{\"late\", \"in\", \"move\", \"ease\"}}")
        d = {{"into": "in", "frames": "in", "takes": "in", "offset": "late", "delay": "late"}.get(str(k).lower(), str(k).lower()): v for k, v in spec.items()}
        if "early" in d:
            d["late"] = -frames(d.pop("early"), fps, bpm, f"{at}.early")
        bad = set(d) - {"late", "in", "move", "ease"}
        if bad:
            raise SheetError(f"{at} has no '{sorted(bad)[0]}'; it takes late, in, move and ease")
        late = d.get("late")
        if isinstance(late, str) and late.strip().startswith("-"):
            late = -frames(late.strip()[1:], fps, bpm, f"{at}.late")
        elif isinstance(late, str):
            late = frames(late, fps, bpm, f"{at}.late")
        if late is not None and not _num(late):
            raise SheetError(f"{at}.late is frames after the pose (negative: before it)")
        into = frames(d["in"], fps, bpm, f"{at}.in") if d.get("in") is not None else None
        move = str(d.get("move") or "").strip().lower()
        if move and move not in MOVES:
            raise SheetError(f"{at}: no move '{move}'{_closest(move, MOVES)}")
        part = Part(None if late is None else float(late), None if into is None else max(1, into), move, read_ease(d.get("ease"), f"{at}.ease"))
        for g in part_groups(name, where):
            out[g] = part
    return out


def read_breakdown(value, pose: dict[str, Any], where) -> Optional[frozenset[str]]:
    """The parts that go through a breakdown: the ones it names, or the ones it has something to say about."""
    if value in (None, False, "", []):
        return None
    names = value if isinstance(value, (list, tuple)) else [value] if isinstance(value, str) else None
    if names is not None:
        groups = {g for n in names for g in part_groups(n, f"{where}.breakdown")}
    else:
        groups = {g for k in pose for g in MOVED_BY.get(k, ())}
    if not groups:
        raise SheetError(f"{where}: a breakdown is a pose only some parts go through; say where they go (r_arm, body, go...)")
    return frozenset(groups)


# ---------------------------------------------------------------- one control
@dataclass
class Part:
    """How one part of the body keeps its own time into a pose."""

    late: Optional[float] = None    # frames after the pose is reached (before it, if negative)
    into: Optional[int] = None      # frames it takes to get there
    move: str = ""
    ease: str = ""


@dataclass
class Arm:
    kind: str                       # aim (a direction from the shoulder times reach) or point
    space: str                      # chest, front, world, head, hips, other
    v: K.Vec3                       # Roblox axes
    roll: float = 0.0
    blade: Optional[K.Vec3] = None  # where a held blade points (front space)
    loose: float = 0.4
    path: Any = ""                  # a word, or a direction the hand swings by on its way
    elbow: Optional[K.Vec3] = None
    word: str = ""
    shift: K.Vec3 = (0.0, 0.0, 0.0)  # how far the arm's own root has moved from the shoulder (chest space)


@dataclass
class Leg:
    kind: str                       # plant (a spot on or over the floor) or aim (like an arm)
    v: K.Vec3
    space: str = "front"
    toe: float = 0.0                # degrees, + the character's right
    lift: Optional[float] = None
    stay: bool = False
    word: str = ""


@dataclass
class State:
    """Everything a pose says, with what it left unsaid carried from the pose before."""

    root: list[float] = field(default_factory=lambda: [0.0] * 6)     # right, up, forward, face, flip, roll
    body: dict[str, Any] = field(default_factory=lambda: dict(right=0.0, up=None, forward=0.0, turn=0.0, lean=0.0, tilt=0.0, drop=0.0))
    head: dict[str, Any] = field(default_factory=lambda: dict(turn=0.0, nod=0.0, tilt=0.0, follow=0.0, at=None))
    arm: dict[str, Arm] = field(default_factory=dict)
    leg: dict[str, Leg] = field(default_factory=dict)
    drop: float = 0.0               # what the stance itself lowers the body by
    joints: dict[str, Any] = field(default_factory=dict)
    items: dict[str, Any] = field(default_factory=dict)


@dataclass
class Pose:
    id: str
    into: int
    hold: int
    stop: int
    move: str
    ease: str
    state: State
    hit: list[str]
    marks: list[dict[str, Any]]
    fx: list[Any]
    lead: Optional[float] = None
    why: str = ""
    timing: dict[str, Part] = field(default_factory=dict)
    keys: Optional[frozenset[str]] = None   # a breakdown: the only parts that go through it
    # filled in by layout()
    arrive: int = 0                 # clip frame it is reached on
    leave: int = 0
    p_arrive: int = 0               # the same without the frozen frames
    explicit_ease: bool = False
    p_leave: int = 0

    @property
    def way(self) -> dict[str, Any]:
        return MOVES[self.move]


def read_parts(value) -> str:
    """How much of the body a clip moves: one of COVERS."""
    key = str(value or "all").strip().lower().replace(" ", "_")
    key = {"whole": "all", "full": "all", "everything": "all", "upper_body": "upper", "upperbody": "upper", "torso": "upper", "right_arm": "r_arm", "left_arm": "l_arm"}.get(key, key)
    if key not in COVERS:
        raise SheetError(f"parts is how much of the body the clip moves: {', '.join(f'{k} ({v})' for k, v in COVERS.items())}; not {value!r}")
    return key


@dataclass
class Sheet:
    name: str
    fps: int
    loop: bool
    style: dict[str, Any]
    poses: list[Pose]
    fx: list[Any]
    parts: str = "all"              # how much of the body it moves
    unheard: list[str] = field(default_factory=list)   # poses with something to say to the rest
    close: int = 0                  # frames from the last pose back to the first (loops)
    frames: int = 0                 # clip frames
    p_frames: int = 0               # performance frames (without freezes)
    clock: list[float] = field(default_factory=list)   # clip frame -> performance frame
    frozen: dict[int, tuple[int, int]] = field(default_factory=dict)  # clip frame -> (pose, frames into its freeze)
    direction: Any = None
    events: list[dict[str, Any]] = field(default_factory=list)

    def at(self, ident: str) -> int:
        for i, p in enumerate(self.poses):
            if p.id == ident:
                return i
        raise SheetError(f"no pose '{ident}'{_closest(ident, [p.id for p in self.poses])}")


# ---------------------------------------------------------------- reading controls
def read_style(value) -> dict[str, Any]:
    if value is None or value == "":
        value = "anime"
    over: dict[str, Any] = {}
    if isinstance(value, dict):
        over = dict(value)
        value = over.pop("base", over.pop("name", "anime"))
    key = str(value).strip().lower()
    if key not in STYLES:
        raise SheetError(f"no style '{value}'{_closest(key, STYLES)}")
    style = {k: v for k, v in STYLES[key].items() if k != "say"}
    for k, v in over.items():
        if k not in STYLE_KEYS:
            raise SheetError(f"style has no '{k}'{_closest(k, STYLE_KEYS)}")
        if k == "spring":
            if not _vec(v, 2) or v[0] <= 0 or not 0 < v[1] <= 2:
                raise SheetError("style spring is [wobbles per second, damping 0..1]")
        elif not _num(v) and not isinstance(v, bool):
            raise SheetError(f"style {k} is a number")
        style[k] = v
    style["name"] = key
    return style


def _flip_axes(d: dict, where: str, allowed: set[str]) -> dict[str, float]:
    """{"down": 0.5} as {"up": -0.5} and so on, checked."""
    opposite = {"left": "right", "down": "up", "back": "forward"}
    rename = {"twist": "turn", "x": "right", "y": "up", "z": "forward", "fwd": "forward", "nod_down": "nod", "pitch": "lean",
              "yaw": "turn", "roll": "tilt", "lower": "drop", "crouch": "drop"}
    out = {}
    for k, v in d.items():
        key = str(k).lower()
        sign = 1.0
        if key not in allowed and key in opposite and opposite[key] in allowed:
            key, sign = opposite[key], -1.0
        if key not in allowed:
            key = rename.get(key, key)
        if key not in allowed:
            raise SheetError(f"{where} has no '{k}'{_closest(k, allowed)}")
        if v is None and key == "up":
            out[key] = None
            continue
        if not _num(v):
            raise SheetError(f"{where}.{k} is a number, not {v!r}")
        out[key] = sign * float(v)
    return out


def read_body(spec, where) -> dict[str, Any]:
    out: dict[str, Any] = dict(right=0.0, up=None, forward=0.0, turn=0.0, lean=0.0, tilt=0.0, drop=0.0)
    items = spec if isinstance(spec, list) else [spec]
    for item in items:
        if isinstance(item, str):
            try:
                for k, v in W.body_words(item).items():
                    out[k] = (out[k] or 0.0) + v
            except W.WordError as error:
                raise SheetError(f"{where}: {error}") from None
        elif isinstance(item, dict):
            plain = {k: v for k, v in item.items() if not str(k).startswith("+") and k != "word"}
            extra = {str(k)[1:]: v for k, v in item.items() if str(k).startswith("+")}
            if isinstance(item.get("word"), str):
                for k, v in W.body_words(item["word"]).items():
                    out[k] = (out[k] or 0.0) + v
            keys = {"right", "up", "forward", "turn", "lean", "tilt", "drop"}
            out.update(_flip_axes(plain, where, keys))
            for k, v in _flip_axes(extra, where, keys).items():
                out[k] = (out[k] or 0.0) + v
        else:
            raise SheetError(f"{where} is a word, an object like {{\"turn\": 40, \"lean\": 10}}, or a list of those")
    return out


def read_head(spec, where) -> dict[str, Any]:
    out: dict[str, Any] = dict(turn=0.0, nod=0.0, tilt=0.0, follow=0.0, at=None)
    if _vec(spec):  # a point to look at, from the character's spot
        out["at"] = ruf(spec)
        return out
    for item in spec if isinstance(spec, list) else [spec]:
        if isinstance(item, str):
            try:
                for k, v in W.head_words(item).items():
                    out[k] = out[k] + v
            except W.WordError as error:
                raise SheetError(f"{where}: {error}") from None
        elif isinstance(item, dict):
            d = dict(item)
            point = d.pop("at", d.pop("look_at", None))
            word = d.pop("word", None)
            if word:
                for k, v in W.head_words(word).items():
                    out[k] = out[k] + v
            if point is not None:
                if not _vec(point):
                    raise SheetError(f"{where}.at is the point to look at, [right, up, forward] from the floor")
                out["at"] = ruf(point)
            out.update(_flip_axes({k: v for k, v in d.items()}, where, {"turn", "nod", "tilt", "follow"}))
        else:
            raise SheetError(f"{where} is a word, a point [right, up, forward], or {{\"turn\", \"nod\", \"tilt\"}}")
    return out


ARM_KEYS = {"word", "aim", "at", "reach", "in", "from", "roll", "blade", "path", "loose", "elbow", "shoulder"}
SPACES = {"chest", "front", "world", "head", "hips", "other"}
PATHS = {"", "over", "under", "out", "in", "front", "back", "line"}


def read_arm(spec, side: str, where: str, mirrored: bool = False) -> Arm:
    """One arm. mirrored: the numbers were written for both arms, so their first is out, not right."""
    entry: dict[str, Any] = {}
    given: dict[str, Any] = {}
    word = ""
    for item in spec if isinstance(spec, list) and not _vec(spec) else [spec]:
        if isinstance(item, str):
            word = (word + " " + item).strip()
        elif _vec(item):
            given["aim"] = item
        elif isinstance(item, dict):
            d = {str(k).lower(): v for k, v in item.items()}
            bad = set(d) - ARM_KEYS
            if bad:
                raise SheetError(f"{where} has no '{sorted(bad)[0]}'{_closest(sorted(bad)[0], ARM_KEYS)}")
            if d.get("word"):
                word = (word + " " + str(d.pop("word"))).strip()
            given.update({k: v for k, v in d.items() if v is not None})
        else:
            raise SheetError(f"{where} is a word (vocabulary('arms')), {{\"aim\": [right, up, forward], \"reach\": 1}}, "
                             "{\"at\": [right, up, forward]}, or a list of a word and an object")
    if word:
        try:
            entry = W.arm_words(word)
        except W.WordError as error:
            raise SheetError(f"{where}: {error}") from None
    sign = SIGN[side]

    def out_first(v):
        return (v[0] * sign, v[1], -v[2])

    space = str(given.get("in", given.get("from", entry.get("in", "front")))).lower()
    space = {"ground": "front", "body": "chest", "torso": "chest", "face": "head", "hip": "hips", "other_hand": "other"}.get(space, space)
    if space not in SPACES:
        raise SheetError(f"{where}.in is one of {', '.join(sorted(SPACES))}")
    reach = given.get("reach", entry.get("reach", 1.0))
    if not _num(reach) or not 0.02 <= reach <= 2.5:
        raise SheetError(f"{where}.reach is the arm's length: 0.15 (fist at the shoulder) to 1 (natural) to 1.4 (stretched)")
    for key in ("aim", "at", "blade", "elbow", "shoulder"):
        if key in given and not _vec(given[key]):
            raise SheetError(f"{where}.{key} is [right, up, forward]")
    shift = out_first(entry["shift"]) if "shift" in entry else (0.0, 0.0, 0.0)
    if "aim" in given or "at" in given:
        shift = (0.0, 0.0, 0.0)
    if "shoulder" in given:
        shift = out_first(given["shoulder"]) if mirrored else ruf(given["shoulder"])
        if K.vlen(shift) > 2.5:
            raise SheetError(f"{where}.shoulder moves the arm off its shoulder, at most 2.5 studs")
    if "at" in given:
        kind, v = "point", (out_first(given["at"]) if mirrored else ruf(given["at"]))
    elif "aim" in given:
        kind, v = "aim", (out_first(given["aim"]) if mirrored else ruf(given["aim"]))
        if "in" not in given and "from" not in given:
            space = "front"
    elif "point" in entry:
        kind, v, space = "point", out_first(entry["point"]), "chest"
    elif "aim" in entry:
        kind, v = "aim", out_first(entry["aim"])
    elif given:
        raise SheetError(f"{where}: say where the arm goes: a word, aim or at")
    else:
        raise SheetError(f"{where} is empty")
    if kind == "aim":
        if K.vlen(v) < 1e-6:
            raise SheetError(f"{where}.aim has no direction")
        v = K.vscale(K.vnorm(v), float(reach))
    path = given.get("path", "")
    if _vec(path):
        if K.vlen(path) < 1e-6:
            raise SheetError(f"{where}.path has no direction")
        path = out_first(path) if mirrored else ruf(path)
    else:
        path = str(path).lower()
        if path not in PATHS:
            raise SheetError(f"{where}.path is one of {', '.join(sorted(p for p in PATHS if p))}, or the direction to swing by: [right, up, forward]")
    loose = given.get("loose", entry.get("loose", 0.4))
    roll = given.get("roll", 0.0)
    for label, value in (("loose", loose), ("roll", roll)):
        if not _num(value):
            raise SheetError(f"{where}.{label} is a number")
    blade = ruf(given["blade"]) if "blade" in given else None
    if blade and mirrored:
        blade = out_first(given["blade"])
    elbow = tuple(float(x) for x in given["elbow"]) if "elbow" in given else None
    return Arm(kind, space, v, float(roll), blade, min(1.0, max(0.0, float(loose))), path, elbow, word, shift)


def _uncross(arms: dict[str, Arm]) -> None:
    """Both arms told the same thing, across the body: one lies over the other, not through it."""
    left = arms["l"]
    apart = W.CROSSED.get(left.word.split("*")[0].split(" ")[0]) if left.word else None
    if not apart:
        return
    size = K.vlen(left.v) if left.kind == "aim" else 1.0
    left.v = K.vadd(left.v, (0.0, apart[0] * size, -apart[1] * size))
    if left.kind == "aim":
        left.v = K.vscale(K.vnorm(left.v), size)


LEG_KEYS = {"word", "at", "aim", "reach", "in", "toe", "turn", "lift", "slide", "stay"}


def read_leg(spec, side: str, where: str) -> Leg:
    """One leg: a spot for its foot, a word, or an aim like an arm's."""
    sign = SIGN[side]
    entry: dict[str, Any] = {}
    given: dict[str, Any] = {}
    word = ""
    for item in spec if isinstance(spec, list) and not _vec(spec) and not _vec(spec, 2) else [spec]:
        if isinstance(item, str):
            if item.strip().lower() in ("stay", "planted", "keep"):
                return Leg("plant", (0.0, 0.0, 0.0), stay=True, word="stay")
            word = (word + " " + item).strip()
        elif _vec(item, 2) or _vec(item):
            given["at"] = item
        elif isinstance(item, dict):
            d = {str(k).lower(): v for k, v in item.items()}
            bad = set(d) - LEG_KEYS
            if bad:
                raise SheetError(f"{where} has no '{sorted(bad)[0]}'{_closest(sorted(bad)[0], LEG_KEYS)}")
            if d.get("stay"):
                return Leg("plant", (0.0, 0.0, 0.0), stay=True, word="stay")
            if d.get("word"):
                word = (word + " " + str(d.pop("word"))).strip()
            given.update({k: v for k, v in d.items() if v is not None})
        else:
            raise SheetError(f"{where} is [right, forward] on the floor, a word, 'stay', or {{\"at\" | \"aim\", \"toe\", \"lift\"}}")
    if word:
        try:
            entry = W.leg1_words(word)
        except W.WordError as error:
            raise SheetError(f"{where}: {error}") from None
    return _leg(entry, given, sign, where, word)


def _leg(entry: dict, given: dict, sign: float, where: str, word: str = "") -> Leg:
    toe = given.get("toe", given.get("turn"))
    if toe is None:
        toe = entry.get("toe", 0.0) * sign
    if not _num(toe):
        raise SheetError(f"{where}.toe is degrees, + to the character's right")
    lift = given.get("lift")
    if given.get("slide"):
        lift = 0.0
    if lift is not None and not _num(lift):
        raise SheetError(f"{where}.lift is how high the foot steps, in studs")
    if "at" in given:
        v = given["at"]
        if _vec(v, 2):
            v = (v[0], 0.0, v[1])
        elif not _vec(v):
            raise SheetError(f"{where}.at is [right, forward] on the floor or [right, up, forward]")
        return Leg("plant", ruf(v), toe=float(toe), lift=lift, word=word)
    aim = given.get("aim")
    reach = given.get("reach", entry.get("reach", 1.0))
    if not _num(reach) or not 0.1 <= reach <= 1.6:
        raise SheetError(f"{where}.reach is the leg's length: 0.4 (tucked) to 1 to 1.2 (stretched)")
    if aim is not None:
        if not _vec(aim) or K.vlen(aim) < 1e-6:
            raise SheetError(f"{where}.aim is a direction, [right, up, forward]")
        d = ruf(aim)
    elif "aim" in entry:
        a = entry["aim"]
        d = (a[0] * sign, a[1], -a[2])
    elif "at" in entry:
        o, f = entry["at"]
        return Leg("plant", (o * sign, 0.0, -f), toe=float(toe), lift=lift, word=word)
    else:
        raise SheetError(f"{where}: say where the foot goes: [right, forward], a word or an aim")
    space = str(given.get("in", "front")).lower()
    if space not in ("front", "chest"):
        raise SheetError(f"{where}.in is front or chest")
    return Leg("aim", K.vscale(K.vnorm(d), float(reach)), space=space, toe=float(toe), lift=lift, word=word)


def read_legs(spec, where) -> tuple[dict[str, Leg], float]:
    legs: dict[str, Leg] = {}
    drop = 0.0
    for item in spec if isinstance(spec, list) else [spec]:
        if isinstance(item, str):
            if item.strip().lower() in ("stay", "planted", "keep"):
                legs = {s: Leg("plant", (0.0, 0.0, 0.0), stay=True, word="stay") for s in SIDES}
                continue
            try:
                feet, d = W.leg_words(item)
            except W.WordError as error:
                raise SheetError(f"{where}: {error}") from None
            drop = d
            legs = {s: _leg(feet[s], {}, SIGN[s], where, item) for s in SIDES}
        elif isinstance(item, dict):
            for k, v in item.items():
                key = {"right": "r", "left": "l", "r_foot": "r", "l_foot": "l"}.get(str(k).lower(), str(k).lower())
                if key in SIDES:
                    legs[key] = read_leg(v, key, f"{where}.{k}")
                elif key == "word":
                    feet, d = W.leg_words(str(v))
                    drop = d
                    for s in SIDES:
                        legs.setdefault(s, _leg(feet[s], {}, SIGN[s], where, str(v)))
                elif key == "drop" and _num(v):
                    drop = float(v)
                else:
                    raise SheetError(f"{where} takes a stance word and {{\"r\": foot, \"l\": foot, \"drop\": studs}}, not '{k}'")
        else:
            raise SheetError(f"{where} is a stance word (vocabulary('legs')) or {{\"r\": [right, forward], \"l\": [right, forward]}}")
    return legs, drop


# ---------------------------------------------------------------- repeats and mirrors
_SWAP = {"r_arm": "l_arm", "l_arm": "r_arm", "r_leg": "l_leg", "l_leg": "r_leg", "r_foot": "l_foot", "l_foot": "r_foot"}


def _mirror_text(text: str) -> str:
    def one(m):
        return m.group(1) + ("_l" if m.group(2) == "_r" else "_r") + m.group(3)

    return re.sub(r"(\w)(_[rl])(\*|\b)", one, text)


def _mirror_value(key: str, v):
    if isinstance(v, str):
        return _mirror_text(v)
    if isinstance(v, list):
        if _vec(v) or _vec(v, 2):
            return [-v[0], *v[1:]]
        return [_mirror_value(key, x) for x in v]
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            name = str(k)
            if name in ("r", "l"):
                name = "l" if name == "r" else "r"
            elif name in ("right", "left") and not _num(x):
                name = "left" if name == "right" else "right"
            if name.lstrip("+") in ("turn", "tilt", "right", "left", "toe", "roll", "twist", "x") and _num(x):
                x = -x
            elif name in ("aim", "at", "blade", "elbow", "shoulder", "path") and isinstance(x, (list, tuple)):
                x = [-x[0], *x[1:]] if name != "elbow" else list(x)
            elif name == "word":
                x = _mirror_text(str(x))
            elif isinstance(x, (dict, list)):
                x = _mirror_value(name, x)
            out[name] = x
        return out
    return v


def mirror_pose(pose: dict[str, Any]) -> dict[str, Any]:
    """The same pose done on the other side."""
    out: dict[str, Any] = {}
    for k, v in pose.items():
        key = _SWAP.get(k, k)
        if k in ("face", "roll") and _num(v):
            v = -v
        elif k == "go":
            v = [-v[0], *v[1:]] if isinstance(v, list) else _mirror_value(k, v)
        elif k == "arms":
            v = v  # written outward for both
        elif k == "hit":
            swap = {"r_hand": "l_hand", "l_hand": "r_hand", "r_foot": "l_foot", "l_foot": "r_foot"}
            v = [swap.get(x, x) for x in v] if isinstance(v, list) else swap.get(v, v)
        elif k in ("body", "head", "legs", "r_arm", "l_arm", "r_leg", "l_leg", "r_foot", "l_foot"):
            v = _mirror_value(k, v)
        elif k == "timing" and isinstance(v, dict):
            v = {_other_side(n): x for n, x in v.items()}
        elif k == "breakdown" and isinstance(v, list):
            v = [_other_side(n) for n in v]
        out[key] = v
    return out


def _other_side(name) -> str:
    """The same part of the body on the other side."""
    key = str(name)
    for a, b in (("r_", "l_"), ("right_", "left_")):
        if key.startswith(a):
            return b + key[len(a):]
        if key.startswith(b):
            return a + key[len(b):]
    return key


def quicken(pose: dict[str, Any], k: float) -> None:
    """Scale the parts' own timing with the pose's: k times as many frames, never past where they were."""
    if not isinstance(pose.get("timing"), dict):
        return

    def scaled(v, least):
        return v if not _num(v) else max(least, math.trunc(v * k)) if v > 0 else math.trunc(v * k)

    out = {}
    for name, spec in pose["timing"].items():
        if isinstance(spec, dict):
            out[name] = {a: scaled(b, 1 if a == "in" else 0) if a in ("late", "in", "early") else b for a, b in spec.items()}
        else:
            out[name] = scaled(spec, 0)
    pose["timing"] = out


def _vary(pose: dict[str, Any], rng: random.Random, amount: float) -> dict[str, Any]:
    """A repeat that is not a copy: small changes to the numbers and the timing."""
    out = copy.deepcopy(pose)
    for key in ("r_arm", "l_arm", "body", "head"):
        v = out.get(key)
        if v is None:
            continue
        if key == "body":
            extra = {"+turn": round(rng.uniform(-1, 1) * 14 * amount, 2), "+lean": round(rng.uniform(-1, 1) * 8 * amount, 2)}
            out[key] = [*(v if isinstance(v, list) else [v]), extra]
        elif key == "head":
            continue
        elif isinstance(v, str):
            out[key] = v + f" {'high' if rng.random() > 0.5 else 'low'}*{round(rng.random() * amount, 2)}" \
                         + f" {'in' if rng.random() > 0.5 else 'out'}*{round(rng.random() * amount * 0.6, 2)}"
    for key in ("in", "hold"):
        if _num(out.get(key)) and out[key] > 2:
            out[key] = max(1, round(out[key] * (1 + rng.uniform(-0.35, 0.35) * amount)))
    if "timing" in out:
        quicken(out, 1 - 0.35 * amount)
    return out


def expand(poses: list, where="poses") -> list[dict[str, Any]]:
    """Poses with repeat groups written out: {"repeat": 6, "poses": [...], "mirror": true, "faster": 0.9, "vary": 0.3}."""
    out: list[dict[str, Any]] = []
    for i, p in enumerate(poses):
        if not isinstance(p, dict):
            raise SheetError(f"{where}[{i}] is not a pose object")
        if "repeat" not in p:
            out.append(p)
            continue
        bad = set(p) - GROUP_FIELDS
        if bad:
            raise SheetError(f"{where}[{i}]: a repeat takes {', '.join(sorted(GROUP_FIELDS))}; put '{sorted(bad)[0]}' on the poses inside it")
        n = p["repeat"]
        inner = p.get("poses")
        if not isinstance(n, int) or not 1 <= n <= 64 or not isinstance(inner, list) or not inner:
            raise SheetError(f"{where}[{i}]: repeat is how many times (1 to 64) and poses is what to repeat")
        faster, vary = p.get("faster", 1.0), p.get("vary", 0.0)
        if not _num(faster) or not 0.3 <= faster <= 1.5 or not _num(vary) or not 0 <= vary <= 1:
            raise SheetError(f"{where}[{i}]: faster is 0.3 to 1.5 (each round's frames times this), vary 0 to 1")
        rng = random.Random(f"{p.get('id', '')}{i}")
        inner = expand(inner, f"{where}[{i}].poses")
        for k in range(n):
            for j, q in enumerate(inner):
                q = copy.deepcopy({SYNONYMS.get(a, a): b for a, b in q.items()})
                if p.get("mirror") and k % 2:
                    q = mirror_pose(q)
                if vary and k:
                    q = _vary(q, rng, vary)
                if faster != 1.0:
                    way = MOVES.get(str(q.get("move", "ease")), MOVES["ease"])
                    for key, usual in (("in", way["frames"]), ("hold", 0)):
                        value = q.get(key, usual)
                        if _num(value) and value:
                            q[key] = max(1, round(value * faster ** k))
                    quicken(q, min(1.0, faster ** k))
                q["id"] = f"{q.get('id') or p.get('id') or 'beat'}{k + 1}" if len(inner) == 1 or q.get("id") else f"{p.get('id', 'beat')}{k + 1}_{j + 1}"
                out.append(q)
    return out


# ---------------------------------------------------------------- reading the whole clip
def _go(value, where) -> list[Optional[float]]:
    if _vec(value, 2):
        return [float(value[0]), None, float(value[1])]
    if _vec(value):
        return [float(v) for v in value]
    if _num(value):
        return [None, None, float(value)]
    if isinstance(value, dict):
        d = _flip_axes(value, where, {"right", "up", "forward"})
        return [d.get("right"), d.get("up"), d.get("forward")]
    raise SheetError(f"{where} is where the character has got to: [right, forward], or [right, up, forward], in studs from where it started")


def _hit(value, state: State, where) -> list[str]:
    if value is True:
        for side in SIDES:
            if state.arm.get(side) and state.arm[side].loose == 0.0:
                return [f"{side}_hand"]
        for side in SIDES:
            if state.leg.get(side) and state.leg[side].kind == "aim":
                return [f"{side}_foot"]
        return ["r_hand"]
    if value in (None, False, ""):
        return []
    names = [value] if isinstance(value, str) else value
    out = []
    short = {"right_hand": "r_hand", "left_hand": "l_hand", "right_foot": "r_foot", "left_foot": "l_foot", "right": "r_hand",
             "left": "l_hand", "r_arm": "r_hand", "l_arm": "l_hand", "r_leg": "r_foot", "l_leg": "l_foot"}
    for n in names if isinstance(names, list) else [names]:
        key = str(n).lower().replace(" ", "_")
        if key in ("hands", "both", "both_hands"):
            out += ["r_hand", "l_hand"]
        elif key in ("feet", "both_feet"):
            out += ["r_foot", "l_foot"]
        else:
            key = short.get(key, key)
            if key not in LIMBS and key not in ("body", "head", "item", "weapon"):
                raise SheetError(f"{where} names what lands: {', '.join(LIMBS)}, hands, feet or item; not {n!r}")
            out.append("item" if key == "weapon" else key)
    return out


def _marks(value, where) -> list[dict[str, Any]]:
    out = []
    for m in value if isinstance(value, list) else [value]:
        if isinstance(m, str):
            name, _, text = m.partition(":")
            out.append(dict(name=name.strip(), value=text.strip(), at=0))
        elif isinstance(m, dict) and str(m.get("name", "")).strip():
            at = m.get("at", m.get("offset", 0))
            if not _num(at):
                raise SheetError(f"{where}: a mark's 'at' is frames after the pose")
            value_ = m.get("value", "")
            out.append(dict(name=str(m["name"]), value=value_ if isinstance(value_, str) else f"{value_:g}", at=int(at)))
        else:
            raise SheetError(f"{where}: a mark is 'Name', 'Name:value' or {{\"name\", \"value\", \"at\": frames}}")
        if not out[-1]["name"]:
            raise SheetError(f"{where}: a mark needs a name")
    return out


def start_state() -> State:
    s = State()
    for side in SIDES:
        s.arm[side] = read_arm("loose", side, "arm")
    legs, _ = read_legs("stand", "legs")
    s.leg = legs
    return s


def read(doc: dict[str, Any], puppet, spots: Optional[dict[int, list[float]]] = None) -> Sheet:
    """A clip document as a Sheet laid out in time. Raises SheetError with what to change.
    spots: where the character is on its way through breakdowns that do not say (worked out, and read again)."""
    poses = doc.get("poses")
    if not isinstance(poses, list) or not poses:
        raise SheetError("a clip needs poses: [{\"id\", \"in\", \"hold\", \"body\", \"arms\", \"legs\", ...}, ...]")
    fps = int(doc.get("fps", 60))
    loop = bool(doc.get("loop", False))
    bpm = doc.get("bpm")
    style = read_style(doc.get("style"))
    parts = read_parts(doc.get("parts"))
    unheard: list[str] = []
    poses = expand(poses)
    if len(poses) > 400:
        raise SheetError("more than 400 poses; split the clip")
    out: list[Pose] = []
    state = start_state()
    carried: Optional[list[float]] = None               # the spot a breakdown passed over leaves the character with
    stood = {side: (state.leg[side], list(state.root)) for side in SIDES}   # where each foot was last put down
    seen: set[str] = set()
    for i, raw in enumerate(poses):
        p = {}
        for k, v in raw.items():
            key = SYNONYMS.get(str(k), str(k))
            if key == "legs" and k == "feet" and isinstance(v, str) and v.lower() in ("planted",):
                v = "stay"
            if key not in POSE_FIELDS:
                raise SheetError(f"pose {i} ('{raw.get('id', '?')}') has no field '{k}'{_closest(k, POSE_FIELDS)}")
            p[key] = v
        ident = str(p.get("id") or f"pose{i + 1}")
        where = f"pose '{ident}'"
        if ident in seen:
            raise SheetError(f"two poses are called '{ident}'")
        seen.add(ident)
        move = str(p.get("move", "ease")).strip().lower()
        if move not in MOVES:
            raise SheetError(f"{where}: no move '{move}'{_closest(move, MOVES)}")
        ease = read_ease(p.get("ease"), f"{where}.ease") or MOVES[move]["ease"]
        keys = read_breakdown(p.get("breakdown"), p, where)
        if keys is not None and i == 0:
            raise SheetError(f"{where}: the clip starts here, so it cannot be a breakdown; put it between two poses")
        if keys is not None and i == len(poses) - 1 and not loop:
            raise SheetError(f"{where}: a breakdown is on the way to another pose, so it cannot be the last")
        timing = read_timing(p["timing"], fps, bpm, f"{where}.timing") if p.get("timing") else {}
        into = frames(p.get("in", MOVES[move]["frames"] if i or loop else 0), fps, bpm, f"{where}.in")
        if i and into == 0 and move != "cut":
            raise SheetError(f"{where}.in: 0 frames is a teleport; write move 'cut' if that is meant, or give it 1 or more frames")
        hold = frames(p.get("hold", 0), fps, bpm, f"{where}.hold")
        if "hold" not in p and i == len(poses) - 1 and not loop:
            hold = 12  # let it settle
        s = copy.deepcopy(state)
        if carried is not None:
            s.root, carried = carried, None
        if p.get("like"):  # the body of an earlier pose; where the character is stays its own
            twin = next((q for q in out if q.id == str(p["like"])), None)
            if twin is None:
                raise SheetError(f"{where}.like: no earlier pose '{p['like']}'{_closest(p['like'], [q.id for q in out])}")
            same = copy.deepcopy(twin.state)
            s.body, s.head, s.arm, s.leg, s.drop, s.joints, s.items = same.body, same.head, same.arm, same.leg, same.drop, same.joints, same.items
        # where the character has got to
        if "go" in p:
            for axis, v in enumerate(_go(p["go"], f"{where}.go")):
                if v is not None:
                    s.root[axis] = v
                elif axis == 1:
                    s.root[1] = 0.0
        if "jump" in p:
            if not _num(p["jump"]):
                raise SheetError(f"{where}.jump is how high off the floor, in studs")
            s.root[1] = float(p["jump"])
        for key, axis in (("face", 3), ("flip", 4), ("roll", 5)):
            if key in p:
                if not _num(p[key]):
                    raise SheetError(f"{where}.{key} is degrees")
                s.root[axis] = float(p[key])
        if spots and i in spots:
            carried, s.root = s.root, list(spots[i])
        if "body" in p:
            s.body = read_body(p["body"], f"{where}.body")
        if "head" in p:
            s.head = read_head(p["head"], f"{where}.head")
        if "arms" in p:
            for side in SIDES:
                s.arm[side] = read_arm(p["arms"], side, f"{where}.arms", mirrored=True)
            _uncross(s.arm)
        for side in SIDES:
            if f"{side}_arm" in p:
                s.arm[side] = read_arm(p[f"{side}_arm"], side, f"{where}.{side}_arm")
        if "legs" in p:
            legs, drop = read_legs(p["legs"], f"{where}.legs")
            s.leg.update(legs)
            s.drop = drop
        for side in SIDES:
            for key in (f"{side}_leg", f"{side}_foot"):
                if key in p:
                    s.leg[side] = read_leg(p[key], side, f"{where}.{key}")
                    if "legs" not in p and s.leg[side].kind == "aim":
                        s.drop = min(s.drop, 0.3)
        for side in SIDES:  # a foot that stays keeps its place on the floor while the character moves over it
            leg = s.leg[side]
            if leg.stay:
                before, spot = stood[side]
                if before.kind == "plant":
                    q0, p0 = puppet.root(*spot)
                    q1, p1 = puppet.root(*s.root)
                    local = puppet.unplace(q1, p1, puppet.place(q0, p0, before.v))
                    s.leg[side] = Leg("plant", local, toe=before.toe + spot[3] - s.root[3], lift=0.0, word="stay")
                else:
                    s.leg[side] = copy.deepcopy(before)
            if keys is None or f"{side}_leg" in keys:
                stood[side] = (s.leg[side], list(s.root))
        if "joints" in p:
            joints = p["joints"]
            if not isinstance(joints, dict):
                raise SheetError(f"{where}.joints is {{joint: [x, y, z degrees]}}")
            own = puppet.joints_of()
            for j, e in joints.items():
                if j not in puppet.rig.joints:
                    raise SheetError(f"{where}.joints: this rig has no joint '{j}'{_closest(j, puppet.rig.joints)}")
                if j in own:
                    raise SheetError(f"{where}.joints: '{j}' is part of the body; pose it with body, arms, legs or head")
                if not _vec(e):
                    raise SheetError(f"{where}.joints.{j} is three degrees")
                s.joints[j] = [float(x) for x in e]
        if "items" in p:
            if not isinstance(p["items"], dict):
                raise SheetError(f"{where}.items is {{item joint: {{\"blade\": [right, up, forward]}}}}")
            for j, d in p["items"].items():
                if j not in puppet.rig.joints:
                    raise SheetError(f"{where}.items: this rig has no '{j}'{_closest(j, puppet.rig.joints)}")
                s.items[j] = dict(d) if isinstance(d, dict) else {"blade": d}
        if parts != "all":  # standing where it is, for whatever else moves it
            mute = ("go", "face", "flip", "roll", "jump", "legs", "r_leg", "l_leg", "r_foot", "l_foot") + (() if parts == "upper" else ("body",))
            if any(k in p for k in mute):
                unheard.append(ident)
            s.root, s.drop = [0.0] * 6, 0.0
            s.body = dict(read_body({}, where), **({k: s.body[k] for k in ("turn", "lean", "tilt")} if parts == "upper" else {}))
            s.leg = start_state().leg
        hit = _hit(p.get("hit"), s, f"{where}.hit")
        stop = frames(p["stop"], fps, bpm, f"{where}.stop") if "stop" in p else (int(style["stop"]) if hit else 0)
        marks = _marks(p["marks"], f"{where}.marks") if p.get("marks") else []
        fx = p.get("fx") or []
        lead = p.get("lead")
        if lead is not None and not _num(lead):
            raise SheetError(f"{where}.lead is how many frames the hips arrive before the striking limb")
        out.append(Pose(ident, into, hold, stop, move, ease, s, hit, marks, fx if isinstance(fx, list) else [fx], lead,
                        str(p.get("why", "")), timing, keys, explicit_ease=bool(p.get("ease"))))
        state = s
    sheet = Sheet(str(doc.get("name", "clip")), fps, loop, style, out, list(doc.get("fx") or []), parts, unheard)
    layout(sheet)
    if sheet.frames > 7200:
        raise SheetError("the clip is longer than two minutes at 60 fps; split it")
    from .direction import Direction, compile_events
    sheet.events = compile_events(sheet, puppet.rig, doc)
    if doc.get("direction"):
        sheet.direction = Direction(sheet, puppet, doc["direction"], doc.get("hooks") or {})
    passed = [i for i, pose in enumerate(out) if pose.keys is not None and "root" not in pose.keys]
    if passed and spots is None:
        from .motion import Timing, root_at

        times = Timing(sheet)
        return read(doc, puppet, {i: root_at(times, sheet, out[i].p_arrive) for i in passed})
    return sheet


def layout(sheet: Sheet) -> None:
    """When every pose is reached and left, with and without the freezes, and the clip's clock."""
    t = p = 0
    for i, pose in enumerate(sheet.poses):
        if i:
            t += pose.into
            p += pose.into
        pose.arrive, pose.p_arrive = t, p
        t += pose.stop + pose.hold
        p += pose.hold
        pose.leave, pose.p_leave = t, p
    sheet.close = 0
    if sheet.loop:
        sheet.close = max(1, sheet.poses[0].into)
        t += sheet.close
        p += sheet.close
    sheet.frames, sheet.p_frames = max(2, t + 1), max(2, p + 1)
    clock, frozen, at = [], {}, 0.0
    stops = {pose.arrive: (i, pose.stop) for i, pose in enumerate(sheet.poses) if pose.stop}
    f = 0
    while len(clock) < sheet.frames:
        clock.append(at)
        if f in stops:
            i, n = stops[f]
            for k in range(1, n + 1):
                if len(clock) < sheet.frames:
                    frozen[f + k] = (i, k)
                    clock.append(at)
            f += n
        f += 1
        at += 1.0
    sheet.clock, sheet.frozen = clock[:sheet.frames], frozen
    for i, pose in enumerate(sheet.poses):
        if pose.stop:
            frozen[pose.arrive] = (i, 0)
