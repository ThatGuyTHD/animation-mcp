"""The Animation Plan: the semantic document the AI edits through MCP tools.

Layered representation:
  Level 1 (choreography): beats with roles, strike names, target duration,
           markers - "what happens and when".
  Level 2 (animator controls): poses, fragments, IK directives, foot locks,
           root motion, hit pauses, style + timing parameters - "how it moves".
  Level 3 (solved geometry): produced by an engine from the compiled Program.
           The AI NEVER writes level 3; it only reads critiques/previews of it.

Everything here is plain dataclasses serializable to/from JSON so the plan can
be exposed as an MCP resource and diffed between iterations.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

ROLES = ("idle", "windup", "strike", "contact", "recover", "settle", "custom")
# General-animation aliases: the same timeline mechanics under non-combat names.
# A wave emote's raise is an "anticipation", its wave peak an "action", the held
# gesture a "hold", the arm dropping a "transition". Aliases canonicalize before
# every role-keyed lookup (timing profiles, easing, exaggeration, gates).
ROLE_ALIASES = {"anticipation": "windup", "action": "strike", "hold": "contact",
                "transition": "recover"}

# Animation categories drive category-aware critique gates and export config.
# None = derive automatically (see plan_category).
CATEGORIES = ("combat", "locomotion", "idle", "emote", "dance", "interaction",
              "reaction", "cutscene", "general")

EFFECTORS = ("right_hand", "left_hand", "right_foot", "left_foot")
ARC_SHAPES = ("straight", "arc_up", "arc_down", "arc_left", "arc_right", "arc_out")
ROOT_KINDS = ("lunge", "dash", "step", "hop", "recoil", "drift")
ROOT_MODES = ("visual", "gameplay", "both")


def canonical_role(role: str) -> str:
    """Map alias roles (anticipation/action/hold/transition) onto the canonical
    set every role-keyed table uses (windup/strike/contact/recover)."""
    return ROLE_ALIASES.get(role, role)


@dataclass
class FragmentRef:
    name: str
    weight: float = 1.0


@dataclass
class Beat:
    """One choreographic beat. `t`/`dur` may be None -> resolved from the
    timing profile by role at compile time. A pose is REACHED at the end of
    the beat; the beat's `ease` shapes the approach into that pose."""
    id: str
    role: str = "custom"
    pose: Optional[str] = None
    fragments: list[FragmentRef] = field(default_factory=list)
    t: Optional[float] = None           # absolute start time (s), optional
    dur: Optional[float] = None         # seconds to reach the pose
    hold: float = 0.0                   # seconds to hold after reaching it
    ease: Optional[str] = None          # easing name; default chosen by role/style
    tags: list[str] = field(default_factory=list)   # e.g. ["finisher", "hit:3"]
    note: str = ""


@dataclass
class IKDirective:
    """Drive an effector to a semantic anchor over a span of beats, optionally
    along an arc. The engine captures the start position itself."""
    effector: str
    from_beat: str
    to_beat: str
    anchor: str                          # name from the rig profile anchor table
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    shape: str = "straight"
    bow: float = 0.0
    keep_orientation: bool = False       # keep FK hand/foot rotation


@dataclass
class FootLock:
    foot: str                            # "left" | "right"
    from_beat: str
    to_beat: str


@dataclass
class RootMotionSeg:
    kind: str
    from_beat: str
    to_beat: str
    vector: tuple[float, float, float] = (0.0, 0.0, 0.0)  # studs, character space
    ease: str = "expo_out"
    mode: str = "both"                   # visual / gameplay / both


@dataclass
class HitPause:
    at_beat: str
    frames: int = 3
    decay: float = 0.5                   # 0..1 vibration intensity during pause


@dataclass
class MarkerSpec:
    at_beat: str
    name: str
    value: str = ""
    offset: float = 0.0                  # seconds relative to the beat's end time


@dataclass
class Overlay:
    """A fragment layered over a span of beats (e.g. keep guard up during
    recovery, head tracking, weapon trail pose)."""
    fragment: str
    from_beat: str
    to_beat: str
    weight: float = 1.0


@dataclass
class StyleSpec:
    base: Optional[str] = "anime_shonen"
    overrides: dict[str, float] = field(default_factory=dict)


