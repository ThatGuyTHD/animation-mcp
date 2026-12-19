"""Tools for reshaping a performed clip (generated, captured or downloaded motion on a Roblox rig):
cut it to the action, stand its rigid legs on the floor again, and make it loop."""
from __future__ import annotations

import copy
import math
import os

from . import kinematics as K
from . import leg_grounding, leg_report, loop_maker
from .compiler import compile_plan
from .schemas import Beat, Plan
from .timeline import carry_events


def frames_plan(plan, program, quats, roots, *, name=None, loop=None, frame_map=None, source_range=None, metadata=None):
    """A per-frame plan from sampled channels: quats {joint: [quat per frame]}, roots [xyz per frame].
    Markers, hits and baked pauses of `program` are carried through frame_map (default: unchanged)."""
    n = len(roots)
    result = Plan(name=name or plan.name, rig=plan.rig, fps=program.fps, loop=plan.loop if loop is None else loop,
                  priority=plan.priority, intent=plan.intent, export_target=plan.export_target)
    for f in range(n):
        result.beats.append(Beat(id=f'f{f}', t=f / program.fps, dur=0, ease='linear',
                                 joint_quaternions={j: list(rows[f]) for j, rows in quats.items()},
                                 root_offset=list(roots[f])))
    if frame_map is None and source_range is None:
        carry_events(result, program)
    else:
        mapped = frame_map or (lambda f: f)
        carry_events(result, program, frame_map=lambda f: max(0, min(n - 1, int(mapped(f)))), source_range=source_range)
    result.metadata = dict(provenance=copy.deepcopy(plan.metadata.get('provenance', {})))
    for key in ('retarget',):
        if key in plan.metadata:
            kept = {k: v for k, v in plan.metadata[key].items() if k not in ('source_plan',)}
            result.metadata[key] = copy.deepcopy(kept)
    result.metadata.update(metadata or {})
    return result


def loop_travel(plan):
    """The per-cycle travel an in-place loop had taken out, or None."""
    loop = (plan.metadata.get('loop') or (plan.metadata.get('before_retime') or {}).get('loop')) if plan is not None else None
    return loop['travel_per_cycle'] if loop and loop.get('in_place') and plan.loop else None


def legs_text(rig, bake, name='', loop=False, plan=None, program=None):
    moving = leg_report.declared_moves(program) if program is not None else None
    return leg_report.summary(leg_report.measure(rig, bake, loop=loop, travel=loop_travel(plan), moving=moving),
                              name).split('\n')


def spans_to_mask(spans, frames):
    mask = [False] * frames
    for span in spans:
        if not isinstance(span, (list, tuple)) or len(span) != 2:
            raise ValueError('contacts: each side is a list of [first_frame, last_frame]')
        a, b = int(span[0]), int(span[1])
        if not 0 <= a <= b < frames:
            raise ValueError(f'contacts: frames run 0..{frames - 1}; got {list(span)}')
        for f in range(a, b + 1):
            mask[f] = True
    return mask


def plant_lines(report):
    """The grounding report, short: where each foot stands and when."""
    out = {}
    for side, plants in (report.get('plants') or {}).items():
        out[side] = [f"f{p['frames'][0]}-{p['frames'][1]} at ({p['at'][0]}, {p['at'][1]})" + (' stepped' if p.get('stepped') else '')
                     for p in plants]
    return out


