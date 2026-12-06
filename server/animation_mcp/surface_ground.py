"""Conservative ground fitting from measured skin or part bounds, with evidence."""
from __future__ import annotations

import copy
import math
from collections import deque

from .compiler import compile_plan
from .engine_blender import BlenderEngine
from .schemas import Plan, Beat
from .timeline import carry_events, preserve_metadata


def _filter_curve(values, radius, loop):
    """Positive compact kernel; clamped ends or a periodic unique-frame row."""
    n=len(values)
    weights=[(1-(d/(radius+1))**2)**3 for d in range(-radius,radius+1)]
    total=math.fsum(weights)
    def at(i):return i % n if loop else min(n-1,max(0,i))
    return [math.fsum(w*values[at(i+d)] for d,w in zip(range(-radius,radius+1),weights))/total for i in range(n)]


def _upper_filter(values, radius, loop):
    """Filtering a radius-dilated row stays above every original value."""
    n=len(values)
    def at(i):return i % n if loop else min(n-1,max(0,i))
    padded=[values[at(i)] for i in range(-radius,n+radius)]
    window=2*radius+1;queue=deque();dilated=[]
    for i,value in enumerate(padded):
        while queue and queue[0]<=i-window:queue.popleft()
        while queue and padded[queue[-1]]<=value:queue.pop()
        queue.append(i)
        if i>=window-1:dilated.append(padded[queue[0]])
    # Every neighbor's dilation contains the original center, so any positive
    # weighted average is a majorant. The max only protects against round-off.
    return [max(a,b) for a,b in zip(values,_filter_curve(dilated,radius,loop))]


def _lift_metrics(lifts, root_y, fps, loop):
    def rates(values):
        speeds=[(b-a)*fps for a,b in zip(values,values[1:])]
        acceleration=[abs(b-a)*fps for a,b in zip(speeds,speeds[1:])]
        if loop and speeds:acceleration.append(abs(speeds[0]-speeds[-1])*fps)
        return max((abs(v) for v in speeds),default=0.),max(acceleration,default=0.)
    speed,acceleration=rates([y+d for y,d in zip(root_y,lifts)])
    _,added_acceleration=rates(lifts)
    return dict(peak_vertical_speed=speed,peak_vertical_acceleration=acceleration,
                peak_added_acceleration=added_acceleration,mean_lift=math.fsum(lifts)/len(lifts))


def _refine_lifts(required, envelope, bake, smooth_seconds, loop):
    """Round envelope ridges while retaining floor bounds and motion peaks."""
    root_y=[p[1] for p in bake.root_pos]
    baseline=_lift_metrics(envelope,root_y,bake.fps,loop)
    if smooth_seconds==0 or max(envelope)-min(envelope)<=1e-12:
        return envelope,dict(method='envelope',reason='Smoothing disabled or constant correction',before=baseline,after=baseline)
    # Filtering the existing envelope changes less height than constructing a
    # new dilated curve directly. Add a smooth majorant only for its deficits.
    periodic=bool(loop and len(envelope)>1)
    raw=required[:-1] if periodic else required
    previous=envelope[:-1] if periodic else envelope
    radius=max(1,math.ceil(smooth_seconds*bake.fps/2))
    base=_filter_curve(previous,radius,periodic)
    residual=[max(0.,r-b) for r,b in zip(raw,base)]
    repair=_upper_filter(residual,radius,periodic)
    peak=max(required)
    candidate=[max(r,min(peak,b+d)) for r,b,d in zip(raw,base,repair)]
    if periodic:candidate.append(candidate[0])
    measured=_lift_metrics(candidate,root_y,bake.fps,loop)
    metrics=('peak_vertical_speed','peak_vertical_acceleration','peak_added_acceleration')
    regressions=[key for key in metrics if measured[key]>baseline[key]+1e-8*max(1.,baseline[key])]
    accepted=not regressions
    return (candidate if accepted else envelope),dict(
        method='filtered_envelope' if accepted else 'envelope',
        reason='Filtered candidate preserves sampled bounds and motion peaks' if accepted else 'Kept existing curve because filtered motion peaks increased',
        radius_frames=radius,before=baseline,proposed=measured,after=measured if accepted else baseline,
        rejected_metrics=regressions,
        maximum_proposed_lift_increase=max(b-a for a,b in zip(envelope,candidate)))


