"""Scene packages (M6): a scene and what a game needs to play it, in one folder.

    package.json           manifest: source scene, clips (session, revision, source hash), files
    scene.json, blobs/     the scene record and every blob it references (reloads identically)
    clips/<clip>.anim.json each clip's KeyframeSequence payload (what import_animation_to_studio sends)
    clips/<clip>.root.json a clip's own gameplay root curve, when it bakes one
    cues/<clip>.json       each clip's cue timeline (animmcp-cues/1, for the CuePlayer kit)
    roots/<actor>.json     the actor's HumanoidRootPart on the story clock, as the scene poses it
                           (the game's root track, pins applied; where a pin takes hold or lets go the
                           root jumps, and `breaks` keep both sides so nothing interpolates across)
    sockets/<actor>.json   chosen landmarks per clip frame, relative to the HumanoidRootPart
    markers.json           every clip marker in story and real time
    camera.json            camera hints: the game camera's shots and samples, and saved cameras
    clock.json, Beats.luau the clock (beat sheet) as JSON and as a Beats module
    luau/ScenePackage.luau the loader, with luau/Data/*.luau; ScenePackage.rbxmx holds both for Studio

The loader returns clip names -> KeyframeSequence paths, root(actor, s), socket(actor, landmark, s),
markers, shots, camera(r), clipAt(actor, s), story(r) and real(s). Every sampler has a Python twin
here (sample_root, sample_socket, camera_at, clip_at; story and real are game_context.Clock), and the
Luau is checked against them.
"""

from __future__ import annotations

import copy
import glob
import json
import math
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from . import beat_sheet as BS
from . import kinematics as K
from . import scene as SC
from .game_context import CameraTrack, Clock
from .sessions import atomic_json, digest

FORMAT = "animmcp-scene-package/1"
DEFAULT_LANDMARKS = ["Right ArmTip", "Left ArmTip", {"name": "HeadCentre", "joint": "Head", "offset": [0, 0.5, 0]}]
DIGITS = 6


# ------------------------------------------------------------------ helpers
def blob_refs(record: dict[str, Any]) -> list[str]:
    """Every blob hash a scene record references."""
    shas = [a["root"]["blob"] for a in record["actors"].values()]
    if record.get("cameras"):
        shas.append(record["cameras"]["blob"])
    ref = record.get("reference") or {}
    shas += list((ref.get("parts") or {}).values()) + list((ref.get("points") or {}).values())
    return list(dict.fromkeys(shas))


def _row(p: K.Vec3, q: K.Quat, previous: Optional[list[float]]) -> list[float]:
    q = K.qnorm(q)
    if previous is not None and sum(a * b for a, b in zip(q, previous[3:])) < 0:
        q = tuple(-v for v in q)  # neighbouring samples on one hemisphere, so lerping takes the short way
    return [round(v, DIGITS) for v in (*p, *q)]


def _clip_material(clip: SC.ClipBake):
    """The plan, compiled program and library of the revision a scene clip uses."""
    from .compiler import compile_plan
    from .library import Library, RigProfile
    from .schemas import Plan

    state = SC.state_dir()
    path = state / f"{clip.session_id}.json" if clip.requested == "latest" else \
        state / clip.session_id / f"r{int(clip.requested)}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    lib = Library()
    lib._rigs = {k: RigProfile.load(v) for k, v in data["rigs"].items()}
    for k, v in data["library"].items():
        setattr(lib, k, copy.deepcopy(v))
    plan = Plan.from_dict(data["plan"])
    return plan, compile_plan(plan, lib), lib


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


# ------------------------------------------------------------------ Python twins of the Luau samplers
def _sample_rows(rows: list[list[float]], frames: int, fps: float, t: float) -> tuple[K.Vec3, K.Quat]:
    x = min(max(t, 0.0), (frames - 1) / fps) * fps
    i = int(math.floor(x))
    if i >= frames - 1:
        return tuple(rows[-1][:3]), tuple(rows[-1][3:])
    u = x - i
    a, b = rows[i], rows[i + 1]
    if u < 1e-9:
        return tuple(a[:3]), tuple(a[3:])
    return K.vlerp(tuple(a[:3]), tuple(b[:3]), u), K.qslerp(tuple(a[3:]), tuple(b[3:]), u)


