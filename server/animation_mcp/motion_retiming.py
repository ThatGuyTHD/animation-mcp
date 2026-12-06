"""Monotone authored time curves for complete solved character performances."""
from __future__ import annotations
from bisect import bisect_right
import copy
import math
import os
from . import kinematics as K
from .compiler import compile_plan
from .object_tracks import prepare_tracks
from .schemas import Plan, Beat
from .timeline import carry_events


class TimeWarp:
    """Piecewise monotone Hermite time, with explicitly reported speed limiting."""
    def __init__(self, keys, duration, fps):
        if not isinstance(keys,list) or not 2<=len(keys)<=4096:
            raise ValueError('Provide 2..4096 ordered time-curve keys')
        if duration<=0 or fps<=0:
            raise ValueError('A time curve requires a positive source duration and fps')
        maximum=int(os.environ.get('ANIMMCP_MAX_FRAMES','144000'))
        self.keys=[]
        for key in keys:
            if not isinstance(key,dict) or set(key)-{'time','source_time','speed'} or not {'time','source_time'}<=set(key):
                raise ValueError('Time keys accept time, source_time and optional nonnegative speed')
            if any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in key.values()):
                raise ValueError('Time-curve values must be finite nonnegative numbers')
            if key['time']>maximum/fps:
                raise ValueError('Retimed clip exceeds ANIMMCP_MAX_FRAMES resource budget')
            # Applied timing is explicit because Plan samples use whole frames.
            self.keys.append({**key,'time':round(key['time']*fps)/fps})
        self.times=[k['time'] for k in self.keys]
        self.values=[k['source_time'] for k in self.keys]
        if self.times[0]!=0 or any(b<=a for a,b in zip(self.times,self.times[1:])):
            raise ValueError('Output times must start at zero and increase on distinct output frames')
        # The last key may be the duration as a tool reported it, rounded
        # (2.967 for 2.9666...): within half a frame it means the clip's end.
        if abs(self.values[0])>1e-8 or abs(self.values[-1]-duration)>.5/fps or any(b<a for a,b in zip(self.values,self.values[1:])):
            raise ValueError('Source times must cover the complete clip without reversing: the first key at 0 and '
                             f'the last at its duration, {duration:.4f} s (this one ends at {self.values[-1]:.4f})')
        # Endpoint roundoff must not turn an intended final hold into a tiny
        # reverse segment when its final key is normalized to the exact duration.
        self.values=[min(duration,v) for v in self.values]
        self.values[0]=0.;self.values[-1]=duration
        self.frames=round(self.times[-1]*fps)+1
        if self.frames>maximum:
            raise ValueError('Retimed clip exceeds ANIMMCP_MAX_FRAMES resource budget')
        widths=[b-a for a,b in zip(self.times,self.times[1:])]
        slopes=[(b-a)/h for a,b,h in zip(self.values,self.values[1:],widths)]
        self.speeds=[slopes[0]]
        for i in range(1,len(self.keys)-1):
            a,b=slopes[i-1],slopes[i];w1=2*widths[i]+widths[i-1];w2=widths[i]+2*widths[i-1]
            self.speeds.append((w1+w2)/(w1/a+w2/b) if a>0 and b>0 else 0.)
        self.speeds.append(slopes[-1])
        for i,key in enumerate(self.keys):
            if 'speed' in key:self.speeds[i]=key['speed']
        requested=list(self.speeds)
        for i,slope in enumerate(slopes):
            if slope==0:
                self.speeds[i]=self.speeds[i+1]=0.
            else:
                norm=math.hypot(self.speeds[i]/slope,self.speeds[i+1]/slope)
                if norm>3:
                    self.speeds[i]*=3/norm;self.speeds[i+1]*=3/norm
        self.limited=[dict(key=i,requested_speed=a,applied_speed=b) for i,(a,b) in enumerate(zip(requested,self.speeds)) if abs(a-b)>1e-12]
        for i,key in enumerate(self.keys):key.update(source_time=self.values[i],speed=self.speeds[i])

    def sample(self,time):
        if time<=self.times[0]:return self.values[0]
        if time>=self.times[-1]:return self.values[-1]
        i=bisect_right(self.times,time)-1;h=self.times[i+1]-self.times[i];u=(time-self.times[i])/h
        a,b=self.values[i:i+2];m,n=self.speeds[i:i+2]
        value=(2*u**3-3*u*u+1)*a+(u**3-2*u*u+u)*h*m+(-2*u**3+3*u*u)*b+(u**3-u*u)*h*n
        return max(a,min(b,value))

    def inverse(self,source_time):
        """Earliest output occurrence: a cue at a held source pose fires once."""
        if source_time<=self.values[0]:return self.times[0]
        if source_time>self.values[-1]+1e-8:
            raise ValueError('Event is outside the source clip')
        # Choosing the earliest equal key avoids numerical ambiguity at holds.
        for i,value in enumerate(self.values):
            if source_time==value:return self.times[i]
            if value>source_time:break
        a,b=self.times[i-1],self.times[i]
        for _ in range(52):
            mid=(a+b)/2
            if self.sample(mid)<source_time:a=mid
            else:b=mid
        return (a+b)/2


