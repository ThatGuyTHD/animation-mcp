"""MCP tools for whole scenes (M6): solve every actor's clips in one call, partners first, and ship
the scene as one package (and load it back)."""

from __future__ import annotations

import asyncio
import copy
import json
import re
import time
from pathlib import Path
from typing import Any, Optional

from . import scene as SC
from . import scene_context as CX
from . import scene_package as PK


def solve_order(record: dict[str, Any]) -> list[str]:
    """Actors in dependency order: an actor after every actor its placement or partner targets use
    (a pin holds it to that actor; a clip's context or partner targets read that actor's clips)."""
    deps: dict[str, set[str]] = {a: set() for a in record["actors"]}
    for pin in record.get("pins", []):
        deps[pin["actor"]].add(pin["target_actor"])
    owner = {c["session_id"]: a for a, v in record["actors"].items() for c in v["clips"]}
    for actor, v in record["actors"].items():
        for clip in v["clips"]:
            plan = CX._plan_of(clip["session_id"]) or {}
            rows = list(((plan.get("context") or {}).get("partners") or {}).values())
            for obj in (plan.get("objects") or {}).values():
                rows += list(((obj.get("partner") or {}).get("clips") or {}).values())
            for row in rows:
                other = row.get("actor") or owner.get(row.get("session_id"))
                if other in deps and other != actor:
                    deps[actor].add(other)
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(actor: str, path: list[str]) -> None:
        if state.get(actor) == 2:
            return
        if state.get(actor) == 1:
            raise ValueError("the scene's actors depend on each other in a cycle: " + " -> ".join(path + [actor]))
        state[actor] = 1
        for other in sorted(deps[actor]):
            visit(other, path + [actor])
        state[actor] = 2
        order.append(actor)

    for actor in record["actors"]:
        visit(actor, [])
    return order


