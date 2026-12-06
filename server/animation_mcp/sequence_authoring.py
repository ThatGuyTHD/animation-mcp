"""Editable clip assembly, retiming and masked layers for arbitrary performances."""
from __future__ import annotations

import copy
import json
import math
from . import kinematics as K
from .compiler import compile_plan
from .engine_fallback import FallbackEngine
from .schemas import Plan, Beat
from .sequence_objects import ObjectAssembly
from .timeline import carry_events, preserve_metadata


def root_heading(rotation):
    """Canonical -Z facing projected onto the +Y-up floor plane."""
    forward=K.qrot(rotation,(0,0,-1))
    if math.hypot(forward[0],forward[2])<1e-6:
        raise ValueError("Root facing is near vertical; choose heading_alignment='preserve' and an explicit heading_offset_deg")
    return math.degrees(math.atan2(-forward[0],-forward[2]))


def source_window(start, end, frames, fps, *, allow_single=False):
    """Validate seconds before arithmetic, then expose the selected source frames."""
    duration = (frames - 1) / fps
    end = duration if end is None else end
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (start, end)):
        raise ValueError('Source window times must be finite numbers')
    if not 0 <= start <= end <= duration + 1e-8:
        raise ValueError('Source window must lie inside the complete solved clip')
    first, last = round(start * fps), min(frames - 1, round(end * fps))
    if not allow_single and last <= first:
        raise ValueError('Source window must contain at least two distinct source frames')
    return first, last


