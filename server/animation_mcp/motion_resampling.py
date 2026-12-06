"""Increase contact solve density while keeping the source timeline in seconds."""
from __future__ import annotations
import copy
from dataclasses import asdict
import os
from .compiler import compile_plan
from .engine_fallback import FallbackEngine
from .schemas import Plan, Beat, FootLock
from .timeline import carry_events


def resample(plan, program, bake, fps, lib):
    """Freeze pre-contact acting, then keep contacts live on a denser frame grid.

    Compiling an unchanged semantic plan at a new rate changes frame-count hit
    pauses and can round beat times differently. The compiled source clock and
    pre-contact samples avoid both effects without solving a contact twice.
    """
    if type(fps) is not int or not program.fps < fps <= 240 or fps % program.fps:
        raise ValueError('fps must be a higher integer multiple of the current rate, at most 240')
    if bake.frames != program.frames or bake.fps != program.fps or plan.fps != program.fps:
        raise ValueError('Resampling requires a matching solved plan, program and bake')
    factor=fps//program.fps;frames=(program.frames-1)*factor+1
    if frames>int(os.environ.get('ANIMMCP_MAX_FRAMES','144000')):
        raise ValueError('Resampled clip exceeds ANIMMCP_MAX_FRAMES resource budget')
    resolved={d['resolved_contact']['id']:d['resolved_contact'] for d in bake.diagnostics
              if d.get('source')=='foot_lock' and 'resolved_contact' in d}
    if len(resolved)!=len(program.locks):
        raise ValueError('Foot-lock evidence is missing; solve this revision again')
    # IK, layers, style and pauses are evaluated exactly once at the source
    # rate. Contacts stay separate so refinement does not reapply their fades
    # to an already corrected source pose or bake away their editable controls.
    pre=copy.deepcopy(program);pre.constraints=[];pre.locks=[]
    engine=FallbackEngine();engine.new_scene(lib.rig(plan.rig).raw,program.fps)
    engine.solve(pre);base=engine.bake()
    result=Plan(name=plan.name,rig=plan.rig,fps=fps,loop=plan.loop,priority=plan.priority,
        intent=plan.intent,export_target=plan.export_target,notes=plan.notes)
    for f in range(base.frames):
        result.beats.append(Beat(id=f'f{f*factor}',t=f/program.fps,dur=0,ease='linear',
            joint_quaternions={j:list(q[f]) for j,q in base.local_quats.items()},
            root_offset=list(base.root_pos[f])))
    carry_events(result,program,frame_map=lambda f:f*factor)
    result.gameplay_root_keys=[dict(time=f/program.fps,position=list(p)) for f,p in program.gameplay_root]
    result.objects=copy.deepcopy(program.objects)
    for c in program.constraints:
        item=copy.deepcopy(c)
        item['from_beat']=f"f{item.pop('start')*factor}"
        item['to_beat']=f"f{item.pop('end')*factor}"
        result.constraints.append(item)
    for i,lock in enumerate(program.locks):
        c=resolved[f'foot_lock_{i}_{lock.chain}'];item=asdict(lock)
        item.pop('chain');item.pop('start');item.pop('end')
        # Sampling a later source pose must not move a captured destination or
        # choose a different corner/edge on a measured rigid sole.
        item.update(anchor=list(c['offset']),effector_offset=list(c['effector_offset']))
        result.foot_locks.append(FootLock('left' if lock.chain=='leg_l' else 'right',
            f'f{lock.start*factor}',f'f{lock.end*factor}',**item))
    result.metadata=dict(resampling_source=plan.to_dict(),provenance=copy.deepcopy(plan.metadata.get('provenance',{})),
        resampling=dict(source_fps=program.fps,fps=fps,factor=factor,source_frames=base.frames,frames=frames,
            duration=(base.frames-1)/program.fps,captured_anchors_preserved=len(program.locks),
            scope='Pre-contact source samples, duration, cues, pauses, gameplay and object clocks are preserved. Live contacts solve on the denser grid; corrected body poses can change. Foot orientation capture follows its existing policy.',
            review='Recheck declared contact tolerances, root correction motion and native playback; a higher rate alone does not guarantee improvement.'))
    compile_plan(result,lib)
    return result


def register(mcp,registry,S,session_tool):
    @session_tool()
    def resample_animation(fps:int) -> dict:
        """Increase contact solve density without changing duration or event timing.
        fps must be a higher integer multiple of the current rate, up to 240
        (for example 30 to 60 or 120). Source pre-contact acting is sampled once;
        foot locks and constraints remain editable and solve on the denser grid.
        Captured foot anchors and sole offsets remain fixed. Frame-count pauses,
        duplicate cues, hit effectors, gameplay root and object tracks retain
        their existing times in seconds. The original semantic plan is kept in
        metadata.resampling_source. This can reduce between-key contact drift;
        it can also change the fitted body trajectory. Solve and critique again
        to compare contact errors and root correction motion before exporting.
        It does not invent new acting detail in motion with no live contacts."""
        plan=S.require_plan();program,bake=S.ensure_solved()
        result=resample(plan,program,bake,fps,S.lib)
        S.plan=result;S.fps=fps;S.mark_dirty()
        return dict(resampling=result.metadata['resampling'],
            next='Solve and critique; compare between-key contact errors and body correction with the saved source revision')
