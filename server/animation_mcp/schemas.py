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
import math
import re
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

ROLES = ("idle", "windup", "strike", "contact", "recover", "settle", "custom")
EFFECTORS = ("right_hand", "left_hand", "right_foot", "left_foot")
ARC_SHAPES = ("straight", "arc_up", "arc_down", "arc_left", "arc_right", "arc_out")
ROOT_KINDS = ("lunge", "dash", "step", "hop", "recoil", "drift")
ROOT_MODES = ("visual", "gameplay", "both")



class NotFound(ValueError, KeyError):
    """A name that does not exist (beat, rig, pose, anchor...). A ValueError for
    callers and MCP clients, and still a KeyError for code that catches lookups."""

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else ""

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
    t: Optional[float] = None  # absolute start time (s), optional
    dur: Optional[float] = None  # seconds to reach the pose
    hold: float = 0.0  # seconds to hold after reaching it
    ease: Optional[str] = None  # easing name; default chosen by role/style
    tags: list[str] = field(default_factory=list)  # e.g. ["finisher", "hit:3"]
    note: str = ""
    joints: dict[str, list[float]] = field(default_factory=dict)
    joint_quaternions: dict[str, list[float]] = field(default_factory=dict)
    root_offset: Optional[list[float]] = None
    # Pose by intent (see body_pose.py): hand/foot targets, look-at, pelvis and
    # spine turn/lean/tilt. Solved into joint rotations at compile time.
    body: dict[str, Any] = field(default_factory=dict)
    # "pose": this beat keys every joint (unnamed controls hold); "channels": it keys only the
    # controls it names and the rest keep moving through it. None follows Plan.keying.
    keying: Optional[str] = None


@dataclass
class IKDirective:
    """Drive an effector to a semantic anchor over a span of beats, optionally
    along an arc. The engine captures the start position itself."""

    effector: str
    from_beat: str
    to_beat: str
    anchor: str  # name from the rig profile anchor table
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    shape: str = "straight"
    bow: float = 0.0
    keep_orientation: bool = False  # keep FK hand/foot rotation


@dataclass
class FootLock:
    foot: str  # "left" | "right"
    from_beat: str
    to_beat: str
    fade_in: float = 0.0  # seconds; acquisition ends at the captured anchor pose
    fade_out: float = 0.0
    anchor: Optional[tuple[float, float, float]] = None  # canonical world contact point
    effector_offset: Optional[tuple[float, float, float]] = None
    orientation: str = "auto"  # auto = flat articulated foot, free rigid R6 leg
    contact_point: str = "sole"  # sole / support (lowest measured face, edge or corner)
    ground_y: Optional[float] = None  # explicitly project the contact anchor to this surface
    root_adjustment: str = "none"  # none / vertical / translate / pose (last two are rigid)
    max_root_adjustment: float = 0.5
    swing_clearance: float = 0.01  # Additional free-leg margin for pose root fitting.
    tolerance: float = 0.02
    root_smooth_seconds: float = 0.08  # Pose-mode correction regularization; zero disables it.
    fade_placement: str = "inside"  # outside: named span is fully planted; fades use adjacent frames.


@dataclass
class RootMotionSeg:
    kind: str
    from_beat: str
    to_beat: str
    vector: tuple[float, float, float] = (0.0, 0.0, 0.0)  # canonical world displacement
    ease: str = "expo_out"
    mode: str = "both"  # visual / gameplay / both


@dataclass
class HitPause:
    at_beat: str
    frames: int = 3
    decay: float = 0.5  # 0..1 vibration intensity during pause


@dataclass
class MarkerSpec:
    at_beat: str
    name: str
    value: str = ""
    offset: float = 0.0  # seconds relative to the beat's end time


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
    base: Optional[str] = None
    overrides: dict[str, float] = field(default_factory=dict)