@dataclass
class Plan:
    name: str = "untitled_move"
    fps: int = 60
    rig: str = "r15_blocky"
    priority: str = "Action"
    loop: bool = False
    category: Optional[str] = None       # None = derive (see plan_category)
    timing_profile: Optional[str] = "snappy_m1"
    style: StyleSpec = field(default_factory=StyleSpec)
    beats: list[Beat] = field(default_factory=list)
    ik: list[IKDirective] = field(default_factory=list)
    foot_locks: list[FootLock] = field(default_factory=list)
    root_motion: list[RootMotionSeg] = field(default_factory=list)
    hit_pauses: list[HitPause] = field(default_factory=list)
    markers: list[MarkerSpec] = field(default_factory=list)
    overlays: list[Overlay] = field(default_factory=list)
    time_scale: float = 1.0              # global multiplier on profile durations
    smooth_root: bool = False            # low-pass the root translation curve
    notes: str = ""

    # ------------------------------------------------------------- helpers
    def beat(self, beat_id: str) -> Beat:
        for b in self.beats:
            if b.id == beat_id:
                return b
        raise KeyError(f"no beat with id '{beat_id}'. Have: {[b.id for b in self.beats]}")

    def beat_index(self, beat_id: str) -> int:
        for i, b in enumerate(self.beats):
            if b.id == beat_id:
                return i
        raise KeyError(f"no beat with id '{beat_id}'")

    def validate(self) -> list[str]:
        from . import easing as E
        ease_names = set(E.names())
        problems: list[str] = []
        if self.category is not None and self.category not in CATEGORIES:
            problems.append(f"unknown category '{self.category}'. Available: {CATEGORIES}")
        seen: set[str] = set()
        for b in self.beats:
            if b.id in seen:
                problems.append(f"duplicate beat id '{b.id}'")
            seen.add(b.id)
            if canonical_role(b.role) not in ROLES:
                problems.append(f"beat '{b.id}': unknown role '{b.role}'. "
                                f"Available: {ROLES + tuple(ROLE_ALIASES)}")
            if b.ease and b.ease.lower() not in ease_names:
                problems.append(f"beat '{b.id}': unknown ease '{b.ease}'. "
                                f"Available: {sorted(ease_names)}")
        for ik in self.ik:
            if ik.effector not in EFFECTORS:
                problems.append(f"ik: unknown effector '{ik.effector}'")
            if ik.shape not in ARC_SHAPES:
                problems.append(f"ik: unknown arc shape '{ik.shape}'")
            for ref in (ik.from_beat, ik.to_beat):
                if ref not in seen:
                    problems.append(f"ik references missing beat '{ref}'")
        for fl in self.foot_locks:
            if fl.foot not in ("left", "right"):
                problems.append(f"foot_lock: foot must be left/right, got '{fl.foot}'")
            for ref in (fl.from_beat, fl.to_beat):
                if ref not in seen:
                    problems.append(f"foot_lock references missing beat '{ref}'")
        for rm in self.root_motion:
            if rm.kind not in ROOT_KINDS:
                problems.append(f"root_motion: unknown kind '{rm.kind}'")
            if rm.mode not in ROOT_MODES:
                problems.append(f"root_motion: unknown mode '{rm.mode}'")
            if rm.ease and rm.ease.lower() not in ease_names:
                problems.append(f"root_motion: unknown ease '{rm.ease}'")
            for ref in (rm.from_beat, rm.to_beat):
                if ref not in seen:
                    problems.append(f"root_motion references missing beat '{ref}'")
        for hp in self.hit_pauses:
            if hp.at_beat not in seen:
                problems.append(f"hit_pause references missing beat '{hp.at_beat}'")
        for m in self.markers:
            if m.at_beat not in seen:
                problems.append(f"marker '{m.name}' references missing beat '{m.at_beat}'")
        for ov in self.overlays:
            for ref in (ov.from_beat, ov.to_beat):
                if ref not in seen:
                    problems.append(f"overlay references missing beat '{ref}'")
        return problems

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Plan":
        d = copy.deepcopy(d)
        d["style"] = StyleSpec(**d.get("style", {}))
        d["beats"] = [
            Beat(**{**b, "fragments": [FragmentRef(**f) for f in b.get("fragments", [])]})
            for b in d.get("beats", [])
        ]
        d["ik"] = [IKDirective(**{**i, "offset": tuple(i.get("offset", (0, 0, 0)))}) for i in d.get("ik", [])]
        d["foot_locks"] = [FootLock(**f) for f in d.get("foot_locks", [])]
        d["root_motion"] = [RootMotionSeg(**{**r, "vector": tuple(r.get("vector", (0, 0, 0)))}) for r in d.get("root_motion", [])]
        d["hit_pauses"] = [HitPause(**h) for h in d.get("hit_pauses", [])]
        d["markers"] = [MarkerSpec(**m) for m in d.get("markers", [])]
        d["overlays"] = [Overlay(**o) for o in d.get("overlays", [])]
        return Plan(**d)


