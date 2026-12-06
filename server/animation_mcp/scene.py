"""Scenes: actors playing saved sessions' clips on a game's clock, posed in game world space.

A scene is review context. It never changes a session's plan or exported clip;
it reads each clip's stored bake and composes it with the root track game code
drives, so the MCP can see a clip the way the game shows it.

Storage sits beside sessions (state_dir()):
    scenes/<scene_id>.json          the current record
    scenes/<scene_id>/r<rev>.json   every revision
    blobs/<sha256>.json             large arrays (root tracks, cameras, captured parts)
The scene revision changes only when the record changes, never because a member
session moved on; every pose result states the session revisions it used.
"""

from __future__ import annotations

import copy
import json
import math
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import kinematics as K
from .game_context import CF, CameraTrack, Clock, GameContext, Track, rotation_angle_deg
from .geometry import world_transforms
from .library import RigProfile
from .schemas import BakeResult
from .sessions import atomic_json, digest, file_lock, state_dir

SCHEMA = "animmcp-scene/1"
_ID = re.compile(r"[a-f0-9]{32}")
PART_ORDER = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")


def scenes_dir() -> Path:
    return state_dir() / "scenes"


def export_base() -> Path:
    """ANIMMCP_EXPORT_DIR, else <workspace>/exports."""
    import os

    base = os.environ.get("ANIMMCP_EXPORT_DIR")
    if not base:
        from .paths import workspace

        base = str(workspace() / "exports")
    return Path(base)


def scene_export_dir(record: dict[str, Any]) -> Path:
    """Where a scene revision's renders and reports go (under export_base())."""
    return export_base() / "scenes" / record["scene_id"] / f"r{record['revision']}"


def blobs_dir() -> Path:
    return state_dir() / "blobs"


# ------------------------------------------------------------------ blobs
_blob_cache: dict[str, Any] = {}
_blob_lock = threading.Lock()


def put_blob(data: Any) -> str:
    """Store JSON content under its sha256 and return the hash (idempotent)."""
    sha = digest(data)
    path = blobs_dir() / f"{sha}.json"
    if not path.is_file():
        atomic_json(path, data)
    with _blob_lock:
        _blob_cache[sha] = data
    return sha


def get_blob(sha: str) -> Any:
    if not re.fullmatch(r"[a-f0-9]{64}", sha or ""):
        raise ValueError("invalid blob hash")
    with _blob_lock:
        if sha in _blob_cache:
            return _blob_cache[sha]
    path = blobs_dir() / f"{sha}.json"
    if not path.is_file():
        raise ValueError(f"scene blob {sha[:12]} is missing from {blobs_dir()}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if digest(data) != sha:
        raise ValueError(f"scene blob {sha[:12]} does not match its hash")
    with _blob_lock:
        _blob_cache[sha] = data
    return data


# ------------------------------------------------------------------ records
def _content(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k not in ("revision", "scene_id")}


def load_scene(scene_id: str, revision: Optional[int] = None) -> dict[str, Any]:
    if not _ID.fullmatch(scene_id or ""):
        raise ValueError("Invalid scene_id")
    path = scenes_dir() / (f"{scene_id}.json" if revision is None else f"{scene_id}/r{revision}.json")
    if not path.is_file():
        raise ValueError("Scene does not exist" if revision is None else f"Scene revision r{revision} does not exist")
    return json.loads(path.read_text(encoding="utf-8"))


def save_scene(record: dict[str, Any], expected_revision: Optional[int] = None) -> dict[str, Any]:
    """Persist a scene. The revision bumps only when the record's content changed."""
    record = copy.deepcopy(record)
    scene_id = record.get("scene_id") or uuid.uuid4().hex
    record["scene_id"] = scene_id
    record["schema"] = SCHEMA
    validate_scene(record)
    with file_lock(scene_id):
        current_path = scenes_dir() / f"{scene_id}.json"
        current = json.loads(current_path.read_text(encoding="utf-8")) if current_path.is_file() else None
        if current is not None and expected_revision is not None and current["revision"] != expected_revision:
            raise ValueError(f"Scene revision conflict: expected {expected_revision}, current {current['revision']}")
        if current is not None and digest(_content(current)) == digest(_content(record)):
            return current
        record["revision"] = (current["revision"] + 1) if current else 1
        revision_path = scenes_dir() / scene_id / f"r{record['revision']}.json"
        atomic_json(revision_path, record)
        try:
            atomic_json(current_path, record)
        except BaseException:
            revision_path.unlink(missing_ok=True)  # no revision the record never reached
            raise
    return record


def list_scenes() -> list[dict[str, Any]]:
    rows = []
    for path in sorted(scenes_dir().glob("*.json")):
        if not _ID.fullmatch(path.stem):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rows.append(dict(file=str(path), status="unreadable"))
            continue
        rows.append(dict(scene_id=data["scene_id"], revision=data["revision"], name=data.get("name"),
                         actors={a: [c["name"] for c in v["clips"]] for a, v in data["actors"].items()}))
    return rows


# ------------------------------------------------------------------ validation and normalization
def _finite(values, n=None) -> bool:
    return (isinstance(values, (list, tuple)) and (n is None or len(values) == n)
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values))