@dataclass
class Plan:
    name: str = "untitled_move"
    fps: int = 60
    rig: str = "r15_blocky"
    priority: str = "Action"
    loop: bool = False
    timing_profile: Optional[str] = None
    style: StyleSpec = field(default_factory=StyleSpec)
    beats: list[Beat] = field(default_factory=list)
    ik: list[IKDirective] = field(default_factory=list)
    foot_locks: list[FootLock] = field(default_factory=list)
    root_motion: list[RootMotionSeg] = field(default_factory=list)
    hit_pauses: list[HitPause] = field(default_factory=list)
    markers: list[MarkerSpec] = field(default_factory=list)
    overlays: list[Overlay] = field(default_factory=list)
    time_scale: float = 1.0  # global multiplier on profile durations
    smooth_root: bool = False  # low-pass the root translation curve
    notes: str = ""
    intent: str = "general"  # combat heuristics are opt-in
    export_target: str = "roblox_game"  # marketplace_emote has extra rules
    objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    constraints: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    gameplay_root_keys: list[dict[str, Any]] = field(default_factory=list)
    # Seconds already present in dense samples; annotation only, no time expansion.
    baked_hit_pauses: list[dict[str, float]] = field(default_factory=list)
    # Ordered sparse additive/replacement layers before IK/contacts, editable by id.
    pose_layers: list[dict[str, Any]] = field(default_factory=list)
    # Secondary motion settings (see polish.py): overlap/follow-through springs
    # and breathing, simulated on the solved performance before contacts.
    polish: dict[str, Any] = field(default_factory=dict)
    # Game context from a scene (set_scene_context; see scene_context.py): the scene, its
    # revision, this clip's actor, start and floor, and blob hashes of the root track, clock
    # and pin targets. Part of source_hash, so a solve that uses it is reproducible.
    context: dict[str, Any] = field(default_factory=dict)
    # Authored span tags [{tag, from_beat, to_beat} | {tag, start, end}] (see span_tags.py).
    span_tags: list[dict[str, Any]] = field(default_factory=list)
    # Feet planted on the game's floor while the game moves the root (see world_feet.py).
    world_plants: list[dict[str, Any]] = field(default_factory=list)
    # How body beats key: "pose" (every joint at every body beat) or "channels" (only what a
    # beat names; see channels.py). Beats may override it.
    keying: str = "pose"
    # Stepped spans [{from_beat, to_beat, drawings_per_second, channels?}]: held drawings, the way
    # anime is timed (12 per second = on 2s at 24 fps). See channels.py.
    steps: list[dict[str, Any]] = field(default_factory=list)
    # Solver automation the author refuses: {"refuse": [kind or adjustment id], "literal": bool}.
    automation: dict[str, Any] = field(default_factory=dict)
    # A clip written as a timing chart of poses (the animate tool; see stage/sheet.py): {style, poses,
    # fx, ...}. Beats and the fields above are then unused.
    sheet: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------- helpers
    def beat(self, beat_id: str) -> Beat:
        for b in self.beats:
            if b.id == beat_id:
                return b
        raise NotFound(f"no beat with id '{beat_id}'. Have: {[b.id for b in self.beats]}")

    def beat_index(self, beat_id: str) -> int:
        for i, b in enumerate(self.beats):
            if b.id == beat_id:
                return i
        raise NotFound(f"no beat with id '{beat_id}'")

    def validate(self) -> list[str]:
        from . import easing as E

        ease_names = set(E.names())
        problems: list[str] = []
        if (
            not self.name
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", self.name)
            or self.name.endswith(".")
        ):
            problems.append(
                "name must be a safe file name: letters, numbers, underscore, hyphen or dot"
            )
        if type(self.fps) is not int or not 1 <= self.fps <= 240:
            problems.append("fps must be an integer from 1 to 240")
        if not math.isfinite(self.time_scale) or self.time_scale <= 0:
            problems.append("time_scale must be finite and positive")
        if self.export_target not in ("roblox_game", "marketplace_emote", "generic"):
            problems.append("unknown export_target")

        def vector(v, count):
            return (
                isinstance(v, (tuple, list))
                and len(v) == count
                and all(isinstance(x, (float, int)) and math.isfinite(x) for x in v)
            )

        seen: set[str] = set()
        for span in self.baked_hit_pauses:
            if (not isinstance(span, dict) or set(span) != {"start", "end"}
                    or not all(isinstance(span[k], (int, float)) and math.isfinite(span[k])
                               for k in ("start", "end"))
                    or not 0 <= span["start"] <= span["end"]):
                problems.append("baked_hit_pauses need finite nonnegative start/end seconds")
        root_times=[]
        for key in self.gameplay_root_keys:
            t=key.get("time")
            if not isinstance(t,(int,float)) or not math.isfinite(t) or t<0 or not vector(key.get("position"),3):
                problems.append("gameplay_root_keys need nonnegative finite times and 3D positions")
            root_times.append(t)
        if len(set(root_times)) != len(root_times):
            problems.append("gameplay_root_keys contain duplicate times")
        for b in self.beats:
            if b.id in seen:
                problems.append(f"duplicate beat id '{b.id}'")
            seen.add(b.id)
            if not b.id:
                problems.append("beat id must not be empty")
            for label, value in (("t", b.t), ("dur", b.dur), ("hold", b.hold)):
                if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)
                                          or not math.isfinite(value) or value < 0):
                    problems.append(f"beat '{b.id}': {label} must be a finite, nonnegative number of seconds")
            if not isinstance(b.joints, dict) or not isinstance(b.joint_quaternions, dict):
                problems.append(f"beat '{b.id}': joints and joint_quaternions map joint names to values")
                continue
            for j, e in b.joints.items():
                if not vector(e, 3):
                    problems.append(
                        f"beat '{b.id}' joint '{j}': expected three finite Euler degrees"
                    )
            for j, q in b.joint_quaternions.items():
                if not vector(q, 4) or sum(x * x for x in q) < 1e-12:
                    problems.append(
                        f"beat '{b.id}' joint '{j}': expected nonzero finite xyzw quaternion"
                    )
                if j in b.joints:
                    problems.append(
                        f"beat '{b.id}' joint '{j}': provide Euler or quaternion, not both"
                    )
            if b.root_offset is not None and not vector(b.root_offset, 3):
                problems.append(f"beat '{b.id}': invalid root_offset")
            if b.body:
                from .body_pose import validate_body

                problems.extend(f"beat '{b.id}': {p}" for p in validate_body(b.body, partial=b.pose is not None))
                if b.root_offset is not None and "offset" in (b.body.get("pelvis") or {}):
                    problems.append(
                        f"beat '{b.id}': use either root_offset or body.pelvis.offset, not both"
                    )
            if b.role not in ROLES:
                problems.append(f"beat '{b.id}': unknown role '{b.role}'; roles are {list(ROLES)}")
            if b.ease and b.ease.lower() not in ease_names:
                problems.append(
                    f"beat '{b.id}': unknown ease '{b.ease}'. Available: {sorted(ease_names)}"
                )
        for ik in self.ik:
            if not vector(ik.offset, 3):
                problems.append("ik: offset must be three finite numbers")
            if ik.shape not in ARC_SHAPES:
                problems.append(f"ik: unknown arc shape '{ik.shape}'")
            for ref in (ik.from_beat, ik.to_beat):
                if ref not in seen:
                    problems.append(f"ik references missing beat '{ref}'")
        for fl in self.foot_locks:
            if fl.foot not in ("left", "right"):
                problems.append(f"foot_lock: foot must be left/right, got '{fl.foot}'")
            if fl.fade_placement not in ('inside','outside'):
                problems.append('foot_lock: fade_placement must be inside or outside')
            for ref in (fl.from_beat, fl.to_beat):
                if ref not in seen:
                    problems.append(f"foot_lock references missing beat '{ref}'")
            for key in ("fade_in", "fade_out", "max_root_adjustment", "swing_clearance", "tolerance", "root_smooth_seconds"):
                value = getattr(fl, key)
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    problems.append(f"foot_lock: {key} must be finite nonnegative seconds/studs")
            if fl.tolerance == 0:
                problems.append("foot_lock: tolerance must be positive")
            if type(fl.root_smooth_seconds) in (int,float) and fl.root_smooth_seconds > .5:
                problems.append("foot_lock: root_smooth_seconds must be between 0 and 0.5")
            for key in ("anchor", "effector_offset"):
                value = getattr(fl, key)
                if value is not None and not vector(value, 3):
                    problems.append(f"foot_lock: {key} must contain three finite numbers")
            if fl.ground_y is not None and (type(fl.ground_y) not in (int, float) or not math.isfinite(fl.ground_y)):
                problems.append("foot_lock: ground_y must be finite")
            if fl.orientation not in ("auto", "flat", "preserve", "free"):
                problems.append("foot_lock: orientation must be auto, flat, preserve or free")
            if fl.contact_point not in ('sole','support'):
                problems.append('foot_lock: contact_point must be sole or support')
            if fl.root_adjustment not in ("none", "vertical", "translate", "pose"):
                problems.append("foot_lock: root_adjustment must be none, vertical, translate or pose")
        for rm in self.root_motion:
            if not vector(rm.vector, 3):
                problems.append("root_motion: vector must contain three finite values")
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
            if type(hp.frames) is not int or hp.frames < 0:
                problems.append("hit pause frames must be a nonnegative integer")
            if hp.at_beat not in seen:
                problems.append(f"hit_pause references missing beat '{hp.at_beat}'")
        for m in self.markers:
            if not math.isfinite(m.offset):
                problems.append("marker offset must be finite")
            if m.at_beat not in seen:
                problems.append(f"marker '{m.name}' references missing beat '{m.at_beat}'")
        for ov in self.overlays:
            for ref in (ov.from_beat, ov.to_beat):
                if ref not in seen:
                    problems.append(f"overlay references missing beat '{ref}'")
        for c in self.constraints:
            if 'preserve_bend' in c and type(c['preserve_bend']) is not bool:
                problems.append('constraint preserve_bend must be a boolean')
            if "quaternion" in c and (
                not vector(c["quaternion"], 4) or sum(v * v for v in c["quaternion"]) < 1e-12
            ):
                problems.append("constraint has an invalid quaternion")
            if c.get("kind", "grip") not in ("grip", "position", "clearance", "root_position", "aim"):
                problems.append(f"unknown constraint kind: {c.get('kind')}")
            for ref in (c.get("from_beat"), c.get("to_beat")):
                if ref not in seen:
                    problems.append(f"constraint references missing beat '{ref}'")
            if c.get('blend_space','joint') not in ('joint','effector'):
                problems.append('Contact blend_space must be joint or effector')
            for key in ("offset", "effector_offset", "pole", "approach_offset", "aim_axis", "up_axis"):
                if key in c and not vector(c[key], 3):
                    problems.append(f"constraint '{c.get('id')}': invalid {key}")
            for key in ("tolerance", "orientation_tolerance_deg", "weight", "priority", "min_y", "fade_in", "fade_out", "max_root_adjustment", "max_angle_deg"):
                if key in c and (not isinstance(c[key], (int, float)) or not math.isfinite(c[key])):
                    problems.append(f"constraint '{c.get('id')}': invalid {key}")
            if not 0 <= c.get("weight", 1) <= 1 or c.get("tolerance", 0.02) <= 0:
                problems.append("constraint weight must be 0..1 and tolerance positive")
            if c.get('orientation_tolerance_deg', 2) <= 0:
                problems.append('Constraint orientation_tolerance_deg must be positive degrees')
            if c.get('fade_in',0)<0 or c.get('fade_out',0)<0:
                problems.append('Contact fades must be nonnegative seconds')
            if c.get('max_root_adjustment',.5)<0:
                problems.append('Constraint max_root_adjustment must be nonnegative studs')
        if self.polish:
            from .polish import validate_polish

            problems.extend(validate_polish(self.polish))
        if self.context:
            from .scene_context import validate_context

            problems.extend(validate_context(self.context))
        if self.span_tags:
            from .span_tags import validate_span_tags

            problems.extend(validate_span_tags(self.span_tags, seen))
        if self.world_plants:
            from .world_feet import validate_world_plants

            problems.extend(validate_world_plants(self.world_plants, seen, bool(self.context)))
        if self.keying not in ("pose", "channels"):
            problems.append("keying must be 'pose' (every body beat keys the whole body) or 'channels' "
                            "(a beat keys only the controls it names)")
        for b in self.beats:
            if b.keying not in (None, "pose", "channels"):
                problems.append(f"beat '{b.id}': keying must be 'pose' or 'channels'")
        if self.steps or self.automation:
            from .channels import validate_automation, validate_steps

            problems.extend(validate_steps(self.steps, [b.id for b in self.beats], self.fps))
            problems.extend(validate_automation(self.automation))
        for name, obj in self.objects.items():
            from .object_tracks import validate_position_offsets
            try:
                validate_position_offsets(obj.get('position_offsets',[]))
            except ValueError as exc:
                problems.append(f"object '{name}': {exc}")
            if not vector(obj.get("position", [0, 0, 0]), 3) or not vector(
                obj.get("quaternion", [0, 0, 0, 1]), 4
            ):
                problems.append(f"object '{name}': invalid static transform")
            if sum(v * v for v in obj.get("quaternion", [0, 0, 0, 1])) < 1e-12:
                problems.append(f"object '{name}': zero quaternion")
            for key in obj.get("keys", []):
                if (
                    type(key.get("time")) not in (int, float)
                    or not math.isfinite(key["time"])
                    or key["time"] < 0
                ):
                    problems.append(f"object '{name}': invalid key time")
                if not vector(key.get("position", [0, 0, 0]), 3):
                    problems.append(f"object '{name}': invalid position")
                q = key.get("quaternion", [0, 0, 0, 1])
                if not vector(q, 4) or sum(v * v for v in q) < 1e-12:
                    problems.append(f"object '{name}': invalid quaternion")
                if not isinstance(key.get('ease','linear'),str) or key.get('ease','linear') not in ease_names:
                    problems.append(f"object '{name}': unknown key ease")
                if (type(key.get('overshoot',.35)) not in (int,float)
                        or not math.isfinite(key.get('overshoot',.35)) or not 0<=key.get('overshoot',.35)<=2):
                    problems.append(f"object '{name}': key overshoot must be finite and between 0 and 2")
            key_times = [k.get("time") for k in obj.get("keys", [])]
            if len(set(key_times)) != len(key_times):
                problems.append(f"object '{name}': duplicate key times")
        return problems

    def to_dict(self) -> dict[str, Any]:
        # Fields added after the first release are left out at their defaults, so code from before
        # them reads the plan and existing plans serialise (and hash) exactly as they did.
        out = {k: v for k, v in asdict(self).items()
               if v or k not in ("context", "span_tags", "world_plants", "steps", "automation", "sheet")}
        if out.get("keying") == "pose":
            del out["keying"]
        for beat in out.get("beats", []):
            if beat.get("keying") is None:
                beat.pop("keying", None)
        return out

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Plan":
        d = copy.deepcopy(d)
        d["style"] = StyleSpec(**d.get("style", {}))
        d["beats"] = [
            Beat(**{**b, "fragments": [FragmentRef(**f) for f in b.get("fragments", [])]})
            for b in d.get("beats", [])
        ]
        d["ik"] = [
            IKDirective(**{**i, "offset": tuple(i.get("offset", (0, 0, 0)))})
            for i in d.get("ik", [])
        ]
        d["foot_locks"] = [FootLock(**f) for f in d.get("foot_locks", [])]
        d["root_motion"] = [
            RootMotionSeg(**{**r, "vector": tuple(r.get("vector", (0, 0, 0)))})
            for r in d.get("root_motion", [])
        ]
        d["hit_pauses"] = [HitPause(**h) for h in d.get("hit_pauses", [])]
        d["markers"] = [MarkerSpec(**m) for m in d.get("markers", [])]
        d["overlays"] = [Overlay(**o) for o in d.get("overlays", [])]
        return Plan(**d)


