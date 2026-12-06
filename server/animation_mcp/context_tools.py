"""Session tools that put a scene's game context into the solve and the checks (M2)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Optional

from .compiler import compile_plan


def register(mcp, registry, S, session_tool, export_root):
    from . import scene as SC
    from . import scene_context as CX
    from . import span_tags as ST

    def _tag_summary(prog) -> dict[str, Any]:
        return ST.summary(prog.tags, prog.fps)

    @session_tool()
    def set_scene_context(scene_id: str = "", actor: Optional[str] = None, clip: Optional[str] = None,
                          clear: bool = False) -> str:
        """Solve this session in its game context: the scene's root track for this clip's actor
        (the HumanoidRootPart game code drives), its pins (a held body's root follows the partner's
        hand, re-derived from this session's own pose every solve), the clock and the floor. Stored
        in the plan, so it is part of source_hash. It derives span tags (airborne, game_driven_root,
        held_by_partner, slow_motion_hold); polish then feels the game root (legs swing where the
        body is airborne or held); plant_feet_world and partner targets in set_object_constraints
        become available; critique_motion measures feet and ground on the game's floor and checks
        held frames through the game's cameras. Results report when the scene or a partner moved on
        (stale); calling this again refreshes. Only the Torso and limbs ever change, never the
        HumanoidRootPart. actor/clip pick the clip when the session plays several; clear=true
        removes the context and the world plants made against it."""
        plan = copy.deepcopy(S.require_plan())
        if clear and not plan.context:  # nothing to clear (plants in the clip's own space stay): no new revision
            return json.dumps(dict(context=None, tags=_tag_summary(compile_plan(plan, S.lib)),
                                   note="no scene context to clear; the revision is unchanged"))
        if clear:
            plan.context, plan.world_plants = {}, []
        else:
            if not scene_id:
                raise ValueError("scene_id is required (see list_scenes), or clear=true")
            record = SC.load_scene(scene_id)
            plan.context = CX.build_context(record, S.session_id, actor, clip)
        prog = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        if clear:
            return json.dumps(dict(context=None, tags=_tag_summary(prog)))
        ctx = plan.context
        return json.dumps(dict(
            context=dict(scene_id=ctx["scene_id"], scene_revision=ctx["scene_revision"], actor=ctx["actor"],
                         clip=ctx["clip"], start=ctx["start"], floor_y=ctx["floor_y"],
                         pins=[dict(id=p["id"], target_actor=p["target_actor"], spans=p["spans"]) for p in ctx["pins"]],
                         partners={k: {kk: v[kk] for kk in ("actor", "revision", "requested")} for k, v in ctx["partners"].items()}),
            tags=_tag_summary(prog),
            next="solve_animation; plant_feet_world for feet the game turns under; critique_motion"))

    @session_tool()
    def set_span_tags(tags: list[dict[str, Any]], clear: bool = False) -> str:
        """Authored span tags that tell the checks where their usual assumptions do not hold:
        [{tag, from_beat, to_beat} | {tag, start, end (clip seconds)}], tag one of airborne,
        game_driven_root, held_by_partner, deliberate_snap, slow_motion_hold. Replaces the authored
        list (clear=true empties it). With a scene context the first four besides deliberate_snap
        are also derived automatically. A tag changes a check only inside its own frames:
        joint pops and craft spacing skip deliberate_snap; without a context, foot sliding and
        skating skip airborne/held/game-driven frames, ground clearance and balance skip
        airborne/held frames (with a context those are measured on the game's floor instead)."""
        plan = copy.deepcopy(S.require_plan())
        plan.span_tags = [] if clear else copy.deepcopy(tags)
        prog = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        return json.dumps(dict(authored=plan.span_tags, tags=_tag_summary(prog)))

    @session_tool()
    def plant_feet_world(plants: list[dict[str, Any]], clear: bool = False) -> str:
        """Plant feet on the GAME's floor while the game turns or moves the root (with
        set_scene_context; without one, on the clip's own floor while the clip's body turns and
        moves): [{foot: left|right, from_beat, to_beat | start, end (clip seconds),
        twist_limit_deg (default 45), step_frames (default: follows the turn rate, 2 frames to
        0.2 s, so the feet can alternate), free_leg_swing_deg (default 15: how far a leg no plant
        holds may swing from the clip's pose to clear the floor; 0 keeps it as the clip has it)}].
        Over the span the contact point and heading stay fixed in world space while the body
        turns above it; a rigid R6 leg tilts to keep its bottom centre over its spot and the Torso
        height puts its lowest corner on the floor (easing a foot the clip has off the floor onto
        it over the first 0.1 s). When the leg's twist would pass the limit, or the spot leaves the
        leg's reach, the foot steps to a spot ahead of the turn, never in toward the other foot (a
        walking root: ahead along the walk). Feet take turns; a rigid leg cannot shorten, so a step
        swings it out about the hip, round the outer side, its lowest corner 0.2 studs clear of
        the floor mid-step; a step under 0.75 studs, as when feet under the hips turn in place,
        shuffles along the floor instead. After the span the legs and Torso height blend back to
        the clip over 0.1 s (not at the clip's last frame); a plant that starts within 0.1 s of the
        same foot's last one takes the foot from where it was (held_through). A leg no plant holds
        is swung clear of the floor, eased in and out. Only the legs and the Torso height change.
        Replaces the list; clear=true removes them.
        solve_animation returns each plant's status, steps, shuffles, slide, twist and height off
        the floor, plus both_feet_up (frame runs), feet_crossed, max_leg_overlap (studs beyond the
        clip's own), max_step_speed and max_step_turn_deg (world_plants); critique_motion lists
        them under constraint_metrics. A plant's status fails when a planted foot slides or stands
        off the floor by more than 0.1 studs, the twist passes the limit, a shuffling foot floats
        more than 0.15, both feet stay off the floor 4 frames running (a hop), the feet cross, or
        the legs pass more than 0.5 studs into each other (failed_because says which): two rigid
        legs cannot always both touch while the body turns over them, so one may hover. Steps
        faster than 60 studs/s or 45 deg of leg turn in a frame are listed in warnings."""
        plan = copy.deepcopy(S.require_plan())
        plan.world_plants = [] if clear else copy.deepcopy(plants)
        problems = plan.validate()
        if problems:
            raise ValueError("; ".join(problems))
        prog = compile_plan(plan, S.lib)
        S.plan = plan
        S.mark_dirty()
        return json.dumps(dict(plants=[dict(p, seconds=[round(p["start"] / prog.fps, 4), round(p["end"] / prog.fps, 4)])
                                       for p in prog.world_plants],
                               next="solve_animation, then critique_motion (world foot slide) and render_preview"))

    @session_tool()
    def export_socket_tracks(landmarks: list[Any], label: str = "") -> str:
        """Export chosen landmarks per frame as CFrames relative to the HumanoidRootPart, so game
        code can pin a body or effect to them without its own FK: world =
        HumanoidRootPart.CFrame * Sockets.sample(name, clipTime). landmarks: rig landmark names
        (e.g. 'Right ArmTip'), joint names, or {name, joint, offset}. Writes JSON and a Luau
        ModuleScript (exact at the clip's frames; between them the sampler lerps like CFrame:Lerp,
        within about a tenth of a stud of the game's own posing in the fastest swings), stamped with
        the session, revision and source hash."""
        from . import sockets as SK
        from .sessions import atomic_json
        import re

        prog, bake = S.ensure_solved()
        plan = S.require_plan()
        rig = S.lib.rig(plan.rig)
        specs = SK.resolve_sockets(rig, landmarks)
        hrp_offset = tuple(plan.context.get("hrp_offset")) if plan.context else SC.hrp_offset(rig)
        provenance = S.provenance()
        data = dict(format=SK.FORMAT, clip=plan.name, session_id=S.session_id, revision=S.revision,
                    source_hash=provenance["source_hash"], fps=bake.fps, frames=bake.frames,
                    space="HumanoidRootPart", hrp_offset=list(hrp_offset),
                    landmarks={k: dict(joint=j, offset=list(o)) for k, (j, o) in specs.items()},
                    sockets=SK.socket_tracks(bake, rig, specs, hrp_offset))
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_", label or f"{plan.name}_sockets")[:80]
        folder = Path(export_root()) / "sockets"
        json_path = folder / f"{stem}.json"
        luau_path = folder / f"{stem}.luau"
        atomic_json(json_path, data)
        luau_path.write_text(SK.emit_luau(data), encoding="utf-8", newline="\n")
        mid = (bake.frames - 1) / bake.fps / 2
        samples = {name: dict(t=round(mid, 4), position=[round(v, 4) for v in SK.sample(data, name, mid)[0]])
                   for name in specs}
        return json.dumps(dict(json=str(json_path), luau=str(luau_path), sockets=list(specs), frames=bake.frames,
                               fps=bake.fps, sample=samples,
                               usage="world = humanoidRootPart.CFrame * require(Sockets).sample(name, clipTime)"))

    return set_scene_context, set_span_tags, plant_feet_world, export_socket_tracks