def _spans(spans, what) -> list[list[float]]:
    out = []
    for span in spans or []:
        if not _finite(span, 2) or span[1] < span[0]:
            raise ValueError(f"{what}: spans are [start, end] story seconds with end >= start")
        out.append([float(span[0]), float(span[1])])
    return out


def resolve_point(rig: RigProfile, spec: Any, what: str) -> dict[str, Any]:
    """A body point as {joint, offset}: a rig landmark name, a joint name (its pivot), {joint, offset}
    or {landmark, offset}. An extra offset is added in the joint's own (canonical, rest-aligned) axes."""
    if isinstance(spec, str):
        spec = {"landmark": spec} if spec in rig.landmarks() or spec not in rig.joints else {"joint": spec}
    if not isinstance(spec, dict):
        raise ValueError(f"{what}: a point is a landmark name or {{joint, offset}}")
    offset = spec.get("offset", [0, 0, 0])
    if not _finite(offset, 3):
        raise ValueError(f"{what}: offset must be three finite numbers")
    if "landmark" in spec:
        marks = rig.landmarks()
        if spec["landmark"] not in marks:
            raise ValueError(f"{what}: unknown landmark {spec['landmark']!r}; available {sorted(marks)}")
        base = marks[spec["landmark"]]
        return dict(joint=base["joint"], offset=[a + b for a, b in zip(base["offset"], offset)])
    joint = spec.get("joint")
    if joint not in rig.joints:
        raise ValueError(f"{what}: unknown joint {joint!r}; joints {sorted(rig.joints)}")
    return dict(joint=joint, offset=[float(v) for v in offset])


CHECK_NAMES = ("contact_hand", "contact_surface", "overlap", "face_cover", "facing_lens", "facing_partner",
               "in_frame")
ACTOR_CHECKS = ("face_cover", "facing_lens", "facing_partner", "in_frame")


def _is_revision(value: Any) -> bool:
    return value == "latest" or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)


def validate_scene(record: dict[str, Any]) -> None:
    if not isinstance(record.get("actors"), dict) or not record["actors"]:
        raise ValueError("a scene needs at least one actor")
    Clock(record["clock"])
    for name, actor in record["actors"].items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", name):
            raise ValueError(f"actor name {name!r} must be an identifier")
        clips = actor.get("clips")
        if not clips:
            raise ValueError(f"actor {name} needs at least one clip")
        for clip in clips:
            if not _ID.fullmatch(clip.get("session_id", "")):
                raise ValueError(f"clip {clip.get('name')}: invalid session_id")
            if not _is_revision(clip.get("revision", "latest")):
                raise ValueError(f"clip {clip.get('name')}: revision is 'latest' or a saved revision number")
            if not _finite([clip.get("start")], 1):
                raise ValueError(f"clip {clip.get('name')}: start must be story seconds")
        starts = [c["start"] for c in clips]
        if starts != sorted(starts):
            raise ValueError(f"actor {name}: clips must be ordered by start")
        if "root" not in actor:
            raise ValueError(f"actor {name} needs a root track")
    for pin in record.get("pins", []):
        for side in ("actor", "target_actor"):
            if pin.get(side) not in record["actors"]:
                raise ValueError(f"pin {pin.get('id')}: unknown actor {pin.get(side)!r}")
    _pin_order(record.get("pins", []))
    normalize_expectations(record.get("expectations", []), record["actors"], Clock(record["clock"]),
                           [c["id"] for c in record.get("contacts", [])])
    from .chains import validate_seams

    validate_seams(record["actors"], {n: a["seams"] for n, a in record["actors"].items() if a.get("seams")})