def assemble(name, clips, lib, rig, fps=60, loop=False, *, source_cache=None, frame_limit=None, object_mode='reject'):
    """Resample clips at the destination rate, crossfade in quaternion space.

Each input remains in metadata so the AI can edit a source and reassemble.
Object tracks require explicit matching of shared scene identities. World tracks
follow clip placement; joint-attached tracks follow the assembled character.
"""
    if not clips:
        raise ValueError("Provide one or more clips containing plan, speed, repeat and transition")
    maximum = int(__import__("os").environ.get("ANIMMCP_MAX_FRAMES", "144000"))
    if frame_limit is not None:
        maximum = min(maximum, frame_limit)
    rotations, roots, gameplay, timelines, boundaries = [], [], [], [], []
    scene = ObjectAssembly(object_mode)
    first_source = Plan.from_dict(clips[0]["plan"])
    root_joint=lib.rig(rig).root_joint
    has_gameplay=False
    for ci, spec in enumerate(clips):
        unknown = set(spec) - {"plan", "speed", "repeat", "transition", "root_alignment", "root_blend", "heading_alignment", "heading_offset_deg", "start_time", "end_time"}
        if unknown:
            raise ValueError(f"Unknown clip settings: {sorted(unknown)}")
        source = Plan.from_dict(spec["plan"])
        if source.export_target != first_source.export_target:
            raise ValueError("Sequence clips must agree on export_target; choose the intended destination explicitly")
        if source.rig != rig:
            raise ValueError("Sequence clips must use the session rig; retarget before assembly")
        object_tracks = scene.prepare(source.objects, source.loop)
        speed, repeats, transition = spec.get("speed", 1.), spec.get("repeat", 1), spec.get("transition", .15)
        if type(speed) not in (int,float) or not math.isfinite(speed) or speed <= 0 or type(repeats) is not int or not 1 <= repeats <= 1000:
            raise ValueError("speed must be positive and repeat an integer from 1 to 1000")
        root_alignment=spec.get('root_alignment','relative')
        if type(transition) not in (int,float) or not math.isfinite(transition) or transition < 0 or root_alignment not in ('relative','absolute','planar'):
            raise ValueError("Invalid transition or root_alignment")
        root_blend=spec.get('root_blend','position')
        if root_blend not in ('position','velocity') or (root_blend=='velocity' and root_alignment=='absolute'):
            raise ValueError('root_blend must be position or velocity; velocity blending requires relative root alignment or planar alignment')
        heading_mode=spec.get('heading_alignment','preserve');authored_heading=spec.get('heading_offset_deg',0.)
        if heading_mode not in ('preserve','match') or type(authored_heading) not in (int,float) or not math.isfinite(authored_heading):
            raise ValueError('heading_alignment must be preserve or match; heading_offset_deg must be finite degrees')
        # A caller evaluating several joins can reuse immutable solved sources.
        # The cache is request-local and never contains assembled output samples.
        source_key = json.dumps(spec['plan'], sort_keys=True, separators=(',', ':')) if source_cache is not None else None
        cached = source_cache.get(source_key) if source_cache is not None else None
        program = cached[0] if cached is not None else compile_plan(source, lib)
        first, last = source_window(spec.get('start_time', 0.), spec.get('end_time'), program.frames, source.fps)
        output_seconds = (last - first) / source.fps / speed
        if not math.isfinite(output_seconds) or output_seconds > maximum / fps:
            raise ValueError('Sequence exceeds ANIMMCP_MAX_FRAMES resource budget')
        count = round(output_seconds * fps) + 1
        if transition > maximum / fps:
            raise ValueError('Transition must be shorter than the incoming clip')
        blend_frames = round(transition * fps)
        if blend_frames >= count:
            raise ValueError("Transition must be shorter than the incoming clip")
        projected=len(roots)
        for _ in range(repeats):
            projected=(projected+count-1-min(blend_frames,projected-1)) if projected else count
        if count < 2 or projected > maximum:
            raise ValueError("Sequence is empty after retiming or exceeds ANIMMCP_MAX_FRAMES resource budget")
        scene.check_budget(count, projected)
        if cached is not None:
            bake = cached[1]
        else:
            engine = FallbackEngine()
            engine.new_scene(lib.rig(rig).raw, source.fps)
            engine.solve(program)
            bake = engine.bake()
            if source_cache is not None:
                source_cache[source_key] = (program, bake)
        qs, ps, gs, object_samples = [], [], [], []
        has_gameplay = has_gameplay or bool(program.gameplay_root)
        gameplay_source = dict(program.gameplay_root)
        for f in range(count):
            t = first + f / (count - 1) * (last - first)
            a, b = int(t), min(int(t) + 1, bake.frames - 1)
            qs.append({j: K.qslerp(bake.local_quats[j][a], bake.local_quats[j][b], t - a) for j in bake.joints})
            ps.append(K.vlerp(bake.root_pos[a], bake.root_pos[b], t - a))
            gs.append(K.vlerp(gameplay_source.get(a,(0,0,0)),gameplay_source.get(b,(0,0,0)),t-a))
            object_samples.append({name: track.sample(t, source.fps) for name, track in object_tracks.items()})
        for repeat in range(repeats):
            blend = min(blend_frames, max(0, len(roots) - 1)) if roots else 0
            start = len(roots) - 1 - blend if roots else 0
            offset = K.vsub(roots[start], ps[0]) if roots and root_alignment!='absolute' else (0,0,0)
            gameplay_offset=K.vsub(gameplay[start],gs[0]) if gameplay and root_alignment!='absolute' else (0,0,0)
            if root_alignment=='planar':
                # Stance height belongs to the shared source floor. Matching a
                # crouched entry to a standing pelvis must not lift the entire
                # incoming performance (or its floor-bound scene objects).
                offset=(offset[0],0.,offset[2])
                gameplay_offset=(gameplay_offset[0],0.,gameplay_offset[2])
            heading=authored_heading
            if roots and heading_mode=='match':
                # Match corresponding poses at the end of the overlap. Using
                # its start would discard the outgoing clip's final turn when
                # the incoming clip has a constant heading.
                heading+=(root_heading(rotations[-1][root_joint])-root_heading(qs[blend][root_joint])+180)%360-180
            alignment=K.q_from_euler_deg([0,heading,0])
            aligned=abs(heading)%360>1e-10
            outgoing=list(roots[start:start+blend+1]);outgoing_gameplay=list(gameplay[start:start+blend+1])
            previous_p=previous_g=None
            for f, pose in enumerate(qs):
                at, p = start + f, K.vadd(ps[f], offset)
                g=K.vadd(gs[f],gameplay_offset)
                if aligned:
                    p=K.vadd(K.vadd(ps[0],offset),K.qrot(alignment,K.vsub(ps[f],ps[0])))
                    g=K.vadd(K.vadd(gs[0],gameplay_offset),K.qrot(alignment,K.vsub(gs[f],gs[0])))
                    pose={**pose,root_joint:K.qmul(alignment,pose[root_joint])}
                if root_blend=='velocity' and outgoing and f>0:
                    # Blend interval displacement at its midpoint, then integrate
                    # from the shared starting point. Position blending toward a
                    # stationary incoming root can otherwise run backward midway
                    # through the overlap. Keep copies of the outgoing samples;
                    # reading already-edited roots would feed corrections back in.
                    delta_p=K.vsub(p,previous_p);delta_g=K.vsub(g,previous_g)
                    if f<=blend:
                        u=(f-.5)/blend;weight=u*u*u*(10+u*(-15+6*u))
                        delta_p=K.vlerp(K.vsub(outgoing[f],outgoing[f-1]),delta_p,weight)
                        delta_g=K.vlerp(K.vsub(outgoing_gameplay[f],outgoing_gameplay[f-1]),delta_g,weight)
                    integrated_p=K.vadd(roots[at-1],delta_p);integrated_g=K.vadd(gameplay[at-1],delta_g)
                else:integrated_p=integrated_g=None
                previous_p,previous_g=p,g
                weight = 1.
                if at < len(roots):
                    u = f / blend if blend else 1.
                    weight = u*u*u*(10 + u*(-15 + 6*u))
                    rotations[at] = {j: K.qslerp(rotations[at][j], pose[j], weight) for j in pose}
                    roots[at] = K.vlerp(roots[at], p, weight)
                    gameplay[at] = K.vlerp(gameplay[at],g,weight)
                else:
                    rotations.append(pose.copy())
                    roots.append(p)
                    gameplay.append(g)
                if integrated_p is not None:
                    if root_alignment=='planar':
                        # Keep velocity integration horizontal. Integrating Y
                        # would leave a residual vertical displacement after the
                        # overlap, even with a zero vertical placement offset.
                        integrated_p=(integrated_p[0],roots[at][1],integrated_p[2])
                        integrated_g=(integrated_g[0],gameplay[at][1],integrated_g[2])
                    roots[at],gameplay[at]=integrated_p,integrated_g
                scene.put(at, object_samples[f], ps[0], offset, alignment, aligned, weight)
            boundaries.append(dict(clip=ci, repeat=repeat, start_frame=start, end_frame=start+count-1, transition_frames=blend,
                root_alignment=root_alignment,root_blend=root_blend,heading_alignment=heading_mode,heading_rotation_deg=heading,
                source_start_frame=first, source_end_frame=last, source_fps=source.fps,
                omitted_markers=[dict(frame=m.frame,name=m.name,value=m.value) for m in program.markers if not first<=m.frame<=last]))
            timelines.append((program, start, (count-1)/(last-first), f"clip{ci}_repeat{repeat}", first, last))
    result = Plan(name=name, rig=rig, fps=fps, loop=loop, priority=first_source.priority,
                  intent=first_source.intent, export_target=first_source.export_target)
    result.beats = [Beat(id=f"f{f}", t=f/fps, dur=0, ease="linear", joint_quaternions=rotations[f], root_offset=list(roots[f])) for f in range(len(roots))]
    for program, start, scale, prefix, first, last in timelines:
        carry_events(result, program, frame_map=lambda f: start+round((f-first)*scale), prefix=prefix,
                     source_range=(first,last))
    if has_gameplay:
        result.gameplay_root_keys=[dict(time=f/fps,position=list(p)) for f,p in enumerate(gameplay)]
    result.objects = scene.objects(fps)
    result.metadata = dict(composition=copy.deepcopy(clips), boundaries=boundaries,
                           contact_review="Recheck support and grips through every crossfade", source_rig=rig)
    if object_mode != 'reject':
        result.metadata['object_assembly'] = scene.metadata()
    compile_plan(result, lib)
    return result