def sample_root(roots: dict[str, Any], s: float) -> tuple[K.Vec3, K.Quat]:
    """The HumanoidRootPart between its samples as the scene interpolates a root track: cubic
    positions with limited tangents (game_context.limited_tangent), spherical rotation. Where the
    root jumps (a pin taking hold or letting go: `breaks`, [s, root just before, root at s]) nothing
    interpolates across the jump, and no tangent reaches over it."""
    from .game_context import limited_tangent

    rows, frames, fps, s0 = roots["rows"], roots["frames"], roots["fps"], roots["s0"]
    x = min(max(s - s0, 0.0), (frames - 1) / fps) * fps
    i = int(math.floor(x))
    if i >= frames - 1:
        return tuple(rows[-1][:3]), tuple(rows[-1][3:])
    u = x - i
    if u < 1e-9:
        return tuple(rows[i][:3]), tuple(rows[i][3:])
    breaks = roots.get("breaks") or []

    def jumps(lo: int, hi: int) -> Optional[list[float]]:  # a break between samples lo and hi
        return next((b for b in breaks if s0 + lo / fps + 1e-9 < b[0] <= s0 + hi / fps + 1e-9), None)
    jump = jumps(i, i + 1)
    if jump is not None:
        t, t0, t1, c = s0 + x / fps, s0 + i / fps, s0 + (i + 1) / fps, jump[0]
        a, z, w = ((rows[i], jump[1:8], (t - t0) / (c - t0)) if t < c - 1e-9 else
                   (jump[8:15], rows[i + 1], (t - c) / max(1e-12, t1 - c)))
        return K.vlerp(tuple(a[:3]), tuple(z[:3]), w), K.qslerp(tuple(a[3:7]), tuple(z[3:7]), w)
    p1, p2 = tuple(rows[i][:3]), tuple(rows[i + 1][:3])
    step = K.vsub(p2, p1)
    m1 = limited_tangent(K.vsub(p1, tuple(rows[i - 1][:3])), step) if i > 0 and jumps(i - 1, i) is None else step
    m2 = (limited_tangent(step, K.vsub(tuple(rows[i + 2][:3]), p2)) if i + 2 < frames and jumps(i + 1, i + 2) is None
          else step)
    u2, u3 = u * u, u * u * u
    h00, h10, h01, h11 = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2
    pos = tuple(h00 * p1[k] + h10 * m1[k] + h01 * p2[k] + h11 * m2[k] for k in range(3))
    return pos, K.qslerp(tuple(rows[i][3:]), tuple(rows[i + 1][3:]), u)


def clip_at(meta: dict[str, Any], actor: str, s: float) -> tuple[str, float]:
    clips = meta["actors"][actor]
    chosen = clips[0]
    for clip in clips:
        if s >= clip["start"] - 1e-6:
            chosen = clip
    return chosen["name"], min(max(s - chosen["start"], 0.0), chosen["length"])


def sample_socket(meta: dict[str, Any], sockets: dict[str, Any], actor: str, landmark: str, s: float):
    name, t = clip_at(meta, actor, s)
    clip = sockets["clips"][name]
    return _sample_rows(clip["sockets"][landmark], clip["frames"], clip["fps"], t)


def camera_at(camera: dict[str, Any], r: float) -> tuple[K.Vec3, K.Quat, float, str]:
    """The camera as render_shot's camera track gives it (game_context.CameraTrack.at): between samples
    it interpolates, a shot that blends in included; across a hard cut (`cuts`: sample index -> real
    time of the cut) nothing blends, and it switches at the clock event between the two samples, else
    at the incoming sample."""
    frames, rows, fov, shot, names = camera["frames"], camera["rows"], camera["fov"], camera["shot"], camera["shot_names"]
    x = min(max((r - camera["r0"]) * camera["fps"], 0.0), frames - 1)
    i = int(math.floor(x))
    if i >= frames - 1:
        return tuple(rows[-1][:3]), tuple(rows[-1][3:]), fov[-1], names[shot[-1]]
    u = x - i
    k = i if u < 1e-6 else i + 1 if 1 - u < 1e-6 else None
    cut = {int(a): b for a, b in camera.get("cuts", [])}.get(i)
    if k is None and cut is not None:
        k = i if camera["r0"] + x / camera["fps"] < cut - 1e-9 else i + 1
    if k is not None:
        return tuple(rows[k][:3]), tuple(rows[k][3:]), fov[k], names[shot[k]]
    p, q = _sample_rows(rows, frames, 1.0, i + u)
    return p, q, fov[i] + (fov[i + 1] - fov[i]) * u, names[shot[i] if u < 0.5 else shot[i + 1]]


# ------------------------------------------------------------------ export
PARTIAL = ".animmcp-partial-"  # an unfinished package beside the folder it is being built for
STALE_PARTIAL_S = 3600.0  # older than this, an unfinished package is a failed export's, not one still running
_LEFT_BEHIND: set[Path] = set()  # unfinished packages this process could not remove