def _pin_order(pins: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pins in dependency order (a target's own pins first). Cycles are refused."""
    by_actor: dict[str, list[dict[str, Any]]] = {}
    for pin in pins:
        if pin["actor"] == pin["target_actor"]:
            raise ValueError(f"pin {pin.get('id')}: an actor cannot be pinned to itself")
        by_actor.setdefault(pin["actor"], []).append(pin)
    order: list[dict[str, Any]] = []
    state: dict[str, int] = {}

    def visit(actor: str, path: list[str]) -> None:
        if state.get(actor) == 2:
            return
        if state.get(actor) == 1:
            raise ValueError("pins form a cycle: " + " -> ".join(path + [actor]))
        state[actor] = 1
        for pin in by_actor.get(actor, []):
            visit(pin["target_actor"], path + [actor])
        order.extend(by_actor.get(actor, []))
        state[actor] = 2

    for actor in list(by_actor):
        visit(actor, [])
    return order


def normalize_pins(pins: list[dict[str, Any]], rigs: dict[str, RigProfile]) -> list[dict[str, Any]]:
    out = []
    for i, pin in enumerate(pins or []):
        pid = pin.get("id", f"pin_{i}")
        actor = pin.get("actor")
        target = pin.get("target") or {}
        target_actor = target.get("actor") if isinstance(target, dict) else None
        if actor not in rigs or target_actor not in rigs:
            raise ValueError(f"pin {pid}: actor and target.actor must be scene actors {sorted(rigs)}")
        tspec = {k: v for k, v in target.items() if k != "actor"}
        out.append(dict(
            id=pid, actor=actor, point=resolve_point(rigs[actor], pin.get("point"), f"pin {pid} point"),
            target_actor=target_actor, target=resolve_point(rigs[target_actor], tspec, f"pin {pid} target"),
            spans=_spans(pin.get("spans"), f"pin {pid}")))
    _pin_order(out)
    return out


def normalize_contacts(contacts: Optional[list[dict[str, Any]]], pins: list[dict[str, Any]],
                       rigs: dict[str, RigProfile]) -> list[dict[str, Any]]:
    """Declared contacts: the last end_length studs of a limb part against a surface part.
    Without explicit contacts, each pin declares one (its target limb against its pinned part)."""
    if contacts is None:
        contacts = [dict(id=p["id"], limb=dict(actor=p["target_actor"], part=p["target"]["joint"]),
                         surface=dict(actor=p["actor"], part=p["point"]["joint"]), spans=p["spans"])
                    for p in pins]
    out = []
    for i, c in enumerate(contacts):
        cid = c.get("id", f"contact_{i}")
        limb, surface = c.get("limb") or {}, c.get("surface") or {}
        for side, spec in (("limb", limb), ("surface", surface)):
            if spec.get("actor") not in rigs or spec.get("part") not in rigs[spec["actor"]].raw.get("parts", {}):
                raise ValueError(f"contact {cid}: {side} needs a scene actor and one of its measured parts")
        end_length = float(limb.get("end_length", 0.5))
        within = float(surface.get("within", 0.3))
        if not (0 < end_length <= 4 and 0 < within <= 2):
            raise ValueError(f"contact {cid}: end_length 0..4 and within 0..2 studs")
        out.append(dict(id=cid, limb=dict(actor=limb["actor"], part=limb["part"], end_length=end_length),
                        surface=dict(actor=surface["actor"], part=surface["part"], within=within),
                        spans=_spans(c.get("spans"), f"contact {cid}")))
    return out


def normalize_expectations(expectations: Optional[list[dict[str, Any]]], actors, clock: Optional[Clock] = None,
                           contacts: Optional[list[str]] = None) -> list[dict[str, Any]]:
    """Per-actor, per-span ranges for check values; a value outside its range is flagged.
    Checks about one body (facing, face cover, in frame) need an actor; contact checks may name a
    declared contact; window spans must name a window of the clock."""
    out = []
    for i, e in enumerate(expectations or []):
        if not isinstance(e, dict) or e.get("check") not in CHECK_NAMES:
            raise ValueError(f"expectation {i}: check must be one of {CHECK_NAMES}")
        if e.get("actor") is not None and e["actor"] not in actors:
            raise ValueError(f"expectation {i}: unknown actor {e['actor']!r}")
        if e["check"] in ACTOR_CHECKS and e.get("actor") is None:
            raise ValueError(f"expectation {i}: {e['check']} is measured per actor; name the actor")
        if e.get("contact") is not None and contacts is not None and e["contact"] not in contacts:
            raise ValueError(f"expectation {i}: unknown contact {e['contact']!r}; contacts {contacts}")
        rng = e.get("range")
        if not _finite(rng, 2) or rng[1] < rng[0]:
            raise ValueError(f"expectation {i}: range is [low, high]")
        span = e.get("span") or {}
        if not isinstance(span, dict) or len(span) > 1 or (span and next(iter(span)) not in ("story", "real", "window")):
            raise ValueError(f"expectation {i}: span is {{story:[a,b]}}, {{real:[a,b]}} or {{window:name}}")
        if "story" in span or "real" in span:
            key = next(iter(span))
            span = {key: _spans([span[key]], f"expectation {i}")[0]}
        if "window" in span and clock is not None and span["window"] not in clock.window_times:
            raise ValueError(f"expectation {i}: no clock window {span['window']!r}; windows {sorted(clock.window_times)}")
        if not isinstance(e.get("acknowledge", False), bool):
            raise ValueError(f"expectation {i}: acknowledge is true or false")
        out.append(dict(id=e.get("id", f"expect_{i}"), actor=e.get("actor"), check=e["check"],
                        contact=e.get("contact"), range=[float(rng[0]), float(rng[1])], span=span,
                        **({"acknowledge": True} if e.get("acknowledge") else {})))
    return out


# ------------------------------------------------------------------ saved session bakes
@dataclass
class ClipBake:
    name: str
    session_id: str
    start: float
    revision: int
    source_hash: str
    engine: str
    bake: BakeResult
    rig: RigProfile
    requested: Any
    solved_now: bool = False
    captured_revision: Any = None

    @property
    def length(self) -> float:
        return (self.bake.frames - 1) / self.bake.fps

    def provenance(self) -> dict[str, Any]:
        return dict(clip=self.name, session_id=self.session_id, revision=self.revision,
                    source_hash=self.source_hash, engine=self.engine, requested=self.requested,
                    **({"captured_revision": self.captured_revision} if self.captured_revision is not None else {}),
                    **({"solved_in_memory": True} if self.solved_now else {}))


_record_cache: dict[tuple[str, int, int], dict[str, Any]] = {}


def _read_record(path: Path) -> dict[str, Any]:
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key not in _record_cache:
        if len(_record_cache) > 64:
            _record_cache.clear()
        data = json.loads(path.read_text(encoding="utf-8"))
        _record_cache[key] = dict(
            revision=data["revision"], source_hash=data.get("source_hash"),
            bake=BakeResult.from_dict(data["bake"]) if data.get("bake") else None,
            rig=RigProfile.load(data["rigs"][data["plan"]["rig"]]) if data.get("plan") else None,
            name=(data.get("plan") or {}).get("name"))
    return _record_cache[key]


_solve_cache: dict[tuple[str, int, int], BakeResult] = {}


def solve_in_memory(path: Path) -> BakeResult:
    """Solve a saved revision that has no bake, without opening or saving the session: scenes are
    review context and never change a session. Uses the reference (fallback) engine, the canonical
    solve that Blender also bakes from."""
    from .compiler import compile_plan
    from .engine_fallback import FallbackEngine
    from .library import Library
    from .schemas import Plan

    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key not in _solve_cache:
        if len(_solve_cache) > 16:
            _solve_cache.clear()
        data = json.loads(path.read_text(encoding="utf-8"))
        if not data.get("plan"):
            raise ValueError(f"{path.name} has no plan to solve")
        lib = Library()
        lib._rigs = {k: RigProfile.load(v) for k, v in data["rigs"].items()}
        for k, v in data["library"].items():
            setattr(lib, k, copy.deepcopy(v))
        plan = Plan.from_dict(data["plan"])
        prog = compile_plan(plan, lib)
        engine = FallbackEngine()
        engine.new_scene(lib.rig(plan.rig).raw, plan.fps)
        engine.solve(prog)
        _solve_cache[key] = engine.bake()
    return _solve_cache[key]


def read_clip(clip: dict[str, Any], revision: Any = None) -> ClipBake:
    """The stored bake a clip refers to. 'latest' reads the session's current record; when that
    revision has no bake yet it is solved in memory (nothing is written to the session)."""
    sid = clip["session_id"]
    want = clip.get("revision", "latest") if revision is None else revision
    if not _is_revision(want):
        raise ValueError(f"clip {clip['name']}: revision is 'latest' or a saved revision number, not {want!r}")
    solved = False
    if want == "latest":
        path = state_dir() / f"{sid}.json"
        if not path.is_file():
            raise ValueError(f"clip {clip['name']}: session {sid} does not exist in {state_dir()}")
        rec = _read_record(path)
        if rec["bake"] is None:
            rec = dict(rec, bake=solve_in_memory(path))
            solved = True
    else:
        path = state_dir() / sid / f"r{int(want)}.json"
        if not path.is_file():
            raise ValueError(f"clip {clip['name']}: session {sid} has no saved revision r{want}")
        rec = _read_record(path)
        if rec["bake"] is None:
            raise ValueError(f"clip {clip['name']}: session {sid} r{want} was saved without a bake; "
                             "use 'latest' or a solved revision")
    return ClipBake(name=clip["name"], session_id=sid, start=float(clip["start"]), revision=rec["revision"],
                    source_hash=rec["source_hash"], engine=rec["bake"].engine, bake=rec["bake"], rig=rec["rig"],
                    requested=want, solved_now=solved, captured_revision=clip.get("captured_revision"))


def sample_bake(bake: BakeResult, t: float) -> tuple[dict[str, K.Quat], K.Vec3, float]:
    """Pose at clip time t: fractional frames, slerped rotations and lerped root (the game's
    key-to-key CFrame:Lerp). Clamped to the clip, so past its end it holds the last frame."""
    frame = min(max(t * bake.fps, 0.0), bake.frames - 1.0)
    lo = int(math.floor(frame))
    hi = min(lo + 1, bake.frames - 1)
    u = frame - lo if hi > lo else 0.0
    if u < 1e-9:
        pose = {j: bake.local_quats[j][lo] for j in bake.joints}
        return pose, bake.root_pos[lo], frame
    pose = {j: K.qslerp(bake.local_quats[j][lo], bake.local_quats[j][hi], u) for j in bake.joints}
    return pose, K.vlerp(bake.root_pos[lo], bake.root_pos[hi], u), frame


# ------------------------------------------------------------------ posing
@dataclass
class ActorPose:
    """One actor at one story time, in game world space."""

    actor: str
    rig: RigProfile
    root: CF
    pos: dict[str, K.Vec3]
    rot: dict[str, K.Quat]
    clip: str
    clip_time: float
    frame: float
    hrp_offset: K.Vec3
    pinned_by: Optional[str] = None

    def canonical_point(self, joint: str, offset=(0.0, 0.0, 0.0)) -> K.Vec3:
        return K.vadd(self.pos[joint], K.qrot(self.rot[joint], tuple(offset)))

    def world(self, canonical: K.Vec3) -> K.Vec3:
        return self.root.point(K.vsub(canonical, self.hrp_offset))

    def point(self, joint: str, offset=(0.0, 0.0, 0.0)) -> K.Vec3:
        return self.world(self.canonical_point(joint, offset))

    def joint_frame(self, joint: str) -> CF:
        """World frame of a joint: at its pivot, with its rest-aligned canonical axes."""
        local = CF.from_quat(K.vsub(self.pos[joint], self.hrp_offset), self.rot[joint])
        return self.root * local

    def part_frame(self, part: str) -> CF:
        """World CFrame of a measured part at its centre, as Roblox reports it."""
        info = self.rig.raw["parts"][part]
        centre = self.canonical_point(part, K.vsub(tuple(info["center"]), self.rig.pivot(part)))
        rot = self.rot[part]
        rest = info.get("rest_cframe")
        if rest:
            rot = K.qmul(rot, K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]))
        return self.root * CF.from_quat(K.vsub(centre, self.hrp_offset), rot)