# ------------------------------------------------------------------ Program
# Compiled, engine-agnostic form. Frames are absolute ints at plan fps.


@dataclass
class FKKey:
    joint: str
    frame: int
    quat: tuple[float, float, float, float]
    ease: str = "cubic_in_out"  # easing INTO this key from previous
    overshoot: float = 0.35
    pos: Optional[tuple[float, float, float]] = None  # studs: the root's offset, or a joint's slide in its parent
    tangent: Optional[tuple[float, float, float]] = None  # fixed spline tangent (a retimed span's ends)


@dataclass
class IKTask:
    chain: str  # arm_l / arm_r / leg_l / leg_r
    start: int
    end: int
    target: tuple[float, float, float]  # character-space end target
    shape: str = "straight"
    bow: float = 0.0
    ease: str = "cubic_out"
    overshoot: float = 0.35
    keep_orientation: bool = False


@dataclass
class LockTask:
    chain: str  # leg_l / leg_r
    start: int
    end: int
    fade_in: float = 0.0
    fade_out: float = 0.0
    anchor: Optional[tuple[float, float, float]] = None
    effector_offset: Optional[tuple[float, float, float]] = None
    orientation: str = "auto"
    contact_point: str = "sole"
    ground_y: Optional[float] = None
    root_adjustment: str = "none"
    max_root_adjustment: float = 0.5
    swing_clearance: float = 0.01
    tolerance: float = 0.02
    root_smooth_seconds: float = 0.08