def register(mcp, registry, S, session_tool):
    from .compiler import compile_plan

    def _solve_in_scene(scene_id: str, critique: bool, verbose: bool) -> str:
        """Inside one session: re-take its scene context and partner targets, then solve."""
        plan = copy.deepcopy(S.require_plan())
        before = plan.to_dict()
        refreshed: dict[str, Any] = {}
        if plan.context and plan.context.get("scene_id") == scene_id:
            record = SC.load_scene(scene_id)
            plan.context = CX.build_context(record, S.session_id, plan.context.get("actor"), plan.context.get("clip"))
            names = CX.refresh_partners(plan, S.session_id, compile_plan(plan, S.lib).frames)
            if plan.to_dict() != before:
                refreshed = dict(context=True, **({"partner_targets": names} if names else {}))
        if plan.to_dict() != before:
            compile_plan(plan, S.lib)
            S.plan = plan
            S.mark_dirty()
        prog, bake = S.ensure_solved()
        # a pinned actor's own pose places its root, which its partner targets were taken against: re-take them
        # until the root they were taken against is the one the solve gives (a gaze on a pinned head converges)
        rounds = 0
        while rounds < 6 and S.plan.context and any((o.get("partner") or {}).get("own_root")
                                                   for o in (S.plan.objects or {}).values()):
            roots = CX.bake_world_roots(prog, S.lib.rig(S.plan.rig), bake)
            status = CX.context_status(S.plan.context, S.session_id, S.plan.objects, roots)
            if not any(row.get("what") == "own pose" for row in status.get("changed", [])):
                break
            again = copy.deepcopy(S.plan)
            CX.refresh_partners(again, S.session_id, compile_plan(again, S.lib).frames)
            S.plan = again
            S.mark_dirty()
            prog, bake = S.ensure_solved()
            rounds += 1
        if rounds:
            refreshed = dict(refreshed or dict(context=False), own_pose_rounds=rounds)
        out: dict[str, Any] = dict(engine=bake.engine, frames=bake.frames, **S.change_report(prog, verbose))
        if refreshed:
            out["refreshed"] = refreshed
        if critique:
            from .server import _critique_report

            report = _critique_report(plan, prog, bake, S.lib.rig(plan.rig), S.session_id, S.revision,
                                      S.provenance()["source_hash"])
            S.last_critique = report
            out["critique"] = dict(mechanical_status=report["mechanical_status"], fails=report["fails"],
                                   warns=report["warns"], craft=(report.get("craft") or {}).get("summary"))
        return json.dumps(out)

    solve_one = registry.wrap(_solve_in_scene)

    def _solve_scene(scene_id, critique, verbose):
        record = SC.load_scene(scene_id)
        order = solve_order(record)
        rows, done = [], {}
        for actor in order:
            for clip in sorted(record["actors"][actor]["clips"], key=lambda c: c["start"]):
                row: dict[str, Any] = dict(actor=actor, clip=clip["name"], session_id=clip["session_id"])
                if clip.get("revision", "latest") != "latest":
                    row["skipped"] = f"the scene pins r{clip['revision']}, a saved revision"
                elif clip["session_id"] in done:
                    row["solved_with"] = done[clip["session_id"]]
                else:
                    out = json.loads(solve_one(scene_id, critique, verbose, session_id=clip["session_id"]))
                    row.update({k: out[k] for k in ("revision", "engine", "frames", "warnings", "warnings_worsened",
                                                    "warnings_resolved", "warnings_unchanged") if k in out})
                    for key in ("refreshed", "critique", "support_moves", "scene_context"):
                        if key in out:
                            row[key] = out[key]
                    done[clip["session_id"]] = clip["name"]
                rows.append(row)
        return dict(scene_id=scene_id, scene_revision=record["revision"], order=order, clips=rows,
                    next="render_shot / check_chain to look; export_scene_package to ship the scene")

    @mcp.tool(structured_output=False)
    async def solve_scene(scene_id: str, critique: bool = False, verbose: bool = False) -> str:
        """Solve every clip of a scene in one call, in dependency order: an actor after the actors
        its placement or partner targets use (a pinned body after the one holding it). A clip whose
        session solves in this scene's context gets its context and partner targets re-taken from
        the clips solved before it (refreshed), then is solved; each row reports only the warnings
        that changed (verbose=true: all). critique=true also critiques each clip (status, fails,
        craft summary). Clips the scene pins at a saved revision are skipped."""
        return json.dumps(await asyncio.to_thread(_solve_scene, scene_id, critique, verbose))

    def _export(scene_id, out_dir, target_path, landmarks, clip_revisions):
        record = SC.load_scene(scene_id)
        folder = Path(out_dir) if out_dir else SC.scene_export_dir(record) / f"package_{time.strftime('%Y%m%d_%H%M%S')}"
        manifest = PK.export(record, folder, target_path, landmarks, clip_revisions)
        return dict(folder=str(folder), scene_id=record["scene_id"], scene_revision=record["revision"],
                    clips={c: dict(path=m["path"], revision=m["revision"]) for c, m in manifest["clips"].items()},
                    files=len(manifest["files"]), loader=str(folder / "luau" / "ScenePackage.luau"),
                    rbxmx=str(folder / manifest["rbxmx"]), usage=manifest["usage"])

    @mcp.tool(structured_output=False)
    async def export_scene_package(scene_id: str, out_dir: str = "", target_path: str = "",
                                   landmarks: Optional[list[Any]] = None,
                                   clip_revisions: Optional[dict[str, Any]] = None) -> str:
        """Write a scene as one folder a game can use: each clip's KeyframeSequence payload (for
        import_animation_to_studio) and cue timeline, each actor's HumanoidRootPart on the story
        clock (pins applied), socket tracks (landmarks per clip frame relative to the
        HumanoidRootPart; default both hand tips and the head centre), every marker in story and
        real time, camera hints (shots and samples, saved cameras), the clock (JSON and a Beats
        module), the scene record with its blobs (load_scene_package rebuilds it), and a Luau loader
        (ScenePackage.rbxmx) returning clip paths, root(actor, s), socket(actor, landmark, s),
        markers, shots, camera(r), story(r) and real(s). target_path is where the clips will live in
        Studio (default ReplicatedStorage.AnimMCP.<scene name>). out_dir must be new or empty."""
        return json.dumps(await asyncio.to_thread(_export, scene_id, out_dir, target_path, landmarks, clip_revisions))

    def _load(path, name):
        loaded = PK.load(Path(path))
        record = loaded["record"]
        if name:
            record["name"] = name
        record = SC.save_scene(dict(record, scene_id=None))
        exported = loaded["manifest"]["clips"]
        out = dict(scene_id=record["scene_id"], scene_revision=record["revision"],
                   identical=loaded["identical"] and not name,
                   source=loaded["manifest"]["source"], clips=len(exported))
        try:
            now = SC.ScenePoser(record).provenance()
        except ValueError as error:  # the clips' sessions are not in this state directory
            out["sessions_missing"] = str(error)
            return out
        moved = [dict(clip=p["clip"], exported=exported[p["clip"]]["revision"], now=p["revision"])
                 for p in now if p["clip"] in exported and p["revision"] != exported[p["clip"]]["revision"]]
        if moved:
            out["sessions_moved_on"] = moved
        return out

    @mcp.tool(structured_output=False)
    async def load_scene_package(path: str, name: str = "") -> str:
        """Rebuild a scene from a package folder (export_scene_package): its record and blobs, as a
        new scene. identical says the record equals the exported one; sessions_moved_on lists clips
        whose session has a newer revision than the one exported (the scene follows 'latest' as the
        source did; pin revisions with update_scene to replay the package exactly)."""
        return json.dumps(await asyncio.to_thread(_load, path, name))

    def _viewer(scene_id, out_dir, serve, sweep, clip_revisions):
        from . import http_serve
        from . import scene_viewer as VW

        started = time.perf_counter()
        record = SC.load_scene(scene_id)
        what_if = "".join(f"_{clip}-r{rev}" for clip, rev in sorted((clip_revisions or {}).items()))
        default = SC.scene_export_dir(record) / ("viewer" + re.sub(r"[^A-Za-z0-9_.-]", "_", what_if))
        folder = (Path(out_dir) if out_dir else default).resolve()
        data = VW.build(record, clip_revisions, sweep=sweep)
        VW.write(folder, data)
        page = folder / "index.html"
        out: dict[str, Any] = dict(
            folder=str(folder), page=str(page), scene_id=record["scene_id"], scene_revision=record["revision"],
            clips=[f"{p['actor']}: {p['clip']} r{p['revision']}" for p in data["revisions"]],
            samples=data["frames"], rate=data["rate"],
            real=[data["r0"], round(data["r0"] + (data["frames"] - 1) / data["rate"], 6)],
            story_end=data["clock"]["story_end"], windows=list(data["clock"]["windows"]),
            cameras=(["game"] if "camera" in data else []) + list(data["saved_cameras"]) + ["orbit"],
            markers=len(data["markers"]), seams=len(data["seams"]),
            seams_flagged=sum(1 for s in data["seams"] if s["flags"]),
            flags=sum(1 for f in data["flags"] if f["kind"] == "flag"),
            notes=sum(1 for f in data["flags"] if f["kind"] == "note"))
        if data["camera_flags"]:
            out["saved_camera_flags"] = {name: sum(1 for f in rows if f["kind"] == "flag")
                                         for name, rows in data["camera_flags"].items()}
        if "sweep" in data:
            out["sweep"] = data["sweep"]
        if "seams_error" in data:
            out["seams_error"] = data["seams_error"]
        if serve:
            base = SC.export_base()
            inside = folder.resolve().is_relative_to(base.resolve())
            # a folder outside the export base gets its own server, never 8973: the Studio plugin fetches
            # the export base from there
            http_serve.serve_exports(str(base if inside else folder),
                                     port=http_serve.DEFAULT_PORT if inside else http_serve.SHELL_PORT)
            out["url"] = http_serve.served_url(str(page))
        # http_serve.py needs only the standard library, so this runs with any Python, installed or not
        out["serve_command"] = f'python "{Path(http_serve.__file__).resolve()}" "{folder}"'
        out["seconds"] = round(time.perf_counter() - started, 2)
        out["next"] = ("open the url (or the page from disk): scrub in real or story time, play at 1x through the "
                       "slow motion, switch cameras; ?window=<name>&camera=game opens on a window")
        return out

    @mcp.tool(structured_output=False)
    async def export_scene_viewer(scene_id: str, out_dir: str = "", serve: bool = True, sweep: bool = True,
                                  clip_revisions: Optional[dict[str, Any]] = None) -> str:
        """Write a scrubbable web viewer of a scene and serve it on localhost (the export server: port
        8973 when free, else any free port): the actors as R6 boxes and cylinders in WebGL, drawn as
        render_shot draws them, on the game's clock. One frame per game-camera sample, precomputed;
        the page shows those frames and nothing in between, so 1x plays as the game does and 1/2x, 1/4x
        repeat frames. Scrub in real or story time; switch between the game camera (it cuts where the
        game cuts), each shot's camera, saved cameras and a free orbit. The timeline shows the clock's
        speed, windows and freezes, beats, shots, each actor's clips, pinned spans and seams, markers,
        and the readability findings of the camera on screen: the sweep runs through the game camera
        and each saved camera (sweep=false skips it; about a second per 60 frames per camera). The page
        is static (index.html, viewer.js, viewer.css, data.js) and also opens from disk. Default
        folder <scene export>/viewer (a what-if with clip_revisions gets its own), replaced on
        re-export; out_dir must be new, empty or an earlier viewer (outside the export folder it is served
        on its own port, 8974 when free, never 8973). serve_command serves it again from a shell (port
        8974 when free, leaving 8973 to the Studio plugin)."""
        return json.dumps(await asyncio.to_thread(_viewer, scene_id, out_dir, serve, sweep, clip_revisions))

    return dict(solve_scene=solve_scene, export_scene_package=export_scene_package,
                load_scene_package=load_scene_package, export_scene_viewer=export_scene_viewer)
