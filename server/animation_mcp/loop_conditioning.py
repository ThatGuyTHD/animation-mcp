"""Localized periodic curve fitting; preserves the untouched interior performance."""
from __future__ import annotations
import copy
import math
from . import kinematics as K
from .curves import Curve
from .schemas import Plan, Beat
from .timeline import carry_events, preserve_metadata


def condition(plan, program, bake, window_seconds=.12, joints=None):
    end=bake.frames-1
    if (type(window_seconds) not in (int,float) or not math.isfinite(window_seconds)
            or window_seconds<=0 or window_seconds>=end/bake.fps):
        raise ValueError('Seam window must be positive, finite and shorter than the clip')
    width=round(window_seconds*bake.fps)
    if width<2 or 2*width+2>=end:
        raise ValueError('Seam window must contain at least two frames and leave an untouched interior')
    joints=list(bake.joints) if joints is None else joints
    if not joints or set(joints)-set(bake.joints):
        raise ValueError('Choose existing joints to condition')
    if K.vdist(bake.root_pos[0],bake.root_pos[-1])>.01:
        raise ValueError('A moving root cannot repeat in place; move travel to gameplay root motion or assemble relative clips')

    # Pauses already occupy time in the solved samples. Treat their poses as
    # fixed data, including pauses touching the cycle boundary; retaining just
    # their cue spans would allow the fitter to erase the intended hold.
    protected={f for a,b in program.pauses for f in range(a,b+1)}
    seam_protected=protected.intersection(range(width+1)) | protected.intersection(range(end-width,end+1))

    def smooth(values, rotation):
        midpoint=K.qslerp if rotation else K.vlerp
        distance=K.q_angle_deg if rotation else K.vdist
        tolerance=1e-5 if rotation else 1e-9
        center=midpoint(values[-1],values[0],.5)
        fixed_center=0 in protected or end in protected
        if fixed_center:
            center=values[0] if 0 in protected else values[end]
            if 0 in protected and end in protected and distance(values[0],values[end])>tolerance:
                raise ValueError('Hit pauses fix different loop endpoint poses; revise the holds or choose a different cycle boundary')
        # When both adjacent samples are fixed, the shared endpoint must be
        # their midpoint to match the two interval velocities. A fixed endpoint
        # that disagrees cannot be repaired without changing an authored pause.
        if 1 in protected and end-1 in protected:
            required=midpoint(values[end-1],values[1],.5)
            if fixed_center and distance(center,required)>tolerance:
                raise ValueError('Hit pauses prevent matching loop velocity; revise the holds or choose a different cycle boundary')
            if not fixed_center:center=required
        anchors={-width:values[end-width],0:center,width:values[width]}
        for f in seam_protected:
            if f not in (0,end):anchors[f if f<=width else f-end]=values[f]
        ks=[(f,v,'spline',0) for f,v in sorted(anchors.items())]
        curve=Curve(ks,rotation=rotation)
        # Match the neighboring sampled velocities where the correction starts
        # and ends, and share one periodic tangent at frame zero.
        curve.tangents[0]=K.vscale(curve.delta(values[end-width],values[end-width-1]),-1)
        curve.tangents[-1]=curve.delta(values[width],values[width+1])
        incoming=K.vscale(curve.delta(center,values[end-1]),-1)
        outgoing=curve.delta(center,values[1])
        velocity=(outgoing if 1 in protected else incoming if end-1 in protected
                  else K.vscale(K.vadd(incoming,outgoing),.5))
        curve.tangents[curve.times.index(0)]=velocity
        for i,(time,value,_,_) in enumerate(ks[1:-1],1):
            if time==0:continue
            f=time if time>0 else end+time
            # At a protected run's edge, match the unchanged side's sampled
            # velocity. Consecutive held samples therefore meet at rest.
            before=f-1 in protected;after=f+1 in protected
            if before or after:
                left=K.vscale(curve.delta(value,values[f-1]),-1) if before else None
                right=curve.delta(value,values[f+1]) if after else None
                curve.tangents[i]=(K.vscale(K.vadd(left,right),.5) if before and after else left if before else right)
        result=list(values)
        for f in range(width+1):
            result[f]=curve.sample(f)
            result[end-f]=curve.sample(-f)
        # The editable output is sampled linear keys. Match its finite-difference
        # velocity exactly too, not just the underlying continuous spline tangent.
        if not (1 in protected or end-1 in protected):
            velocity=K.vscale(K.vsub(curve.delta(center,result[1]),curve.delta(center,result[end-1])),.5)
        if rotation:
            from .curves import exp_rotation
            if 1 not in protected:result[1]=K.qmul(center,exp_rotation(velocity))
            if end-1 not in protected:result[end-1]=K.qmul(center,exp_rotation(K.vscale(velocity,-1)))
        else:
            if 1 not in protected:result[1]=K.vadd(center,velocity)
            if end-1 not in protected:result[end-1]=K.vsub(center,velocity)
        for f in seam_protected:result[f]=values[f]
        return result

    rotations={j:smooth(bake.local_quats[j],True) if j in joints else bake.local_quats[j] for j in bake.joints}
    roots=smooth(bake.root_pos,False)
    result=Plan(name=plan.name,rig=plan.rig,fps=plan.fps,loop=True,priority=plan.priority,
                intent=plan.intent,export_target=plan.export_target,notes=plan.notes)
    result.beats=[Beat(id=f'f{f}',t=f/bake.fps,dur=0,ease='linear',
                       joint_quaternions={j:rotations[j][f] for j in bake.joints},root_offset=list(roots[f])) for f in range(bake.frames)]
    carry_events(result, program)
    result.objects=copy.deepcopy(plan.objects)
    result.gameplay_root_keys=[dict(time=f/program.fps,position=list(p)) for f,p in program.gameplay_root]
    result.metadata=preserve_metadata(plan,loop_source=plan.to_dict(),conditioning=dict(window_frames=width,joints=joints,
                         preserved_pause_frames=len(protected),preserved_seam_pause_frames=len(seam_protected)),
                         provenance=copy.deepcopy(plan.metadata.get('provenance',{})),
                         contact_review='Inspect and reapply contacts within the corrected seam window')
    return result
