"""Inspectible landmark position/velocity search for offline clip transitions."""
from __future__ import annotations

import hashlib
import json
import math

from . import kinematics as K
from .compiler import compile_plan
from .engine_fallback import FallbackEngine
from .geometry import world_transforms
from .schemas import Plan
from .sequence_authoring import root_heading, source_window
from .sequence_objects import ObjectAssembly


def _landmarks(points, rig):
    if not isinstance(points, dict) or not 1 <= len(points) <= 64:
        raise ValueError('Provide 1..64 named landmarks with a joint and optional offset/weight')
    result = {}
    for name, point in points.items():
        if (not isinstance(name, str) or not name or not isinstance(point, dict)
                or set(point) - {'joint', 'offset', 'weight'} or not isinstance(point.get('joint'), str)
                or point['joint'] not in rig.joints):
            raise ValueError('Each landmark needs an existing joint and only joint, offset and weight fields')
        offset, weight = point.get('offset', [0, 0, 0]), point.get('weight', 1.)
        if (not isinstance(offset, (list, tuple)) or len(offset) != 3
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in offset)
                or type(weight) not in (int, float) or not math.isfinite(weight) or not 0 < weight <= 1000):
            raise ValueError('Landmark offsets must be finite XYZ; weights must be positive and at most 1000')
        result[name] = dict(joint=point['joint'], offset=list(offset), weight=weight)
    return result


class Features:
    def __init__(self, rig, bake, points):
        self.rig, self.bake, self.points = rig, bake, points
        self.samples, self.features = {}, {}

    def sample(self, frame):
        frame = max(0., min(self.bake.frames - 1, frame))
        if frame not in self.samples:
            a = int(frame); b = min(a + 1, self.bake.frames - 1); u = frame - a
            pose = {j: K.qslerp(q[a], q[b], u) for j, q in self.bake.local_quats.items()}
            root = K.vlerp(self.bake.root_pos[a], self.bake.root_pos[b], u)
            positions, rotations = world_transforms(self.rig, pose, root)
            points = {name: K.vadd(positions[p['joint']], K.qrot(rotations[p['joint']], p['offset']))
                      for name, p in self.points.items()}
            self.samples[frame] = points, positions[self.rig.root_joint], pose[self.rig.root_joint]
        return self.samples[frame]

    def at(self, frame):
        if frame not in self.features:
            points, root, rotation = self.sample(frame)
            a, b = max(0., frame - 1), min(self.bake.frames - 1, frame + 1)
            first, last = self.sample(a)[0], self.sample(b)[0]
            velocities = {name: K.vscale(K.vsub(last[name], first[name]), self.bake.fps / (b - a))
                          for name in points}
            self.features[frame] = ({name: K.vsub(p, root) for name, p in points.items()}, velocities, rotation)
        return self.features[frame]