def retime(plan, program, bake, keys, lib):
    warp=TimeWarp(keys,(bake.frames-1)/bake.fps,bake.fps)
    result=Plan(name=plan.name,rig=plan.rig,fps=bake.fps,loop=plan.loop,priority=plan.priority,
        intent=plan.intent,export_target=plan.export_target)
    samples=[warp.sample(f/bake.fps)*bake.fps for f in range(warp.frames)]
    gameplay=dict(program.gameplay_root)
    for f,t in enumerate(samples):
        a=min(int(t),bake.frames-1);b=min(a+1,bake.frames-1);u=t-a
        result.beats.append(Beat(id=f'f{f}',t=f/bake.fps,dur=0,ease='linear',
            joint_quaternions={j:list(K.qslerp(qs[a],qs[b],u)) for j,qs in bake.local_quats.items()},
            root_offset=list(K.vlerp(bake.root_pos[a],bake.root_pos[b],u))))
        if gameplay:
            result.gameplay_root_keys.append(dict(time=f/bake.fps,position=list(K.vlerp(gameplay[a],gameplay[b],u))))
    frame_map=lambda f: max(0,min(warp.frames-1,round(warp.inverse(f/program.fps)*bake.fps)))
    carry_events(result,program,frame_map=frame_map)
    result.objects=copy.deepcopy(plan.objects)
    tracks=prepare_tracks(program.objects,loop=program.loop)
    for name,obj in result.objects.items():
        if not obj.get('keys') and not obj.get('position_offsets'):continue
        obj['keys']=[dict(time=f/bake.fps,position=list(p),quaternion=list(q)) for f,t in enumerate(samples)
            for p,q in [tracks[name].sample(t,program.fps)]]
        # The sampled keys already contain the displacement. Keep the sparse
        # source in retime_source rather than adding it again on the new clock.
        obj.pop('position_offsets',None)
    result.metadata=dict(retime_source=plan.to_dict(),provenance=copy.deepcopy(plan.metadata.get('provenance',{})),
        retiming=dict(requested_keys=copy.deepcopy(keys),applied_keys=warp.keys,speed_limits=warp.limited,
            source_seconds=(bake.frames-1)/bake.fps,seconds=(warp.frames-1)/bake.fps,
            cue_policy='Each source cue fires once at its earliest output occurrence, rounded to the nearest output frame',
            loop_speed_mismatch=bool(plan.loop and abs(warp.speeds[0]-warp.speeds[-1])>1e-8)),
        contact_review='Constraints were baked before retiming. Recheck interpolated contacts, clearance and loop seams; refit if needed')
    performance=plan.metadata.get('performance')
    if performance and performance.get('frames')==bake.frames:
        # what the legs performed and when each foot stood, on the new clock (ground_legs, make_loop)
        from . import leg_grounding
        kept=leg_grounding.remap_performance(performance,samples)
        result.metadata['performance']=kept
        rig=lib.rig(plan.rig)
        if leg_grounding.rigid_legs(rig) and not plan.loop:
            # Steps and plants are laid out on the performance's clock. A snap squeezes a three-frame
            # step into a fraction of a frame (the leg pops), so the legs are grounded again here.
            frames=[b for b in result.beats if b.id.startswith('f')]
            poses,roots,report,kept=leg_grounding.reground(rig,[dict(b.joint_quaternions) for b in frames],kept)
            if report.get('grounded'):
                for beat,pose,root in zip(frames,poses,roots):
                    beat.joint_quaternions={j:list(q) for j,q in pose.items()};beat.root_offset=list(root)
                result.metadata['performance']=kept;result.metadata['leg_grounding']=report
    for key in ('leg_grounding','loop','trim'):
        if key in plan.metadata:
            result.metadata.setdefault('before_retime',{})[key]=copy.deepcopy(plan.metadata[key])
    compile_plan(result,lib)
    return result


def register(mcp,registry,S,session_tool,export_root):
    @session_tool()
    def retime_animation(keys:list[dict]) -> dict:
        """Shape a complete performance's tempo with an editable monotone time curve.
        keys: [{time:0,source_time:0,speed:1}, {time:3,source_time:3,speed:1},
               {time:4.5,source_time:4,speed:0}]. Seconds map output time to source
        time; speed is source seconds per output second. Omit speed for smooth
        automatic tangents. Source times cover the entire clip without reversing.
        Repeated source times create a held pose. Output key times round to the
        existing frame rate; infeasible speeds are limited and reported explicitly.
        Pose, visual root, gameplay root and animated objects use the same clock.
        All cues retain multiplicity and fire once at their earliest occurrence,
        rounded to the nearest output frame. Useful for acceleration, braking,
        anticipation and VFX holds. Source plan and requested/applied keys stay
        editable in metadata. This does not create balancing poses or foot plants;
        recheck contacts, clearance and loop velocity after retiming."""
        plan=S.require_plan();program,bake=S.ensure_solved()
        result=retime(plan,program,bake,keys,S.lib)
        S.plan=result;S.mark_dirty()
        return dict(frames=len([b for b in result.beats if b.id.startswith('f')]),retiming=result.metadata['retiming'],
            next='Inspect timing, support and clearance in complete playback; refit affected contacts')