def hrp_offset(rig: RigProfile) -> K.Vec3:
    """Where the HumanoidRootPart centre sits in canonical character space: the root joint's
    pivot (R6: the Torso pivot (0, 3, 0)), unless the rig declares root_part_offset."""
    return tuple(rig.raw.get("root_part_offset", rig.pivot(rig.root_joint)))  # type: ignore[return-value]


@dataclass
class ActorTimeline:
    name: str
    clips: list[ClipBake]
    root: Track
    rig: RigProfile = field(init=False)

    def __post_init__(self):
        self.rig = self.clips[0].rig
        for clip in self.clips[1:]:
            if clip.rig.raw["joints"] != self.rig.raw["joints"]:
                raise ValueError(f"actor {self.name}: clips {self.clips[0].name} and {clip.name} use different rigs")

    def owning(self, s: float) -> ClipBake:
        """The last clip that has started owns the pose (the first one before any starts)."""
        chosen = self.clips[0]
        for clip in self.clips:
            if s >= clip.start - 1e-6:
                chosen = clip
        return chosen

    def pose(self, s: float) -> ActorPose:
        clip = self.owning(s)
        t = min(max(s - clip.start, 0.0), clip.length)
        local, root_pos, frame = sample_bake(clip.bake, t)
        pos, rot = world_transforms(self.rig, local, root_pos)
        return ActorPose(actor=self.name, rig=self.rig, root=self.root.at(s), pos=pos, rot=rot,
                         clip=clip.name, clip_time=t, frame=frame, hrp_offset=hrp_offset(self.rig))


