"""MCP tools for scenes: load a game context, render shots on the game's clock, verify conventions."""

from __future__ import annotations

import asyncio
import json
import math
import re
from typing import Any, Optional

from mcp.server.fastmcp import Image

from . import scene as SC
from . import shot_render as SR
from . import readability as R
from .game_context import GameContext


def _round(value: Any, digits: int = 3) -> Any:
    if isinstance(value, float):
        return round(value, digits) if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _round(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_round(v, digits) for v in value]
    return value


def scene_summary(record: dict[str, Any]) -> dict[str, Any]:
    clock = SC.Clock(record["clock"])
    return dict(
        scene_id=record["scene_id"], scene_revision=record["revision"], name=record.get("name"),
        floor_y=record.get("floor_y", 0.0),
        actors={a: [dict(clip=c["name"], session_id=c["session_id"], start=c["start"], revision=c["revision"],
                         **({"captured_revision": c["captured_revision"]} if c.get("captured_revision") is not None else {}))
                    for c in v["clips"]] for a, v in record["actors"].items()},
        seams={a: v["seams"] for a, v in record["actors"].items() if v.get("seams")},
        clock=dict(story_end=clock.story_end, real_duration=round(clock.duration, 4),
                   windows={n: _round({k: w[k] for k in ("rStart", "rAt", "rHold", "rHoldEnd", "rEnd", "sAt", "sEnd")}, 4)
                            for n, w in clock.window_times.items()},
                   held_seconds=round(sum(b - a for a, b in clock.held_spans(R.THRESHOLDS["held_speed"])), 3)),
        shots=(record.get("cameras") or {}).get("shots", []),
        saved_cameras=sorted(record.get("custom_cameras") or {}),
        pins=[dict(id=p["id"], actor=p["actor"], point=p["point"], target_actor=p["target_actor"], target=p["target"],
                   spans=p["spans"]) for p in record.get("pins", [])],
        contacts=[c["id"] for c in record.get("contacts", [])],
        expectations=record.get("expectations", []),
        source={k: v for k, v in (record.get("source") or {}).items() if k != "notes"},
    )