def lift_from_measurements(plan, program, bake, measurement, clearance=.01, smooth_seconds=.12, mode='lift'):
    if plan.objects:
        raise ValueError('Fit character surfaces separately from scene object tracks')
    if mode not in ('lift','support'):
        raise ValueError('Ground mode must be lift or support')
    if (type(clearance) not in (float,int) or not math.isfinite(clearance) or clearance < 0
            or type(smooth_seconds) not in (float,int) or not math.isfinite(smooth_seconds) or not 0 <= smooth_seconds <= 2):
        raise ValueError('Use finite clearance >= 0 and smooth_seconds between 0 and 2')
    if (program.frames != bake.frames or program.fps != bake.fps or
            measurement.get('frames') != bake.frames or measurement.get('fps') != bake.fps):
        raise ValueError('Surface measurement and solved motion timing must match')
    floor = measurement.get('ground_y')
    samples = measurement.get('samples', [])
    subdivisions = measurement.get('subsamples')
    if (type(subdivisions) is not int or not 1 <= subdivisions <= 8 or
            len(samples) != (bake.frames-1)*subdivisions+1 or
            type(floor) not in (float,int) or not math.isfinite(floor)):
        raise ValueError('Need complete ordered surface samples and a finite measured ground height')
    required = [0.]*bake.frames
    signed=[]
    for k,s in enumerate(samples):
        frame, y = s.get('frame'), s.get('minimum_y')
        if (type(frame) not in (float,int) or not math.isfinite(frame) or abs(frame-k/subdivisions)>1e-8
                or type(y) not in (float,int) or not math.isfinite(y)):
            raise ValueError('Surface samples have invalid heights or frame order')
        signed.append(floor+clearance-y)
        amount = max(0., signed[-1])
        for f in {math.floor(frame), math.ceil(frame)}:
            required[f] = max(required[f], amount)
    if mode=='support':
        # Full-interval support is an explicit authoring choice. Correct both
        # hovering and intrusion at source frames, then conservatively project
        # adjacent shifts against each measured subframe. Keep the original
        # rotations and horizontal path; do not infer fixed tangent anchors.
        required=[signed[f*subdivisions] for f in range(bake.frames)]
        for index,amount in enumerate(signed):
            frame=index/subdivisions;a=int(frame);b=min(a+1,bake.frames-1);u=frame-a
            deficit=amount-(required[a]*(1-u)+required[b]*u)
            if deficit>0:
                required[a]+=deficit
                if b!=a:required[b]+=deficit
    # Lift envelopes soften root correction without touching clear source
    # heights. Support mode follows the measured contact height instead.
    radius = math.ceil(smooth_seconds*bake.fps) if mode=='lift' else 0
    if plan.loop:
        required[0] = required[-1] = max(required[0],required[-1])
    lifts = required[:]
    source_rows = required[:-1] if plan.loop and bake.frames>1 else required
    for f, amount in enumerate(source_rows):
        for offset in range(-radius,radius+1):
            g = f+offset
            if plan.loop and bake.frames>1:
                g %= bake.frames-1
            elif not 0 <= g < bake.frames:
                continue
            t = abs(offset)/(radius+1)
            weight = 1-(6*t**5-15*t**4+10*t**3)
            lifts[g] = max(lifts[g], amount*weight)
    if plan.loop:
        lifts[-1] = lifts[0]
    if mode=='lift':
        lifts,smoothing=_refine_lifts(required,lifts,bake,smooth_seconds,plan.loop)
    else:
        smoothing=dict(method='support',reason='Explicit contact-following mode does not smooth root lifts')
    result=Plan(name=plan.name,rig=plan.rig,fps=bake.fps,loop=plan.loop,
                intent=plan.intent,priority=plan.priority,export_target=plan.export_target)
    for f in range(bake.frames):
        root = list(bake.root_pos[f]); root[1] += lifts[f]
        result.beats.append(Beat(id=f'f{f}',t=f/bake.fps,dur=0,ease='linear',root_offset=root,
                               joint_quaternions={j:list(bake.local_quats[j][f]) for j in bake.joints}))
    carry_events(result,program)
    result.gameplay_root_keys=[dict(time=f/program.fps,position=list(p)) for f,p in program.gameplay_root]
    result.metadata=preserve_metadata(plan,surface_fit_source=plan.to_dict(),
        surface_ground_fit=dict(clearance=clearance,smooth_seconds=smooth_seconds,
                                mode=mode,max_lift=max(0.,max(lifts)),max_lowering=max(0.,-min(lifts)),
                                lifts=lifts,smoothing=smoothing,before=copy.deepcopy(measurement)),
        contact_review='Surface fitting changes root height. Refit support/grips and inspect weight transfer; no foot lock was inferred.')
    return result


