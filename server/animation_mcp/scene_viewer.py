"""The scrubbable scene viewer (M7): a static page (assets/viewer) plus data.js that this module
precomputes, served from an export directory by http_serve.

One frame per game-camera sample (the game's frame rate on the real clock; 60 Hz without a camera):
the story time, the clock's speed, every actor's parts as world CFrames (the scene's poses: clips on
the clock, game roots, pins) and the game camera (CFrame, vertical FOV, shot). Plus what the timeline
shows: windows, beats, shots, each actor's clips and pinned spans, markers in story and real time,
seams, and the readability sweep's flagged and noted spans.

The page shows those frames and nothing in between, as the game does (1x walks them at the game's
rate; slower rates repeat them; scrubbing lands on the nearest), and draws them as render_shot does:
R6 boxes and the cylinder head in raw WebGL with a depth buffer, the same palette, camera-relative key
and fill light, floor grid, fog and outlines. A frame the page shows matches render_shot's frame of that
sample except at silhouette and grid-line edges and in rounding (on the Moonshot catch, 99.7% of pixels
identical and under 0.1% more than 2 levels apart).

The readability sweep runs through the game camera and through each saved camera, and the page shows
the findings of the camera on screen only.
"""

from __future__ import annotations

import json
import math
import shutil
import time
from pathlib import Path
from typing import Any, Optional

from . import kinematics as K
from . import scene as SC
from .game_context import CF
from .raycast import HEAD_HALF_HEIGHT, HEAD_RADIUS, PinholeCamera
from .shot_render import ACTOR_COLORS, PART_SHADE, resolve_camera

FORMAT = "animmcp-scene-viewer/1"
DIGITS = 5


def _row(p: K.Vec3, q: K.Quat, previous: Optional[list[float]]) -> list[float]:
    q = K.qnorm(q)
    if previous is not None and sum(a * b for a, b in zip(q, previous[3:])) < 0:
        q = tuple(-v for v in q)
    return [round(v, DIGITS) for v in (*p, *q)]


def _shapes(rig) -> list[dict[str, Any]]:
    """The volumes render_shot draws for a rig's parts (the R6 head as a cylinder)."""
    out = []
    for part, info in rig.raw.get("parts", {}).items():
        if part == "Head" and rig.raw.get("rig_type") == "R6":
            out.append(dict(name=part, shape="cylinder", half=[HEAD_RADIUS, HEAD_HALF_HEIGHT, HEAD_RADIUS]))
        else:
            out.append(dict(name=part, shape="box", half=[s / 2 for s in info["size"]]))
        out[-1]["shade"] = PART_SHADE.get(part, 0.9)
    return out