def compact_checks(checks: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if checks.get("contacts"):
        out["contacts"] = [dict(id=c["id"], hand=round(c["hand"], 3), surface=round(c["surface"], 3),
                                **({"blocked_by": [f"{b['side']}: {b['shape']} ({b['samples']})" for b in c["blockers"][:3]]}
                                   if c["blockers"] else {}),
                                **{k: c[k] for k in ("hand_note", "surface_note") if k in c})
                           for c in checks["contacts"]]
    if checks.get("overlap"):
        out["overlap"] = round(checks["overlap"]["value"], 3)
    out["facing"] = {a: ({"lens_deg": round(f["lens_deg"], 1)} if "lens_deg" in f else {})
                     | ({"partner_deg": round(f["partner_deg"], 1)} if "partner_deg" in f else {})
                     | ({"upright": False, "torso_tilt_deg": round(f["torso_tilt_deg"], 1)} if not f["upright"] else {})
                     for a, f in (checks.get("facing") or {}).items()}
    out["face_cover"] = {a: round(v["value"], 3) for a, v in (checks.get("face_cover") or {}).items()
                         if v.get("value") is not None}
    out["in_frame"] = {a: round(v["value"], 3) if v.get("subject", True) else "not in this shot"
                       for a, v in (checks.get("in_frame") or {}).items()}
    beyond = [a for a, v in (checks.get("in_frame") or {}).items() if v.get("beyond_measured_extent")]
    if beyond:
        out["in_frame_beyond_measured_extent"] = beyond
    out["flags"] = [f["message"] for f in checks.get("flags", [])]
    out["notes"] = [f["message"] for f in checks.get("notes", [])]
    return out


def register(mcp, registry):
    export_dir = SC.scene_export_dir

    def _load_game_context(path, actors, pins, contacts, expectations, sessions, revisions, name, floor_y,
                           scene_id, expected_revision, seams=None):
        ctx = GameContext.load(path)
        record = SC.scene_from_game_context(ctx, actors, name=name, sessions=sessions, revisions=revisions,
                                            pins=pins, contacts=contacts, expectations=expectations,
                                            floor_y=floor_y, scene_id=scene_id, seams=seams)
        if scene_id:
            old = SC.load_scene(scene_id)
            record["custom_cameras"] = old.get("custom_cameras", {})
            for actor, a in record["actors"].items():  # seams marked before stay marked
                kept = (old["actors"].get(actor) or {}).get("seams")
                if kept and not a.get("seams"):
                    names = {f"{x['name']}>{y['name']}" for x, y in zip(a["clips"], a["clips"][1:])}
                    a["seams"] = {k: v for k, v in kept.items() if k in names}
            if old.get("beat_sheet"):
                record["beat_sheet"] = old["beat_sheet"]
        record = SC.save_scene(record, expected_revision)
        poser = SC.ScenePoser(record)
        out = scene_summary(record)
        out["revisions"] = poser.provenance()
        stale = [dict(clip=c["name"], captured=c["captured_revision"], used=p["revision"])
                 for a in record["actors"].values() for c in a["clips"]
                 for p in out["revisions"] if p["clip"] == c["name"] and c.get("captured_revision") is not None
                 and p["revision"] != c["captured_revision"]]
        if stale:
            out["context_stale_for"] = stale
            out["stale_note"] = ("These clips moved on since the capture: their poses are current, but root tracks "
                                 "the game derives from them (pendulums, holds) are approximate. Re-capture for exact tracks.")
        out["next"] = "render_shot (window/held/real_times), verify_scene for the convention test"
        return out

    @mcp.tool(structured_output=False)
    async def load_game_context(
        path: str,
        actors: dict[str, list[str]],
        pins: Optional[list[dict[str, Any]]] = None,
        contacts: Optional[list[dict[str, Any]]] = None,
        expectations: Optional[list[dict[str, Any]]] = None,
        sessions: Optional[dict[str, str]] = None,
        revisions: Optional[dict[str, Any]] = None,
        name: str = "",
        floor_y: Optional[float] = None,
        scene_id: Optional[str] = None,
        expected_revision: Optional[int] = None,
        seams: Optional[dict[str, dict[str, str]]] = None,
    ) -> str:
        """Load a game context (captured by running the game's own modules; format in
        animmcp://docs/game-context) into a durable scene. Review context only: it never changes
        a session's plan or exported clip.
        actors: {actor: [clip names in play order]} on the context clock, e.g.
          {"caster": ["C_Open", "C_Finale"], "victim": ["V_Open", "V_Flight", "V_Finale"]}.
        sessions: {clip: session_id} (default: the context's notes.clip_sources).
        revisions: {clip: n} pins a saved revision; default 'latest' (edits show up on re-render).
        pins: one actor's point follows another's, re-deriving its root translation per frame
          (rotation from its captured track), e.g. {"id":"grip","actor":"victim",
          "point":{"joint":"Head","offset":[0,0.5,0]}, "target":{"actor":"caster","landmark":
          "Right ArmTip","offset":[0,-0.47,0]}, "spans":[[0.2333,1.35],[3.3,5.35]]}. Offsets are
          in the joint's axes. Without contacts, each pin declares a contact (target limb's last
          0.5 studs vs the pinned part's surface within 0.3 studs).
        expectations: [{actor, check (facing_lens, facing_partner, contact_hand, contact_surface,
          overlap, face_cover, in_frame), range:[lo,hi], span:{story:[a,b]}|{real:[a,b]}|{window},
          acknowledge}]; values outside are flagged. acknowledge=true also declares the check's own
          flags (in_frame, overlap, contact) expected there: inside the span, where the value is in
          range, they become notes naming the expectation (a close-up framing one body on purpose).
          Pass scene_id to rebuild an existing scene in place.
        seams marks where one clip hands an actor to the next: {actor: {"ClipA>ClipB":
          "continuous" | "cut"}} (check_chain measures them)."""
        return json.dumps(await asyncio.to_thread(
            _load_game_context, path, actors, pins, contacts, expectations, sessions, revisions, name, floor_y,
            scene_id, expected_revision, seams))

    @mcp.tool()
    def list_scenes() -> dict:
        """Durable scenes in this state directory."""
        return {"scenes": SC.list_scenes()}

    @mcp.tool(structured_output=False)
    async def get_scene(scene_id: str, revision: Optional[int] = None) -> str:
        """A scene's actors, clips (and which session revisions they would use now), clock windows,
        shots, saved cameras, pins, contacts and expectations."""
        def run():
            record = SC.load_scene(scene_id, revision)
            out = scene_summary(record)
            try:
                out["revisions"] = SC.ScenePoser(record).provenance()
            except ValueError as error:
                out["revisions_unavailable"] = str(error)
            return out
        return json.dumps(await asyncio.to_thread(run))

    def _update_scene(scene_id, expected_revision, clips, pins, contacts, expectations, cameras, floor_y, name,
                      seams=None):
        record = SC.load_scene(scene_id)
        from .chains import validate_seams

        for actor, marks in validate_seams(record["actors"], seams).items():
            if marks:
                record["actors"][actor]["seams"] = marks
            else:
                record["actors"][actor].pop("seams", None)
        rigs = {}
        for a, v in record["actors"].items():
            first = v["clips"][0]
            captured = first.get("captured_revision")
            rigs[a] = SC.read_clip(first, captured if captured is not None else first["revision"]).rig
        for clip_name, revision in (clips or {}).items():
            found = [c for a in record["actors"].values() for c in a["clips"] if c["name"] == clip_name]
            if not found:
                raise ValueError(f"no clip {clip_name!r} in this scene")
            found[0]["revision"] = revision
        if pins is not None:
            record["pins"] = SC.normalize_pins(pins, rigs)
            if contacts is None:
                record["contacts"] = SC.normalize_contacts(None, record["pins"], rigs)
        if contacts is not None:
            record["contacts"] = SC.normalize_contacts(contacts, record["pins"], rigs)
        if expectations is not None:
            record["expectations"] = SC.normalize_expectations(
                expectations, record["actors"], SC.Clock(record["clock"]), [c["id"] for c in record.get("contacts", [])])
        for cam_name, spec in (cameras or {}).items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", cam_name):
                raise ValueError("camera names are identifiers")
            saved = record.setdefault("custom_cameras", {})
            if spec is None:
                saved.pop(cam_name, None)
            else:
                saved[cam_name] = SR.validate_camera_spec(spec)
        if floor_y is not None:
            record["floor_y"] = float(floor_y)
        if name:
            record["name"] = name
        record = SC.save_scene(record, expected_revision)
        return scene_summary(record)

    @mcp.tool(structured_output=False)
    async def update_scene(
        scene_id: str,
        expected_revision: Optional[int] = None,
        clips: Optional[dict[str, Any]] = None,
        pins: Optional[list[dict[str, Any]]] = None,
        contacts: Optional[list[dict[str, Any]]] = None,
        expectations: Optional[list[dict[str, Any]]] = None,
        cameras: Optional[dict[str, Any]] = None,
        floor_y: Optional[float] = None,
        name: str = "",
        seams: Optional[dict[str, dict[str, str]]] = None,
    ) -> str:
        """Change a scene record (its revision bumps only when something changed).
        clips: {clip: revision number | 'latest'}; pins/contacts/expectations replace the lists
        (see load_game_context); cameras: {name: {position, look_at, fov} | {cframe, fov} | null}
        saves named cameras for render_shot(camera={"name": ...}); seams {actor: {"ClipA>ClipB":
        "continuous" | "cut"}} replaces that actor's seam marks ({} clears them)."""
        return json.dumps(await asyncio.to_thread(_update_scene, scene_id, expected_revision, clips, pins, contacts,
                                                  expectations, cameras, floor_y, name, seams))

    def _render(scene_id, real_times, story_times, window, held, camera, clip_revisions, width, height, max_frames,
                checks, sweep, crop_aspect, style, annotate, label):
        record = SC.load_scene(scene_id)
        poser = SC.ScenePoser(record, clip_revisions)
        if not label:
            label = (f"window-{window}" if window else "held" if held else "frames")
            if camera:
                label += "-" + str(camera.get("name") or camera.get("shot") or "custom")
        label = re.sub(r"[^A-Za-z0-9_.-]", "_", label)[:64]
        spans = []
        if checks and sweep not in (None, False):
            spans = SR.sweep_spans(poser.clock, window=window, held=held, spec=None if sweep is True else sweep,
                                   camera_track=poser.camera if record.get("cameras") else None)
            if not spans:
                raise ValueError("sweep=true covers the selection's window or held spans; with real_times or "
                                 "story_times pass sweep=[r0, r1], {shot: name} or {window: name}")
        elif checks and sweep is None:
            spans = SR.sweep_spans(poser.clock, window=window, held=held)
        result = SR.render_shot(record, poser, export_dir(record) / label, real_times=real_times,
                                story_times=story_times, window=window, held=held, camera=camera, width=width,
                                height=height, max_frames=max_frames, checks=checks, label=label,
                                crop_aspect=crop_aspect, annotate=annotate, style=style)
        frames = []
        for f in result["frames"]:
            frames.append(dict(r=round(f["r"], 4), s=round(f["s"], 4), speed=round(f["speed"], 3), held=f["held"],
                               shot=f["shot"], window=f["window"], reason=f["reason"], fov=round(f["fov"], 2),
                               clips={a: f"{c['clip']} f{c['frame']:.2f}" + (f" pinned:{c['pinned_by']}" if c.get("pinned_by") else "")
                                      for a, c in f["clips"].items()},
                               **(compact_checks(f["checks"]) if checks else {}), file=f["file"]))
        out: dict[str, Any] = dict(scene_id=record["scene_id"], scene_revision=record["revision"],
                                   revisions=poser.provenance(), frames=frames, sheet=result["sheet"],
                                   thresholds=R.THRESHOLDS_VERSION)
        if result.get("picks_left_out"):
            out["picks_left_out"] = result["picks_left_out"]
        moved = [p for p in out["revisions"] if p.get("captured_revision") is not None
                 and p["revision"] != p["captured_revision"]]
        if moved and record.get("pins"):
            out["pin_note"] = ("pinned bodies follow these clips' new hand positions exactly, but their swing "
                               "and rotation come from the capture of the captured revisions; re-capture for exact tracks")
        all_flags = [{"key": fl["key"], "r": f["r"], "message": fl["message"]}
                     for f in result["frames"] for fl in f["checks"].get("flags", [])]
        band = []  # findings no drawn frame shows go under the sheet, so it never looks clean
        if spans:
            sw = SR.sweep(record, poser, spans, camera=camera, width=width, height=height)
            out["sweep"] = dict(spans=_round(spans), samples=sw["samples"], rate=sw["rate"],
                                flagged=[_round(s) for s in sw["flagged"]], noted=[_round(s) for s in sw["noted"]])
            frames_for_expect = sw["frames"]
            counted = (sw["samples"], "sweep samples")
            # what the sweep found that no drawn frame shows
            drawn = {kind: {x["key"] for f in result["frames"] for x in f["checks"].get(kind, [])}
                     for kind in ("flags", "notes")}
            between = [("FLAG", SR.FLAG, s) for s in sw["flagged"] if s["key"] not in drawn["flags"]] + \
                      [("note", SR.NOTE, s) for s in sw["noted"] if s["key"] not in drawn["notes"]]
            band += [(f"{word} {s['key']} between the drawn frames: r {s['r0']:.3f}-{s['r1']:.3f} "
                      f"({s['frames']} of {sw['samples']} sweep samples)", color) for word, color, s in between]
            if between:
                out["sweep"]["between_drawn_frames"] = sorted({s["key"] for _, _, s in between})
        else:
            frames_for_expect = result["frames"]
            counted = (len(result["frames"]), "drawn frames")
        if checks and record.get("expectations"):
            out["expectations"] = _round(R.expectation_findings(record["expectations"], frames_for_expect, poser.clock))
            # an expectation's findings are the scene's, never a single frame's default checks
            band += [(f"FLAG {e['key']}: {e['message']}: r {e['r0']:.3f}-{e['r1']:.3f} "
                      f"({e['frames']} of {counted[0]} {counted[1]})", SR.FLAG) for e in out["expectations"]]
        if band:
            SR.band_under(result["sheet"], band)
        out["summary"] = dict(
            flagged=sorted({f["key"] for f in all_flags} | {s["key"] for s in out.get("sweep", {}).get("flagged", [])}
                           | {f["key"] for f in out.get("expectations", [])}),
            noted=sorted({n["key"] for f in result["frames"] for n in f["checks"].get("notes", [])}
                         | {s["key"] for s in out.get("sweep", {}).get("noted", [])}))
        out["evidence_kind"] = "schematic_game_camera_render"
        return result["sheet"], out

    @mcp.tool(structured_output=False)
    async def render_shot(
        scene_id: str,
        real_times: Optional[list[float]] = None,
        story_times: Optional[list[float]] = None,
        window: Optional[str] = None,
        held: bool = False,
        camera: Optional[dict[str, Any]] = None,
        clip_revisions: Optional[dict[str, Any]] = None,
        width: int = 480,
        height: int = 270,
        max_frames: int = 12,
        checks: bool = True,
        sweep: Optional[Any] = None,
        crop_aspect: Optional[float] = None,
        style: str = "shaded",
        annotate: bool = True,
        label: str = "",
    ) -> list:
        """See a scene the way the game shows it: frames through a perspective camera (vertical
        FOV, as Roblox) on the game's clock, both actors as solid R6 volumes at their game
        positions, with readability checks from the same ray caster.
        Frames: real_times; story_times (rendered at the earliest real time story reaches them);
        window (a clock window's held frames: one per freeze, start/middle/end of each slow hold);
        held=true (every span with story speed <= 0.3). camera: default the game's camera at each
        frame; {"shot": name} that shot's camera; {"time": r}; {"name": saved}; or
        {position, look_at | cframe, fov}. clip_revisions {clip: n} renders a what-if without
        changing the scene. Each frame reports how much of each declared contact shows (hand and
        surface sides, with blockers), silhouette overlap, facing (degrees from the lens and from
        the partner's head, upright torsos only), face cover and in-frame share; flags need
        attention, notes inform. A window/held selection also sweeps every camera sample for
        duration findings (overlap held for 0.15 s); sweep=[r0, r1], {shot: name} or {window: name}
        sweeps any span, sweep=false skips it. Findings no drawn frame shows (sweep spans between the
        frames, the scene's expectations) are written in a band under the sheet. crop_aspect crops the saved images to compare with a letterboxed
        screenshot; style 'silhouette' draws the impact-frame look. The set is not rendered."""
        def run():
            return _render(scene_id, real_times, story_times, window, held, camera, clip_revisions, width, height,
                           max_frames, checks, sweep, crop_aspect, style, annotate, label)
        sheet, out = await asyncio.to_thread(run)
        return [Image(path=sheet), json.dumps(out)]

    @mcp.tool(structured_output=False)
    async def verify_scene(scene_id: str, clip_revisions: Optional[dict[str, Any]] = None,
                           tolerance: float = 0.05, angle_tolerance_deg: float = 1.5) -> str:
        """The convention test: compare the scene's world poses with the game's captured part
        CFrames at every story sample (captured roots, pins off), using the revisions the
        capture was made from unless clip_revisions overrides them. Reports the max centre and
        rotation error and the worst frame per clip, plus the hand point and grip points."""
        def run():
            report = SC.verify_against_capture(SC.load_scene(scene_id), clip_revisions, tolerance, angle_tolerance_deg)
            return _round(report, 5)
        return json.dumps(await asyncio.to_thread(run))