def register(mcp, registry, S, session_tool):
    def performed(plan):
        performance = plan.metadata.get('performance')
        if not performance:
            raise ValueError('This clip has no kept performance. It comes with adopt_generated_motion (rigid_legs="grounded"); '
                             'hand-posed clips use lock_feet / plant_feet_world instead.')
        return performance

    @session_tool()
    def ground_legs(style: dict | None = None, contacts: dict | None = None, spots: dict | None = None,
                    travel: float | None = None) -> dict:
        """Stand a performed clip on its rigid legs again, with your corrections. The clip must come
        from adopt_generated_motion (it keeps what the legs and pelvis performed and when each foot
        stood). Run it after anything that moves the pelvis or to change how the legs are drawn.
        What it does: each standing foot gets one spot on the floor and stays there (the leg aims at
        it, its heading holds while the body turns), the pelvis height is what the rigid legs give,
        a foot the body turns or travels away from steps, a leg in the air keeps the performance.
        contacts: {left: [[first_frame, last_frame], ...], right: [...]} replaces when that foot
        stands (frames of this clip); leave a side out to keep its measured contacts. Use it when a
        foot plants that should swing, or the reverse.
        spots: {left: [{frame: 12, at: [x, z]}]} puts the contact covering that frame on that floor
        spot (studs, clip space; +X is the character's right, -Z forward).
        travel: the most the pelvis may move over the floor from its first frame, in studs (0 = in
        place, the game moves the character); omit to keep the performed travel.
        style (all optional, degrees and studs for a 2-stud leg): plant_limit_deg 12 (the stance: a
        standing leg's lean is compressed toward this; raise it for a wider stance) with knee_deg 4
        (lean kept as performed below this); stride_limit_deg 32 and stride_knee_deg 18 (the same
        pair for the lean along the body's travel while a foot is walked over: a stride needs it);
        stretch_limit_deg 34 (a planted leg past this steps; lower = more, smaller steps),
        step_frames 3, blend_frames 4, crouch_limit_deg 28 with crouch_from 0.45 and crouch_full
        1.2 (how a performed crouch spreads the legs; a rigid body cannot sink, the spread is what
        reads as low), twist_limit_deg 50, min_gap 1.02, nudge 0.45, pelvis_smooth_frames 2.
        Returns the plants per foot and leg numbers (legs): standing share, slide while standing,
        tilt from vertical, stance spread, crossed feet. Look at render_preview(views=['front',
        'side','top']) afterwards: numbers do not show whether a stance reads."""
        plan = S.require_plan(); program, bake = S.ensure_solved()
        rig = S.lib.rig(plan.rig)
        performance = performed(plan)
        if plan.loop:
            raise ValueError('This clip is a loop: its feet were grounded round the seam by make_loop, and grounding it '
                             'as a one-off clip would pin the treadmilling feet and break the seam. Correct the legs '
                             'with ground_legs before make_loop.')
        n = bake.frames
        masks = None
        if contacts:
            masks = {side: spans_to_mask(spans, n) for side, spans in contacts.items()}
        poses = [{j: bake.local_quats[j][f] for j in bake.joints} for f in range(n)]
        out_poses, out_roots, report, kept = leg_grounding.reground(rig, poses, performance, style=style,
                                                                    contacts=masks, spots=spots, travel=travel)
        if not report.get('grounded'):
            raise ValueError(report.get('reason', 'This rig has no rigid legs to ground'))
        quats = {j: [out_poses[f][j] for f in range(n)] for j in bake.joints}
        result = frames_plan(plan, program, quats, out_roots, metadata=dict(performance=kept, leg_grounding=report))
        compile_plan(result, S.lib)
        S.plan = result; S.mark_dirty()
        _, solved = S.ensure_solved()
        warnings = []
        if report['plant_frames_off_floor']:
            warnings.append(f"a planted foot is off the floor on {report['plant_frames_off_floor']} frames: the body cannot "
                            "reach that contact from where the performance has the pelvis; start the contact later or move its spot")
        return dict(plants=plant_lines(report), legs=legs_text(rig, solved, plan.name, plan.loop),
                    max_tilt_deg=report['max_tilt_deg'], body_lift=report['max_body_lift'], warnings=warnings,
                    next="render_preview(views=['front','side','top']) to look at the stance")

    @session_tool()
    def inspect_legs() -> dict:
        """What the legs and the loop seam do, as numbers: for each foot the share of the clip it
        stands, how far it slides while standing, how deep it sinks, its largest tilt from vertical
        and where; stance spread, frames the feet cross, frames both are off the floor; for a
        looping clip the pose and speed jump at the seam. Any solved clip, any rig with leg chains.
        Findings are listed under '!'. For a clip from adopt_generated_motion it also lists where
        each foot is planted (plants) so ground_legs can be given corrections."""
        plan = S.require_plan(); program, bake = S.ensure_solved()
        rig = S.lib.rig(plan.rig)
        out = dict(legs=legs_text(rig, bake, plan.name, plan.loop, plan, program))
        grounding = plan.metadata.get('leg_grounding') or (plan.metadata.get('retarget') or {}).get('leg_grounding')
        if grounding and grounding.get('grounded'):
            out['plants'] = plant_lines(grounding)
        performance = plan.metadata.get('performance')
        if performance:
            out['contacts'] = {side: [list(r) for r in leg_grounding.runs(leg_grounding.mask_from(text, performance['frames']))]
                               for side, text in performance['contacts'].items()}
        return out

    @session_tool()
    def trim_animation(start: float, end: float, travel: float | None = None, name: str | None = None) -> dict:
        """Cut the clip to one action: keep start..end (seconds of the current clip), starting at the
        origin. A generated clip usually holds more than the move asked for (a settle, an extra
        punch); cut to the window before retiming. travel limits how far the root may move over the
        floor inside the cut, in studs (0 = in place): in a game the code moves the character and the
        clip only leans into it. Markers inside the window are kept. A performed clip
        (adopt_generated_motion) is grounded again for the new travel, so its feet stay planted.
        Returns the new length, the travel kept, and leg numbers."""
        plan = S.require_plan(); program, bake = S.ensure_solved()
        rig = S.lib.rig(plan.rig)
        fps = bake.fps
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (start, end)) or not 0 <= start < end:
            raise ValueError('start and end are seconds with 0 <= start < end')
        a, b = int(round(start * fps)), min(bake.frames - 1, int(round(end * fps)))
        if b - a < 2:
            raise ValueError(f'The window is {b - a + 1} frames; the clip is {(bake.frames - 1) / fps:.3f} s long')
        if travel is not None and (not isinstance(travel, (int, float)) or travel < 0):
            raise ValueError('travel is a distance in studs, 0 or more')
        n = b - a + 1
        quats = {j: list(bake.local_quats[j][a:b + 1]) for j in bake.joints}
        x0, _, z0 = bake.root_pos[a]
        roots = [(p[0] - x0, p[1], p[2] - z0) for p in bake.root_pos[a:b + 1]]
        furthest = max(math.hypot(p[0], p[2]) for p in roots)
        metadata = dict(trim=dict(source_seconds=[round(a / fps, 4), round(b / fps, 4)], source_frames=[a, b],
                                  performed_travel=round(furthest, 3), travel_limit=travel))
        report = None
        performance = plan.metadata.get('performance')
        if performance and performance.get('frames') == bake.frames and leg_grounding.rigid_legs(rig):
            cut = leg_grounding.remap_performance(performance, list(range(a, b + 1)))
            px, pz = cut['pelvis'][0][0], cut['pelvis'][0][2]
            cut['pelvis'] = [[p[0] - px, p[1], p[2] - pz] for p in cut['pelvis']]
            poses = [{j: quats[j][f] for j in quats} for f in range(n)]
            out_poses, out_roots, report, kept = leg_grounding.reground(rig, poses, cut, travel=travel)
            quats = {j: [out_poses[f][j] for f in range(n)] for j in quats}
            roots = out_roots
            metadata.update(performance=kept, leg_grounding=report)
        elif travel is not None and furthest > 1e-6:
            scale = min(1.0, travel / furthest)
            roots = [(p[0] * scale, p[1], p[2] * scale) for p in roots]
        result = frames_plan(plan, program, quats, roots, name=name, frame_map=lambda f: f - a, source_range=(a, b),
                             metadata=metadata)
        compile_plan(result, S.lib)
        S.plan = result; S.mark_dirty()
        _, solved = S.ensure_solved()
        kept_travel = max(math.hypot(p[0], p[2]) for p in solved.root_pos)
        return dict(name=result.name, frames=n, seconds=round((n - 1) / fps, 3), source_frames=[a, b],
                    performed_travel=round(furthest, 2), travel=round(kept_travel, 2),
                    legs=legs_text(rig, solved, result.name), plants=plant_lines(report) if report else None,
                    next='retime_animation for snap-and-hold timing, add_markers for the hit, then render_preview')

    @session_tool()
    def make_loop(min_seconds: float = 0.4, max_seconds: float = 2.0, first_frame: int | None = None,
                  last_frame: int | None = None, search_start: float | None = None, search_end: float | None = None,
                  in_place: bool = True, seam_frames: int = 3, name: str | None = None,
                  min_travel_speed: float = 0.0) -> dict:
        """Turn a clip that only roughly repeats (a generated walk, run, idle, guard) into a loop.
        It finds the two frames, min_seconds..max_seconds apart, where the whole body is in the
        same pose and moving the same way; cuts the clip there; spreads the small difference left
        over the whole cycle so the last frame equals the first; and (in_place) takes the root's
        travel out at a constant rate, keeping the bob and sway. A walk repeats after a full
        stride (both steps), so give a range that holds one stride: about 0.8-1.3 s for a walk,
        0.5-0.9 s for a run, 1-3 s for an idle or guard.
        first_frame/last_frame set the cut by hand (frames of the current clip) instead of
        searching; search_start/search_end (seconds) limit the search, for example to skip the
        first steps while the walk settles. min_travel_speed (studs per second) only accepts a cut
        where the root travels at least that fast: a generated walk or run often starts or ends
        standing, and the stillest stretch otherwise wins the search. in_place=false keeps the
        travel (a clip the game does not move). seam_frames eases the change of speed across the seam (0 = off).
        A performed clip (adopt_generated_motion) is grounded again as a loop: feet land the same
        every time round and treadmill at the travel's speed.
        Returns the cut, mismatch_deg (what had to be spread: under about 6 is clean, over 15 means
        the clip does not really repeat in that range: try another range or one of alternatives),
        travel_speed in studs per second (set the game's WalkSpeed to it, or scale playback speed
        by WalkSpeed / travel_speed, or the feet slide), and leg and seam numbers.
        The plan becomes a looping clip; check it with render_preview(mode='loop')."""
        plan = S.require_plan(); program, bake = S.ensure_solved()
        rig = S.lib.rig(plan.rig)
        fps = bake.fps
        if (first_frame is None) != (last_frame is None):
            raise ValueError('Give both first_frame and last_frame, or neither')
        if first_frame is not None:
            if not 0 <= first_frame < last_frame <= bake.frames - 1 or last_frame - first_frame < 4:
                raise ValueError(f'first_frame < last_frame, at least 4 apart, within 0..{bake.frames - 1}')
            cycle = dict(first=first_frame, last=last_frame, frames=last_frame - first_frame,
                         seconds=round((last_frame - first_frame) / fps, 3), mismatch_deg=None, alternatives=[])
        else:
            if not 0 < min_seconds < max_seconds:
                raise ValueError('0 < min_seconds < max_seconds')
            step = 2 if bake.frames > 240 else 1
            cycle = loop_maker.find_cycle(rig, bake, min_seconds, max_seconds, search_start, search_end, step,
                                          min_travel_speed)
        first, last = cycle['first'], cycle['last']
        quats, roots, travel = loop_maker.make_cycle(rig, bake, first, last, in_place=in_place, seam_frames=seam_frames)
        metadata = dict(loop=dict(source_frames=[first, last], mismatch_deg=cycle['mismatch_deg'], in_place=in_place,
                                  travel_per_cycle=[round(v, 3) for v in travel]))
        report = None
        performance = plan.metadata.get('performance')
        if performance and performance.get('frames') == bake.frames:
            grounded = loop_maker.ground_cycle(rig, quats, roots, travel, performance, first, last, in_place=in_place)
            if grounded:
                quats, roots, report, kept = grounded
                metadata.update(performance=kept, leg_grounding=report)
        seconds = (last - first) / fps
        speed = math.hypot(travel[0], travel[2]) / seconds
        metadata['loop']['travel_speed'] = round(speed, 2)
        result = frames_plan(plan, program, quats, roots, name=name, loop=True, frame_map=lambda f: f - first,
                             source_range=(first, last - 1), metadata=metadata)
        compile_plan(result, S.lib)
        S.plan = result; S.mark_dirty()
        _, solved = S.ensure_solved()
        heading = math.degrees(math.atan2(travel[0], -travel[2])) if speed > 0.05 else None
        return dict(name=result.name, loop=True, source_frames=[first, last], seconds=round(seconds, 3),
                    mismatch_deg=cycle['mismatch_deg'], alternatives=cycle['alternatives'],
                    travel_speed=round(speed, 2), travel_heading_deg=None if heading is None else round(heading, 1),
                    in_place=in_place, legs=legs_text(rig, solved, result.name, True, result),
                    loop_leg_gap_deg=report.get('loop_leg_gap_deg') if report else None,
                    next="render_preview(mode='loop') plays it three times round; export keeps travel_speed in the clip's data")

    @session_tool()
    def set_clip(name: str | None = None, priority: str | None = None, loop: bool | None = None) -> dict:
        """Name the clip and say how a game plays it. name: the clip's name in exports and packs
        (letters, digits, _). priority: the Roblox AnimationPriority it exports with: Idle,
        Movement, Action, Action2, Action3, Action4 or Core (a higher one wins where two clips move
        the same joint: locomotion on Idle/Movement, attacks on Action, a guard above the attack
        it interrupts, hit reactions above both). loop: whether it repeats (make_loop sets it).
        Omitted fields stay as they are."""
        plan = S.require_plan()
        priorities = ('Idle', 'Movement', 'Action', 'Action2', 'Action3', 'Action4', 'Core')
        if priority is not None and priority not in priorities:
            raise ValueError(f'priority is one of {list(priorities)}')
        if name is not None:
            import re
            if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name):
                raise ValueError('name: letters, digits and _ only, not starting with a digit')
            plan.name = name
        if priority is not None:
            plan.priority = priority
        if loop is not None:
            plan.loop = bool(loop)
        compile_plan(plan, S.lib)
        S.mark_dirty()
        return dict(name=plan.name, priority=plan.priority, loop=plan.loop)

    def solved_session(session_id):
        session = registry.resolve(session_id)
        plan = session.require_plan()
        program, bake = session.ensure_solved()
        return session, plan, program, bake, session.lib.rig(plan.rig)

    @mcp.tool()
    def export_game_pack(name: str, sessions: list[str], names: dict | None = None, out_dir: str | None = None,
                         asset_ids: dict | None = None, studio: bool = True) -> dict:
        """Put a set of finished clips in a game with one model file. sessions: the session ids of
        the clips (one rig); names: {session_id: ClipName} to rename (default: each clip's own name).
        Builds <name>.rbxm: Folder <name> with
          Sequences   the KeyframeSequences
          Manifest    per clip: length, loop, priority, markers (name -> seconds), hit (first Hit
                      marker), hits (every hit: where it lands, which way it goes and, for a cut,
                      the plane it swings in, so hitboxes and effects match the animation),
                      travelSpeed (a loop's foot speed, studs per second), and assetIds to fill in
          AnimPack    runtime: local anims = AnimPack.load(character); anims:play("Jab");
                      anims:onHit("Jab", function(hit) ... end) gives hit.cframe, hit.direction and
                      hit.slash in the world; anims:onMarker("Jab", "Hit", fn); AnimPack.info.Jab.hit;
                      anims:locomotion({idle=..., walk=..., run=...}) replaces the default Animate
                      script and scales walk and run to the character's speed.
        Clips play in Studio straight away (from Sequences). A published game needs each clip
        uploaded as an Animation asset: animations/<clip>.rbxm is the file Roblox takes; put the
        ids in Manifest.assetIds or pass asset_ids here. Uploading is the user's decision.
        studio=true also copies the pack into this PC's Studio content folder and returns
        install_luau, which loads it into ReplicatedStorage when run in Edit mode (Studio MCP
        execute_luau); dragging the .rbxm into the Explorer does the same by hand.
        Returns the files and every clip's manifest data. Needs Lune on PATH."""
        from . import game_pack
        from .server import _export_base
        if not sessions:
            raise ValueError('sessions: the session ids of the clips to pack')
        clips = []
        for session_id in sessions:
            session, plan, program, bake, rig = solved_session(session_id)
            clip_name = (names or {}).get(session_id, plan.name)
            clips.append((clip_name, rig, plan, program, bake, session.provenance()))
        target = out_dir or os.path.join(_export_base(), 'packs', name)
        return game_pack.build(name, clips, target, asset_ids=asset_ids, studio=studio)

    @mcp.tool()
    def compare_clips(sessions: list[str], view: str = 'side', count: int = 8, labels: dict | None = None) -> list:
        """Several clips in one image, one row each with the same number of evenly timed poses: for
        choosing among variations (the four seeds of one generate_motion prompt, two cuts of one
        clip) before working on one. sessions: session ids; labels: {session_id: text} (default the
        clip name); view: side, front, top, three_quarter, ...; count: poses per row. Also returns
        each clip's leg numbers, so a pick is made on what the feet do as well as how it looks."""
        from mcp.server.fastmcp import Image
        from . import playback_render
        from .server import _export_base, _j
        if not sessions or len(sessions) > 12:
            raise ValueError('sessions: 1 to 12 session ids')
        rows, numbers = [], {}
        for session_id in sessions:
            session, plan, program, bake, rig = solved_session(session_id)
            label = (labels or {}).get(session_id, plan.name)
            rows.append((label, rig, program, bake))
            numbers[label] = legs_text(rig, bake, '', plan.loop, plan)[1:]
        path = os.path.join(_export_base(), 'compare', '_'.join(s[:6] for s in sessions) + f'_{view}.png')
        playback_render.compare(rows, path, view=view, count=max(3, min(16, int(count))))
        return [Image(path=path), _j(dict(file=path, legs=numbers))]

