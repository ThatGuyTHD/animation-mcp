"""Named-point measurements on the actual assembled quaternion/root curves."""
from __future__ import annotations

import copy
import json
import math

from . import kinematics as K
from .compiler import compile_plan
from .engine_fallback import FallbackEngine
from .geometry import part_bottom, world_transforms
from .motion_matching import Features, _landmarks
from .schemas import Plan
from .sequence_authoring import assemble, source_window
from .sequence_objects import ObjectAssembly
from .scene_contact_metrics import ContactMeasurements


def inspect_landmarks(rig, bake, landmarks, *, start_time=0., end_time=None, subsamples=2,
                      include_samples=False, part_bounds=True, objects=None, contacts=None, loop=False):
    points = _landmarks(landmarks, rig)
    if type(subsamples) is not int or not 1 <= subsamples <= 8:
        raise ValueError('subsamples must be an integer from 1 to 8')
    if type(include_samples) is not bool or type(part_bounds) is not bool:
        raise ValueError('include_samples and part_bounds must be booleans')
    if part_bounds and set(rig.raw.get('parts',{}))-set(rig.joints):
        raise ValueError('Part bounds require a matching rig joint for every measured part')
    floor = rig.raw.get('ground_y')
    if floor is not None and (type(floor) not in (int, float) or not math.isfinite(floor)):
        raise ValueError('The rig ground_y must be finite when provided')
    first, last = source_window(start_time, end_time, bake.frames, bake.fps)
    count = (last - first) * subsamples + 1
    contact_sampler = ContactMeasurements(rig, points, contacts, objects, loop=loop) if contacts is not None else None
    contact_count = len(contact_sampler.specs) if contact_sampler else 0
    if count * max(len(points) + contact_count, len(rig.order)) > 2_000_000:
        raise ValueError('Landmark inspection exceeds two million joint/point samples; narrow the window or lower subsamples')
    if include_samples and count * (len(points) + contact_count) > 20000:
        raise ValueError('Returning point samples exceeds 20000 values; narrow the window or omit include_samples')
    sampler = Features(rig, bake, points)
    dt = 1 / (bake.fps * subsamples)
    trajectories = {name: [] for name in points}
    frames = [first + i / subsamples for i in range(count)]
    lowest = None
    for frame in frames:
        sampled, _, _ = sampler.sample(frame)
        for name, p in sampled.items():
            if not all(math.isfinite(v) for v in p):
                raise ValueError('Sampled landmark positions must remain finite')
            trajectories[name].append(p)
        if (part_bounds and rig.raw.get('parts')) or contact_sampler:
            a = int(frame); b = min(a + 1, bake.frames - 1); u = frame - a
            pose = {j: K.qslerp(q[a], q[b], u) for j, q in bake.local_quats.items()}
            positions, rotations = world_transforms(rig, pose, K.vlerp(bake.root_pos[a], bake.root_pos[b], u))
        if contact_sampler:
            contact_sampler.sample(frame, bake.fps, sampled, positions, rotations)
        if part_bounds and rig.raw.get('parts'):
            for joint in rig.raw['parts']:
                y = part_bottom(rig, joint, positions[joint], rotations[joint])
                if lowest is None or y < lowest['minimum_y']:
                    lowest = dict(minimum_y=y, joint=joint, frame=frame, time=frame/bake.fps)
    result = {}; weighted_speed = weighted_acceleration = total_weight = 0.
    for name, ps in trajectories.items():
        velocities = [K.vscale(K.vsub(b, a), 1/dt) for a, b in zip(ps, ps[1:])]
        accelerations = [K.vscale(K.vsub(b, a), 1/dt) for a, b in zip(velocities, velocities[1:])]
        speeds = [K.vlen(v) for v in velocities]
        accels = [K.vlen(v) for v in accelerations]
        if not all(math.isfinite(v) for v in speeds + accels):
            raise ValueError('Landmark magnitudes exceed the finite measurement range')
        speed_index = max(range(len(speeds)), key=speeds.__getitem__)
        accel_index = max(range(len(accels)), key=accels.__getitem__) if accels else None
        rms_speed = math.hypot(*speeds) / math.sqrt(len(speeds))
        rms_acceleration = math.hypot(*accels) / math.sqrt(len(accels)) if accels else None
        ymin, ymax = min(p[1] for p in ps), max(p[1] for p in ps)
        row = dict(landmark=points[name], sample_count=count, velocity_samples=len(speeds),
            acceleration_samples=len(accels), peak_speed=speeds[speed_index], rms_speed=rms_speed,
            peak_speed_time=(frames[speed_index]+.5/subsamples)/bake.fps,
            peak_acceleration=accels[accel_index] if accel_index is not None else None,
            rms_acceleration=rms_acceleration,
            peak_acceleration_time=frames[accel_index+1]/bake.fps if accel_index is not None else None,
            path_length=sum(speeds)*dt, displacement=K.vdist(ps[0],ps[-1]),
            max_displacement_from_start=max(K.vdist(ps[0],p) for p in ps),
            minimum_y=ymin, maximum_y=ymax, minimum_point_clearance=ymin-floor if floor is not None else None)
        if any(isinstance(v,float) and not math.isfinite(v) for v in row.values()):
            raise ValueError('Landmark magnitudes exceed the finite measurement range')
        if include_samples:
            row['samples'] = [dict(time=f/bake.fps, position=list(p)) for f,p in zip(frames,ps)]
        result[name] = row
        weight = points[name]['weight']; total_weight += weight
        weighted_speed += weight*rms_speed*rms_speed
        if rms_acceleration is not None:weighted_acceleration += weight*rms_acceleration*rms_acceleration
    aggregate = dict(peak_speed=max(r['peak_speed'] for r in result.values()),
        weighted_rms_speed=math.sqrt(weighted_speed/total_weight),
        peak_acceleration=max((r['peak_acceleration'] for r in result.values() if r['peak_acceleration'] is not None), default=None),
        weighted_rms_acceleration=math.sqrt(weighted_acceleration/total_weight) if count>2 else None)
    if any(v is not None and not math.isfinite(v) for v in aggregate.values()):
        raise ValueError('Landmark magnitudes exceed the finite measurement range')
    if lowest is not None:
        lowest.update(minimum_clearance=lowest['minimum_y']-floor if floor is not None else None,
            samples=count, scope='Oriented measured part bounds, not evaluated skin geometry')
        if any(isinstance(v,float) and not math.isfinite(v) for v in lowest.values()):
            raise ValueError('Part magnitudes exceed the finite measurement range')
    report = dict(start_time=first/bake.fps,end_time=last/bake.fps,fps=bake.fps,subsamples=subsamples,
        sample_count=count,landmarks=result,aggregate=aggregate,part_bounds=lowest,
        scope='Solved visual-root and quaternion curves sampled before FK. Speeds are interval finite differences; accelerations are differences of adjacent interval velocities. Point drift is relative to the first sampled point, without assuming a contact. Native part bounds are optional; imported skin clearance needs a separate mesh measurement. No artistic acceptance.')
    if contact_sampler:
        report['scene_contacts'] = contact_sampler.report(frames, bake.fps, subsamples, include_samples)
        report['contact_scope'] = 'Explicit landmark-to-object points measured in the target local frame, including eased world tracks and current joint attachments. Relative speed/drift exclude target translation and rotation. Optional tolerance applies to peak distance over the entire requested window. Rigid point measurements do not establish skin contact, friction, physical support or artistic acceptance.'
    return report