def build(record: dict[str, Any], clip_revisions: Optional[dict[str, Any]] = None, sweep: bool = True,
          sweep_size: tuple[int, int] = (240, 135)) -> dict[str, Any]:
    """Everything the page needs, as one JSON-ready dict."""
    from . import beat_sheet as BS
    from . import chains as CH
    from . import readability as R
    from . import shot_render as SR

    poser = SC.ScenePoser(record, clip_revisions)
    clock = poser.clock
    has_camera = bool(record.get("cameras"))
    camera = poser.camera if has_camera else None
    rate = camera.fps if camera else 60.0
    r0 = camera.r[0] if camera else 0.0
    frames = len(camera.r) if camera else int(round(clock.duration * rate)) + 1
    times = [r0 + i / rate for i in range(frames)]
    actors = list(poser.actors)
    shapes = {a: _shapes(poser.actors[a].rig) for a in actors}
    poses: dict[str, list[float]] = {a: [] for a in actors}
    last: dict[tuple[str, str], list[float]] = {}
    story, speed, owner, pinned = [], [], {a: [] for a in actors}, {a: [] for a in actors}
    clip_index = {a: {c.name: i for i, c in enumerate(poser.actors[a].clips)} for a in actors}
    for r in times:
        s = clock.story(r)
        story.append(round(s, 7))
        speed.append(round(clock.speed_after(r), 5))
        at = poser.pose(s)
        for a in actors:
            pose = at[a]
            for part in shapes[a]:
                frame = pose.part_frame(part["name"])
                row = _row(frame.p, frame.quat(), last.get((a, part["name"])))
                last[(a, part["name"])] = row
                poses[a].extend(row)
            owner[a].append([clip_index[a][pose.clip], round(pose.frame, 3)])
            pinned[a].append(pose.pinned_by)
    data: dict[str, Any] = dict(
        format=FORMAT, created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        name=record.get("name") or "scene", scene_id=record["scene_id"], scene_revision=record["revision"],
        revisions=poser.provenance(), floor_y=poser.floor_y, rate=rate, r0=r0, frames=frames, s=story, speed=speed,
        clock=dict(story_end=clock.story_end, duration=clock.duration,
                   segments=[[g.r0, g.r1, g.s0, g.s1, g.a, g.b] for g in clock.segments],
                   windows=clock.window_times, beats=clock.beats),
        actors=[dict(name=a, color=list(ACTOR_COLORS[i % len(ACTOR_COLORS)]), parts=shapes[a],
                     clips=[dict(name=c.name, start=c.start, length=round(c.length, 6), revision=c.revision,
                                 session_id=c.session_id) for c in poser.actors[a].clips],
                     owner=owner[a], pinned=_pinned_spans(pinned[a], times, story))
                for i, a in enumerate(actors)],
        poses={a: poses[a] for a in actors})
    if camera is not None:
        rows: list[list[float]] = []
        for frame in camera.frames:
            rows.append(_row(frame.p, frame.quat(), rows[-1] if rows else None))
        names = list(dict.fromkeys(camera.shot))
        data["camera"] = dict(rows=[v for row in rows for v in row], fov=[round(v, 4) for v in camera.fov],
                              shot=[names.index(n) for n in camera.shot], shot_names=names)
        data["shots"] = [dict(name=s["name"], r0=round(s["r0"], 6), r1=round(s["r1"], 6)) for s in camera.shots()]
    saved = {}
    for name in record.get("custom_cameras") or {}:
        frame, fov, _ = resolve_camera({"name": name}, record, poser, 0.0)
        saved[name] = dict(row=_row(frame.p, frame.quat(), None), fov=fov)
    data["saved_cameras"] = saved
    markers = []
    for a in actors:
        for c in poser.actors[a].clips:
            try:
                from .scene_package import _clip_material

                _, prog, _ = _clip_material(c)
            except (OSError, ValueError, KeyError):
                continue
            for m in prog.markers:
                s = c.start + m.frame / prog.fps
                markers.append(dict(actor=a, clip=c.name, name=m.name, value=m.value, s=round(s, 6),
                                    r=round(clock.real(s), 6)))
    data["markers"] = sorted(markers, key=lambda m: (m["r"], m["name"]))
    try:
        report = CH.check(record, poser)
        data["seams"] = [dict(actor=a, seam=s["seam"], kind=s["kind"], s=s["handoff"]["story"], r=s["handoff"]["real"],
                              flags=[f["message"] for f in s["flags"]], notes=[n["message"] for n in s["notes"]])
                         for a, chain in report["chains"].items() for s in chain["seams"]]
    except (ValueError, KeyError) as error:
        data["seams"], data["seams_error"] = [], str(error)
    def swept(spec: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
        """Flagged and noted spans through one camera; a span ends where its last frame ends."""
        result = SR.sweep(record, poser, [(r0, times[-1])], camera=spec, width=sweep_size[0], height=sweep_size[1])
        rows: list[dict[str, Any]] = []
        for kind, found in (("flag", result["flagged"]), ("note", result["noted"])):
            for row in found:
                rows.append(dict(kind=kind, key=row["key"], check=row["check"], r0=round(row["r0"], 6),
                                 r1=round(row["r1"] + 1 / rate, 6), s0=round(row["s0"], 6), s1=round(row["s1"], 6),
                                 message=row["message"]))
        if record.get("expectations"):
            for row in R.expectation_findings(record["expectations"], result["frames"], clock):
                rows.append(dict(kind="flag", key=row.get("key", "expectation"), check="expectation",
                                 r0=round(row.get("r0", 0.0), 6), r1=round(row.get("r1", 0.0) + 1 / rate, 6),
                                 s0=row.get("s0", 0.0), s1=row.get("s1", 0.0), message=row.get("message", "")))
        return sorted(rows, key=lambda f: (f["r0"], f["key"]))

    # Findings depend on the camera, so each camera the page can show carries its own: the game camera's
    # (a shot camera is the game camera inside its shot) and each saved camera's.
    data["flags"] = swept(None) if sweep and has_camera else []
    data["camera_flags"] = {name: swept({"name": name}) for name in saved} if sweep else {}
    if sweep:
        data["sweep"] = dict(samples=frames, size=list(sweep_size),
                             cameras=(["game"] if has_camera else []) + list(saved))
    return data


def _pinned_spans(pins: list[Optional[str]], times: list[float], story: list[float]) -> list[dict[str, Any]]:
    spans: list[dict[str, Any]] = []
    for i, pin in enumerate(pins):
        if pin and spans and spans[-1]["pin"] == pin and spans[-1]["last"] == i - 1:
            spans[-1].update(r1=times[i], s1=story[i], last=i)
        elif pin:
            spans.append(dict(pin=pin, r0=times[i], r1=times[i], s0=story[i], s1=story[i], last=i))
    for span in spans:
        span.pop("last")
    return spans


PAGE_FILES = ("index.html", "viewer.css", "viewer.js", "data.js")


def write(folder: Path, data: dict[str, Any]) -> dict[str, str]:
    """The page (assets/viewer) and its data, into a new or empty folder, or over an earlier viewer
    (a folder holding only the page's files); anything else is refused, never overwritten."""
    from .library import Library

    if folder.exists():
        if not folder.is_dir():
            raise ValueError(f"{folder} is a file; a viewer goes in a folder")
        others = sorted(p.name for p in folder.iterdir() if p.name not in PAGE_FILES)
        if others:
            raise ValueError(f"{folder} holds other files ({', '.join(others[:5])}); a viewer goes in a new or empty "
                             "folder, or replaces an earlier viewer")
    source = Path(Library().assets_dir) / "viewer"
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in ("index.html", "viewer.css", "viewer.js"):
        shutil.copyfile(source / name, folder / name)
        files[name] = str(folder / name)
    text = json.dumps(data, separators=(",", ":"), allow_nan=False)
    (folder / "data.js").write_text(f"window.SCENE = {text};\n", encoding="utf-8")
    files["data.js"] = str(folder / "data.js")
    return files


# ------------------------------------------------------------------ the Python twin of the page's frames
def frame_index(data: dict[str, Any], r: float) -> int:
    """The frame the page shows for real time r: the nearest sample (Math.round, as the page)."""
    return min(max(math.floor((r - data["r0"]) * data["rate"] + 0.5), 0), data["frames"] - 1)


def camera_at(data: dict[str, Any], k: int) -> tuple[CF, float, str]:
    """The game camera on frame k: CFrame, vertical FOV, shot."""
    cam = data["camera"]
    v = cam["rows"][k * 7:k * 7 + 7]
    return CF.from_quat(tuple(v[:3]), tuple(v[3:])), cam["fov"][k], cam["shot_names"][cam["shot"][k]]


def part_at(data: dict[str, Any], actor: str, part: str, k: int) -> CF:
    """An actor's part on frame k, in world space."""
    a = next(x for x in data["actors"] if x["name"] == actor)
    o = (k * len(a["parts"]) + [x["name"] for x in a["parts"]].index(part)) * 7
    v = data["poses"][actor][o:o + 7]
    return CF.from_quat(tuple(v[:3]), tuple(v[3:]))


def project_parts(data: dict[str, Any], r: float, width: int, height: int) -> dict[str, Any]:
    """Each part centre on the frame the page shows at r, through the game camera, in pixels (what the
    page's window.viewer.project() returns)."""
    k = frame_index(data, r)
    frame, fov, _ = camera_at(data, k)
    cam = PinholeCamera(frame, fov, width, height)
    out = {}
    for a in data["actors"]:
        for part in a["parts"]:
            pr = cam.project(part_at(data, a["name"], part["name"], k).p)
            out[f"{a['name']}|{part['name']}"] = None if pr is None else [pr[0], pr[1]]
    return out