def _active(spans: list[list[float]], s: float) -> bool:
    return any(a - 1e-9 <= s < b - 1e-9 for a, b in spans)


class ScenePoser:
    """Poses every actor at a story time: clip bakes on the clock, game root tracks, then pins."""

    def __init__(self, record: dict[str, Any], clip_revisions: Optional[dict[str, Any]] = None,
                 use_pins: bool = True, clip_bakes: Optional[dict[str, ClipBake]] = None):
        """clip_bakes stands in in-memory bakes for named clips (a session's unsaved solve)."""
        self.record = record
        self.clock = Clock(record["clock"])
        self.floor_y = float(record.get("floor_y", 0.0))
        overrides = dict(clip_revisions or {})
        given = dict(clip_bakes or {})
        known = {c["name"] for a in record["actors"].values() for c in a["clips"]}
        unknown = (set(overrides) | set(given)) - known
        if unknown:
            raise ValueError(f"clip_revisions names unknown clips {sorted(unknown)}; clips {sorted(known)}")
        self.actors: dict[str, ActorTimeline] = {}
        for name, actor in record["actors"].items():
            clips = [given[c["name"]] if c["name"] in given else read_clip(c, overrides.get(c["name"]))
                     for c in actor["clips"]]
            root = actor["root"]
            track = Track.from_components(get_blob(root["blob"]), root["fps"], root.get("s0", 0.0))
            self.actors[name] = ActorTimeline(name, clips, track)
        self.pins = _pin_order(record.get("pins", [])) if use_pins else []
        self.contacts = record.get("contacts", [])
        self._camera: Optional[CameraTrack] = None

    @property
    def camera(self) -> CameraTrack:
        if self._camera is None:
            cams = self.record.get("cameras")
            if not cams:
                raise ValueError("this scene has no game camera; pass a custom camera")
            self._camera = CameraTrack(get_blob(cams["blob"]))
        return self._camera

    def provenance(self) -> list[dict[str, Any]]:
        return [dict(actor=a, **c.provenance()) for a, tl in self.actors.items() for c in tl.clips]

    def pose(self, s: float) -> dict[str, ActorPose]:
        poses = {name: tl.pose(s) for name, tl in self.actors.items()}
        for pin in self.pins:
            if not _active(pin["spans"], s):
                continue
            target = poses[pin["target_actor"]].point(pin["target"]["joint"], pin["target"]["offset"])
            held = poses[pin["actor"]]
            local = K.vsub(held.canonical_point(pin["point"]["joint"], pin["point"]["offset"]), held.hrp_offset)
            root = CF(K.vsub(target, held.root.vector(local)), held.root.r)
            poses[pin["actor"]] = ActorPose(**{**held.__dict__, "root": root, "pinned_by": pin["id"]})
        return poses

    def active_contacts(self, s: float) -> list[dict[str, Any]]:
        return [c for c in self.contacts if not c["spans"] or _active(c["spans"], s)]