def fit_surface_ground(plan, program, bake, rig, lib, *, clearance=.01, smooth_seconds=.12, subsamples=2, mode='lift'):
    from .surface_support import check_ground_fit
    if mode not in ('lift','support'):
        raise ValueError('Ground mode must be lift or support')
    if mode=='support' and rig.raw.get('mesh_source'):
        raise ValueError('Support mode uses measured native part bounds; imported skins use explicit fit_model_supports regions')
    if not rig.raw.get('mesh_source'):
        from .engine_fallback import FallbackEngine
        from .geometry import measure_part_ground
        before=measure_part_ground(rig,bake,subsamples)
        candidate=lift_from_measurements(plan,program,bake,before,clearance,smooth_seconds,mode)
        compiled=compile_plan(candidate,lib)
        engine=FallbackEngine();engine.new_scene(rig.raw,compiled.fps);engine.solve(compiled)
        after=measure_part_ground(rig,engine.bake(),subsamples)
        check_ground_fit(before,after,bake.frames,bake.fps,subsamples,0.)
        minimum=min(s['minimum_y']-after['ground_y'] for s in after['samples'])
        if minimum<clearance-1e-8:
            raise ValueError(f'Candidate part clearance failed verification: {minimum:.6f}; original plan remains unchanged')
        candidate.metadata['surface_ground_fit'].update(after=after,minimum_clearance=minimum,
            measurement_kind='oriented_part_bounds',
            verification_scope='Measured oriented part bounds at recorded frames/subframes; actual MeshPart surfaces, foot plants and continuous collision remain unverified')
        return candidate
    engine=BlenderEngine()
    try:
        engine.new_scene(rig.raw,program.fps);engine.solve(program)
        before=engine.call('measure_surface_ground',subsamples=subsamples)
        candidate=lift_from_measurements(plan,program,bake,before,clearance,smooth_seconds)
        compiled=compile_plan(candidate,lib)
        engine.solve(compiled)
        after=engine.call('measure_surface_ground',subsamples=subsamples)
        check_ground_fit(before,after,bake.frames,bake.fps,subsamples,0.)
        minimum=min(s['minimum_y']-after['ground_y'] for s in after['samples'])
        if minimum < clearance-1e-4:
            raise ValueError(f'Candidate surface clearance failed verification: {minimum:.6f}; original plan remains unchanged')
        candidate.metadata['surface_ground_fit'].update(after=after,minimum_clearance=minimum,
            measurement_kind='evaluated_skin_vertices',
            verification_scope='Evaluated vertices at the recorded frames and subframes; continuous collision and final game playback remain unverified')
        return candidate
    finally:
        engine.close()


def register(mcp,registry,S,session_tool):
    @session_tool()
    def fit_model_ground(clearance: float=.01, smooth_seconds: float=.12, subsamples: int=2, mode: str='lift') -> dict:
        """Lift a character using measured native part bounds or actual imported skin vertices.
        Samples every frame and optional subframes, smooths lifts conservatively,
        then remeasures the edited skin before committing. Preserves poses, timing,
        cues and gameplay travel. Useful after retargeting prone, seated or other
        floor actions. Imported mesh_source uses Blender; measured native parts
        are fitted directly without Blender. Keeps the source plan in metadata.
        Reports which geometry was measured. This does not design support,
        foot plants, grips or continuous collision. mode='lift' only raises the
        body with a smooth_seconds envelope. Native-only mode='support' also
        lowers hovering parts and follows the measured contact height throughout
        the clip without that envelope; use only when continuous floor contact
        is intended. Lift smoothing compares a filtered candidate with the
        original envelope, retaining the original when vertical speed, vertical
        acceleration or added acceleration gets worse, including loop seams.
        Reports the selected method and measured peaks. A smoother lift can
        increase local hovering; it does not fix horizontal sliding. Recheck contacts."""
        plan=S.require_plan();program,bake=S.ensure_solved();rig=S.lib.rig(plan.rig)
        result=fit_surface_ground(plan,program,bake,rig,S.lib,clearance=clearance,
                                  smooth_seconds=smooth_seconds,subsamples=subsamples,mode=mode)
        S.plan=result;S.mark_dirty()
        report=result.metadata['surface_ground_fit']
        return dict(frames=bake.frames,max_lift=report['max_lift'],minimum_clearance=report['minimum_clearance'],
                    max_lowering=report['max_lowering'],mode=mode,
                    mesh_vertices=report['after']['vertex_count'] if rig.raw.get('mesh_source') else 0,
                    part_corners=report['after']['vertex_count'] if not rig.raw.get('mesh_source') else 0,
                    measurement_kind=report['measurement_kind'],samples=len(report['after']['samples']),
                    smoothing=report['smoothing'],
                    scope=report['verification_scope'],next='Review actual skin, support transitions and player-camera playback')