def find_transition(plan, program, bake, incoming, lib, outgoing_range, incoming_range, landmarks,
                    *, transition=.15, velocity_weight=.1, heading_alignment='match', heading_offset_deg=0.,
                    sample_step_frames=1, top_k=5, fps=None, object_mode='reject'):
    """Rank full overlap samples; returned source windows use unit-speed assembly."""
    fps = program.fps if fps is None else fps
    if plan.rig != incoming.rig or plan.export_target != incoming.export_target:
        raise ValueError('Transition sources must share the rig and export target; retarget first')
    scene = ObjectAssembly(object_mode)
    scene.prepare(plan.objects, plan.loop); scene.prepare(incoming.objects, incoming.loop)
    if program.frames != bake.frames or program.fps != bake.fps or bake.frames < 2:
        raise ValueError('A solved source with matching Program/Bake timing is required')
    rig = lib.rig(plan.rig)
    points = _landmarks(landmarks, rig)
    if (type(transition) not in (int, float) or not math.isfinite(transition) or not 0 <= transition <= 10
            or type(velocity_weight) not in (int, float) or not math.isfinite(velocity_weight) or not 0 <= velocity_weight <= 10
            or type(heading_offset_deg) not in (int, float) or not math.isfinite(heading_offset_deg)
            or heading_alignment not in ('match', 'preserve')):
        raise ValueError('Use transition/velocity_weight between 0 and 10, finite heading degrees and match/preserve alignment')
    if type(top_k) is not int or not 1 <= top_k <= 50 or type(sample_step_frames) is not int or not 1 <= sample_step_frames <= 1000:
        raise ValueError('top_k must be 1..50 and sample_step_frames 1..1000')
    incoming_program = compile_plan(incoming, lib)
    def candidates(interval, frames, source_fps):
        if not isinstance(interval, list) or len(interval) != 2:
            raise ValueError('Search ranges must contain start and end source seconds')
        a, b = source_window(*interval, frames, source_fps, allow_single=True)
        return list(range(a, b + 1, sample_step_frames))
    outs = candidates(outgoing_range, bake.frames, bake.fps)
    ins = candidates(incoming_range, incoming_program.frames, incoming_program.fps)
    if len(outs) * len(ins) > 50000:
        raise ValueError('Search exceeds 50000 frame pairs; narrow the ranges or increase sample_step_frames')
    blend = round(transition * fps)
    # Match assemble_sequence's endpoint-inclusive resampling, including sources
    # at a different frame rate. Each candidate spans a different source window.
    outs = [(f, round(f / bake.fps * fps)) for f in outs if f > 0]
    ins = [(f, round((incoming_program.frames - 1 - f) / incoming_program.fps * fps))
           for f in ins if f < incoming_program.frames - 1]
    outs = [(f, n) for f, n in outs if n >= max(1, blend)]
    ins = [(f, n) for f, n in ins if n >= max(1, blend)]
    if not outs or not ins:
        raise ValueError('No source windows can contain the requested transition and at least two output frames')
    engine = FallbackEngine()
    engine.new_scene(rig.raw, incoming.fps); engine.solve(incoming_program)
    other = engine.bake()
    outgoing_features, incoming_features = Features(rig, bake, points), Features(rig, other, points)
    rows = []; weights = sum(p['weight'] for p in points.values())
    samples = (0., .5, 1.) if blend else (1.,)
    for end, count_out in outs:
        out_speed = end / count_out * fps / bake.fps
        for start, count_in in ins:
            span = other.frames - 1 - start
            in_speed = span / count_in * fps / other.fps
            incoming_end = start + blend / count_in * span
            yaw = heading_offset_deg
            if heading_alignment == 'match':
                yaw += (root_heading(outgoing_features.at(end)[2]) - root_heading(incoming_features.at(incoming_end)[2]) + 180) % 360 - 180
            alignment = K.q_from_euler_deg([0, yaw, 0])
            position_cost = velocity_cost = 0.
            for u in samples:
                f = end - blend * (1 - u) / count_out * end
                g = start + blend * u / count_in * span
                p, v, _ = outgoing_features.at(f); q, w, _ = incoming_features.at(g)
                for name, point in points.items():
                    distance = K.vdist(p[name], K.qrot(alignment, q[name]))
                    speed_error = K.vdist(K.vscale(v[name], out_speed), K.qrot(alignment, K.vscale(w[name], in_speed)))
                    position_cost += point['weight'] * distance * distance
                    velocity_cost += point['weight'] * speed_error * speed_error
            position_rms = math.sqrt(position_cost / weights / len(samples))
            velocity_rms = math.sqrt(velocity_cost / weights / len(samples))
            cost = math.hypot(position_rms, velocity_weight * velocity_rms)
            if not math.isfinite(cost):
                raise ValueError('Landmark magnitudes exceed the finite comparison range')
            rows.append(dict(cost=cost, position_rms=position_rms, velocity_rms=velocity_rms,
                outgoing_end_time=end / bake.fps, incoming_start_time=start / other.fps,
                outgoing_end_frame=end, incoming_start_frame=start,
                incoming_overlap_end_frame=incoming_end, heading_rotation_deg=yaw))
    rows.sort(key=lambda r: (r['cost'], r['outgoing_end_frame'], r['incoming_start_frame']))
    for row in rows[:top_k]:
        row['assembly_settings'] = dict(object_mode=object_mode)
        row['outgoing_settings'] = dict(end_time=row['outgoing_end_time'])
        row['incoming_settings'] = dict(start_time=row['incoming_start_time'], transition=blend/fps,
            heading_alignment=heading_alignment, heading_offset_deg=heading_offset_deg)
    return dict(candidates=rows[:top_k], pairs_evaluated=len(rows), landmarks=points,
        transition_seconds=blend / fps, velocity_weight_seconds=velocity_weight,
        samples_per_overlap=len(samples), output_fps=fps, assembly_settings=dict(object_mode=object_mode),
        incoming_plan_sha256=hashlib.sha256(json.dumps(incoming.to_dict(), sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
        scope='Weighted landmark positions relative to the root and world velocities across the start, middle and end of the overlap. Unit-speed source windows with source-frame cuts and destination-frame resampling. Shared object identities are validated but object/contact errors are not included in this search cost; use evaluate_motion_transitions with explicit contacts. No inferred contacts, collision, balance or artistic acceptance.',
        next='Apply the chosen settings to assemble_sequence, inspect omitted cues, then fit and review support through the resulting transition')


def register(mcp, registry, S, session_tool):
    @session_tool()
    def find_motion_transition(incoming_plan: dict, outgoing_range: list[float], incoming_range: list[float],
                               landmarks: dict, transition: float=.15, velocity_weight: float=.1,
                               heading_alignment: str='match', heading_offset_deg: float=0.,
                               sample_step_frames: int=1, top_k: int=5, object_mode: str='reject') -> dict:
        """Rank possible clip transitions using measured landmark positions and velocities.
        The current plan is outgoing. Supply a complete incoming Plan on the same rig.
        outgoing_range is an inclusive range of possible outgoing END times;
        incoming_range contains possible incoming START times (both in source seconds).
        landmarks: {left_sole:{joint:'Left Leg',offset:[0,-2,0],weight:2}}; use
        measured points for this rig. R6 needs nonzero offsets to observe rigid limb tips.
        transition is output seconds. The comparison samples the overlap start/middle/end,
        matching assembly's heading alignment. velocity_weight is seconds and converts
        velocity error into comparable distance. Returns costs and explicit source-window
        settings for assemble_sequence at speed=1. Search at most 50000 frame pairs.
        object_mode='match' permits the same named scene objects and parents in both
        clips. Pass the returned assembly_settings to evaluation and final assembly.
        Search cost measures character points; evaluate explicit contacts separately.
        This read-only comparison does not invent a stopping step or contact state.
        Lower cost is not an artistic score. Review omitted cues and resulting support."""
        plan = S.require_plan(); program, bake = S.ensure_solved()
        return find_transition(plan, program, bake, Plan.from_dict(incoming_plan), S.lib,
            outgoing_range, incoming_range, landmarks, transition=transition, velocity_weight=velocity_weight,
            heading_alignment=heading_alignment, heading_offset_deg=heading_offset_deg,
            sample_step_frames=sample_step_frames, top_k=top_k, fps=S.fps, object_mode=object_mode)