@dataclass
class ResolvedMarker:
    frame: int
    name: str
    value: str = ""


@dataclass
class Program:
    fps: int = 60
    frames: int = 60  # exclusive end (length)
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
    hits: list[dict[str, Any]] = field(default_factory=list)  # {frame, effector, index}
    pauses: list[tuple[int, int]] = field(default_factory=list)  # hit-pause frame spans
    warnings: list[str] = field(default_factory=list)
    objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    constraints: list[dict[str, Any]] = field(default_factory=list)

    # Compiled offset FK channels; never mixed into the base keys used by IK
    # to locate the original acquisition, hold and release intervals.
    pose_layers: list[dict[str, Any]] = field(default_factory=list)
    # Secondary-motion settings applied after FK sampling and before contacts.
    polish: dict[str, Any] = field(default_factory=dict)
    # Per-beat body-control solve reports (targets reached, limits).
    body: list[dict[str, Any]] = field(default_factory=list)
    # Automatic foot locks for body-control plants: {control, beat, through, frames}.
    plants: list[dict[str, Any]] = field(default_factory=list)
    # Automatic steps between plants: {control, from_beat, to_beat, frames, lift, distance}.
    steps: list[dict[str, Any]] = field(default_factory=list)
    # Game context resolved per clip frame: captured root CFrames, pin targets, floor, HRP offset.
    context: dict[str, Any] = field(default_factory=dict)
    # Span tags as inclusive frame spans {tag: [[start, end], ...]}, authored and derived.
    tags: dict[str, list[list[int]]] = field(default_factory=dict)
    # World-space plants resolved to frames.
    world_plants: list[dict[str, Any]] = field(default_factory=list)
    # Limb paths between keys (limb_paths): {joint, control, start, end, via_quat, path, beat}.
    routes: list[dict[str, Any]] = field(default_factory=list)
    # Per-channel keys for the dope sheet: {control, frame, beat, source, ease, value, offset_frames?}.
    channel_keys: list[dict[str, Any]] = field(default_factory=list)
    # Stepped spans in frames (channels.resolve_steps): held drawings applied to the final pose.
    stepped: list[dict[str, Any]] = field(default_factory=list)
    # offset_keeps "pose" retimes (compiler._warp_channels): per joint, its keys before the retime and the
    # time maps applied, so live polish is simulated on the original motion and retimed with the channel.
    polish_warps: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The clip document of a pose chart (stage/bridge.py); the engine performs it instead of fk_keys.
    sheet: dict[str, Any] = field(default_factory=dict)

    def swings(self, control: str) -> list[tuple[int, int]]:
        """Frame spans where an automatic step lifts this foot (exclusive ends)."""
        return [tuple(s["frames"]) for s in self.steps
                if s["control"] == control and s.get("lift", 0) > 0 and "note" not in s]

    def slides(self, control: str) -> list[tuple[int, int]]:
        """Frame spans where a straight (R6) leg deliberately slides to a new spot."""
        return [tuple(s["frames"]) for s in self.steps if s["control"] == control and s.get("slide")]

    def to_dict(self) -> dict[str, Any]:
        # The game-context fields are left out while empty, so code from before them reads the program.
        out = {k: v for k, v in asdict(self).items()
               if v or k not in ("context", "tags", "world_plants", "routes", "channel_keys", "stepped",
                                 "polish_warps", "sheet")}
        for key in out.get("fk_keys", []):
            if key.get("tangent") is None:
                key.pop("tangent", None)
        return out

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Program":
        d = copy.deepcopy(d)
        d["fk_keys"] = [
            FKKey(
                **{
                    **k,
                    "quat": tuple(k["quat"]) if k["quat"] is not None else None,
                    "pos": tuple(k["pos"]) if k.get("pos") else None,
                    "tangent": tuple(k["tangent"]) if k.get("tangent") else None,
                }
            )
            for k in d.get("fk_keys", [])
        ]
        d["ik_tasks"] = [
            IKTask(**{**k, "target": tuple(k["target"])}) for k in d.get("ik_tasks", [])
        ]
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
    root_pos: list[tuple[float, float, float]]  # Root joint translation
    world_pos: dict[str, list[tuple[float, float, float]]]  # joint pivot world positions
    engine: str = "fallback"
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    # How far each joint slides in its parent, per frame (R6 limbs made with the stage); joints that
    # only turn are absent.
    local_pos: dict[str, list[tuple[float, float, float]]] = field(default_factory=dict)

    def pose(self, frame: int):
        """One frame's local rotations (and slides), as geometry.world_transforms takes them."""
        from .geometry import Pose

        return Pose({j: self.local_quats[j][frame] for j in self.joints},
                    {j: row[frame] for j, row in self.local_pos.items()})

    def between(self, lo: int, hi: int, u: float):
        """A pose part of the way between two frames."""
        from . import kinematics as K
        from .geometry import Pose

        return Pose({j: K.qslerp(q[lo], q[hi], u) for j, q in self.local_quats.items()},
                    {j: K.vlerp(row[lo], row[hi], u) for j, row in self.local_pos.items()})

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        if not out["local_pos"]:
            del out["local_pos"]
        return out

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "BakeResult":
        return BakeResult(
            fps=d["fps"],
            frames=d["frames"],
            joints=list(d["joints"]),
            local_quats={j: [tuple(q) for q in qs] for j, qs in d["local_quats"].items()},
            root_pos=[tuple(p) for p in d["root_pos"]],
            world_pos={j: [tuple(p) for p in ps] for j, ps in d["world_pos"].items()},
            engine=d.get("engine", "unknown"),
            diagnostics=d.get("diagnostics", []),
            local_pos={j: [tuple(p) for p in ps] for j, ps in d.get("local_pos", {}).items()},
        )