def plan_category(plan: "Plan") -> str:
    """The plan's animation category: the explicit field wins, otherwise derive
    from structure. Hit markers -> combat; looping Movement track -> locomotion;
    looping Idle track -> idle; everything else -> general. Critique gates and
    export use this to judge each animation by its own rules (treadmill feet are
    correct on locomotion, low speed contrast is correct on an idle, ...)."""
    if plan.category:
        return plan.category
    if any(m.name == "Hit" for m in plan.markers):
        return "combat"
    if plan.loop and plan.priority == "Movement":
        return "locomotion"
    if plan.loop and plan.priority in ("Idle", "Core"):
        return "idle"
    if plan.loop and plan.priority in ("Action", "Action2", "Action3", "Action4"):
        # a looping action-tier track is a looping emote/dance, not combat -
        # Beat markers (dance downbeats) disambiguate
        return "dance" if any(m.name == "Beat" for m in plan.markers) else "emote"
    return "general"


# ------------------------------------------------------------------ Program
# Compiled, engine-agnostic form. Frames are absolute ints at plan fps.

@dataclass
class FKKey:
    joint: str
    frame: int
    quat: tuple[float, float, float, float]
    ease: str = "cubic_in_out"           # easing INTO this key from previous
    overshoot: float = 0.35
    pos: Optional[tuple[float, float, float]] = None   # Root joint only (studs)


@dataclass
class IKTask:
    chain: str                           # arm_l / arm_r / leg_l / leg_r
    start: int
    end: int
    target: tuple[float, float, float]   # character-space end target
    shape: str = "straight"
    bow: float = 0.0
    ease: str = "cubic_out"
    overshoot: float = 0.35
    keep_orientation: bool = False


@dataclass
class LockTask:
    chain: str                           # leg_l / leg_r
    start: int
    end: int


@dataclass
class ResolvedMarker:
    frame: int
    name: str
    value: str = ""


@dataclass
class Program:
    fps: int = 60
    frames: int = 60                     # exclusive end (length)
    rig: str = "r15_blocky"
    loop: bool = False
    priority: str = "Action"
    name: str = "untitled"
    fk_keys: list[FKKey] = field(default_factory=list)
    ik_tasks: list[IKTask] = field(default_factory=list)
    locks: list[LockTask] = field(default_factory=list)
    markers: list[ResolvedMarker] = field(default_factory=list)
    gameplay_root: list[tuple[int, tuple[float, float, float]]] = field(default_factory=list)
    beat_frames: dict[str, int] = field(default_factory=dict)  # beat id -> pose frame
    beat_meta: dict[str, dict[str, Any]] = field(default_factory=dict)
    hits: list[dict[str, Any]] = field(default_factory=list)   # {frame, effector, index}
    pauses: list[tuple[int, int]] = field(default_factory=list)  # hit-pause frame spans
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Program":
        d = copy.deepcopy(d)
        d["fk_keys"] = [FKKey(**{**k, "quat": tuple(k["quat"]) if k["quat"] is not None else None,
                                 "pos": tuple(k["pos"]) if k.get("pos") else None})
                        for k in d.get("fk_keys", [])]
        d["ik_tasks"] = [IKTask(**{**k, "target": tuple(k["target"])}) for k in d.get("ik_tasks", [])]
        d["locks"] = [LockTask(**k) for k in d.get("locks", [])]
        d["markers"] = [ResolvedMarker(**m) for m in d.get("markers", [])]
        d["gameplay_root"] = [(f, tuple(p)) for f, p in d.get("gameplay_root", [])]
        return Program(**d)


@dataclass
class BakeResult:
    """Level 3: solved geometry sampled every frame. Produced by engines."""
    fps: int
    frames: int
    joints: list[str]
    local_quats: dict[str, list[tuple[float, float, float, float]]]
    root_pos: list[tuple[float, float, float]]            # Root joint translation
    world_pos: dict[str, list[tuple[float, float, float]]]  # joint pivot world positions
    engine: str = "fallback"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "BakeResult":
        return BakeResult(
            fps=d["fps"], frames=d["frames"], joints=list(d["joints"]),
            local_quats={j: [tuple(q) for q in qs] for j, qs in d["local_quats"].items()},
            root_pos=[tuple(p) for p in d["root_pos"]],
            world_pos={j: [tuple(p) for p in ps] for j, ps in d["world_pos"].items()},
            engine=d.get("engine", "unknown"),
        )
