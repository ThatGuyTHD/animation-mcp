"""MCP tool for M8: a reference video (or its landmark track) to R6 key poses in a new session."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

from . import kinematics as K
from . import video_reference as VR

ESTIMATORS = ("mediapipe", "onnxruntime")
GAP = 0.15  # seconds: the longest stretch a point may go missing and still be bridged



def _estimate(video: str, estimator: str) -> dict[str, Any]:
    import importlib.util

    if importlib.util.find_spec(estimator) is None:
        raise ValueError(
            f"estimating landmarks from a video needs a pose estimator, and {estimator} is not installed "
            "(adding it is the user's decision). Pass a landmark track instead: a JSON file in the "
            f"'{VR.FORMAT}' format (see animmcp://docs/video-reference).")
    raise ValueError(f"the {estimator} adapter is not built yet; pass a landmark track ('{VR.FORMAT}')")


MAX_SECONDS = 600.0  # the longest span of video one draft covers


def _finite(label: str, value, low: Optional[float] = None, high: Optional[float] = None) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    if (low is not None and value < low) or (high is not None and value > high):
        raise ValueError(f"{label} must be from {low} to {high}" if high is not None else f"{label} must be at least {low}")
    return float(value)


def _read_track(path: Path) -> dict[str, Any]:
    if path.read_bytes()[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise ValueError(f"{path} is saved as UTF-16; save the landmark track as UTF-8")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{path} is not a readable JSON landmark track: {e}") from None
    try:
        return VR.read_track(data)
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from None


def _looks_like_json(path: Path) -> bool:
    """A landmark track saved under another extension: its first character, past a byte order mark and
    whitespace, opens a JSON object."""
    raw = path.read_bytes()[:64]
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):  # UTF-16 text (read_track says so)
        return True
    head = raw.lstrip(b"\xef\xbb\xbf \t\r\n")
    return head[:1] == b"{"


def _source_video(track: dict[str, Any], path: Path) -> Optional[str]:
    """The video a track names, found as given or beside the track."""
    named = track["source"].get("video")
    if not isinstance(named, str) or not named:
        return None
    for candidate in (Path(named), path.parent / named):
        if candidate.is_file():
            return str(candidate)
    return None


def _angle(a: K.Vec3, b: K.Vec3) -> float:
    return round(math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(K.vnorm(a), K.vnorm(b)))))), 1)


def register(mcp, registry, S, new_session_tool, export_base):
    from PIL import Image
    from mcp.server.fastmcp import Image as MCPImage

    from .compiler import compile_plan
    from .engine_fallback import FallbackEngine
    from .geometry import world_transforms
    from .schemas import Beat, Plan, StyleSpec

    @new_session_tool()
    def import_video_reference(source: str, name: str = "", keys: Optional[list[int]] = None,
                               start: Optional[float] = None, end: Optional[float] = None,
                               smoothing: float = 0.05, min_gap: float = 0.12, prominence: float = 0.3,
                               camera_pitch: float = 0.0, fps: int = 60, engine: str = "",
                               estimator: str = "mediapipe") -> list:
        """Draft R6 key poses from a reference video, in a NEW session. source: a video file (needs a pose
        estimator) or its landmark track (.json, animmcp-landmarks/1). Points the estimator loses for up
        to 0.15 s are bridged; camera_pitch (degrees the camera looks down) levels the view. Key poses go
        where the motion holds or turns (or at the video frames you give as keys), found on a copy
        smoothed without lag (smoothing: the Gaussian's sigma, seconds) and placed on the raw motion; a
        hold keys its arrival and holds until it leaves. Each key's landmarks (raw, or averaged over a
        hold) become body controls relative to the subject's facing at the first key, at R6 size: pelvis
        turn, lean and tilt; arm directions (shoulder to wrist); legs aimed hip to ankle, a foot on the
        floor placed under its leg (`at`) and kept `planted` at the next keys while the video's foot stays
        put, held there between keys by plant_feet_world (`plants`: each plant's slide, twist, vertical
        error and status); the head's turn and nod; and a pelvis
        offset that places the hips across the floor and stands the rigid legs on it. R6 limbs are rigid,
        so a bent elbow or knee becomes a straight limb along its end points and a deep crouch stands
        higher than the video's. The track must follow the format (+Y up, the subject's own sides) or it
        is refused. Returns a sheet (each key's video frame and R6 pose, from the camera and from the
        side), the keys with how far each R6 limb lies from the key frame's raw landmarks, key_times (the
        keys and where each hold ends, to compare with keys marked by eye), and what the estimator did
        not see. start/end: seconds of the video. keys: video frame numbers. Next: solve_animation,
        render_preview, critique_motion; refine with edit_poses."""
        if not isinstance(source, str) or not source.strip():
            raise ValueError("source is the path to a video or to a landmark track (.json)")
        if not isinstance(name, str):
            raise ValueError("name must be a string")
        if type(fps) is not int or not 1 <= fps <= 240:
            raise ValueError("fps must be an integer from 1 to 240")
        smoothing = _finite("smoothing", smoothing, 0.0, 1.0)
        min_gap = _finite("min_gap", min_gap, 0.0, 10.0)
        prominence = _finite("prominence", prominence, 0.0, 1e3)
        camera_pitch = _finite("camera_pitch", camera_pitch, -89.0, 89.0)
        start = None if start is None else _finite("start", start, 0.0, 86400.0)
        end = None if end is None else _finite("end", end, 0.0, 86400.0)
        if start is not None and end is not None and end <= start:
            raise ValueError("end must be after start")
        if estimator not in ESTIMATORS:
            raise ValueError(f"estimator is one of {list(ESTIMATORS)}")
        if keys is not None and (not isinstance(keys, list) or any(type(k) is not int for k in keys)):
            raise ValueError("keys are video frame numbers (integers)")
        path = Path(source)
        if not path.is_file():
            raise ValueError(f"no file at {source}")
        if path.suffix.lower() == ".json" or _looks_like_json(path):
            track = _read_track(path)
            video = _source_video(track, path)
        else:
            video = str(path)
            track = VR.read_track(_estimate(video, estimator))
        rate, everything = track["fps"], track["frames"]
        total = len(everything)
        first = 0 if start is None else int(math.floor(start * rate + 1e-9))
        last = total - 1 if end is None else min(total - 1, int(math.ceil(end * rate - 1e-9)))
        if first > total - 1:
            raise ValueError(f"start {start} s is past the track's last frame ({total} frames at {rate:g} fps)")
        if last - first < 2:
            left = max(0, last - first + 1)
            raise ValueError(f"start/end leave {left} frame{'' if left == 1 else 's'}; at least 3 are needed")
        if (last - first) / rate > MAX_SECONDS:
            raise ValueError(f"the span is {(last - first) / rate:.0f} s of video; draft at most {MAX_SECONDS:g} s at a "
                             "time (start/end pick the part)")
        frames = VR.level(everything[first:last + 1], camera_pitch)
        frames, filled = VR.fill_gaps(frames, max(1, round(GAP * rate)))
        notes: list[str] = VR.check_conventions(frames)
        if VR.hips_held(frames):
            frames = VR.rebuild_travel(frames)
            notes.append("the track holds its hips still, within 3 cm (hip-centred, as MediaPipe's world landmarks are, "
                         "relative to a pelvis root, or a subject standing in place): their travel is rebuilt from the "
                         "foot it stands on; a jump's height cannot be")
        if keys:
            outside = sorted({k for k in keys if not first <= k <= last})
            if outside:
                raise ValueError(f"keys {outside} are outside the frames used ({first}..{last})")
            chosen = sorted({k - first for k in keys})
            picked = dict(keys=chosen, kinds=["given"] * len(chosen), holds={})
            how = "given"
        else:
            picked = VR.pick_keys(frames, rate, smoothing=smoothing, min_gap=min_gap, prominence=prominence)
            how = "detected"
        at = next((j for j in (VR.nearest_seen(frames, k, VR.TORSO) for k in picked["keys"]) if j is not None), None)
        if at is None:
            if not any(VR.sees(f, VR.TORSO) for f in frames):
                raise ValueError(f"no frame shows the torso (both hips and shoulders with visibility of at least "
                                 f"{VR.VISIBLE}), so there is no body to draft")
            raise ValueError(f"no key pose shows the torso (both hips and shoulders) within {VR.NEAR} frames")
        lib_rig = "r6_classic"
        rig = S.lib.rig(lib_rig)
        ref = VR.Reference(frames, at, rig)
        heads = VR.smooth(frames, smoothing * rate)

        def draft(replace):
            poses, rows = VR.poses_for(frames, rate, picked["keys"], ref, offset=first, kinds=picked["kinds"],
                                       holds=picked["holds"], heads=heads, out_fps=fps, replace=frozenset(replace))
            if not poses:
                raise ValueError("no key pose shows the torso")
            shift = poses[0]["time"]  # a skipped first key: start the draft at the first kept pose
            for p in poses:
                p["time"] = round(p["time"] - shift, 4)
            plan = Plan(name=name or path.stem, rig=lib_rig, fps=fps, loop=False, intent="general",
                        priority="Action", timing_profile=None, style=StyleSpec(base=None))
            for p in poses:
                plan.beats.append(Beat(id=p["id"], t=p["time"], dur=0, joints={}, joint_quaternions={},
                                       root_offset=None, body=p["body"], ease="spline", hold=p.get("hold", 0),
                                       note=p["note"]))
            # rigid legs are not held between keys by themselves: plant each foot while the video's stays put
            # (its bottom centre over the spot, the Torso height putting its lowest corner on the floor)
            times = {p["id"]: p["time"] for p in poses}
            # the drafted legs follow the video: plants keep the other leg as drafted (its own swing-up clears the
            # floor at keys), and a leg the plants' body height still dips under the floor is reported
            plan.world_plants = [dict(foot=span["foot"], free_leg_swing_deg=0, start=times[span["from_beat"]],
                                      end=round(times[span["from_beat"]] + (span["frames"][1] - span["frames"][0]) / rate, 4))
                                 for span in VR.plant_spans(rows, frames, ref, offset=first)
                                 if (span["frames"][1] - span["frames"][0]) / rate >= 1.5 / fps]  # a frame or two
            program = compile_plan(plan, S.lib)
            solver = FallbackEngine()  # the solved key poses, to measure against the video
            try:
                solver.new_scene(rig.raw, fps)
                solver.solve(program)
                bake = solver.bake()
            finally:
                solver.close()
            return poses, rows, shift, plan, program, bake

        def leg_at_key(program, bake, row, limb):
            f = program.beat_frames[row["id"]]
            _, rot = world_transforms(rig, {j: bake.local_quats[j][f] for j in bake.joints}, bake.root_pos[f])
            return K.qrot(rot[ref.parts[limb]], ref.axes[limb])

        # A planted foot whose rigid leg leans more than PLANT_TILT from the video's at a key steps there
        # instead (placed anew), so the legs stay near the video's; a few passes settle it.
        replace: set[tuple[int, str]] = set()
        for _ in range(4):
            poses, rows, shift, plan, program, bake = draft(replace)
            leaning = {(row["frame"], limb) for row in rows if "skipped" not in row
                       for limb, how in row["feet"].items() if how == "planted" and limb in row["measured"]
                       and _angle(leg_at_key(program, bake, row, limb), row["measured"][limb]) > VR.PLANT_TILT}
            if not leaning - replace:
                break
            replace |= leaning
        S.plan = None
        S.program = None
        S.bake = None
        S.rig_name = lib_rig
        S.fps = fps
        engine_name = S.ensure_engine(engine)
        S.plan = plan
        S.mark_dirty()
        out_dir = Path(export_base()) / S.session_id / "video_reference"
        stills: dict[int, Path] = {}
        if video:
            info = VR.probe(video)
            extracted = VR.extract_frames(video, out_dir / "frames")
            if abs(info["fps"] - rate) > 0.005 * rate:
                notes.append(f"the track runs at {rate:g} fps and the video at {info['fps']:g} fps; "
                             "video frames are matched by time")
            for row in rows:
                index = int(round(row["frame"] / rate * info["fps"]))
                if index < len(extracted):
                    stills[row["frame"]] = extracted[index]
                else:
                    notes.append(f"video frame {index} (track frame {row['frame']}) is not in the video "
                                 f"({len(extracted)} frames); the sheet shows the landmarks")
        kept = [r for r in rows if "skipped" not in r]
        side_landmarks = K.qrot(K.qconj(ref.q0), (1.0, 0.0, 0.0))  # the subject's right at the first key
        local = [r.get("landmarks_from", r["frame"]) - first for r in kept]
        front = VR.figure(frames, local, (VR.PANEL, VR.PANEL), toward=(0.0, 0.0, 1.0))
        side = VR.figure(frames, local, (VR.PANEL, VR.PANEL), toward=side_landmarks)
        report, sheet_rows = [], []
        for row, k in zip(kept, local):
            f = program.beat_frames[row["id"]]
            joints = {j: bake.local_quats[j][f] for j in bake.joints}
            _, rot = world_transforms(rig, joints, bake.root_pos[f])
            # against the key frame's own raw landmarks (or what stood in for a limb it does not show)
            errors = {limb: _angle(K.qrot(rot[ref.parts[limb]], ref.axes[limb]), row["raw"].get(limb, row["measured"][limb]))
                      for limb in VR.LIMBS if limb in row["measured"]}
            entry = dict(frame=row["frame"], time=round(row["time"] - shift, 4), id=row["id"], kind=row["kind"],
                         limb_error_deg=errors)
            if "head" in row["measured"] and ref.anatomy.head:
                entry["head_error_deg"] = _angle(K.qrot(rot[ref.anatomy.head], (0.0, 0.0, -1.0)),
                                                 row["measured"]["head"])
            if "hold_until" in row:
                entry.update(hold=round((row["hold_until"] - row["frame"]) / rate, 4), hold_until=row["hold_until"])
            for extra in ("landmarks_from", "landmarks_averaged", "borrowed", "unseen", "notes"):
                if row.get(extra):
                    entry[extra] = row[extra]
            feet = {k: v for k, v in row.get("feet", {}).items() if v != "aimed"}
            if feet:
                entry["feet"] = feet
            report.append(entry)
            actor = VR.r6_actor(rig, bake, f)
            video_still = Image.open(stills[row["frame"]]).convert("RGB") if row["frame"] in stills else None
            worst = max(errors.values()) if errors else 0.0
            text = [f"{row['id']}: video frame {row['frame']}, t {entry['time']:.2f} s"
                    + (f", holds to frame {row['hold_until']}" if "hold_until" in row else ""),
                    f"R6 limbs within {worst:.1f} deg of the video's"
                    + (f"; not seen: {', '.join(row['unseen'])}" if row.get("unseen") else "")
                    + (f"; landmarks from frame {row['landmarks_from']}" if row.get("landmarks_from") else "")]
            sheet_rows.append(([video_still or front[k], VR.render_r6(actor, ref, (VR.PANEL, VR.PANEL)), side[k],
                                VR.render_r6(actor, ref, (VR.PANEL, VR.PANEL), toward=(1.0, 0.0, 0.0))], text))
        for row in rows:
            if "skipped" in row:
                notes.append(f"key at video frame {row['frame']} skipped: {row['skipped']}")
        sheet = VR.sheet(sheet_rows, out_dir / "sheet.png")
        landmarks = out_dir / "landmarks.json"
        landmarks.write_text(json.dumps(VR.write_track(rate, frames, dict(track["source"], first_frame=first,
                                                                           camera_pitch=camera_pitch),
                                                       track.get("size"))), encoding="utf-8")
        hold_ends = {r["hold_until"] for r in report if "hold_until" in r}
        result = dict(session_id=S.session_id, engine=engine_name, rig=lib_rig, fps=fps, keys=report,
                      key_times=sorted({r["frame"] for r in report} | hold_ends), key_selection=how,
                      video_fps=rate, frames_used=[first, last], camera_pitch=camera_pitch,
                      facing_deg=round(ref.yaw, 1), scale_studs_per_metre=round(ref.scale, 3),
                      worst_limb_error_deg=max((max(r["limb_error_deg"].values()) for r in report
                                                if r["limb_error_deg"]), default=None),
                      bridged={j: [[a + first, b + first] for a, b in spans] for j, spans in filled.items()},
                      plants=[{k: d.get(k) for k in ("foot", "start", "end", "steps", "shuffles", "max_slide", "max_twist_deg",
                                                    "max_vertical_error", "eases_onto_floor", "release_frames", "status",
                                                    "failed_because", "warnings", "both_feet_up", "other_leg_dips") if k in d}
                              for d in bake.diagnostics if d.get("kind") == "world_plant"],
                      body=[dict(beat=b["beat"], **{k: c[k] for k in ("control", "status", "note") if c.get(k)})
                            for b in program.body for c in b["controls"]
                            if c.get("status") not in ("reached", "placed", "aimed", None)][:12],
                      notes=notes, files=dict(sheet=str(sheet), landmarks=str(landmarks)),
                      next="solve_animation, render_preview, critique_motion; refine with edit_poses")
        if how == "detected":
            result["jitter_mm"] = [round(1000 * x, 1) for x in picked["jitter"]]
        if video:
            result["video"] = dict(path=video, fps=round(info["fps"], 4), frames=len(extracted))
        return [MCPImage(path=str(sheet)), json.dumps(result)]

    return dict(import_video_reference=import_video_reference)