def export(record: dict[str, Any], out_dir: Path, target_path: str = "", landmarks: Optional[list[Any]] = None,
           clip_revisions: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Write the package for a scene record into out_dir (which must be empty or not exist). It is built
    in a temporary folder beside out_dir and moved into place whole, so a failure leaves nothing. (A
    file another program keeps open can keep that folder from being removed: the error names it, and
    a later export clears it.)"""
    out_dir = Path(out_dir)
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"{out_dir} is a file; out_dir names a new or empty folder for the package")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValueError(f"{out_dir} is not empty; choose a new folder for the package")
    try:
        out_dir.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ValueError(f"cannot make the folder {out_dir.parent} for the package: {error}") from None
    _clear_left_behind(out_dir)
    work = Path(tempfile.mkdtemp(prefix=f".{out_dir.name}{PARTIAL}", dir=out_dir.parent))
    existed = out_dir.exists()  # an empty folder the caller made: it is back if the export fails
    try:
        manifest = _export_into(record, work, target_path, landmarks, clip_revisions)
        if existed:
            try:
                out_dir.rmdir()  # empty, checked above
            except OSError as busy:
                raise OSError(f"the empty folder {out_dir} is held open by another program (an Explorer window, a "
                              f"terminal in it): close it, or export into another folder ({busy})") from busy
        _move_into_place(work, out_dir)
    except BaseException as error:
        if existed and not out_dir.exists():
            out_dir.mkdir()
        if _remove(work) or not isinstance(error, Exception):
            raise
        _LEFT_BEHIND.add(work)
        raise OSError(f"{error}; the unfinished package in {work} could not be removed (a program holds one of "
                      "its files open): delete it, or the next export clears it") from error
    return manifest


def _move_into_place(work: Path, out_dir: Path) -> None:
    """Rename the finished package into place. Windows refuses to rename a folder while another program
    holds a file in it open; an indexer or antivirus reading the new files lets go within moments, so
    the rename is retried for about three seconds before the export fails."""
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8, 1.6, None):
        try:
            work.rename(out_dir)
            return
        except PermissionError as error:
            if wait is None:
                raise OSError(f"could not move the finished package into {out_dir}: {error}; another program may "
                              "hold one of its files open. Try again") from error
            time.sleep(wait)


def _remove(folder: Path) -> bool:
    """Delete a folder, retrying briefly while another program holds a file in it; whether it is gone."""
    for wait in (0.05, 0.2, 0.5, None):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return True
        if wait is not None:
            time.sleep(wait)
    return False


def _clear_left_behind(out_dir: Path) -> None:
    """Remove unfinished packages earlier exports could not: those this process left, and those beside
    out_dir built for it that are over an hour old (a younger one may be an export still running)."""
    now = time.time()
    stale = []
    for p in out_dir.parent.glob(f".{glob.escape(out_dir.name)}{PARTIAL}*"):
        try:
            if p.is_dir() and now - p.stat().st_mtime > STALE_PARTIAL_S:
                stale.append(p)
        except OSError:
            continue
    for p in sorted(_LEFT_BEHIND) + stale:
        shutil.rmtree(p, ignore_errors=True)
        if not p.exists():
            _LEFT_BEHIND.discard(p)


def _export_into(record: dict[str, Any], out_dir: Path, target_path: str, landmarks: Optional[list[Any]],
                 clip_revisions: Optional[dict[str, Any]]) -> dict[str, Any]:
    from .roblox_export import build_anim_json
    from .sockets import resolve_sockets, socket_tracks
    from .timeline import build_cue_timeline

    poser = SC.ScenePoser(record, clip_revisions)
    clock = poser.clock
    name = record.get("name") or "scene"
    target = target_path.strip(".") if target_path else f"ReplicatedStorage.AnimMCP.{_slug(name)}"
    if not re.fullmatch(r"[^\x00-\x1f.]+(\.[^\x00-\x1f.]+)*", target):
        raise ValueError("target_path is a dotted Studio path such as ReplicatedStorage.Moonshot.Clips")
    files: dict[str, str] = {}

    def write(rel: str, data: Any) -> None:
        atomic_json(out_dir / rel, data)
        files[rel] = digest(data)

    # the scene itself, reloadable
    content = {k: v for k, v in record.items() if k not in ("scene_id", "revision")}
    write("scene.json", content)
    for sha in blob_refs(record):
        write(f"blobs/{sha}.json", SC.get_blob(sha))
    # clips
    meta_actors: dict[str, list[dict[str, Any]]] = {}
    clips_meta: dict[str, Any] = {}
    markers = []
    specs_cache: dict[str, Any] = {}
    sockets: dict[str, Any] = {}
    for actor, timeline in poser.actors.items():
        meta_actors[actor] = []
        specs = resolve_sockets(timeline.rig, list(landmarks or DEFAULT_LANDMARKS))
        specs_cache[actor] = specs
        sockets[actor] = dict(format=FORMAT, actor=actor, landmarks=list(specs), clips={})
        for clip in timeline.clips:
            plan, prog, lib = _clip_material(clip)
            rig = clip.rig
            provenance = dict(session_id=clip.session_id, revision=clip.revision, source_hash=clip.source_hash)
            anim = build_anim_json(clip.bake, prog, plan, rig)
            anim["provenance"] = provenance
            write(f"clips/{clip.name}.anim.json", anim)
            write(f"cues/{clip.name}.json", build_cue_timeline(prog, provenance))
            if prog.gameplay_root:  # (frame, position) pairs: the clip's own root curve, as baked
                curve = sorted(prog.gameplay_root, key=lambda row: row[0])
                write(f"clips/{clip.name}.root.json",
                      dict(fps=prog.fps, frames=[int(f) for f, _ in curve],
                           positions=[[round(v, DIGITS) for v in position] for _, position in curve]))
            length = (clip.bake.frames - 1) / clip.bake.fps
            meta_actors[actor].append(dict(name=clip.name, start=clip.start, length=round(length, 9)))
            clips_meta[clip.name] = dict(actor=actor, path=f"{target}.{clip.name}", start=clip.start,
                                         length=round(length, 9), **provenance, engine=clip.engine,
                                         requested=clip.requested)
            rows = socket_tracks(clip.bake, rig, specs, SC.hrp_offset(rig))
            sockets[actor]["clips"][clip.name] = dict(start=clip.start, fps=clip.bake.fps, frames=clip.bake.frames,
                                                      revision=clip.revision, sockets=rows)
            for m in prog.markers:
                t = m.frame / prog.fps
                s = clip.start + t
                markers.append(dict(actor=actor, clip=clip.name, name=m.name, value=m.value, t=round(t, 6),
                                    s=round(s, 6), r=round(clock.real(s), 6)))
        write(f"sockets/{actor}.json", sockets[actor])
    markers.sort(key=lambda m: (m["s"], m["actor"], m["name"]))
    write("markers.json", dict(format=FORMAT, markers=markers))
    # roots on the story clock, as the scene poses them (pins applied)
    fps = float(next(iter(record["actors"].values()))["root"]["fps"])
    frames = int(round(clock.story_end * fps)) + 1
    roots = {a: dict(format=FORMAT, actor=a, fps=fps, s0=0.0, frames=frames, rows=[], breaks=[]) for a in poser.actors}
    for i in range(frames):
        poses = poser.pose(i / fps)
        for a, pose in poses.items():
            rows = roots[a]["rows"]
            rows.append(_row(pose.root.p, pose.root.quat(), rows[-1] if rows else None))
    # where a pin takes hold or lets go the root jumps: keep the root just before and at each edge
    for pin in record.get("pins", []):
        actor = pin["actor"]
        for c in sorted({float(v) for span in pin["spans"] for v in span}):
            if not 0.0 < c < clock.story_end:
                continue
            before, at = poser.pose(c - 1e-6)[actor].root, poser.pose(c)[actor].root
            if K.vdist(before.p, at.p) < 1e-4 and abs(K.vdot(K.qnorm(before.quat()), K.qnorm(at.quat()))) > 1 - 1e-9:
                continue
            near = roots[actor]["rows"][min(frames - 1, int(c * fps))]
            left = _row(before.p, before.quat(), near)
            roots[actor]["breaks"].append([round(c, DIGITS), *left, *_row(at.p, at.quat(), left)])
    for a, data in roots.items():
        data["breaks"].sort(key=lambda b: b[0])
        write(f"roots/{a}.json", data)
    # camera hints
    camera = None
    if record.get("cameras"):
        track = CameraTrack(SC.get_blob(record["cameras"]["blob"]))
        names = list(dict.fromkeys(track.shot))
        rows: list[list[float]] = []
        for frame in track.frames:
            rows.append(_row(frame.p, frame.quat(), rows[-1] if rows else None))
        events = list(clock.events())
        cuts = []
        for i in range(len(track.r) - 1):
            if track.is_cut(i):  # as CameraTrack.at: the clock event between the samples, else the incoming one
                inside = [e for e in events if track.r[i] + 1e-9 < e <= track.r[i + 1] + 1e-9]
                cuts.append([i, round(inside[0] if len(inside) == 1 else track.r[i + 1], DIGITS)])
        camera = dict(format=FORMAT, fps=track.fps, r0=track.r[0], frames=len(track.r), rows=rows,
                      fov=[round(v, 4) for v in track.fov], shot=[names.index(n) for n in track.shot],
                      shot_names=names, cuts=cuts,
                      shots=[dict(name=s["name"], r0=round(s["r0"], 6), r1=round(s["r1"], 6)) for s in track.shots()],
                      saved=record.get("custom_cameras") or {})
        write("camera.json", camera)
    sheet = BS.normalize(record["clock"])
    write("clock.json", sheet)
    (out_dir / "Beats.luau").write_text(BS.to_luau(sheet, f"Beat sheet of scene {name}."), encoding="utf-8",
                                        newline="\n")
    meta = dict(name=name, format=FORMAT, source=dict(scene_id=record["scene_id"], revision=record["revision"]),
                clips={c: m["path"] for c, m in clips_meta.items()}, actors=meta_actors, markers=markers,
                shots=camera["shots"] if camera else [], landmarks={a: s["landmarks"] for a, s in sockets.items()},
                story_end=clock.story_end, real_duration=clock.duration)
    luau = write_luau(out_dir / "luau", meta, sheet, roots, sockets, camera)
    rbxmx = write_rbxmx(out_dir / "ScenePackage.rbxmx", luau)
    manifest = dict(format=FORMAT, created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), name=name,
                    source=dict(scene_id=record["scene_id"], revision=record["revision"]),
                    scene_digest=digest(content), target_path=target, clips=clips_meta, actors=meta_actors,
                    landmarks={a: s["landmarks"] for a, s in sockets.items()}, files=files,
                    luau=[str(p.relative_to(out_dir)).replace("\\", "/") for p in luau.values()],
                    rbxmx=rbxmx.name,
                    usage=("local Scene = require(ScenePackage); Scene.root(actor, s), Scene.socket(actor, landmark, s), "
                           "Scene.story(r), Scene.real(s), Scene.clips[name], Scene.markers, Scene.shots, Scene.camera(r)"))
    atomic_json(out_dir / "package.json", manifest)
    (out_dir / "README.md").write_text(_readme(manifest), encoding="utf-8", newline="\n")
    return manifest


def _readme(manifest: dict[str, Any]) -> str:
    clips = "\n".join(f"- `{c}` ({m['actor']}, r{m['revision']}, starts at s {m['start']:g}) -> `{m['path']}`"
                      for c, m in manifest["clips"].items())
    return f"""# Scene package: {manifest['name']}

Exported by Animation MCP ({manifest['format']}) from scene {manifest['source']['scene_id']}
r{manifest['source']['revision']} on {manifest['created']}.

Clips, and where each goes:

{clips}

Import a clip to its path from the MCP with import_animation_to_studio on its session (the session
and revision above; target_path, name and replace=true put it at the path), or in Studio with this
repo's AnimationIO module: `AnimationIO.importSequenceAt(data, {{path = ..., name = ..., replace = true}})`
with `data` read from `clips/<clip>.anim.json`. Both stamp the session, revision and source hash.

In Studio, insert `ScenePackage.rbxmx` (a ModuleScript `ScenePackage` with its `Data` folder) and:

```lua
local Scene = require(path.to.ScenePackage)
local s = Scene.story(realTime)                                  -- the game's slow-motion clock
local hrp = Scene.root("victim", s)                              -- HumanoidRootPart CFrame (pins applied)
local hand = Scene.root("caster", s) * Scene.socket("caster", "Right ArmTip", s)
local clip, clipTime = Scene.clipAt("caster", s)                  -- the clip that owns the actor at s
local sequence = Scene.sequence(clip)                            -- the KeyframeSequence at Scene.clips[clip]
local cameraCFrame, fov, shot = Scene.camera(realTime)
```

`markers.json` lists every marker in story and real time; `cues/<clip>.json` are cue timelines for
the CuePlayer kit; `clock.json` and `Beats.luau` are the beat sheet. `load_scene_package` reloads the
scene record from `scene.json` and `blobs/` (identical to the source); posing its clips also needs
their sessions, at the revisions above, in the MCP's state.

`Scene.root` and `Scene.socket` sample per-frame tracks: exact at the samples, interpolated between
them, so during the fastest swings a value between samples can be off by about a tenth of a stud.
"""


# ------------------------------------------------------------------ Luau
def _flat(rows: list[list[float]]) -> str:
    return "{" + ",".join(repr(round(float(v), DIGITS)) for row in rows for v in row) + "}"


def _module(comment: str, body: str) -> str:
    return f"--!strict\n-- {comment}\n-- Generated by Animation MCP ({FORMAT}); regenerate with export_scene_package.\nreturn {body}\n"


def write_luau(folder: Path, meta: dict[str, Any], sheet: dict[str, Any], roots: dict[str, Any],
               sockets: dict[str, Any], camera: Optional[dict[str, Any]]) -> dict[str, Path]:
    """The loader and its data modules. Returns {module name: path}; the loader is 'ScenePackage'."""
    data = folder / "Data"
    data.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}

    def put(name: str, text: str) -> None:
        path = (data if name != "ScenePackage" else folder) / f"{name}.luau"
        path.write_text(text, encoding="utf-8", newline="\n")
        out[name] = path

    put("Meta", _module("Clips, actors, markers, shots and landmarks.", BS._luau_value(meta, "")))
    segments = [[s["r0"], s["r1"], s["s0"], s["s1"], s["a"], s["b"]] for s in sheet["segments"]]
    put("Clock", _module("The clock: real time <-> story time (segments r0, r1, s0, s1, a, b).",
                         BS._luau_value(dict(storyEnd=sheet["story_end"], duration=sheet["real_duration"],
                                             segments=segments, beats=sheet["beats"]), "")))
    for actor, r in roots.items():
        put(f"Roots_{actor}", _module(f"{actor}'s HumanoidRootPart per story sample: x, y, z, qx, qy, qz, qw; breaks: "
                                      "s, the root just before s, the root at s (where a pin takes hold or lets go).",
                                      f"{{ fps = {r['fps']!r}, s0 = {r['s0']!r}, frames = {r['frames']}, "
                                      f"rows = {_flat(r['rows'])}, breaks = {_flat(r.get('breaks') or [])} }}"))
    for actor, s in sockets.items():
        clips = []
        for clip, c in s["clips"].items():
            tracks = ", ".join(f"[{json.dumps(n)}] = {_flat(rows)}" for n, rows in c["sockets"].items())
            clips.append(f"\t[{json.dumps(clip)}] = {{ start = {c['start']!r}, fps = {c['fps']!r}, frames = {c['frames']}, "
                         f"sockets = {{ {tracks} }} }},")
        put(f"Sockets_{actor}", _module(f"{actor}'s sockets per clip frame, relative to the HumanoidRootPart.",
                                        "{\n" + "\n".join(clips) + "\n}"))
    if camera is not None:
        cuts = ", ".join(f"[{i + 1}] = {t!r}" for i, t in camera.get("cuts", []))
        put("Camera", _module("The game camera per real-time sample: x, y, z, qx, qy, qz, qw; fov; shot index; "
                              "cuts: sample index (1-based) -> real time of a hard cut after it.",
                              f"{{ fps = {camera['fps']!r}, r0 = {camera['r0']!r}, frames = {camera['frames']}, "
                              f"rows = {_flat(camera['rows'])}, fov = {BS._luau_value(camera['fov'], '')}, "
                              f"shot = {BS._luau_value([i + 1 for i in camera['shot']], '')}, "
                              f"shotNames = {BS._luau_value(camera['shot_names'], '')}, cuts = {{ {cuts} }} }}"))
    put("ScenePackage", LOADER.replace("{NAME}", meta["name"]).replace("{CAMERA}", "true" if camera else "false"))
    return out


def write_rbxmx(path: Path, modules: dict[str, Path]) -> Path:
    """A ModuleScript 'ScenePackage' with a Folder 'Data' of ModuleScripts, for Studio's Insert from File."""
    import xml.etree.ElementTree as ET

    document = ET.Element("roblox", version="4")
    referents = iter(range(1, 10 ** 6))

    def module(parent, name, source):
        item = ET.SubElement(parent, "Item", {"class": "ModuleScript", "referent": f"RBX{next(referents)}"})
        props = ET.SubElement(item, "Properties")
        ET.SubElement(props, "string", name="Name").text = name
        ET.SubElement(props, "ProtectedString", name="Source").text = source
        return item

    loader = module(document, "ScenePackage", modules["ScenePackage"].read_text(encoding="utf-8"))
    folder = ET.SubElement(loader, "Item", {"class": "Folder", "referent": "RBXDataFolder"})
    ET.SubElement(ET.SubElement(folder, "Properties"), "string", name="Name").text = "Data"
    for name, file in modules.items():
        if name != "ScenePackage":
            module(folder, name, file.read_text(encoding="utf-8"))
    # as Studio writes them: no XML declaration, LF line ends (ElementTree's own writer would add a
    # declaration and, on Windows, CRLF)
    path.write_text(ET.tostring(document, encoding="unicode"), encoding="utf-8", newline="\n")
    return path


LOADER = r'''--!strict
-- Scene package loader for {NAME}, generated by Animation MCP (animmcp-scene-package/1).
-- In Studio: insert ScenePackage.rbxmx (this ModuleScript with its Data folder) and require it.
--   Scene.clips[name]                KeyframeSequence path of each clip (Scene.sequence(name) finds it)
--   Scene.root(actor, s)             the actor's HumanoidRootPart at story time s (pins applied)
--   Scene.socket(actor, landmark, s) a landmark relative to the HumanoidRootPart at story time s
--   Scene.markers, Scene.shots       every marker in story/real time; the camera's shots in real time
--   Scene.camera(r)                  the game camera at real time r: CFrame, vertical FOV, shot
--   Scene.story(r), Scene.real(s)    the game's clock (real(s) is the earliest real time story reaches s)
local Data = script.Data
local Meta = require(Data.Meta)
local Clock = require(Data.Clock)
local HAS_CAMERA = {CAMERA}
local Camera = if HAS_CAMERA then require(Data.Camera) else nil
local Roots = {}
local Sockets = {}
for actor in Meta.actors do
	Roots[actor] = require(Data["Roots_" .. actor])
	Sockets[actor] = require(Data["Sockets_" .. actor])
end

local Scene = {}
Scene.name = Meta.name
Scene.source = Meta.source
Scene.clips = Meta.clips
Scene.actors = Meta.actors
Scene.markers = Meta.markers
Scene.shots = Meta.shots
Scene.landmarks = Meta.landmarks
Scene.storyEnd = Clock.storyEnd
Scene.duration = Clock.duration

-- ---------------------------------------------------------------- the clock
local segments = Clock.segments

local function rampArea(u: number): number
	return u * u * u - 0.5 * u * u * u * u
end

local function segStory(seg: { number }, r: number): number
	local d = seg[2] - seg[1]
	if d <= 0 then
		return seg[4]
	end
	local x = math.clamp(r - seg[1], 0, d)
	if seg[5] == seg[6] then
		return seg[3] + seg[5] * x
	end
	return seg[3] + seg[5] * x + (seg[6] - seg[5]) * d * rampArea(x / d)
end

local function find(r: number): { number }
	if r <= segments[1][1] then
		return segments[1]
	end
	local lo, hi = 1, #segments
	while lo < hi do -- the first segment whose end reaches r
		local mid = (lo + hi) // 2
		if segments[mid][2] < r then
			lo = mid + 1
		else
			hi = mid
		end
	end
	return segments[lo]
end

function Scene.story(r: number): number
	if r <= 0 then
		return r
	end
	if r >= Clock.duration then
		return Clock.storyEnd + (r - Clock.duration)
	end
	return segStory(find(r), r)
end

function Scene.real(s: number): number
	if s <= 0 then
		return s
	end
	if s >= Clock.storyEnd then
		return Clock.duration + (s - Clock.storyEnd)
	end
	for _, seg in segments do
		if seg[4] >= s and seg[4] > seg[3] then
			if seg[3] >= s then
				return seg[1]
			end
			local lo, hi = seg[1], seg[2]
			for _ = 1, 48 do
				local mid = (lo + hi) / 2
				if segStory(seg, mid) < s then
					lo = mid
				else
					hi = mid
				end
			end
			return hi
		end
	end
	return Clock.duration
end

-- ---------------------------------------------------------------- tracks
local function rowAt(rows: { number }, k: number): CFrame
	local o = k * 7
	return CFrame.new(rows[o + 1], rows[o + 2], rows[o + 3], rows[o + 4], rows[o + 5], rows[o + 6], rows[o + 7])
end

local function sampleRows(rows: { number }, frames: number, fps: number, t: number): CFrame
	local x = math.clamp(t, 0, (frames - 1) / fps) * fps
	local i = math.floor(x)
	if i >= frames - 1 then
		return rowAt(rows, frames - 1)
	end
	local u = x - i
	local a = rowAt(rows, i)
	if u < 1e-9 then
		return a
	end
	return a:Lerp(rowAt(rows, i + 1), u)
end

-- The clip that owns the actor at story time s (the last one started) and its clip time; past its
-- end a clip holds its last frame.
function Scene.clipAt(actor: string, s: number): (string, number)
	local list = Meta.actors[actor]
	assert(list, "ScenePackage: no actor " .. tostring(actor))
	local chosen = list[1]
	for _, clip in list do
		if s >= clip.start - 1e-6 then
			chosen = clip
		end
	end
	return chosen.name, math.clamp(s - chosen.start, 0, chosen.length)
end

-- A position track's tangent per axis: the central difference, 0 where the steps change sign or one
-- is zero, at most 3x the smaller step (no overshoot where game code stops a body dead).
local function limited(a: number, b: number): number
	if a * b <= 0 then
		return 0
	end
	local m = (a + b) / 2
	local cap = 3 * math.min(math.abs(a), math.abs(b))
	return if math.abs(m) > cap then (if m > 0 then cap else -cap) else m
end

-- A break's root just before its time (side 0) or at it (side 1), from the flat breaks list.
local function breakRow(breaks: { number }, b: number, side: number): CFrame
	local o = b * 15 + 1 + side * 7
	return CFrame.new(breaks[o + 1], breaks[o + 2], breaks[o + 3], breaks[o + 4], breaks[o + 5], breaks[o + 6], breaks[o + 7])
end

-- Between samples the HumanoidRootPart moves on a cubic with limited tangents, as the scene samples
-- a root track; it turns spherically. Where it jumps (a pin taking hold or letting go) nothing
-- interpolates across the jump, and no tangent reaches over it.
function Scene.root(actor: string, s: number): CFrame
	local track = Roots[actor]
	assert(track, "ScenePackage: no actor " .. tostring(actor))
	local rows, frames, fps, s0 = track.rows, track.frames, track.fps, track.s0
	local x = math.clamp(s - s0, 0, (frames - 1) / fps) * fps
	local i = math.floor(x)
	if i >= frames - 1 then
		return rowAt(rows, frames - 1)
	end
	local u = x - i
	local a = rowAt(rows, i)
	if u < 1e-9 then
		return a
	end
	local breaks = track.breaks or {}
	local function jump(lo: number, hi: number): number?
		for b = 0, #breaks // 15 - 1 do
			local c = breaks[b * 15 + 1]
			if s0 + lo / fps + 1e-9 < c and c <= s0 + hi / fps + 1e-9 then
				return b
			end
		end
		return nil
	end
	local within = jump(i, i + 1)
	if within ~= nil then
		local t, t0, t1, c = s0 + x / fps, s0 + i / fps, s0 + (i + 1) / fps, breaks[within * 15 + 1]
		if t < c - 1e-9 then
			return a:Lerp(breakRow(breaks, within, 0), (t - t0) / (c - t0))
		end
		return breakRow(breaks, within, 1):Lerp(rowAt(rows, i + 1), (t - c) / math.max(1e-12, t1 - c))
	end
	local function p(k: number, axis: number): number
		return rows[k * 7 + axis]
	end
	local h00, h10 = 2 * u ^ 3 - 3 * u ^ 2 + 1, u ^ 3 - 2 * u ^ 2 + u
	local h01, h11 = -2 * u ^ 3 + 3 * u ^ 2, u ^ 3 - u ^ 2
	local pos = {}
	local before, after = i > 0 and jump(i - 1, i) == nil, i + 2 < frames and jump(i + 1, i + 2) == nil
	for axis = 1, 3 do
		local step = p(i + 1, axis) - p(i, axis)
		local m1 = if before then limited(p(i, axis) - p(i - 1, axis), step) else step
		local m2 = if after then limited(step, p(i + 2, axis) - p(i + 1, axis)) else step
		pos[axis] = h00 * p(i, axis) + h10 * m1 + h01 * p(i + 1, axis) + h11 * m2
	end
	local _, _, _, r00, r01, r02, r10, r11, r12, r20, r21, r22 = a:Lerp(rowAt(rows, i + 1), u):GetComponents()
	return CFrame.new(pos[1], pos[2], pos[3], r00, r01, r02, r10, r11, r12, r20, r21, r22)
end

function Scene.socket(actor: string, landmark: string, s: number): CFrame
	local name, t = Scene.clipAt(actor, s)
	local clip = Sockets[actor][name]
	local rows = clip.sockets[landmark]
	assert(rows, "ScenePackage: no socket " .. tostring(landmark) .. " on " .. tostring(actor))
	return sampleRows(rows, clip.frames, clip.fps, t)
end

function Scene.socketWorld(actor: string, landmark: string, s: number): CFrame
	return Scene.root(actor, s) * Scene.socket(actor, landmark, s)
end

-- The camera as render_shot's camera gives it: between samples it interpolates (a shot that blends in
-- too); across a hard cut nothing blends, and it switches at the clock event between the two samples,
-- else at the incoming sample (cam.cuts holds the time).
function Scene.camera(r: number): (CFrame, number, string)
	assert(Camera, "ScenePackage: this scene has no game camera")
	local cam = Camera :: any
	local x = math.clamp((r - cam.r0) * cam.fps, 0, cam.frames - 1)
	local i = math.floor(x)
	if i >= cam.frames - 1 then
		local k = cam.frames - 1
		return rowAt(cam.rows, k), cam.fov[k + 1], cam.shotNames[cam.shot[k + 1]]
	end
	local u = x - i
	local k: number? = if u < 1e-6 then i elseif 1 - u < 1e-6 then i + 1 else nil
	local cut = (cam.cuts or {})[i + 1]
	if k == nil and cut ~= nil then
		k = if cam.r0 + x / cam.fps < cut - 1e-9 then i else i + 1
	end
	if k ~= nil then
		return rowAt(cam.rows, k), cam.fov[k + 1], cam.shotNames[cam.shot[k + 1]]
	end
	local name = if u < 0.5 then cam.shot[i + 1] else cam.shot[i + 2]
	return rowAt(cam.rows, i):Lerp(rowAt(cam.rows, i + 1), u), cam.fov[i + 1] + (cam.fov[i + 2] - cam.fov[i + 1]) * u,
		cam.shotNames[name]
end

-- The KeyframeSequence at a clip's path, once imported (nil when it is not there).
function Scene.sequence(name: string): Instance?
	local path = Meta.clips[name]
	if not path then
		return nil
	end
	local node: Instance = game
	for part in string.gmatch(path, "[^%.]+") do
		local child = node:FindFirstChild(part)
		if not child then
			return nil
		end
		node = child
	end
	return node
end

return Scene
'''


# ------------------------------------------------------------------ reload
def load(folder: Path) -> dict[str, Any]:
    """A scene record (unsaved, no id) from a package folder, its blobs stored, plus what the
    manifest says it should equal."""
    folder = Path(folder)
    manifest_path = folder / "package.json"
    if not manifest_path.is_file():
        raise ValueError(f"{folder} has no package.json; export_scene_package writes one")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT:
        raise ValueError(f"unsupported package format {manifest.get('format')!r}; this reads {FORMAT}")
    content = json.loads((folder / "scene.json").read_text(encoding="utf-8"))
    for sha in blob_refs(content):
        path = folder / "blobs" / f"{sha}.json"
        if not path.is_file():
            raise ValueError(f"the package is missing blob {sha[:12]}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if digest(data) != sha:
            raise ValueError(f"blob {sha[:12]} does not match its hash")
        SC.put_blob(data)
    return dict(record=content, manifest=manifest, identical=digest(content) == manifest.get("scene_digest"))