def evaluate_transitions(plan, program, bake, incoming, lib, candidates, landmarks, *, context_seconds=.1,
                         subsamples=2, fps=None, object_mode='reject', contacts=None):
    if not isinstance(candidates,list) or not 1 <= len(candidates) <= 32:
        raise ValueError('Provide 1..32 transition candidates')
    if type(context_seconds) not in (int,float) or not math.isfinite(context_seconds) or not 0 <= context_seconds <= 2:
        raise ValueError('context_seconds must be finite and between 0 and 2')
    if type(subsamples) is not int or not 1 <= subsamples <= 8:
        raise ValueError('subsamples must be an integer from 1 to 8')
    if program.frames!=bake.frames or program.fps!=bake.fps:
        raise ValueError('Program and Bake timing must match')
    rig=lib.rig(plan.rig);points=_landmarks(landmarks,rig)
    if incoming.rig!=plan.rig or incoming.export_target!=plan.export_target:
        raise ValueError('Transition sources must share the rig and export target')
    scene=ObjectAssembly(object_mode)
    scene.prepare(plan.objects,plan.loop);scene.prepare(incoming.objects,incoming.loop)
    if contacts is not None:
        ContactMeasurements(rig,points,contacts,program.objects,loop=plan.loop)
    fps=program.fps if fps is None else fps
    source=plan.to_dict();target=incoming.to_dict()
    cache={json.dumps(source,sort_keys=True,separators=(',',':')):(program,bake)}
    allowed={'start_time','end_time','speed','root_alignment','root_blend','heading_alignment','heading_offset_deg','transition'}
    rows=[];remaining=20000
    for i,candidate in enumerate(candidates):
        if not isinstance(candidate,dict):
            rows.append(dict(index=i,label=str(i),status='not_evaluated',reason='Each candidate must be an object'))
            continue
        outgoing=candidate.get('outgoing_settings',{});entering=candidate.get('incoming_settings',{})
        row=dict(index=i,label=candidate.get('label',str(i)),outgoing_settings=copy.deepcopy(outgoing),incoming_settings=copy.deepcopy(entering),
            assembly_settings=dict(object_mode=object_mode))
        try:
            if candidate.get('assembly_settings',dict(object_mode=object_mode)) != dict(object_mode=object_mode):
                raise ValueError('Candidate assembly_settings must match the explicit object_mode for this request')
            if not isinstance(outgoing,dict) or not isinstance(entering,dict) or set(outgoing)-allowed or set(entering)-allowed:
                raise ValueError('Candidate settings accept source windows, speed, transition, root and heading controls only')
            assembled=assemble('transition_evaluation',[
                dict(plan=source,**{'transition':0,**outgoing}),
                dict(plan=target,**entering)],lib,plan.rig,fps=fps,source_cache=cache,frame_limit=remaining,object_mode=object_mode)
            compiled=compile_plan(assembled,lib);remaining-=compiled.frames
            engine=FallbackEngine();engine.new_scene(rig.raw,fps);engine.solve(compiled);actual=engine.bake()
            boundary=next(b for b in assembled.metadata['boundaries'] if b['clip']==1)
            start,end=boundary['start_frame'],boundary['start_frame']+boundary['transition_frames']
            padding=max(1,math.ceil(context_seconds*fps))
            metrics=inspect_landmarks(rig,actual,points,start_time=max(0,start-padding)/fps,
                end_time=min(actual.frames-1,end+padding)/fps,subsamples=subsamples,
                objects=compiled.objects,contacts=contacts,loop=assembled.loop)
            row.update(status='evaluated',frames=actual.frames,seconds=(actual.frames-1)/fps,
                overlap_frames=[start,end],boundaries=assembled.metadata['boundaries'],metrics=metrics)
        except ValueError as error:
            row.update(status='not_evaluated',reason=str(error))
        rows.append(row)
    return dict(candidates=rows,evaluated_count=sum(r['status']=='evaluated' for r in rows),
        all_evaluated=all(r['status']=='evaluated' for r in rows),output_fps=fps,assembly_settings=dict(object_mode=object_mode),
        frame_budget=20000,remaining_frame_budget=remaining,
        scope='Actual assemble_sequence output with identical settings, sampled around its first incoming join. Complete source constraints are solved before cuts. Request-local source bakes are reused. Metrics preserve input order and do not automatically rank, accept or replace a plan. Floor bounds cover native parts; imported skins need separate measurements.',
        next='Choose using the motion brief and actual blended paths, assemble the chosen settings, then inspect skin, support and complete playback')


