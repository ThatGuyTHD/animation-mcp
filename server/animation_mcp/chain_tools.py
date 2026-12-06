"""MCP tools for clip chains and beat sheets (M5): measure and fix the seams where one clip hands an
actor to the next, preview them on the clock, and move a game's beat sheet in and out of a scene."""

from __future__ import annotations

import asyncio
import copy
import json
import re
from pathlib import Path
from typing import Any, Optional

from mcp.server.fastmcp import Image

from . import beat_sheet as BS
from . import chains as CH
from . import scene as SC


def register(mcp, registry, S, session_tool, export_root):
    from .compiler import compile_plan
    from .library import Library, RigProfile
    from .schemas import Plan
    from .sessions import atomic_json, state_dir

    def poser_for(scene_id, clip_revisions=None, clip_bakes=None):
        record = SC.load_scene(scene_id)
        return record, SC.ScenePoser(record, clip_revisions, clip_bakes=clip_bakes)

    # ---------------------------------------------------------------- seams
    def _check_chain(scene_id, actor, clip_revisions):
        record, poser = poser_for(scene_id, clip_revisions)
        report = CH.check(record, poser, actor)
        out_dir = SC.scene_export_dir(record) / "chains"
        name = "seam_report" + (f"_{actor}" if actor else "") + ".json"
        atomic_json(out_dir / name, report)
        out = CH.compact(report)
        out["report_file"] = str(out_dir / name)
        out["next"] = ("fix_seam on the session of a flagged seam's incoming clip (or outgoing, side='outgoing'); "
                       "render_chain to look at the seams; update_scene(seams=...) marks them")
        return out

    @mcp.tool(structured_output=False)
    async def check_chain(scene_id: str, actor: Optional[str] = None,
                          clip_revisions: Optional[dict[str, Any]] = None) -> str:
        """Measure every seam of a scene's clip chains (each actor's clips in play order): where the
        next clip takes over (its start on the story clock; an outgoing clip that already ended holds
        its last frame), compare the outgoing pose with the incoming first frame per joint (flag over
        1 deg), the change of each joint's angular velocity (flag over 60 deg/s), the clip root's
        offset, how far the body jumps in the game world, and whether the game's camera cuts there
        and sees the actor. Seams marked 'cut' (update_scene seams) report the same numbers as
        notes; unmarked seams are checked as continuous. The full per-joint report is written to
        report_file. clip_revisions {clip: n} measures a what-if."""
        return json.dumps(await asyncio.to_thread(_check_chain, scene_id, actor, clip_revisions))

    def _render_chain(scene_id, actor, around, frames, view, clip_revisions, label):
        record, poser = poser_for(scene_id, clip_revisions)
        out = CH.render_chain(record, poser, actor, SC.scene_export_dir(record) / "chains", around=around,
                              frames=frames, view=view, label=label)
        out.update(scene_id=record["scene_id"], scene_revision=record["revision"], revisions=poser.provenance())
        return out

    @mcp.tool(structured_output=False)
    async def render_chain(scene_id: str, actor: str, around: float = 0.3, frames: int = 6,
                           view: str = "three_quarter", clip_revisions: Optional[dict[str, Any]] = None,
                           label: str = "chain") -> list:
        """Preview an actor's chain across its seams on the clock: per seam, frames from `around` real
        seconds before the handoff to after it (slow motion shows more of it), through a camera that
        keeps its direction (view three_quarter, front or side of the actor at the handoff) and
        follows the actor's root, so the body's own continuity reads; then the outgoing pose at the
        handoff overlaid on the incoming first frame; under each row, the fastest joint's speed
        across the seam (a spike or a step is a hitch)."""
        out = await asyncio.to_thread(_render_chain, scene_id, actor, around, frames, view, clip_revisions, label)
        return [Image(path=out["sheet"]), json.dumps(out)]

    def _seam_numbers(row):
        return dict(pose_deg=row["pose"]["max_deg"], pose_joint=row["pose"]["joint"],
                    velocity_jump_deg_s=row["angular_velocity"]["max_jump_deg_s"],
                    velocity_joint=row["angular_velocity"]["joint"], root_offset_studs=row["root"]["studs"],
                    world_jump_studs=row["world"]["max_part_studs"], flags=[f["message"] for f in row["flags"]])

    @session_tool()
    def fix_seam(scene_id: str, seam: str, mode: str = "blend", duration: Optional[float] = None, root: bool = True,
                 side: Optional[str] = None) -> str:
        """Make a seam of a scene's chain continuous by changing this session's clip (the incoming
        one by default; side='outgoing' when this session plays the clip that ends there). seam is
        'ClipA>ClipB'. The fix is inertialization: this clip keeps its own motion plus an offset
        that starts as its difference from the other clip at the seam and settles to nothing.
        mode 'blend' (default) matches pose and angular velocity over `duration` seconds (default
        0.25): the other clip's momentum carries on and settles, as follow-through (peak_offset_deg
        says how far). mode 'copy' matches the pose only, settling by this clip's next key pose
        (or `duration`). root=true does the same for the clip root. Secondary motion (polish) is
        quiet under the fix and fades back over 0.15 s. The fix is an override pose layer
        'seam:ClipA>ClipB' (replaced on a second call); the seam is re-measured with this revision
        standing in."""
        a_name, sep, b_name = seam.partition(">")
        if not sep or not a_name or not b_name:
            raise ValueError("seam is 'ClipA>ClipB'")
        record = SC.load_scene(scene_id)
        actor = next((n for n, a in record["actors"].items()
                      if CH.seam_name(a_name, b_name) in {CH.seam_name(x["name"], y["name"])
                                                          for x, y in zip(a["clips"], a["clips"][1:])}), None)
        if actor is None:
            raise ValueError(f"no seam {seam!r} in this scene; seams "
                             f"{[CH.seam_name(x['name'], y['name']) for a in record['actors'].values() for x, y in zip(a['clips'], a['clips'][1:])]}")
        clips = {c["name"]: c for c in record["actors"][actor]["clips"]}
        sides = [s for s, n in (("outgoing", a_name), ("incoming", b_name)) if clips[n]["session_id"] == S.session_id]
        if not sides:
            raise ValueError(f"this session plays neither {a_name} nor {b_name}; call fix_seam on "
                             f"{clips[b_name]['session_id']} ({b_name}) or {clips[a_name]['session_id']} ({a_name})")
        if side is None:
            if len(sides) > 1:
                raise ValueError("this session plays both clips: pass side='incoming' or 'outgoing'")
            side = sides[0]
        elif side not in sides:
            raise ValueError(f"this session plays the {sides[0]} clip, not the {side} one")
        own_name = b_name if side == "incoming" else a_name
        plan = copy.deepcopy(S.require_plan())
        prog, bake = S.ensure_solved()
        layer_id = f"seam:{CH.seam_name(a_name, b_name)}"
        if any(isinstance(row, dict) and row.get("id") == layer_id for row in plan.pose_layers):
            # a second fix is measured from the clip without the first (which it replaces), not on top of it
            from .engine_fallback import FallbackEngine

            plan.pose_layers = [row for row in plan.pose_layers
                                if not (isinstance(row, dict) and row.get("id") == layer_id)]
            prog = compile_plan(plan, S.lib)
            solver = FallbackEngine()
            try:
                solver.new_scene(S.lib.rig(plan.rig).raw, plan.fps)
                solver.solve(prog)
                bake = solver.bake()
            finally:
                solver.close()

        def standing_in(bake_now, revision):
            return SC.ClipBake(name=own_name, session_id=S.session_id, start=float(clips[own_name]["start"]),
                               revision=revision, source_hash="", engine=bake_now.engine, bake=bake_now,
                               rig=S.lib.rig(plan.rig), requested="this session")

        def measure(own):
            poser = SC.ScenePoser(record, clip_bakes={own_name: own})
            chain = poser.actors[actor].clips
            i = [c.name for c in chain].index(a_name)
            return poser, chain[i], chain[i + 1], CH.measure(poser, actor, chain[i], chain[i + 1],
                                                              CH.seam_kinds(record, actor).get(seam))
        own = standing_in(bake, S.revision)
        _, a, b, before = measure(own)
        other = b if side == "outgoing" else a
        key_times = sorted(f / prog.fps for f in prog.beat_frames.values())
        fix = CH.fix_layer(own, other, side, mode, duration, root, key_times, b.start)
        layer = fix["layer"]
        plan.pose_layers = [row for row in plan.pose_layers if not (isinstance(row, dict) and row.get("id") == layer["id"])]
        plan.pose_layers.append(layer)
        compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        _, bake_after = S.ensure_solved()
        _, _, _, after = measure(standing_in(bake_after, S.revision))
        out = dict(seam=seam, actor=actor, side=side, mode=mode, layer=layer["id"], span=fix["span"],
                   matched=fix["matched"], peak_offset_deg=fix["peak_offset_deg"],
                   before=_seam_numbers(before), after=_seam_numbers(after))
        if clips[own_name].get("revision", "latest") != "latest":
            out["note"] = (f"the scene pins {own_name} at r{clips[own_name]['revision']}; "
                           f"update_scene(clips={{'{own_name}': 'latest'}}) to see this in renders")
        return json.dumps(out)

    # ---------------------------------------------------------------- beat sheets
    def _record_plan(session_id):
        """A session's current plan, compiled program and library, read without opening the session."""
        path = state_dir() / f"{session_id}.json"
        if not path.is_file():
            raise ValueError(f"session {session_id} does not exist in {state_dir()}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not data.get("plan"):
            raise ValueError(f"session {session_id} has no plan")
        lib = Library()
        lib._rigs = {k: RigProfile.load(v) for k, v in data["rigs"].items()}
        for k, v in data["library"].items():
            setattr(lib, k, copy.deepcopy(v))
        plan = Plan.from_dict(data["plan"])
        return plan, compile_plan(plan, lib), lib, data["revision"]

    def _sheet_edit(owned: list, aliases: dict, anchors: Optional[list], riders: list) -> str:
        """Inside one session: retime onto the beats (when asked), then place the markers."""
        plan, after, found = BS.edit_plan(S.require_plan(), S.lib, [tuple(o) for o in owned], aliases, anchors)
        S.plan = plan
        S.mark_dirty()
        tracked = {m["beat"] for m in found["matched"]} | {r["key_pose"] for r in riders}
        return json.dumps(dict(retimed=bool(anchors), markers=len(found["ops"]),
                               key_poses_off_after=BS.off_after(after, found, riders if anchors else []),
                               beat_frames={k: v for k, v in after.beat_frames.items() if k in tracked}))

    edit_session = registry.wrap(_sheet_edit)

    def _put_plan_back(plan: dict) -> str:
        """Inside one session: its plan as it was before an import that failed part-way (a new revision)."""
        S.plan = Plan.from_dict(plan)
        S.mark_dirty()
        return json.dumps(dict(restored=True))

    put_plan_back = registry.wrap(_put_plan_back)

    def _import_beat_sheet(scene_id, sheet, path, aliases, place_markers, retime, expected_revision):
        record = SC.load_scene(scene_id)
        if expected_revision is not None and record["revision"] != expected_revision:
            raise ValueError(f"Scene revision conflict: expected {expected_revision}, current {record['revision']}")
        new = BS.load(sheet, path)
        digest = BS.digest(new)
        kept = (record.get("beat_sheet") or {}).get("aliases") or {}
        aliases = BS.validate_aliases(aliases) if aliases is not None else BS.validate_aliases(kept)
        if not (retime is True or retime is False or (isinstance(retime, list) and all(isinstance(c, str) for c in retime))):
            raise ValueError("retime is true, false or a list of clip names")
        names = {c["name"] for a in record["actors"].values() for c in a["clips"]}
        if isinstance(retime, list) and set(retime) - names:
            raise ValueError(f"retime names clips not in the scene: {sorted(set(retime) - names)}")
        # Each clip's key poses sit on the clock they were last fitted to: the scene's sheet, or, for a clip
        # an earlier import offered a retime that was not applied, the sheet before that import (`fitted`). Its
        # retime is worked out against that clock and those clip starts, so a later import, of the same sheet or
        # another, moves its key poses as one import from there would.
        scene_now = dict(clock=copy.deepcopy(record["clock"]),
                         starts={c["name"]: float(c["start"]) for a in record["actors"].values() for c in a["clips"]})
        fitted = BS.fitted_bases(record.get("beat_sheet") or {})

        def base_of(name):
            return fitted.get(name) or scene_now

        changes = BS.diff(scene_now["clock"], new)
        placements = {}
        for a in record["actors"].values():
            for c in a["clips"]:
                placed = new.get("clips", {}).get(c["name"])
                if placed is not None and abs(float(placed["start"]) - float(c["start"])) > 1e-9:
                    placements[c["name"]] = [c["start"], float(placed["start"])]
                    c["start"] = float(placed["start"])
            a["clips"].sort(key=lambda c: c["start"])
        record["clock"] = new
        record["beat_sheet"] = dict(aliases=aliases, source=str(path) if path else "inline")
        commit = bool(place_markers)  # place_markers=false only reports: nothing is edited or saved
        # every clip is worked out (and its edit tried) before any session is edited: all or nothing
        clips_out, edits, problems = {}, [], []
        for actor, a in record["actors"].items():
            chain = a["clips"]
            for i, c in enumerate(chain):
                until = chain[i + 1]["start"] if i + 1 < len(chain) else None
                plan, prog, lib, revision = _record_plan(c["session_id"])
                length = (prog.frames - 1) / prog.fps
                owned, held = BS.owned_beats(new, float(c["start"]), until, length, prog.fps)
                base = base_of(c["name"])  # the clock (and clip starts) its key poses sit on
                order = sorted(((o["name"], float(base["starts"].get(o["name"], o["start"]))) for o in chain),
                               key=lambda nc: (nc[1], nc[0]))
                j = [n for n, _ in order].index(c["name"])
                owned_before, _ = BS.owned_beats(base["clock"], order[j][1],
                                                 order[j + 1][1] if j + 1 < len(order) else None, length, prog.fps)
                beat_times = {bid: f / prog.fps for bid, f in prog.beat_frames.items()}
                found = BS.plan_sheet_markers(plan, beat_times, prog.fps, owned, aliases)
                riders, rider_notes = BS.beat_riders(beat_times, prog.fps, owned_before, owned,
                                                     {m["beat"] for m in found["matched"]})
                sheet_length = (new.get("clips", {}).get(c["name"]) or {}).get("length")
                offer = BS.retime_offer(found["matched"], length, sheet_length, prog.fps, riders)
                row: dict[str, Any] = dict(actor=actor, session_id=c["session_id"], revision=revision,
                                           start=c["start"], beats=[o[0] for o in owned],
                                           markers=dict(add=[f"{o['name']}@{o['at_beat']}{o['offset']:+.4f}s"
                                                             for o in found["ops"] if o["op"] == "add"],
                                                        move=[f"{o['name']} {o['was']:.4f}->{o['time']:.4f}s"
                                                              for o in found["ops"] if o["op"] == "move"],
                                                        unchanged=found["unchanged"]),
                                           key_poses_off=found["off"])
                if held:
                    row["beats_while_held"] = [name for name, _ in held]
                if sheet_length is not None and abs(sheet_length - length) > 1.0 / prog.fps + 1e-6:
                    row["length"] = dict(clip=round(length, 6), sheet=sheet_length)
                if c.get("revision", "latest") != "latest":
                    row["note"] = f"the scene pins r{c['revision']}; markers go to the session's latest revision"
                if offer:
                    offer = dict(offer, applied=False)
                    if rider_notes:
                        offer["notes"] = rider_notes
                    if not offer["moves"] and offer["length"][0] == offer["length"][1]:
                        offer.update(applicable=False, why="every move would carry a key pose off the beat it rides "
                                                           "(see left_out)")
                    else:
                        try:  # the offer is tried on a copy before it is made
                            _, tried, done = BS.edit_plan(plan, lib, owned, aliases, offer["anchors"])
                            offer.update(applicable=True, would_leave_off=BS.off_after(tried, done, riders))
                        except ValueError as error:
                            offer.update(applicable=False, why=str(error))
                    row["retime"] = offer
                    if isinstance(retime, list) and c["name"] in retime and not offer["applicable"]:
                        problems.append(f"{c['name']} cannot be retimed: {offer['why']}")
                asked = retime is True or (isinstance(retime, list) and c["name"] in retime)
                do_retime = bool(offer) and offer["applicable"] and asked and commit
                if (commit and found["ops"]) or do_retime:
                    if not do_retime:
                        try:
                            BS.edit_plan(plan, lib, owned, aliases, None)
                        except ValueError as error:
                            problems.append(f"{c['name']}: its markers cannot be placed: {error}")
                    edits.append((c["name"], c["session_id"], owned, offer["anchors"] if do_retime else None, riders))
                clips_out[c["name"]] = row
        if problems:
            raise ValueError("; ".join(problems) + ". Nothing was changed (no session edited, the scene kept its sheet)")
        offers = [n for n, r in clips_out.items() if "retime" in r and r["retime"]["applicable"]
                  and not any(e[0] == n and e[3] for e in edits)]
        blocked = [n for n, r in clips_out.items() if "retime" in r and not r["retime"]["applicable"]]
        steps = []
        if offers:
            steps.append(f"retime offered for {offers}: import_beat_sheet again with retime=true (or a list of "
                         "clips) to move their key poses onto the beats")
        if blocked:
            steps.append(f"{blocked} cannot be retimed onto the sheet this way (retime.why); retime_animation "
                         "resamples a whole performance")
        if not commit:
            return dict(scene_id=record["scene_id"], scene_revision=record["revision"], dry_run=True, changes=changes,
                        placements=placements, sheet_clips_not_in_scene=sorted(set(new.get("clips", {})) - names),
                        clips=clips_out,
                        next="nothing was changed (place_markers=false only reports); import again without it to "
                             "place the markers" + (" and retime=true to apply the offers" if offers else ""))
        # what the clips' key poses sit on once this import is done: a clip retimed now sits on the new sheet;
        # any other keeps the clock it sat on (unless that is the new sheet itself)
        retimed = {e[0] for e in edits if e[3]}
        bases = {c["name"]: base_of(c["name"]) for a in record["actors"].values() for c in a["clips"]
                 if c["name"] not in retimed}
        now_starts = {c["name"]: float(c["start"]) for a in record["actors"].values() for c in a["clips"]}
        record["beat_sheet"]["fitted"] = BS.pack_bases({n: b for n, b in bases.items()
                                                         if BS.digest(b["clock"]) != digest or b["starts"] != now_starts})
        if not record["beat_sheet"]["fitted"]:
            record["beat_sheet"].pop("fitted")
        SC.validate_scene(record)  # a sheet the scene refuses (a window an expectation names is gone) edits nothing
        done_edits = []

        def put_all_back(error, what):
            put_back = []
            for other, other_id, other_plan in done_edits:  # all or nothing: put the edited clips back
                try:
                    back = json.loads(put_plan_back(other_plan, session_id=other_id))
                    put_back.append(f"{other} (r{back['revision']} has its plan from before the import)")
                except Exception as failure:  # noqa: BLE001 - reported with the original error
                    put_back.append(f"{other} could not be put back: {failure}")
            raise ValueError(f"{what}. " + (f"Put back: {'; '.join(put_back)}. " if put_back else "") +
                             "The scene kept its sheet") from error

        for name, session_id, owned, anchors, riders in edits:
            plan_before = _record_plan(session_id)[0].to_dict()
            try:
                done = json.loads(edit_session([list(o) for o in owned], aliases, anchors, riders, session_id=session_id))
            except Exception as error:
                put_all_back(error, f"{name}: the edit failed ({error})")
            done_edits.append((name, session_id, plan_before))
            clips_out[name]["session_revision"] = done["revision"]
            if anchors:
                clips_out[name]["retime"].update(applied=True, key_poses_off_after=done["key_poses_off_after"])
        try:
            record = SC.save_scene(record, expected_revision)
        except Exception as error:
            put_all_back(error, f"the scene could not be saved ({error})")
        return dict(scene_id=record["scene_id"], scene_revision=record["revision"], changes=changes,
                    placements=placements, sheet_clips_not_in_scene=sorted(set(new.get("clips", {})) - names),
                    clips=clips_out,
                    next="; ".join(steps) if steps else
                    "render_shot / check_chain on the new clock; export_beat_sheet writes it back out")

    @mcp.tool(structured_output=False)
    async def import_beat_sheet(scene_id: str, sheet: Optional[dict[str, Any]] = None, path: str = "",
                                aliases: Optional[dict[str, Any]] = None, place_markers: bool = True,
                                retime: Any = False, expected_revision: Optional[int] = None) -> str:
        """Bring a beat sheet into a scene: named beats in story seconds, clip placements {start,
        length} and slow-motion windows (a game-context file's clock is one; pass the object or a
        JSON path). The scene's clock becomes the sheet (windows resolved exactly as the game's
        TimeMap does) and its clips move to the sheet's starts. Each clip owns the story time from
        its start to the actor's next clip: the beats it owns become markers at clip time (an
        existing marker with the beat's name, ignoring case and separators or through aliases
        {beat: name or [names]} (keys matched the same way), moves there and keeps its beat; else
        one is added on the nearest key pose), and key poses named like a beat that sit more than a
        frame off it are reported. changes shows what moved since the scene's sheet; clips whose key
        poses are off get a retime offer: a warp in which key poses that sit on a beat keep riding it
        (following it when the sheet moved it) and named ones move onto theirs, unless that would
        carry them past or onto one riding a beat (left_out says why). Each offer is tried first:
        applicable=false says why it cannot be applied (it would squeeze key poses onto one frame).
        retime=true applies the applicable offers, [clip names] those clips' (naming one that cannot
        be applied refuses the whole import), keeping key poses as key poses; key_poses_off_after
        lists any key pose left off its beat. Importing a sheet, then the same sheet again with
        retime=true, applies the offer the first import made (it is worked out against the clock that
        import replaced). place_markers=false is a dry run: it reports (offers included) and changes
        nothing. Every clip is worked out before any session is edited (one revision each); if an
        edit still fails, the clips already edited get their plans back (a new revision) and the scene
        keeps its sheet. Aliases are kept for the next import."""
        return json.dumps(await asyncio.to_thread(_import_beat_sheet, scene_id, sheet, path, aliases, place_markers,
                                                  retime, expected_revision))

    def _export_beat_sheet(scene_id, out_dir):
        record = SC.load_scene(scene_id)
        sheet = BS.normalize(record["clock"])
        folder = Path(out_dir) if out_dir else SC.scene_export_dir(record) / "beat_sheet"
        folder.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_", record.get("name") or "scene")
        json_path = folder / "beat_sheet.json"
        atomic_json(json_path, sheet)
        luau_path = folder / "Beats.luau"
        header = (f"Beat sheet exported by Animation MCP from scene {stem} r{record['revision']} "
                  f"({record['scene_id']}).\nDrop-in shape of a game's Beats module: beats as fields, "
                  "Beats.clips, Beats.windows.")
        luau_path.write_text(BS.to_luau(sheet, header), encoding="utf-8", newline="\n")
        return dict(scene_id=record["scene_id"], scene_revision=record["revision"], json=str(json_path),
                    luau=str(luau_path), beats=len(sheet["beats"]), clips=len(sheet.get("clips", {})),
                    windows=len(sheet.get("windows", [])), story_end=sheet["story_end"],
                    real_duration=round(sheet["real_duration"], 6))

    @mcp.tool(structured_output=False)
    async def export_beat_sheet(scene_id: str, out_dir: str = "") -> str:
        """Write a scene's beat sheet (its clock: beats, clip placements, windows, story_end and the
        resolved timing, plus any other keys the imported sheet carried) as beat_sheet.json and as
        Beats.luau, a module shaped like a game's Beats module (beats as fields, Beats.clips,
        Beats.windows anchored on beats). out_dir defaults to the scene's export folder."""
        return json.dumps(await asyncio.to_thread(_export_beat_sheet, scene_id, out_dir))

    return dict(check_chain=check_chain, render_chain=render_chain, fix_seam=fix_seam,
                import_beat_sheet=import_beat_sheet, export_beat_sheet=export_beat_sheet)