# ------------------------------------------------------------------ building a scene from a game context
def scene_from_game_context(ctx: GameContext, actors: dict[str, list[str]], *, name: str = "",
                            sessions: Optional[dict[str, str]] = None,
                            revisions: Optional[dict[str, Any]] = None,
                            pins: Optional[list[dict[str, Any]]] = None,
                            contacts: Optional[list[dict[str, Any]]] = None,
                            expectations: Optional[list[dict[str, Any]]] = None,
                            floor_y: Optional[float] = None,
                            scene_id: Optional[str] = None,
                            seams: Optional[dict[str, dict[str, str]]] = None) -> dict[str, Any]:
    """A scene record (unsaved) whose root tracks, cameras and captured parts come from ctx.
    seams marks each actor's seams {actor: {"ClipA>ClipB": "continuous" | "cut"}} (see chains.py)."""
    if not isinstance(actors, dict) or not actors:
        raise ValueError("actors maps each actor in the context to its clip names, in play order")
    clock = Clock(ctx.clock)
    sources = ctx.clip_sources()
    sessions = dict(sessions or {})
    revisions = dict(revisions or {})
    record_actors: dict[str, Any] = {}
    rigs: dict[str, RigProfile] = {}
    for actor, clip_names in actors.items():
        if actor not in ctx.actors:
            raise ValueError(f"actor {actor!r} is not in the game context; actors {ctx.actors}")
        if not clip_names:
            raise ValueError(f"actor {actor} needs at least one clip")
        clips = []
        for clip_name in clip_names:
            if clip_name not in clock.clips:
                raise ValueError(f"clip {clip_name!r} is not on the context clock; clips {sorted(clock.clips)}")
            sid = sessions.get(clip_name) or sources.get(clip_name, {}).get("session_id")
            if not sid:
                raise ValueError(f"clip {clip_name}: no session_id (pass sessions={{{clip_name!r}: id}})")
            clip = dict(name=clip_name, session_id=sid, start=float(clock.clips[clip_name]["start"]),
                        revision=revisions.get(clip_name, "latest"))
            if clip_name in sources and sources[clip_name].get("revision") is not None:
                clip["captured_revision"] = sources[clip_name]["revision"]
                clip["captured_source_hash"] = sources[clip_name].get("source_hash")
            clips.append(clip)
        clips.sort(key=lambda c: c["start"])
        captured = clips[0].get("captured_revision")
        first = read_clip(clips[0], captured if captured is not None else clips[0]["revision"])
        rigs[actor] = first.rig
        root_rows = ctx.story[actor]["root"]
        record_actors[actor] = dict(clips=clips, root=dict(blob=put_blob(root_rows), fps=ctx.fps, s0=0.0,
                                                           frames=len(root_rows)))
    from .chains import validate_seams

    for actor, marks in validate_seams(record_actors, seams).items():
        if marks:
            record_actors[actor]["seams"] = marks
    norm_pins = normalize_pins(pins or [], rigs)
    norm_contacts = normalize_contacts(contacts, norm_pins, rigs)
    camera = CameraTrack(ctx.camera)
    reference = dict(fps=ctx.fps, parts={}, points={})
    for actor in actors:
        parts = ctx.story[actor].get("parts")
        if parts:
            reference["parts"][actor] = put_blob(parts)
        for key, rows in ctx.story[actor].items():
            if key not in ("root", "parts") and isinstance(rows, list) and rows and _finite(rows[0], 3):
                reference["points"][f"{actor}.{key}"] = put_blob(rows)
    for key, rows in ctx.story.items():
        if isinstance(rows, list) and rows and _finite(rows[0], 3):
            reference["points"][key] = put_blob(rows)
    return dict(
        schema=SCHEMA,
        scene_id=scene_id,
        name=name or Path(ctx.path).stem or "scene",
        floor_y=float(floor_y if floor_y is not None else 0.0),
        clock=ctx.clock,
        actors=record_actors,
        cameras=dict(blob=put_blob(ctx.camera), fps=camera.fps, samples=len(camera.r),
                     shots=[s["name"] for s in camera.shots()]),
        pins=norm_pins,
        contacts=norm_contacts,
        expectations=normalize_expectations(expectations, actors, clock, [c["id"] for c in norm_contacts]),
        custom_cameras={},
        reference=reference,
        source=dict(kind="game_context", format=ctx.format, path=ctx.path, sha256=ctx.raw_sha256,
                    notes=ctx.notes),
    )