def register(mcp,registry,S,session_tool):
    @session_tool()
    def inspect_motion_landmarks(landmarks:dict,start_time:float=0.,end_time:float|None=None,
                                 subsamples:int=2,include_samples:bool=False,part_bounds:bool=True,
                                 contacts:dict|None=None)->dict:
        """Measure named points in the current solved animation, including between frames.
        landmarks: {sole:{joint:'Left Leg',offset:[0,-2,0],weight:1}} using measured
        offsets on the actual rig. Returns point speed, acceleration, travel, drift
        from the first sample and height; optional oriented native part bounds.
        Use a foot stance, hand contact, weapon arc or VFX joint window as needed.
        Motion uses the solved visual root; external gameplay travel is not added.
        subsamples=2 includes half frames. start/end round to source frames.
        Optional contacts: {grip:{landmark:'hand',target_object:'handle',
        target_offset:[0,0,0],tolerance:.01}}. Measures error and relative speed/drift
        in each target's local frame, including moving joint-attached objects.
        Declare contacts only over windows where that relationship is intended.
        This read-only measurement does not assume contacts or grant artistic approval."""
        plan=S.require_plan();program,bake=S.ensure_solved()
        return inspect_landmarks(S.lib.rig(plan.rig),bake,landmarks,start_time=start_time,end_time=end_time,
            subsamples=subsamples,include_samples=include_samples,part_bounds=part_bounds,
            objects=program.objects,contacts=contacts,loop=plan.loop)

    @session_tool()
    def evaluate_motion_transitions(incoming_plan:dict,candidates:list[dict],landmarks:dict,
                                    context_seconds:float=.1,subsamples:int=2,object_mode:str='reject',
                                    contacts:dict|None=None)->dict:
        """Inspect actual blended motion for up to 32 candidate joins without editing.
        The current plan is outgoing. candidates accepts find_motion_transition rows
        or {label:'longer blend',outgoing_settings:{end_time:2},incoming_settings:
        {start_time:0,transition:.3,heading_alignment:'match',root_blend:'velocity'}}.
        Supply measured landmark joint/offset/weight points. Metrics sample the actual
        assembled quaternion/root curves through each overlap and surrounding context.
        Exposes acceleration, speed, drift, point height and measured native part bounds.
        object_mode='match' keeps shared named object tracks and parents through each
        join; use the same mode in search and final assembly. Optional contacts use
        inspect_motion_landmarks' named landmark/target_object/target_offset/tolerance
        format, measured over the entire overlap plus context. Candidate assembly_settings
        must agree with this request. Source contacts are baked before pose blending.
        Reuses solved sources within this request; at most 20000 assembled frames are
        evaluated. Invalid/over-budget candidates report not_evaluated with a reason.
        Results retain input order and never select a winner or overwrite the plan.
        Imported skin clearance and artistic quality still require separate inspection."""
        plan=S.require_plan();program,bake=S.ensure_solved()
        return evaluate_transitions(plan,program,bake,Plan.from_dict(incoming_plan),S.lib,candidates,landmarks,
            context_seconds=context_seconds,subsamples=subsamples,fps=S.fps,object_mode=object_mode,contacts=contacts)
