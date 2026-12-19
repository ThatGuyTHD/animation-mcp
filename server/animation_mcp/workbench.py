"""Original motion authoring and compact, revision-specific observation tools."""

from __future__ import annotations
import json
import copy
import hashlib
import math
from pathlib import Path
from .schemas import Plan, Beat, StyleSpec, BakeResult, HitPause, MarkerSpec
from .body_pose import SETTLED
from .compiler import compile_plan
from . import kinematics as K
from .sessions import Plain, state_dir, atomic_json


def effector_tags(tags, effector, rig) -> list:
    """A beat's tags naming ``effector`` as its striking limb (replacing any other); None leaves
    them as they are, and '' or 'none' clears it (the solve then infers one for a Hit)."""
    if effector is None:
        return list(tags)
    kept = [t for t in tags if not t.startswith("effector:")]
    if effector in ("", "none"):
        return kept
    from .body_pose import anatomy

    limbs = sorted(anatomy(rig).limbs)
    if effector not in limbs:
        raise ValueError(f"effector names the striking limb, one of {limbs} (or 'none'); got {effector!r}")
    return [*kept, f"effector:{effector}"]


def register(mcp, registry, S, session_tool, export_root):
    @mcp.tool()
    def list_rig_profiles() -> dict:
        """Discover bundled rigs including native R6. Built-in fixtures are starting
        points; inspect_rig measures the actual Studio target, including custom
        Bone, Motor6D and AnimationConstraint rigs."""
        from .library import Library
        lib=Library()
        names=set(lib._rigs)
        names.update(p.stem for p in (Path(lib.assets_dir)/'rigs').glob('*.json'))
        return dict(rigs=[dict(name=n,joints=len(lib.rig(n).joints),
                              root_joint=lib.rig(n).root_joint,
                              chains={k:len(v['joints']) for k,v in lib.rig(n).chains.items()}) for n in sorted(names)],
                    arbitrary_motion='author_poses, import_motion_asset, assemble_sequence and submit_blender_job')

    def saved_sessions():
        """(modified time, path) of every saved session, newest first."""
        paths = [path for path in state_dir().glob("*.json")
                 if len(path.stem) == 32 and all(c in "0123456789abcdef" for c in path.stem)]
        return sorted(((path.stat().st_mtime, path) for path in paths), reverse=True)

    @mcp.tool()
    def list_sessions(search: str = "", limit: int = 30) -> str:
        """Saved sessions, newest first, one line each: id, clip name, rig, frames, revision, when it
        was last saved. search keeps the ones whose clip name or rig contains the text (any case).
        limit: how many lines (default 30). Resume one by passing its session_id (or the first 6 or
        more characters of it) to any session tool; fork_session copies one to work on, leaving the
        original as it was."""
        import time

        if type(limit) is not int or limit < 1:
            raise ValueError("limit is how many sessions to list, 1 or more")
        rows, unreadable, matched = [], 0, 0
        for modified, path in saved_sessions():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                unreadable += 1
                continue
            plan = data.get("plan") or {}
            name, rig = plan.get("name") or "(no clip yet)", data.get("rig_name") or ""
            if search and search.lower() not in name.lower() and search.lower() not in rig.lower():
                continue
            matched += 1
            if len(rows) < limit:
                frames = (data.get("bake") or {}).get("frames")
                rows.append((data.get("session_id", path.stem), name, rig, f"{frames}f" if frames else "unsolved",
                             f"r{data.get('revision')}", time.strftime("%Y-%m-%d %H:%M", time.localtime(modified))))
        if not rows:
            return "no saved session" + (f" matches '{search}'" if search else "s")
        widths = [max(len(str(row[i])) for row in rows) for i in range(len(rows[0]))]
        lines = ["  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows]
        if matched > len(rows):
            lines.append(f"{matched - len(rows)} older ones not listed: raise limit, or narrow with search")
        if unreadable:
            lines.append(f"{unreadable} session files could not be read")
        return "\n".join(lines)

    @mcp.tool()
    def fork_session(session_id: str, name: str = "") -> str:
        """Copy a saved session into a new one and return the new session_id. The copy has the same
        clip, rig, solve and revision; the original is not touched, now or by anything done to the
        copy. Use it to change a clip that has to stay as it is (a saved kit, an approved take), or
        to try a variation. name renames the copy's clip. session_id: the id, or its first 6 or more
        characters."""
        import uuid

        source = registry.full_id(session_id)
        path = state_dir() / (source + ".json")
        if not path.is_file():
            raise ValueError("Session does not exist; list_sessions shows the saved ones")
        data = json.loads(path.read_text(encoding="utf-8"))
        copy_id = uuid.uuid4().hex
        # This is a persisted session, including when only the rig has been
        # measured so far. Generation zero is reserved for an unsaved session.
        data["session_id"], data["storage_generation"] = copy_id, 1
        if name:
            if not data.get("plan"):
                raise ValueError("that session has no clip to rename yet")
            data["plan"]["name"] = name
            if data.get("program"):
                data["program"]["name"] = name
        atomic_json(state_dir() / copy_id / f"r{data['revision']}.json", data)
        atomic_json(state_dir() / (copy_id + ".json"), data)
        clip = (data.get("plan") or {}).get("name")
        return json.dumps(dict(session_id=copy_id, revision=data["revision"], name=clip, rig=data.get("rig_name"),
                               copied_from=source))

    @session_tool()
    def release_session_engine() -> str:
        """Release this session's Blender/solver process after work. Durable plans, rigs, baked
        samples and reviews remain resumable by session_id; future rendering starts a fresh engine."""
        if S.engine is not None:
            S.engine.close()
            S.engine = None
        S.engine_name = "none"
        return json.dumps({"released": True})

    @session_tool()
    def compare_motion(
        other_session_id: str, other_revision: int, alignment: str = "absolute_time"
    ) -> str:
        """Compare the current solve with a saved revision, including old revisions of this
        session. Reports changed joint angles, world-landmark drift, duration and marker timing.
        alignment is absolute_time or normalized_time; at most 240 sample pairs are compared.
        This is a numerical difference report; inspect matching renders/playback for artistic judgement."""
        other_session_id = registry.full_id(other_session_id)  # the id, or the first 6+ characters of it
        if other_revision < 0:
            raise ValueError("Invalid comparison session/revision")
        if alignment not in ("absolute_time", "normalized_time"):
            raise ValueError("Choose absolute_time or normalized_time")
        path = state_dir() / other_session_id / f"r{other_revision}.json"
        if not path.is_file():
            raise ValueError("Saved revision does not exist")
        previous = json.loads(path.read_text(encoding="utf-8"))
        if not previous.get("bake"):
            raise ValueError(
                "That revision was not solved; compare its plan or choose a baked revision"
            )
        prog, bake = S.ensure_solved()
        other = BakeResult.from_dict(previous["bake"])
        joints = sorted(set(bake.joints) & set(other.joints))
        duration = (bake.frames - 1) / bake.fps
        other_duration = (other.frames - 1) / other.fps
        count = max(2, min(240, bake.frames, other.frames))
        pairs = []
        for i in range(count):
            t = i / (count - 1)
            if alignment == "absolute_time":
                now = round(t * min(duration, other_duration) * bake.fps)
                old = round(t * min(duration, other_duration) * other.fps)
            else:
                now, old = round(t * (bake.frames - 1)), round(t * (other.frames - 1))
            pairs.append((now, old))
        deltas = []
        for j in joints:
            angle = max(
                K.q_angle_deg(bake.local_quats[j][a], other.local_quats[j][b]) for a, b in pairs
            )
            position = max(K.vdist(bake.world_pos[j][a], other.world_pos[j][b]) for a, b in pairs)
            if angle > 0.001 or position > 0.00001:
                deltas.append(dict(joint=j, max_angle_deg=angle, max_position_delta=position))
        old_markers = {}
        for marker in previous["program"]["markers"]:
            old_markers.setdefault((marker["name"], marker["value"]), []).append(
                marker["frame"] / other.fps
            )
        marker_deltas = []
        added_markers = []
        for marker in prog.markers:
            key = (marker.name, marker.value)
            times = old_markers.get(key, [])
            if times:
                marker_deltas.append(
                    dict(
                        name=marker.name,
                        value=marker.value,
                        delta_seconds=marker.frame / bake.fps - times.pop(0),
                    )
                )
            else:
                added_markers.append(
                    dict(name=marker.name, value=marker.value, time=marker.frame / bake.fps)
                )
        removed_markers = [
            dict(name=name, value=value, time=t)
            for (name, value), times in old_markers.items()
            for t in times
        ]
        previous_rig = previous["rigs"][previous["plan"]["rig"]]
        current_rig = S.lib.rig(S.require_plan().rig).raw
        return json.dumps(
            dict(
                comparison=dict(
                    session_id=other_session_id,
                    revision=other_revision,
                    source_hash=previous.get("source_hash"),
                ),
                alignment=alignment,
                sample_pairs=count,
                duration_delta=duration - other_duration,
                changed_joints=sorted(deltas, key=lambda d: d["max_angle_deg"], reverse=True),
                marker_deltas=marker_deltas,
                added_markers=added_markers,
                removed_markers=removed_markers,
                added_joints=sorted(set(bake.joints) - set(other.joints)),
                removed_joints=sorted(set(other.joints) - set(bake.joints)),
                marker_counts=[len(prog.markers), len(previous["program"]["markers"])],
                rig_changed=previous_rig != current_rig,
            )
        )

    def authored_summary(plan, program, beats=None, verbose=False):
        """Compact confirmation: timing, body-control results and the warnings that changed
        since the parent revision (all of them with verbose)."""
        reports = {r["beat"]: r["controls"] for r in program.body}
        rows = []
        for b in plan.beats:
            if beats is not None and b.id not in beats:
                continue
            row = {"id": b.id, "frame": program.beat_frames.get(b.id), "t": b.t, "ease": b.ease}
            if b.hold:
                row["hold"] = b.hold
            if b.body:
                row["body"] = sorted(b.body)
            if b.joints or b.joint_quaternions:
                row["joints"] = sorted({*b.joints, *b.joint_quaternions})
            unresolved = [c for c in reports.get(b.id, []) if c.get("status") not in SETTLED]
            if unresolved:
                row["needs_attention"] = unresolved
            rows.append(row)
        changes = S.change_report(program, verbose)
        # Whole-plan warnings (loop closure, IK spans) first; per-beat ones can repeat.
        warnings = sorted(changes.pop("warnings"), key=lambda w: w.startswith("beat '"))
        out = dict(frames=program.frames, seconds=round((program.frames - 1) / program.fps, 3), beats=rows,
                   auto_plants=program.plants, warnings=warnings[:12])
        # What this rig cannot show and what stands in for it (R6), said once per kind.
        translated: dict = {}
        for r in program.body:
            for c in r["controls"]:
                if c.get("r6"):
                    item = translated.setdefault(c["r6"], {"note": c["r6"], "beats": []})
                    if r["beat"] not in item["beats"]:
                        item["beats"].append(r["beat"])
        if translated:
            out["r6_translations"] = list(translated.values())
        routes = [dict(beat=rt["beat"], control=rt["control"], path=rt["path"],
                       **({"why": rt["reason"]} if rt.get("reason") else {})) for rt in program.routes]
        if routes:
            out["limb_paths"] = routes
        if program.steps:
            out["auto_steps"] = program.steps
        if len(warnings) > 12:
            out["warnings_omitted"] = len(warnings) - 12
        out.update(changes)
        return out

    @session_tool()
    def author_poses(
        name: str = "",
        poses: list[dict] | None = None,
        duration: float | None = None,
        loop: bool = False,
        intent: str = "general",
        priority: str = "Action",
        include_plan: bool = False,
        verbose: bool = False,
        keep_annotations: bool = True,
        keying: str = "pose",
        polish: dict | None = None,
        merge: bool = False,
    ) -> str:
        """Create ORIGINAL motion from sparse key poses (replaces the current plan). A whole clip
        fits in this one call: a pose may carry its markers ("markers": ["Hit", {"name": "SFX",
        "value": "whoosh", "offset": 0.0}]) and its hit-stop ("hit_pause": 2 frames), polish sets the
        secondary motion ({"overlap": 0.4, "breathing": 0.3}, the fields of set_polish), and
        review=true with look='keys' returns the review and the key-pose picture of the result.
        merge=true changes the current clip instead of replacing it: each pose given needs an id; one
        whose id exists replaces that pose, a new id is inserted at its time (an in-between, a later
        beat), and every other pose, marker and setting stays. name may be left out then.
        keying: "pose" (default) - every pose keys the whole body (controls a pose leaves out hold
        their previous value); "channels" - a pose keys ONLY the controls it names and the others keep
        moving through it on their own keys (breakdowns, overlapping action). A pose's own "keying"
        overrides it. Any control may carry its own timing: offset_frames (arrive N frames after the
        pose, negative = before; the Hit limb cannot), ease and overshoot (its own move into this key).
        Re-authoring the same name keeps the markers, hit pauses (freezes), polish and span
        tags whose poses still exist (matched by id, or by time for unnamed pose_N ids) and
        lists anything it had to drop; keep_annotations=false starts clean.
        pose: a library pose name to start from (list_pose_library shows the ones built for
        this rig, e.g. the R6 poses written for straight limbs). The pose's own body controls
        go over the library pose's: a control that aims anew (at, direction, planted, free,
        look_at) replaces it, one that only adds fields (a path, a lift, a turn) is merged in.
        Each pose: time (s), optional id, ease (spline default for smooth motion; sine_in_out
        or cubic_in_out ease both ends with no velocity jump at either key; cubic_in snaps into
        a strike, cubic_out/expo_out settle; snap, linear...), hold (s), note, effector (the
        striking limb: right_hand, left_hand, right_foot or left_foot; a Hit marker on a pose
        without one is measured on the limb that drove furthest into it, reported as inferred),
        and either BODY CONTROLS or explicit joints (or both, on different joints):
          body: {pelvis:{offset:[x,y,z], turn, lean, tilt},  spine:{turn, lean, tilt},
                 head:{look_at:[x,y,z]} or {turn, nod, tilt},
                 right_hand/left_hand: {at:[x,y,z], from:'ground'|'chest'|'pelvis'|'head'|'shoulder',
                     elbow:'natural'|'down'|'out'|'back'|'up'|'in'|'forward'} or
                     {direction:[x,y,z], reach:0.05..1} (from the shoulder, chest axes),
                 right_foot/left_foot: {at:[x,0,z], turn, heel_up, knee, lift} or {planted:true} or {free:true},
                 feet:'planted'}
          Axes: +X character right, +Y up, -Z forward; studs from the floor under the
          character (see create_rig_session body_reference). turn +right, lean
          +forward, tilt +right, nod +down. Hand/foot targets are solved by IK (hinge
          elbows/knees); placed feet stay planted on later body beats and are auto-locked
          between them (the body lowers if a planted foot cannot reach the floor); a placed
          foot given a new at steps there on a lifted arc (lift studs, 0 slides).
          Unreachable targets are reported, never stretched. A hold must end at least
          one frame before the next pose's time.
          Opt-in assists: a hand's assist:true turns or leans the torso within limits (R6: the
          Torso; R15: spine, then pelvis; never past 85 deg from upright) before moving the body,
          until it reaches; straight legs on the floor only let the body go where they can hold
          it (carried feet may spread front to back, placed or locked feet keep their spots), and
          what is still out of reach comes back as unreachable with the reason; assist:'rotate'
          only turns (planted straight legs may still set the body back over the feet;
          query_reach shows what either would add, without the legs' limit). head distribute:true turns the
          head to its limits and gives the torso the rest of a look_at, turn or nod.
          joints: {joint:[intrinsic XYZ degrees]} / joint_quaternions {joint:[x,y,z,w]} /
          root_offset [x,y,z] for anything else (fingers, props, custom rigs).
        Unspecified joints keep their previous key. Returns beat frames, body solve
        results needing attention and auto plants; include_plan=true adds the full plan."""
        if not poses:
            raise ValueError("Provide at least one original pose key")
        if not name and not merge:
            raise ValueError("name the clip (merge=true changes the current clip and needs no name)")
        if any(not isinstance(p, dict) for p in poses):
            raise ValueError("Each pose is an object: {time, body | joints, ease, hold, id}")
        if any("time" not in p for p in poses):
            raise ValueError("Every pose needs a time in seconds")
        if any(not isinstance(p["time"], (int, float)) or isinstance(p["time"], bool) or not math.isfinite(p["time"])
               or p["time"] < 0 for p in poses):
            raise ValueError("Pose times must be finite, nonnegative numbers of seconds")
        ordered = sorted(poses, key=lambda p: p["time"])
        if len({p["time"] for p in ordered}) != len(ordered):
            raise ValueError("Combine joint changes at the same time into one pose")
        if merge:
            current = S.require_plan()
            if name and name != current.name:
                raise ValueError(f"merge=true changes the current clip '{current.name}'; leave name out, or pass that name")
            if any("id" not in p for p in ordered):
                raise ValueError("with merge=true every pose needs an id: an existing one replaces that pose, "
                                 f"a new one is inserted; the clip's poses are {[b.id for b in current.beats]}")
            if any(b.t is None for b in current.beats):
                raise ValueError("merge=true needs a clip whose poses have times (one made with author_poses)")
            plan = copy.deepcopy(current)
        else:
            plan = Plan(
                name=name,
                rig=S.rig_name,
                fps=S.fps,
                loop=loop,
                intent=intent,
                priority=priority,
                timing_profile=None,
                style=StyleSpec(base=None),
                keying=keying,
            )
        made = []
        for i, p in enumerate(ordered):
            unknown = set(p) - {
                "id",
                "time",
                "joints",
                "joint_quaternions",
                "root_offset",
                "body",
                "ease",
                "hold",
                "note",
                "pose",
                "effector",
                "keying",
                "markers",
                "hit_pause",
            }
            if unknown:
                raise ValueError(f"Unknown pose fields: {sorted(unknown)}")
            if p.get("pose") is not None:
                if not isinstance(p["pose"], str):
                    raise ValueError("pose names a library pose (a string); see list_pose_library")
                S.lib.check_pose_for_rig(p["pose"], S.lib.rig(S.rig_name))
            made.append(
                Beat(
                    id=p.get("id", f"pose_{i}"),
                    t=p["time"],
                    dur=0,
                    joints=p.get("joints", {}),
                    joint_quaternions=p.get("joint_quaternions", {}),
                    root_offset=p.get("root_offset"),
                    body=p.get("body") or {},
                    ease=p.get("ease", "spline"),
                    hold=p.get("hold", 0),
                    note=p.get("note", ""),
                    pose=p.get("pose"),
                    tags=effector_tags([], p.get("effector"), S.lib.rig(S.rig_name)),
                    keying=p.get("keying"),
                )
            )
        merged = {}
        if merge:
            at = {b.id: k for k, b in enumerate(plan.beats)}
            for beat in made:
                if beat.id in at:
                    plan.beats[at[beat.id]] = beat
                else:
                    plan.beats.append(beat)
                merged.setdefault("replaced" if beat.id in at else "inserted", []).append(beat.id)
            plan.beats.sort(key=lambda b: b.t)
            times = [b.t for b in plan.beats]
            clash = [(a.id, b.id) for a, b in zip(plan.beats, plan.beats[1:]) if b.t <= a.t]
            if clash:
                raise ValueError(f"poses {clash[0][0]!r} and {clash[0][1]!r} would share the time {times[plan.beats.index(next(b for b in plan.beats if b.id == clash[0][1]))]}s; "
                                 "give the new pose its own time")
        else:
            plan.beats.extend(made)
        if duration is not None:
            if duration < plan.beats[-1].t:
                raise ValueError("duration precedes the last pose")
            plan.beats[-1].hold = max(plan.beats[-1].hold, duration - plan.beats[-1].t)
        carried = None
        if not merge and keep_annotations and S.plan is not None and S.plan.name == plan.name and S.plan.rig == plan.rig:
            carried = carry_annotations(S.plan, plan, explicit_ids={p["id"] for p in ordered if "id" in p})
        # What a pose says about its own markers and hit-stop replaces what was carried onto it.
        for p, beat in zip(ordered, made):
            if "markers" in p:
                given = p["markers"] or []
                if not isinstance(given, list):
                    raise ValueError(f"pose '{beat.id}': markers is a list of names or {{name, value, offset}} objects")
                plan.markers = [m for m in plan.markers if m.at_beat != beat.id]
                for m in given:
                    m = {"name": m} if isinstance(m, str) else m
                    if not isinstance(m, dict) or not str(m.get("name", "")).strip() or set(m) - {"name", "value", "offset"}:
                        raise ValueError(f"pose '{beat.id}': a marker is a name ('Hit') or {{name, value, offset}}")
                    value = m.get("value", "")
                    plan.markers.append(MarkerSpec(at_beat=beat.id, name=str(m["name"]),
                                                   value=value if isinstance(value, str) else f"{value:g}",
                                                   offset=float(m.get("offset", 0.0))))
            if "hit_pause" in p:
                frames = p["hit_pause"] or 0
                if type(frames) is not int or frames < 0:
                    raise ValueError(f"pose '{beat.id}': hit_pause is a whole number of frames (0 for none)")
                plan.hit_pauses = [h for h in plan.hit_pauses if h.at_beat != beat.id]
                if frames:
                    plan.hit_pauses.append(HitPause(at_beat=beat.id, frames=frames, decay=0.5))
        if polish is not None:
            if not isinstance(polish, dict):
                raise ValueError("polish is an object of set_polish fields, e.g. {overlap: 0.4, breathing: 0.3}")
            plan.polish = dict(polish)
            problems = plan.validate()
            if problems:
                raise ValueError("; ".join(problems))
        program = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        out = authored_summary(plan, program, verbose=verbose)
        out.update(merged)
        if plan.markers:
            out["markers"] = [f"{m.name}{'=' + m.value if m.value else ''}@{m.at_beat}" for m in plan.markers]
        if plan.hit_pauses:
            out["hit_pauses"] = [f"{h.frames}f@{h.at_beat}" for h in plan.hit_pauses]
        if carried:
            if carried["kept"]:
                out["kept"] = carried["kept"]
            if carried["changed"]:
                out["kept_on_changed_poses"] = carried["changed"]
                out["warnings"].insert(0, "KEPT on poses that changed at the same moment (check they still belong "
                                       "there): " + "; ".join(carried["changed"]))
            if carried["dropped"]:
                out["dropped"] = carried["dropped"]
                out["warnings"].insert(0, "DROPPED from the previous version (their poses are gone): "
                                       + "; ".join(carried["dropped"]) + ". Re-add them on the new poses.")
        if include_plan:
            out["plan"] = plan.to_dict()
        return json.dumps(out)

    def carry_annotations(old, new, explicit_ids) -> dict:
        """Move what was added to the previous version of this clip onto the re-authored
        poses: by id when the author named the pose; else (pose_N ids shift when a pose is
        inserted) onto the nearest pose within RETIME seconds that shows the same thing (the
        same library pose, or the same body controls), or, failing that, a changed pose at
        the very same frame, which is reported. Returns kept counts, what landed on a changed
        pose and what was dropped."""
        import re

        fps = new.fps
        old_beats = {b.id: b for b in old.beats}
        new_ids = {b.id for b in new.beats}
        changed: dict = {}

        def shows(b):
            return b.pose if b.pose else tuple(sorted(b.body or {})) if b.body else tuple(sorted(b.joints or {}))

        def target(beat_id):
            was = old_beats.get(beat_id)
            if beat_id in new_ids and (beat_id in explicit_ids or not re.fullmatch(r"pose_\d+", beat_id)):
                return beat_id
            if was is None or was.t is None:
                return None
            near = sorted((b for b in new.beats if b.t is not None and abs(b.t - was.t) <= RETIME + 1e-9),
                          key=lambda b: abs(b.t - was.t))
            same = [b for b in near if shows(b) == shows(was)]
            if same:
                return same[0].id
            here = [b for b in near if round(b.t * fps) == round(was.t * fps)]
            if not here:
                return None
            changed[beat_id] = (here[0].id, shows(was), shows(here[0]))
            return here[0].id

        kept: dict = {}
        dropped: list = []
        for m in old.markers:
            at = target(m.at_beat)
            if at is None:
                dropped.append(f"marker {m.name}{'=' + m.value if m.value else ''} on '{m.at_beat}'")
                continue
            new.markers.append(MarkerSpec(at_beat=at, name=m.name, value=m.value, offset=m.offset))
            kept["markers"] = kept.get("markers", 0) + 1
        for hp in old.hit_pauses:
            at = target(hp.at_beat)
            if at is None:
                dropped.append(f"hit pause ({hp.frames} frames) on '{hp.at_beat}'")
                continue
            new.hit_pauses.append(HitPause(at_beat=at, frames=hp.frames, decay=hp.decay))
            kept["hit_pauses"] = kept.get("hit_pauses", 0) + 1
        for tag in old.span_tags:
            if "from_beat" in tag:
                a, b = target(tag["from_beat"]), target(tag["to_beat"])
                if a is None or b is None:
                    dropped.append(f"span tag {tag.get('tag')} '{tag['from_beat']}'..'{tag['to_beat']}'")
                    continue
                new.span_tags.append({**tag, "from_beat": a, "to_beat": b})
            else:
                new.span_tags.append(dict(tag))
            kept["span_tags"] = kept.get("span_tags", 0) + 1
        if old.polish:
            new.polish = copy.deepcopy(old.polish)
            kept["polish"] = sorted(old.polish)
        for label, items in (("IK target", old.ik), ("foot lock", old.foot_locks), ("root motion", old.root_motion),
                             ("overlay", old.overlays), ("pose layer", old.pose_layers),
                             ("object constraint", old.constraints), ("world plant", old.world_plants)):
            if items:
                dropped.append(f"{len(items)} {label}{'s' if len(items) > 1 else ''} (set again on the new poses)")
        notes = [f"'{was}' -> '{now}' ({_shown(before)} became {_shown(after)})"
                 for was, (now, before, after) in changed.items()]
        return dict(kept=kept, dropped=dropped, changed=notes)

    def _shown(signature) -> str:
        return signature if isinstance(signature, str) else ("controls " + ", ".join(signature) if signature else "rest")

    RETIME = 0.1  # seconds a re-authored pose may move and keep its markers, hit pauses and tags

    @session_tool()
    def set_appearance(
        body_colors: dict | None = None,
        shirt: str | None = None,
        pants: str | None = None,
        face: str | None = None,
        clear: bool = False,
    ) -> str:
        """Dress engine renders (render_preview contact_sheet, gif, mp4) as the real avatar
        instead of grey boxes: body_colors {part: [r,g,b] 0..1 or 0..255 | '#RRGGBB'}, and
        local image files: shirt and pants as Roblox classic clothing templates (585 x 559;
        shirts dress the torso and arms, pants the torso and legs, the shirt over the pants),
        face as the head's front decal. A rig measured from Studio already brings its body
        colours and the clothing asset ids it wears (shown here); give the template images
        to show the clothes. clear=true goes back to grey boxes. The review images stay
        schematic; the motion is unchanged."""
        import os

        from .appearance import build_atlases, parse_color

        plan = S.plan
        rig = S.lib.rig(plan.rig if plan else S.rig_name)
        look = {} if clear else {k: v for k, v in (rig.raw.get("appearance") or {}).items() if k != "atlases"}
        if body_colors is not None:
            if not isinstance(body_colors, dict):
                raise ValueError("body_colors is {part: colour}")
            parts = set(rig.raw.get("parts", {}))
            unknown = sorted(set(body_colors) - parts)
            if unknown:
                raise ValueError(f"no parts {unknown} on this rig; parts: {sorted(parts)}")
            colours = dict(look.get("body_colors") or {})
            colours.update({k: list(parse_color(v)) for k, v in body_colors.items()})
            look["body_colors"] = colours
        for key, path in (("shirt", shirt), ("pants", pants), ("face", face)):
            if path is not None:
                if path == "":
                    look.pop(key, None)
                    continue
                full = os.path.abspath(os.path.expanduser(path))
                if not os.path.isfile(full):
                    raise ValueError(f"{key}: no file at {full}")
                look[key] = full
        if not clear and any(look.get(k) for k in ("body_colors", "shirt", "pants", "face")):
            out_dir = str(state_dir() / S.session_id / "appearance" / f"r{S.revision + 1}")
            look["atlases"] = build_atlases(rig.raw, look, out_dir)
        if look:
            rig.raw["appearance"] = look
        else:
            rig.raw.pop("appearance", None)
        S.mark_dirty()
        shown = {k: v for k, v in look.items() if k != "atlases"}
        out = dict(appearance=shown, dressed_parts=sorted(look.get("atlases", {})))
        for key in ("shirt_asset", "pants_asset", "face_asset"):
            if look.get(key) and not look.get(key.split("_")[0]):
                out.setdefault("missing_images", []).append(
                    f"{key.split('_')[0]}: the avatar wears {look[key]}; pass its template image to show it")
        out["next"] = "render_preview(mode='contact_sheet' or 'mp4') with the Blender engine shows it"
        return json.dumps(out)

    @session_tool()
    def add_barrage(
        start: float,
        count: int = 12,
        gaps: list[float] | None = None,
        lead: str = "right",
        alternate: bool = True,
        heights: list[float] | str = "vary",
        turn: float = 12.0,
        distance: float = 2.2,
        finisher: bool = True,
        prefix: str = "rush",
        verbose: bool = False,
    ) -> str:
        """Rapid punches (a barrage, a rush) as one pattern, added to the current poses:
        count punches from start (s), the gap between hits easing from gaps[0] to gaps[1]
        (default 0.15 -> 0.085 s: a rush that builds; 0.2 -> 0.13 s for one hand), hands alternating
        from lead (or all one hand with alternate=false, pulling back half way between hits), hit
        heights varied around the shoulders ('vary', or a
        list of studs above/below shoulder height cycled per punch), the torso counter-turning
        turn degrees either side of where it stood into each punch and growing toward the end,
        the arm aimed straight at a point distance studs ahead (ground axes, so the torso
        turn never crosses it over), the other fist pulled back. Every punch gets a Hit
        marker; the span is tagged barrage (no combo cadence or contact hold is asked of
        it). finisher adds a load and one bigger last punch with a hit pause. Feet stay
        planted. Poses already inside the window are refused; later poses stay. Returns the
        new beats and the window."""
        from .body_pose import anatomy, body_reference

        plan = copy.deepcopy(S.require_plan())
        rig = S.lib.rig(plan.rig)
        a = anatomy(rig)
        if "right_hand" not in a.limbs or "left_hand" not in a.limbs:
            raise ValueError("add_barrage needs two arms")
        if not isinstance(count, int) or isinstance(count, bool) or not 2 <= count <= 60:
            raise ValueError("count is 2..60 punches")
        # One hand punching again has to pull back between hits: it cannot fire as fast as two.
        gaps = list(gaps if gaps is not None else (0.15, 0.085) if alternate else (0.2, 0.13))
        if (len(gaps) != 2 or not all(isinstance(g, (int, float)) and not isinstance(g, bool)
                                      and 2 / S.fps <= g <= 1.0 for g in gaps)):
            raise ValueError(f"gaps is [first, last] seconds between hits, each {2 / S.fps:.3f}..1.0")
        if lead not in ("right", "left"):
            raise ValueError("lead is 'right' or 'left'")
        if not isinstance(start, (int, float)) or isinstance(start, bool) or start < 0:
            raise ValueError("start is the first punch's time in seconds")
        if not 0 <= float(turn) <= 45:
            raise ValueError("turn is 0..45 degrees each side")
        if not isinstance(distance, (int, float)) or isinstance(distance, bool) or not 0.5 <= distance <= 6:
            raise ValueError("distance is 0.5..6 studs ahead of the shoulders, where the punches land")
        if not isinstance(prefix, str) or not prefix.strip() or not prefix.replace("_", "").isalnum():
            raise ValueError("prefix names the new poses: letters, digits and _")
        if heights == "vary":
            pattern = [0.0, 0.35, -0.3, 0.2, -0.45, 0.4, -0.15, 0.3, -0.35, 0.1]
        elif isinstance(heights, list) and heights and all(isinstance(h, (int, float)) and not isinstance(h, bool)
                                                            and abs(h) <= 2 for h in heights):
            pattern = [float(h) for h in heights]
        else:
            raise ValueError("heights is 'vary' or a list of studs above (+) or below (-) shoulder height")
        ref = body_reference(rig)
        times, t = [], float(start)
        for i in range(count):
            times.append(round(t, 4))
            u = i / max(1, count - 2)
            t += gaps[0] + (gaps[1] - gaps[0]) * min(1.0, u)
        end = times[-1] + (0.24 if finisher else 0.0)
        held = end + (0.1 if finisher else 0.0) + 1.0 / S.fps  # the finisher's hold, then a frame to move
        inside = [b.id for b in plan.beats if b.t is not None and start - 1e-9 <= b.t <= held + 1e-9]
        if inside:
            raise ValueError(f"poses {inside} lie inside the barrage window {start:.3f}-{held:.3f}s; move them "
                             "later, start earlier, or use fewer punches or shorter gaps")
        before = [b for b in plan.beats if b.t is not None and b.t < start]
        if not before:
            raise ValueError("add a stance pose before the barrage starts (it holds the feet and the base turn)")
        # The torso turns either side of where it stood before the barrage.
        base_turn = 0.0
        for b in reversed(before):
            body = {**S.lib.pose_body(b.pose), **(b.body or {})}
            if isinstance(body.get("pelvis"), dict) and any(k in body["pelvis"] for k in ("turn", "lean", "tilt")):
                base_turn = float(body["pelvis"].get("turn", 0.0))
                break
        rigid = a.limbs["right_hand"].rigid
        side_of = {"right": 1.0, "left": -1.0}

        def guard(side):
            # A fist pulled back between hits: a straight R6 arm angles forward and down (short,
            # pumping strokes that never swing under), a bendable one comes back in front of the
            # chest, clear of it.
            return ({"direction": [side_of[side] * 0.1, -0.7, -0.7]} if rigid else
                    {"at": [side_of[side] * 0.45, 0.2, -0.75], "from": "chest", "elbow": "down"})

        def recoil(side):
            # Half way back between hits of one hand: a fast jab snaps back short of the guard.
            return ({"direction": [side_of[side] * 0.1, -0.35, -0.93]} if rigid else
                    {"at": [side_of[side] * 0.45, 0.15, -1.05], "from": "chest", "elbow": "down"})

        def twist(degrees, lean):
            # The torso turns into each punch; with a spine the chest takes part of the turn.
            if rigid or not a.spine:
                return {"pelvis": {"turn": round(base_turn + degrees, 2), "lean": round(lean, 2)}}
            return {"pelvis": {"turn": round(base_turn + 0.6 * degrees, 2), "lean": round(lean, 2)},
                    "spine": {"turn": round(0.5 * degrees, 2)}}

        new_beats, punches = [], []
        for i, t in enumerate(times):
            hand = lead if not alternate or i % 2 == 0 else ("left" if lead == "right" else "right")
            other = "left" if hand == "right" else "right"
            s = side_of[hand]
            shoulder = ref[f"{hand}_shoulder"]
            build = 0.8 + 0.4 * i / max(1, count - 1)  # the turn grows toward the end
            point = (s * 0.12, shoulder[1] + pattern[i % len(pattern)], -float(distance))
            aim = [round(v, 3) for v in K.vsub(point, shoulder)]
            lean = 6 + 4 * i / max(1, count - 1)
            if not alternate and i > 0:
                # The same hand again: it pulls back between hits, the torso turning away to drive
                # the next one (an arm held out and nudged up and down reads as a twitch, not a rush).
                new_beats.append(Beat(id=f"{prefix}_{i}_back", t=round((times[i - 1] + t) / 2, 4), dur=0,
                                      ease="cubic_out", body={**twist(s * turn * build * 0.4, lean),
                                                              f"{hand}_hand": recoil(hand), f"{other}_hand": guard(other)},
                                      note=f"barrage recoil {i} ({hand})"))
            body = {**twist(-s * turn * build, lean), f"{hand}_hand": {"direction": aim, "from": "ground"},
                    f"{other}_hand": guard(other)}
            punches.append(Beat(id=f"{prefix}_{i + 1}", t=t, dur=0, ease="cubic_in", body=body,
                                tags=[f"effector:{hand}_hand"], note=f"barrage punch {i + 1} ({hand})"))
            new_beats.append(punches[-1])
        if finisher:
            hand = lead
            s = side_of[hand]
            shoulder = ref[f"{hand}_shoulder"]
            load = {**twist(s * turn * 1.6, 4),
                    # drawn back (beside the body, not in it), the other fist up in guard. A straight R6
                    # arm cocks back beside the shoulder: from the hip its shortest swing into the punch
                    # scoops under the waist, and the way over the top leaps in the last frame.
                    f"{hand}_hand": ({"direction": [s * 0.5, -0.1, 0.86]} if rigid else
                                     {"at": [s * 1.45, -0.9, 0.25], "from": "chest", "elbow": "back"}),
                    f"{'left' if hand == 'right' else 'right'}_hand": (
                        {"direction": [-s * 0.2, -0.4, -0.9]} if rigid else
                        {"at": [-s * 0.45, 0.25, -0.85], "from": "chest", "elbow": "down"})}
            aim = [round(v, 3) for v in K.vsub((s * 0.08, shoulder[1] - 0.1, -float(distance) - 0.3), shoulder)]
            hit = {**twist(-s * turn * 2.2, 14), f"{hand}_hand": {"direction": aim, "from": "ground"}}
            new_beats.append(Beat(id=f"{prefix}_load", t=round(times[-1] + 0.12, 4), dur=0, body=load,
                                  note="barrage finisher load"))
            new_beats.append(Beat(id=f"{prefix}_finish", t=round(times[-1] + 0.24, 4), dur=0, hold=0.1,
                                  ease="cubic_in", body=hit, tags=[f"effector:{hand}_hand"],
                                  note="barrage finisher"))
        taken = {b.id for b in plan.beats}
        clash = [b.id for b in new_beats if b.id in taken]
        if clash:
            raise ValueError(f"beat ids {clash} already exist; pass another prefix")
        plan.beats = sorted(plan.beats + new_beats, key=lambda b: (b.t if b.t is not None else 0.0))
        for i in range(count):
            plan.markers.append(MarkerSpec(at_beat=f"{prefix}_{i + 1}", name="Hit", value=str(i + 1)))
        plan.span_tags.append({"tag": "barrage", "from_beat": f"{prefix}_1", "to_beat": f"{prefix}_{count}"})
        if finisher:
            plan.span_tags.append({"tag": "deliberate_snap", "from_beat": f"{prefix}_load",
                                   "to_beat": f"{prefix}_finish"})  # the finisher's whip is meant
            plan.markers.append(MarkerSpec(at_beat=f"{prefix}_finish", name="Hit", value=str(count + 1)))
            plan.hit_pauses.append(HitPause(at_beat=f"{prefix}_finish", frames=4, decay=0.6))
        program = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        out = authored_summary(plan, program, beats={b.id for b in new_beats}, verbose=verbose)
        out["barrage"] = dict(start=times[0], end=end, punches=count, gaps=[round(times[i + 1] - times[i], 3)
                                                                            for i in range(count - 1)],
                              hands=[("L" if b.note.endswith("(left)") else "R") for b in punches],
                              heights=[round(pattern[i % len(pattern)], 2) for i in range(count)])
        out["next"] = "solve_animation, render_preview(window=[start, end]), critique_motion"
        return json.dumps(out)

    @session_tool()
    def edit_pose(
        beat_id: str,
        joints: dict | None = None,
        joint_quaternions: dict | None = None,
        root_offset: list[float] | None = None,
        body: dict | None = None,
        time: float | None = None,
        ease: str | None = None,
        hold: float | None = None,
        effector: str | None = None,
        verbose: bool = False,
    ) -> str:
        """Edit one key pose, keeping the others. body merges per control: pass
        {"right_hand": {"at": [...]}} to replace that control and {"right_hand": null}
        to remove it (see author_poses for the controls). joints are intrinsic XYZ
        degrees in canonical character axes; joint_quaternions are xyzw; a joint
        cannot be both explicit and body-controlled at one beat. time/ease/hold
        retime the pose; effector names its striking limb ('none' clears it). Returns
        the solve result for this beat."""
        plan = copy.deepcopy(S.require_plan())
        b = plan.beat(beat_id)
        b.tags = effector_tags(b.tags, effector, S.lib.rig(plan.rig))
        for j, e in (joints or {}).items():
            b.joints[j] = e
            b.joint_quaternions.pop(j, None)
        for j, q in (joint_quaternions or {}).items():
            b.joint_quaternions[j] = q
            b.joints.pop(j, None)
        if root_offset is not None:
            b.root_offset = root_offset
        if body is not None:
            if not isinstance(body, dict):
                raise ValueError("body must be an object of controls")
            merged = dict(b.body)
            for key, value in body.items():
                if value is None:
                    merged.pop(key, None)
                else:
                    merged[key] = value
            b.body = merged
        if time is not None:
            b.t = time
        if ease is not None:
            b.ease = ease
        if hold is not None:
            b.hold = hold
        times = [x.t for x in plan.beats if x.t is not None]
        if time is not None and any(b2 <= b1 for b1, b2 in zip(times, times[1:])):
            raise ValueError("time must stay strictly between the neighbouring poses' times")
        program = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        out = authored_summary(plan, program, beats={beat_id}, verbose=verbose)
        out["edited"] = beat_id
        out["controls"] = next((r["controls"] for r in program.body if r["beat"] == beat_id), [])
        return json.dumps(out)

    @session_tool()
    def edit_poses(
        beats: list[str] | None = None,
        from_beat: str | None = None,
        to_beat: str | None = None,
        set: dict | None = None,
        add: dict | None = None,
        remove: list[str] | None = None,
        verbose: bool = False,
        keep_neighbours: bool = False,
    ) -> str:
        """Change many key poses in one call (one compile, one revision): beats=[ids] or a
        range from_beat..to_beat, and per field path ('pelvis.turn', 'right_hand.at',
        'head.nod', 'joints.Head', 'root_offset', 'time', 'ease', 'hold', 'keying', and per-channel
        timing on any control: 'left_hand.offset_frames', 'head.offset_keeps', 'right_hand.ease',
        'right_hand.overshoot'; see get_dope_sheet):
          set {path: value}     writes that field; the control's other fields are kept
                                (pelvis lean, tilt and offset survive a new turn);
          add {path: delta}     adds to the field's effective value at each beat (carried
                                from earlier beats when the beat does not set it) and writes
                                the absolute result; vectors add per axis;
          remove [path]         deletes that field (an emptied control is removed).
        e.g. beats=[...six catch beats], add={"pelvis.turn": 14, "right_hand.at": [0.65, 0.05, 0]}.
        Controls carry the way the solve carries them: pelvis turn/lean/tilt, spine and head
        turn/nod/tilt are each one rotation (a beat naming any of its fields sets all of them,
        the missing ones 0; a beat naming none holds the previous beat's), so a field set on a
        beat that holds its rotation copies the held values in first. Setting or adding head
        turn or nod on a head aimed with look_at keys it by turn and nod from the aimed angles;
        setting a limb's at, direction, planted or free switches that limb's mode.
        Returns the new values per beat, notes when a removal leaves a beat holding an earlier
        rotation, and only the warnings that changed since the parent revision; verbose=true
        lists every warning, the controls needing attention and the resolved beats. edit_pose
        still replaces whole controls.
        keep_neighbours=true: a smooth (spline) curve's slope at a key depends on the keys beside it, so
        changing one key also bends the curve just past its neighbouring keys. This pins the slopes the
        neighbouring keys of the edited channels have now (like locking handles in a graph editor), so
        the motion outside the span between them stays exactly as it was. The pins are listed in
        get_dope_sheet and stay with those beats."""
        from . import pose_edits as PE
        from .body_pose import anatomy

        original = S.require_plan()
        plan = copy.deepcopy(original)
        ids = PE.select_beats(plan, beats, from_beat, to_beat)
        a = anatomy(S.lib.rig(plan.rig))
        torso = {a.pelvis} if a.pelvis else {*()}  # 'set' is this tool's parameter here
        solved: dict = {}

        def head_angles(beat_id):
            # The angles the solve aimed a look_at head at (this revision's own solve when current).
            if "program" not in solved:
                solved["program"] = S.program if (S.program is not None and not S.dirty) \
                    else compile_plan(original, S.lib)
            for report in solved["program"].body:
                if report["beat"] == beat_id:
                    for c in report["controls"]:
                        if c.get("control") == "head" and "turn" in c:
                            return c["turn"], c["nod"]
            return None

        ctx = PE.Context(head_angles, {"pelvis": torso, "spine": {*a.spine} or torso,
                                       "head": {*a.neck} or ({a.head} if a.head else {*()})})
        pins = _neighbour_pins(original, ids, set, add, remove, a) if keep_neighbours else []
        applied, notes = PE.apply_edits(plan, ids, set, add, remove, ctx)
        if pins:
            kept = [p for p in (plan.metadata or {}).get("tangent_pins", [])
                    if (p["joint"], p["beat"], p["at"]) not in {(q["joint"], q["beat"], q["at"]) for q in pins}]
            plan.metadata = {**(plan.metadata or {}), "tangent_pins": kept + pins}
        times = [x.t for x in plan.beats if x.t is not None]
        if any(b2 <= b1 for b1, b2 in zip(times, times[1:])):
            raise ValueError("times must stay strictly increasing across the poses")
        program = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        changes = S.change_report(program, verbose)
        reports = {r["beat"]: r["controls"] for r in program.body}
        attention = {b: [dict(control=c["control"], status=c["status"],
                              **({"error": c["error"]} if c.get("error") else {}))
                         for c in reports.get(b, []) if c.get("status") not in SETTLED] for b in ids}
        out = dict(edited=len(ids), changed=applied, **changes)
        if notes:
            out["notes"] = notes
        if verbose:  # unsettled controls already appear as warnings (new, worsened or unchanged)
            out["needs_attention"] = {b: rows for b, rows in attention.items() if rows}
            out["beats"] = authored_summary(plan, program, beats=set_of(ids), verbose=True)["beats"]
        return json.dumps(out, separators=(",", ":"))

    def set_of(items):
        return {*items}

    @session_tool()
    def set_polish(
        overlap: float | None = None,
        breathing: float | None = None,
        stiffness: float | None = None,
        damping: float | None = None,
        regions: dict | None = None,
        protect_hits: bool | None = None,
        max_angle: float | None = None,
        clear: bool = False,
        protect_markers: list[str] | None = None,
        root_dynamics: bool | None = None,
        pin: bool | None = None,
        still: list[dict] | None = None,
    ) -> str:
        """Secondary motion simulated on the solved performance (before contacts):
        overlap 0..1.5 - inertia of head, spine, arms, forearms, hands and loose custom
        joints: they drag behind fast body moves, overshoot and settle (follow-through,
        overlapping action). 0.3-0.5 subtle/realistic, 0.6-0.9 loose/cartoony.
        breathing 0..1 - subtle chest/shoulder breath so holds and idles stay alive.
        stiffness 0.25..4 scales spring speed (higher = snappier); damping 0.2..3
        (lower = more wobble); regions {head, spine, arms, forearms, hands, other: 0..2};
        max_angle 2..45 degrees caps offsets (default 12); protect_hits (default true)
        keeps the spine and arms on their authored path around protected markers so strikes
        land where posed; protect_markers names them (default ['Hit']). Legs and feet are
        untouched, except with a scene context where the body is airborne or held by a partner
        (region 'legs'; regions {legs: 0} keeps them as authored); plants and grips still solve on
        top. root_dynamics (default true) lets a scene context's game root drive the springs (a
        whirl or dash drags the limbs); false stops that, not the airborne or held legs' swing. Only
        joint rotations change. Merges into current settings; clear=true resets them.
        pin=true freezes what polish adds now (per joint, per frame) into a pose layer
        'pinned_polish' and turns the live springs off: later timing edits then change only the
        channels they touch, because the springs are not re-run on the others (a faster torso would
        otherwise re-lag the head and arms). pin=false removes the layer and restores the springs.
        still=[{beat} (its hold) | {from_beat, to_beat} | {from_frame, to_frame}, with optional controls
        (pelvis, spine, head, right_hand...), hold ('start' default, or 'end': the value the span ends on)
        and blend_frames (default 3)] holds the pinned polish still over a span (pins first if needed):
        the named controls keep one polish value through the span, then blend back - a held
        pose that should not drift, an arm that stays loaded while the torso turns - and nothing
        outside the span changes. The list is the complete set of still spans: it replaces the
        previous list (pass every span you want), and still=[] removes them all."""
        plan = copy.deepcopy(S.require_plan())
        if still is not None:
            return json.dumps(_still_polish(plan, still))
        if pin is not None:
            return json.dumps(_pin_polish(plan, pin))
        polish = {} if clear else dict(plan.polish)
        for key, value in (("overlap", overlap), ("breathing", breathing), ("stiffness", stiffness),
                           ("damping", damping), ("regions", regions), ("protect_hits", protect_hits),
                           ("max_angle", max_angle), ("protect_markers", protect_markers),
                           ("root_dynamics", root_dynamics)):
            if value is not None:
                polish[key] = value
        plan.polish = polish
        problems = plan.validate()
        if problems:
            raise ValueError("; ".join(problems))
        S.plan = plan
        S.mark_dirty()
        return json.dumps({"polish": polish})

    def _pin_polish(plan, pin: bool) -> dict:
        from .engine_fallback import FallbackEngine

        layers = [layer for layer in plan.pose_layers if layer.get("id") != "pinned_polish"]
        if not pin:
            restored = dict((plan.metadata or {}).pop("pinned_polish", None) or {})
            if not restored and len(layers) == len(plan.pose_layers):
                raise ValueError("polish is not pinned")
            plan.pose_layers = layers
            plan.polish = restored or plan.polish
            compile_plan(plan, S.lib)
            S.plan = plan
            S.mark_dirty()
            return {"pinned": False, "polish": plan.polish, "next": "solve_animation"}
        if not plan.polish:
            raise ValueError("no live polish to pin; set_polish(overlap=..., breathing=...) first")
        prog = compile_plan(plan, S.lib)
        engine = FallbackEngine()
        engine.new_scene(S.lib.rig(plan.rig).raw, plan.fps)
        engine.solve(prog)
        engine.bake()
        offsets = engine.polish_offsets
        keys = [{"time": f / plan.fps, "ease": "linear",
                 "joint_quaternions": {j: list(offsets[j][f]) for j in offsets}} for f in range(prog.frames)]
        if not offsets:
            raise ValueError("polish adds nothing to this clip; nothing to pin")
        plan.metadata = {**(plan.metadata or {}), "pinned_polish": dict(plan.polish)}
        plan.pose_layers = layers + [{"id": "pinned_polish", "keys": keys, "mode": "additive",
                                      "rotation_space": "local"}]
        plan.polish = {}
        compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        return {"pinned": True, "joints": sorted(offsets), "frames": prog.frames,
                "note": "polish is frozen in time: edits no longer re-run the springs; pin=false restores them",
                "next": "solve_animation"}

    def _still_polish(plan, still: list) -> dict:
        from .body_pose import anatomy
        from .channels import CONTROLS, driven_joints

        if not any(layer.get("id") == "pinned_polish" for layer in plan.pose_layers):
            if not still:
                raise ValueError("polish is not pinned, so there are no still spans to clear")
            _pin_polish(plan, True)
            plan = copy.deepcopy(S.require_plan())
        prog = compile_plan(plan, S.lib)
        rig = S.lib.rig(plan.rig)
        a = anatomy(rig)
        windows = []
        for item in still:
            if not isinstance(item, dict) or set(item) - {"beat", "from_beat", "to_beat", "from_frame", "to_frame",
                                                          "controls", "blend_frames", "hold"}:
                raise ValueError("still items are {beat} (its hold), {from_beat, to_beat} or {from_frame, to_frame}, "
                                 "with optional controls and blend_frames")
            for ref in ("beat", "from_beat", "to_beat"):
                if ref in item and item[ref] not in prog.beat_frames:
                    raise ValueError(f"still: {ref} '{item[ref]}' is not a beat")
            if "beat" in item:
                start, end = prog.beat_meta[item["beat"]]["frame"], prog.beat_meta[item["beat"]]["end"]
            elif "from_beat" in item and "to_beat" in item:
                start, end = prog.beat_frames[item["from_beat"]], prog.beat_frames[item["to_beat"]]
            elif "from_frame" in item and "to_frame" in item:
                start, end = int(item["from_frame"]), int(item["to_frame"])
            else:
                raise ValueError("still: give beat, from_beat and to_beat, or from_frame and to_frame")
            if not 0 <= start <= end < prog.frames:
                raise ValueError(f"still: frames {start}-{end} are not a span inside the clip (0-{prog.frames - 1})")
            controls = item.get("controls")
            if controls is not None and any(c not in CONTROLS for c in controls):
                raise ValueError(f"still: controls must be body controls {list(CONTROLS)}")
            joints = sorted(set().union(*(driven_joints(rig, a, c) for c in controls))) if controls else None
            window = dict(start=start, end=end, blend=int(item.get("blend_frames", 3)), hold=item.get("hold", "start"))
            if joints:
                window["joints"] = joints
            windows.append(window)
        # The list is the whole set of still windows: it replaces the previous one, and [] clears them.
        for layer in plan.pose_layers:
            if layer.get("id") == "pinned_polish":
                if windows:
                    layer["still"] = windows
                else:
                    layer.pop("still", None)
        compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        return {"pinned": True, "still": windows, "next": "solve_animation"}

    def _neighbour_pins(plan, ids, set_fields, add, remove, a) -> list[dict]:
        """The slopes the edited channels have at their neighbouring keys now, by beat."""
        from .channels import CONTROLS, driven_joints
        from .curves import Curve

        rig = S.lib.rig(plan.rig)
        joints = set()
        for path in [*(set_fields or {}), *(add or {}), *(remove or [])]:
            head, _, field = path.partition(".")
            if head in CONTROLS:
                joints |= driven_joints(rig, a, head)
            elif head in ("joints", "joint_quaternions") and field:
                joints.add(field)
        if not joints:
            return []
        prog = compile_plan(plan, S.lib)
        spots = {}
        for bid, m in prog.beat_meta.items():
            spots.setdefault(m["frame"], (bid, "key"))
            if m["end"] > m["frame"]:
                spots.setdefault(m["end"], (bid, "end"))
        pins = []
        for j in sorted(joints):
            keys = sorted((k for k in prog.fk_keys if k.joint == j and k.quat is not None), key=lambda k: k.frame)
            if len(keys) < 2:
                continue
            curve = Curve([(k.frame, tuple(k.quat), k.ease, k.overshoot)
                           + ((tuple(k.tangent),) if k.tangent is not None else ()) for k in keys],
                          rotation=True, loop=prog.loop)
            frames = [k.frame for k in keys]
            for bid in ids:
                m = prog.beat_meta[bid]
                before = [f for f in frames if f < m["frame"] and f in spots]
                after = [f for f in frames if f > m["end"] and f in spots]
                for f in ([before[-1]] if before else []) + ([after[0]] if after else []):
                    beat, at = spots[f]
                    pins.append(dict(joint=j, beat=beat, at=at,
                                     tangent=[round(v, 9) for v in curve.tangents[curve.times.index(f)]]))
        return pins

    @session_tool()
    def list_adjustments() -> str:
        """Every automatic change the solver made to your poses, as addressable items: {id
        ('kind:control@beat'), kind, control, beat, frame(s), amount, note, refused, refusable}. Kinds:
        body_refit (the body moved so planted straight legs reach the floor), stance_pivot (an R6 stance
        turned with a big torso turn), stance_spread / stance_refit (R6 feet slid front to back for a
        lower body or shifted hips), limb_route (a hand or foot took an automatic path), polish (springs),
        and, reported but not refusable yet, auto_step, assist. Refuse one with set_automation."""
        from .channels import adjustments

        plan = S.require_plan()
        prog = compile_plan(plan, S.lib)
        items = adjustments(plan, prog)
        return json.dumps({"adjustments": items, "automation": plan.automation or {},
                           "next": "set_automation(refuse=[kind or id]) to turn one down"})

    @session_tool()
    def set_automation(refuse: list[str] | None = None, literal: bool | None = None, clear: bool = False) -> str:
        """Turn the solver's automatic adjustments down. refuse=[kind or id from list_adjustments,
        e.g. 'stance_pivot' or 'stance_pivot:feet@cross']: those are not applied; the solve reports
        what they would have done and what is left (feet that hover, legs that cross). literal=true
        refuses every refusable kind: what you key is what you get, and problems come back as
        reports. Adds to the current refusals; clear=true resets them."""
        plan = copy.deepcopy(S.require_plan())
        spec = {} if clear else dict(plan.automation or {})
        if refuse:
            spec["refuse"] = sorted(set(spec.get("refuse", [])) | set(refuse))
        if literal is not None:
            spec["literal"] = literal
        plan.automation = spec
        problems = plan.validate()
        if problems:
            raise ValueError("; ".join(problems))
        prog = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        from .channels import adjustments

        refused = [a for a in adjustments(plan, prog) if a["refused"]]
        return json.dumps({"automation": spec, "refused": refused, "next": "solve_animation, render_preview"})

    @session_tool()
    def set_keying(keying: str) -> str:
        """How body poses key the plan: "pose" - every pose keys the whole body (a control a pose
        leaves out holds its previous value there); "channels" - a pose keys only the controls it
        names, and the others keep moving through it on their own keys (breakdowns that move one hand,
        overlapping action). One pose can override it with its own keying (edit_poses path 'keying').
        Existing poses are not rewritten; read get_dope_sheet to see which keys each channel has."""
        plan = copy.deepcopy(S.require_plan())
        plan.keying = keying
        problems = plan.validate()
        if problems:
            raise ValueError("; ".join(problems))
        compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        return json.dumps({"keying": keying, "next": "get_dope_sheet, solve_animation, render_preview"})

    @session_tool()
    def set_steps(spans: list[dict], clear: bool = False) -> str:
        """Stepped timing (held drawings, the way anime is timed): each span {from_beat, to_beat,
        drawings_per_second (default 12 = "on 2s" at 24 fps; 8 = on 3s), channels (optional list of
        body controls; default all)}. Inside a span every frame shows the drawing it belongs to: a new
        drawing every fps/dps frames from the span's start, and every pose inside it is a drawing on its
        own frame (a Hit pose always shows). Applied to the final pose (polish, contacts), so nothing
        drifts inside a drawing; the poses at both ends stay where they are. Adds to the current spans;
        clear=true replaces them (spans=[] with clear removes stepping). render_preview(step=12) previews
        stepping without changing the clip."""
        plan = copy.deepcopy(S.require_plan())
        plan.steps = ([] if clear else list(plan.steps)) + list(spans)
        problems = plan.validate()
        if problems:
            raise ValueError("; ".join(problems))
        prog = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        return json.dumps({"steps": prog.stepped, "next": "solve_animation, render_preview, critique_motion"})

    @session_tool()
    def get_dope_sheet(controls: list[str] | None = None, window: list[int] | None = None) -> str:
        """The plan's timing as text: per body control (and explicit joint), every key by frame with
        its beat, source (authored; held = a pose-keyed beat that did not name it; dependent = legs
        re-solved because the torso moved over planted feet), ease, value, offset and holds; plus Hit
        frames, hit pauses (every channel frozen), stepped spans, the solver's automatic steps and limb
        routes, and polish. controls narrows the channels; window=[first, last] the frames.
        Use it to see offsets, holds and collisions before rendering, and to plan per-channel edits
        (offset_frames / ease on one control, keying channels for a breakdown)."""
        from .channels import dope_sheet

        plan = S.require_plan()
        prog = compile_plan(plan, S.lib)
        return dope_sheet(plan, prog, S.lib.rig(plan.rig), controls=controls, window=window)

    @session_tool()
    def set_object_constraints(objects: dict, constraints: list[dict]) -> str:
        """Replace editable prop tracks and contact constraints. Objects have optional parent_joint
        and keys [{time,position,quaternion,ease}]. Key ease applies to the incoming
        segment; default linear, spline gives smooth shape-preserving position and
        spherical rotation curves. Repeated equal transforms create exact holds.
        Closed tracks in looping plans use periodic tangents when endpoints match.
        Key overshoot is optional (0..2); back/elastic eases may leave endpoint bounds.
        Each key is a complete transform; omitted components use zero/identity.
        Optional position_offsets: [{time:0,offset:[0,0,0]},
        {time:1,offset:[.2,0,0],ease:'spline'},{time:2,offset:[0,0,0]}]
        adds a sparse displacement curve over the untouched base path. Offsets
        use world axes for world objects or parent_joint axes for attached ones;
        the object's own quaternion does not rotate them. Times strictly increase,
        default ease is spline, and endpoint offsets persist until changed.
        Empty position_offsets removes displacement. Rotation stays unchanged.
        Retime, sequence assembly and support fitting bake the combined path
        exactly once at output frames and preserve original controls in metadata.
        Constraints have id, kind (grip/position/clearance/root_position/aim),
        from_beat, to_beat, chain, target_object or target_joint, offset, effector_offset,
        quaternion, pole, tolerance, orientation_tolerance_deg and priority (higher wins).
        Optional fade_in/fade_out seconds smoothly acquire/release the contact.
        Limb contacts may use blend_space="effector" to blend the contact point and
        grip orientation before IK. approach_offset adds a smooth bow in the target's
        frame, zero at both ends. Default blend_space="joint" retains joint-angle fades.
        pole is a direction; optional pole_joint or pole_object rotates it with that
        frame. A position contact with nonzero effector_offset retains the source
        effector orientation so the measured point stays on its target.
        For two-segment limbs, preserve_bend=True retains the source bend plane
        instead of the supplied pole as the target moves; R6 stays a rigid limb.
        weight=0 disables the contact without constraining other contacts.
        Residuals cover full-strength contact; transition target/path errors are separate.
        Static world targets use offset alone. Clearance measures joint+offset against min_y.
        root_position translates the whole body to place joint+effector_offset on an
        external target; max_root_adjustment caps added contact-stage XYZ travel
        after foot-support root fitting (default 0.5 studs).
        Optional position_axes=['x','z'] steers only those canonical WORLD axes;
        omitted axes retain motion from the authored pose and other constraints.
        Default is all three axes. A distant target on a free axis does not consume
        the cap. Body residuals and between-frame checks use only selected axes;
        max_unmasked_target_distance also reports the full point gap. The shared
        XYZ adjustment cap still applies across simultaneous body constraints.
        Use it for a measured seat, bed or support point, then check other contacts and
        bounds. It does not rotate the body, change joint lengths or move a scene prop.
        aim rotates one joint toward the target point using its local aim_axis
        (default [0,0,-1]). Optional max_angle_deg (0..180, default 180) limits
        the swing from its authored local pose. Authored twist is retained;
        up_axis (default [0,1,0], nonparallel) chooses the exactly-opposite turn.
        Fades and weight blend once, even with coupled contacts. Targets cannot
        belong to the aimed joint's own subtree. Zero-distance/limited targets
        remain explicit in angular diagnostics. Use for gaze, aiming or VFX rigs;
        it has no eye solver, automatic body turn, collision or anatomical limits.
        Coupled grips are solved without stretching; contradictions and unreachable targets
        appear in constraint_metrics. Clearance is measured, never silently auto-corrected.
        With a scene context (set_scene_context) a constraint may instead name a partner's
        landmark: target_partner {actor, point (landmark/joint name or {joint, offset}),
        offset}. It becomes a dense object track in this actor's canonical frame,
        p = HRP_self(t)^-1 * world_partner(t) + (0, 3, 0), recording the partner clips'
        revisions and source hashes; results report it stale when they move on, and calling
        this again refreshes it. A target that would form a dependency cycle is refused (e.g.
        the caster targeting the victim whose root comes from the caster's hand)."""
        return json.dumps(apply_object_constraints(objects, constraints))

    def apply_object_constraints(objects, constraints):
        """Replace the plan's objects and constraints (partner targets materialised) and commit."""
        plan = copy.deepcopy(S.require_plan())
        objects, constraints = copy.deepcopy(objects), copy.deepcopy(constraints)
        partner_objects = []
        if plan.context:  # the pose a new partner target is taken against: the clip's before this edit
            from .scene_context import pose_digest

            taken_from = pose_digest(plan)
        for c in constraints:
            spec = c.get("target_partner")
            if spec is None:
                continue
            if not plan.context:
                raise ValueError(f"constraint {c.get('id')}: target_partner needs a scene context "
                                 "(call set_scene_context first)")
            if c.get("target_joint"):
                raise ValueError(f"constraint {c.get('id')}: choose target_partner or target_joint, not both")
            from .scene_context import materialise_partner
            frames = compile_plan(plan, S.lib).frames
            object_id, obj = materialise_partner(plan.context, spec, plan.fps, frames, S.session_id)
            if object_id in objects and "partner" not in objects[object_id] and object_id not in partner_objects:
                raise ValueError(f"object {object_id!r} already exists and is not a partner track; rename it")
            objects[object_id] = obj
            c["target_object"] = object_id
            partner_objects.append(object_id)
        plan.objects, plan.constraints = objects, constraints
        for name in partner_objects:  # partner targets record the own pose they were taken against
            meta = objects[name].get("partner") or {}
            if meta.get("own_root"):
                meta["own_plan"] = taken_from
        compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        out = {"objects": list(objects), "constraints": len(constraints)}
        if partner_objects:
            out["partner_targets"] = {name: dict(actor=objects[name]["partner"]["actor"],
                                                 point=objects[name]["partner"]["point"],
                                                 clips={k: v["revision"] for k, v in objects[name]["partner"]["clips"].items()})
                                      for name in partner_objects}
        return out

    @session_tool()
    def sample_motion(frames: list[int] | None = None, joints: list[str] | None = None,
                      window: list[int] | None = None, every: int = 0, format: str = "table") -> str:
        """Read the solved clip as numbers. format 'table' (default): one row per frame with the
        body's offset and turn/lean/tilt, each hand and foot's position (a foot's middle number is
        its lowest corner above the floor; _ standing, ^ in the air), the head's turn and nod, and
        the speed of the fastest hand or foot since the row above, all in the units and signs poses
        are authored in. With no arguments it covers the whole clip in about 40 rows, always with the
        key poses and Hit frames; a held pose folds into one row with a frame range. window=[first,
        last] reads a stretch, every=1 every frame of it, frames=[...] exactly those frames; joints
        adds a world-position column for each named joint or landmark (a prop, a tip).
        format 'json': the object-per-joint form for scripts (frames required, at most 24 frames and
        32 joints): local quaternion, euler degrees and world position per joint."""
        prog, bake = S.ensure_solved()
        if format == "table":
            from . import motion_readout

            plan = S.require_plan()
            return Plain(motion_readout.trace(S.lib.rig(plan.rig), prog, bake, plan, frames=frames, window=window,
                                              every=every, joints=joints))
        if format != "json":
            raise ValueError("format is 'table' or 'json'")
        if not frames:
            raise ValueError("format 'json' reads the frames named in frames=[...]")
        selected = joints or bake.joints[:32]
        if len(frames) > 24 or len(selected) > 32:
            raise ValueError("Use at most 24 frames and 32 joints per observation")
        if any(type(f) is not int or f < 0 or f >= bake.frames for f in frames):
            raise ValueError(f"Frames must be integers from 0 to {bake.frames - 1}")
        if set(selected) - set(bake.world_pos):
            raise ValueError("Unknown selected joint or measured landmark")
        return json.dumps(
            {
                "samples": [
                    dict(
                        frame=f,
                        time=f / bake.fps,
                        root_offset=bake.root_pos[f],
                        joints={
                            j: dict(
                                quaternion=bake.local_quats[j][f] if j in bake.local_quats else None,
                                euler_deg=K.euler_deg_from_q(bake.local_quats[j][f]) if j in bake.local_quats else None,
                                kind='joint' if j in bake.local_quats else 'landmark',
                                world_position=bake.world_pos[j][f],
                            )
                            for j in selected
                        },
                    )
                    for f in frames
                ],
                "constraint_metrics": [d for d in bake.diagnostics if d.get("kind") != "polish"],
            }
        )

    @session_tool()
    def query_reach(hand: str, target: list[float], beat: str | None = None, time: float | None = None) -> str:
        """Can this hand reach a point at a beat (its key pose) or a time? target is [x, y, z]
        studs from the floor in character axes (as body.*_hand.at with from='ground'). Returns
        reachable, the shoulder, the arm's length (a rigid R6 arm only points: its hand lands
        exactly on one distance), the shortfall (+ too far, - too close), and when it cannot:
        the smallest torso rotation that helps (R6: the Torso; R15: spine, then pelvis), then the
        root translation that finishes it - what body.*_hand.assist would add."""
        from .assists import query_reach as reach

        prog, bake = S.ensure_solved()
        if (beat is None) == (time is None):
            raise ValueError("give a beat or a time")
        if beat is not None:
            if beat not in prog.beat_frames:
                raise ValueError(f"no beat {beat!r}; beats {list(prog.beat_frames)}")
            f = prog.beat_frames[beat]
        else:
            if not isinstance(time, (int, float)) or isinstance(time, bool) or not math.isfinite(time):
                raise ValueError("time is seconds")
            f = round(time * bake.fps)
        if not 0 <= f < bake.frames:
            raise ValueError(f"frame {f} is outside the clip (0..{bake.frames - 1})")
        if not isinstance(target, list) or len(target) != 3 or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in target):
            raise ValueError("target is [x, y, z] studs")
        rig = S.lib.rig(S.require_plan().rig)
        pose = bake.pose(f)
        out = reach(rig, hand, pose, bake.root_pos[f], tuple(float(v) for v in target))
        out.update(frame=f, time=round(f / bake.fps, 4))
        return json.dumps(out)

    @session_tool()
    def hold_gaze(from_beat: str, to_beat: str, target: list[float] | None = None,
                  target_partner: dict | None = None, max_angle_deg: float = 80.0, id: str = "gaze") -> str:
        """Hold the head's gaze on a point every frame (an aim constraint on the head), instead of
        interpolating look_at between key poses, which drifts as the body moves. target is
        [x, y, z] studs from the floor in character axes; target_partner {actor, point, offset}
        follows a scene partner (needs set_scene_context). max_angle_deg limits the swing from the
        authored head, and the head stays within its range on the torso (80 deg turn, 60 down, 50
        up, as body controls hold it). The aim constraint turns the head about its pivot; its target
        is lowered by the eyes' height above the pivot, so the line from the eyes meets the point
        (exact for an upright head). Replaces an earlier gaze with the same id."""
        from .body_pose import HEAD_RANGE, _part_center_offset, anatomy

        plan = copy.deepcopy(S.require_plan())
        rig = S.lib.rig(plan.rig)
        head = anatomy(rig).head
        if not head:
            raise ValueError("this rig has no head joint")
        if (target is None) == (target_partner is None):
            raise ValueError("give target or target_partner")
        if target is not None and (not isinstance(target, list) or len(target) != 3 or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in target)):
            raise ValueError("target is [x, y, z] studs")
        eye = _part_center_offset(rig, head)  # the eyes relative to the head pivot, at rest
        objects = {k: v for k, v in plan.objects.items() if k != f"{id}_target"}
        constraints = [c for c in plan.constraints if c.get("id") != id]
        constraint = dict(id=id, kind="aim", joint=head, aim_axis=[0, 0, -1], from_beat=from_beat, to_beat=to_beat,
                          max_angle_deg=float(max_angle_deg), target_object=f"{id}_target",
                          local_range=dict(HEAD_RANGE))
        if target_partner is not None:
            if not plan.context:
                raise ValueError("target_partner needs a scene context (call set_scene_context first)")
            from .scene_context import materialise_partner

            from .scene_context import pose_digest

            frames = compile_plan(plan, S.lib).frames
            _, obj = materialise_partner(plan.context, target_partner, plan.fps, frames, S.session_id)
            for key in obj["keys"]:
                key["position"] = [round(a - b, 6) for a, b in zip(key["position"], eye)]
            obj["partner"]["shift"] = [round(-b, 6) for b in eye]  # kept when the target is re-taken
            if obj["partner"].get("own_root"):  # taken against the pose before the gaze turns the head
                obj["partner"]["own_plan"] = pose_digest(plan)
            objects[f"{id}_target"] = obj
        else:
            objects[f"{id}_target"] = dict(position=[float(a) - b for a, b in zip(target, eye)])
        out = apply_object_constraints(objects, constraints + [constraint])
        out["gaze"] = dict(id=id, joint=head, from_beat=from_beat, to_beat=to_beat,
                           target=constraint.get("target_object") or "partner")
        return json.dumps(out)

    @session_tool()
    def record_motion_review(
        kind: str, status: str, source_hash: str, evidence_paths: list[str], observations: str
    ) -> str:
        """Record an ACTUAL visual or runtime review of this exact revision, after inspecting
        rendered images/playback or game capture. Requires existing evidence and observations.
        Mechanical solver output alone is not review evidence. Any plan edit invalidates this."""
        if kind not in ("visual", "runtime") or status not in ("accepted", "needs_changes"):
            raise ValueError("kind visual/runtime; status accepted/needs_changes")
        if source_hash != S.provenance()["source_hash"]:
            raise ValueError("Review refers to a different source revision")
        if (
            not observations.strip()
            or not evidence_paths
            or any(not Path(p).is_file() for p in evidence_paths)
        ):
            raise ValueError("Provide observations and existing reviewed evidence files")
        review = dict(
            status=status,
            source_hash=source_hash,
            revision=S.revision,
            evidence=evidence_paths,
            observations=observations,
        )
        review["evidence_hashes"] = {}
        for filename in evidence_paths:
            with Path(filename).open("rb") as stream:
                review["evidence_hashes"][str(Path(filename).resolve())] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
        setattr(S, kind + "_review", review)
        return json.dumps({kind + "_review": review})

    @session_tool()
    def export_cue_timeline() -> str:
        """Export a versioned shared cue timeline from compiled animation markers. Animation,
        VFX, sound and camera consumers can follow the same times. Cosmetic cues are not
        authority for server damage. Includes an editable Luau player and inert Studio
        module kit for state reconstruction, loop/end delivery and owned cleanup."""
        prog, bake = S.ensure_solved()
        from .timeline import build_cue_timeline
        data = build_cue_timeline(prog, S.provenance())
        path = Path(export_root()) / "cues.json"
        atomic_json(path, data)
        from .cue_runtime import write_cue_runtime
        files = write_cue_runtime(path.parent, data, S.plan.name)
        return json.dumps({"file": str(path), "timeline": data, "runtime_files": files})