# ------------------------------------------------------------------ the convention test
def verify_against_capture(record: dict[str, Any], clip_revisions: Optional[dict[str, Any]] = None,
                           tolerance: float = 0.05, angle_tolerance: float = 1.5) -> dict[str, Any]:
    """Compare scene poses with the game's captured part CFrames at every story sample.

    Captured roots, no pins: this tests the conventions themselves. Defaults to the
    revisions the capture was made from. Returns max error and worst frame per clip."""
    ref = record.get("reference") or {}
    if not ref.get("parts"):
        raise ValueError("this scene has no captured parts to verify against")
    revisions = {c["name"]: c["captured_revision"] for a in record["actors"].values() for c in a["clips"]
                 if c.get("captured_revision") is not None}
    revisions.update(clip_revisions or {})
    poser = ScenePoser(record, revisions, use_pins=False)
    fps = float(ref["fps"])
    parts_ref = {a: get_blob(sha) for a, sha in ref["parts"].items()}
    points = {k: get_blob(sha) for k, sha in ref.get("points", {}).items()}
    frames = min(len(next(iter(p.values()))) for p in parts_ref.values())
    clips: dict[str, dict[str, Any]] = {}
    hand_rows = {}
    for key, rows in points.items():
        if "." in key and key.split(".", 1)[1] == "right_hand_end":
            hand_rows[key.split(".", 1)[0]] = rows
    grip_rows = points.get("grip_point")
    point_rows: dict[str, dict[str, Any]] = {}

    def worse(table, key, err, frame, what):
        row = table.setdefault(key, dict(max=0.0, frame=None, what=None))
        if err > row["max"]:
            row.update(max=err, frame=frame, what=what)

    pinned = poser.pins or _pin_order(record.get("pins", []))
    for i in range(frames):
        s = i / fps
        poses = poser.pose(s)
        for actor, pose in poses.items():
            if actor not in parts_ref:
                continue
            row = clips.setdefault(pose.clip, dict(actor=actor, frames=0, position=dict(max=0.0, frame=None, part=None),
                                                   rotation_deg=dict(max=0.0, frame=None, part=None)))
            row["frames"] += 1
            for part, cframes in parts_ref[actor].items():
                if part not in pose.rig.raw.get("parts", {}):
                    continue
                game = CF.from_components(cframes[i])
                ours = pose.part_frame(part)
                err = K.vdist(ours.p, game.p)
                ang = rotation_angle_deg(ours, game)
                if err > row["position"]["max"]:
                    row["position"].update(max=err, frame=i, part=part)
                if ang > row["rotation_deg"]["max"]:
                    row["rotation_deg"].update(max=ang, frame=i, part=part)
            if actor in hand_rows and "Right Arm" in pose.rig.joints:
                tip = pose.rig.landmarks()["Right ArmTip"]
                worse(point_rows, f"{actor} Right ArmTip vs {actor}.right_hand_end",
                      K.vdist(pose.point(tip["joint"], tip["offset"]), tuple(hand_rows[actor][i])), i, pose.clip)
        if grip_rows is not None:
            for pin in pinned:
                if _active(pin["spans"], s):
                    held = poses[pin["actor"]]
                    worse(point_rows, f"{pin['actor']} {pin['point']['joint']} pin point vs grip_point ({pin['id']})",
                          K.vdist(held.point(pin["point"]["joint"], pin["point"]["offset"]), tuple(grip_rows[i])),
                          i, held.clip)
                    target = poses[pin["target_actor"]].point(pin["target"]["joint"], pin["target"]["offset"])
                    worse(point_rows, f"pin {pin['id']} target vs grip_point", K.vdist(target, tuple(grip_rows[i])),
                          i, held.clip)
    ok = all(r["position"]["max"] <= tolerance and r["rotation_deg"]["max"] <= angle_tolerance for r in clips.values())
    ok = ok and all(r["max"] <= tolerance for r in point_rows.values())
    return dict(passed=ok, tolerance=tolerance, angle_tolerance_deg=angle_tolerance, frames=frames,
                clips=clips, points=point_rows, revisions=poser.provenance())