def register(mcp, registry, S, session_tool, export_root):
    @session_tool()
    def condition_loop(window_seconds: float = .12, joints: list[str] | None = None) -> dict:
        """Fit matching pose and velocity through a repeated clip's seam. Only the
        first/last window_seconds change; interior samples and cue times stay intact.
        Authored hit-pause samples stay fixed, including holds near the seam.
        Incompatible fixed endpoint poses/velocities reject without editing.
        A moving root must first be separated into gameplay motion or assembled
        as relative clips. Recheck foot contacts through the corrected seam."""
        from .loop_conditioning import condition
        plan=S.require_plan();program,bake=S.ensure_solved()
        if not math.isfinite(window_seconds) or window_seconds <= 0:
            raise ValueError('window_seconds must be positive and finite')
        result=condition(plan,program,bake,window_seconds,joints)
        compile_plan(result,S.lib)
        S.plan=result;S.mark_dirty()
        return dict(conditioning=result.metadata['conditioning'],next='Review loop seam and contacts in repeated playback')

    @session_tool()
    def assemble_sequence(name: str, clips: list[dict], loop: bool = False, object_mode: str = 'reject') -> dict:
        """Join arbitrary original character clips into boss choreography or long performances.
        clips: [{plan: <Plan JSON object>, speed:1, repeat:1, transition:0.15,
        root_alignment:'relative', root_blend:'velocity', heading_alignment:'match', heading_offset_deg:0,
        start_time:0, end_time:<optional source seconds>}].
        start_time/end_time select an inclusive window of the fully solved source
        before speed/repeat; they round to source frames. Original plans remain intact.
        Only cues in the selected window are emitted; boundary metadata lists omitted
        cues. Already-baked pause annotations are clipped, without inserting time.
        Inspect sustained VFX state when its start or stop cue is outside the window.
        root_alignment='relative' matches XYZ position; 'absolute' keeps authored
        location. 'planar' matches only horizontal XZ position and keeps each
        source's canonical Y height. Use planar for clips sharing a ground plane
        with different entry stances, such as standing, rolling, sitting or lying.
        Heights crossfade over the overlap and match the incoming source afterward.
        Optional root_blend='velocity' blends relative visual/gameplay displacement
        through overlaps without a position-blend pullback when a clip stops. It can
        change the final position; with planar alignment it integrates horizontal
        XZ displacement only and position-blends Y to avoid vertical drift.
        Default 'position' retains the existing behavior.
        Optional heading_alignment='match' aligns incoming facing to outgoing facing at
        the overlap end and rotates both visual and gameplay travel. Default 'preserve'
        keeps authored headings; heading_offset_deg adds an explicit yaw around the clip's
        first root position. Near-vertical facing requires preserve plus an authored offset.
        Crossfades use quaternion interpolation and smooth
        weights, preserve markers and accumulate root motion. Use transition=0 for
        matching loops. Sources remain editable in plan.metadata.composition.
        object_mode='match' carries shared scene tracks with the same object names,
        parent_joint and non-transform attributes in every clip. External world
        tracks receive the clip's rigid root/heading placement and crossfade in
        world space. Joint-attached tracks crossfade locally and follow the blended
        character. Velocity root blending does not translate external scenery.
        Tracks are sampled at the same source times as poses, including trims,
        speed, repeats and solved pauses. Constraints are baked into the source
        poses; review/refit contacts across transitions. Objects remain editable,
        but this does not add a native scene-object player to character exports.
        Default 'reject' requires this explicit choice for clips with objects."""
        result = assemble(name, clips, S.lib, S.rig_name, S.fps, loop, object_mode=object_mode)
        S.plan = result
        S.mark_dirty()
        frames = compile_plan(result, S.lib).frames
        return dict(name=name, frames=frames, seconds=(frames-1)/S.fps,
                    boundaries=result.metadata["boundaries"], objects=list(result.objects),
                    object_assembly=result.metadata.get('object_assembly'),
                    next="solve_animation then critique_motion and render_preview; inspect scene contacts at joins")

    @session_tool()
    def add_motion_layer(joints: list[str], axis: list[float], amplitude_deg: float,
                         frequency_hz: float, start: float = 0., end: float | None = None,
                         phase_deg: float = 0., fade_seconds: float = .15) -> dict:
        """Add a deterministic masked secondary motion layer: breathing, charge tremor,
        wing flutter, recoil oscillation or prop-joint motion. Specify real joint names,
        local axis, amplitude/frequency/phase, and time range. Root and markers stay
        unchanged. Preserve the base plan in metadata for editing/reconstruction.
        Full-strength procedural shaking is not a substitute for authored acting."""
        plan = S.require_plan()
        prog, bake = S.ensure_solved()
        end = (bake.frames - 1)/bake.fps if end is None else end
        if not joints or set(joints) - set(bake.joints) or len(axis) != 3 or not all(math.isfinite(v) for v in axis) or K.vlen(axis) < 1e-8:
            raise ValueError("Use existing joints and a nonzero finite axis")
        if not all(math.isfinite(v) for v in (amplitude_deg,frequency_hz,start,end,phase_deg,fade_seconds)) or frequency_hz < 0 or fade_seconds < 0 or not 0 <= start < end <= (bake.frames-1)/bake.fps:
            raise ValueError("Layer values must be finite and interval inside the clip")
        if frequency_hz >= bake.fps/2:
            raise ValueError("Layer frequency exceeds the sampling Nyquist limit; raise fps")
        result = Plan(name=plan.name, rig=plan.rig, fps=plan.fps, loop=plan.loop, priority=plan.priority, intent=plan.intent)
        for f in range(bake.frames):
            t = f/bake.fps
            pose = {j:list(bake.local_quats[j][f]) for j in bake.joints}
            if start <= t <= end:
                fade = 1. if fade_seconds == 0 else min(1.,(t-start)/fade_seconds,(end-t)/fade_seconds)
                fade = fade*fade*(3-2*fade)
                q = K.q_axis_angle(axis, math.radians(amplitude_deg)*math.sin(2*math.pi*frequency_hz*(t-start)+math.radians(phase_deg))*fade)
                for j in joints:
                    pose[j] = list(K.qmul(pose[j], q))
            result.beats.append(Beat(id=f"f{f}",t=t,dur=0,ease="linear",joint_quaternions=pose,root_offset=list(bake.root_pos[f])))
        carry_events(result, prog)
        result.objects = copy.deepcopy(plan.objects)
        result.gameplay_root_keys = [dict(time=f/prog.fps,position=list(p)) for f,p in prog.gameplay_root]
        result.export_target = plan.export_target
        result.metadata = preserve_metadata(plan,layer_source=plan.to_dict(), layer=dict(joints=joints,axis=axis,amplitude_deg=amplitude_deg,frequency_hz=frequency_hz,start=start,end=end,phase_deg=phase_deg,fade_seconds=fade_seconds),
                               contact_review="Reapply/review constraints affected by this layer")
        compile_plan(result, S.lib)
        S.plan = result
        S.mark_dirty()
        return dict(layered_joints=joints, frames=bake.frames, next="critique_motion and visual playback; constraints were baked before layering")
