"""Public contact-window controls on measured short and long native motion."""
import argparse
import asyncio
import copy
from dataclasses import asdict
from datetime import timedelta
import json
import math
import os
from pathlib import Path
import sys

from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library,RigProfile
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import Plan,Beat,FootLock,MarkerSpec,HitPause,Program,BakeResult
from animation_mcp.sequence_authoring import assemble
from animation_mcp.sessions import IMPLEMENTATION_HASH
from probe_contact_root_edges import measure
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write


def basic(rig,fps=60,pause=False):
    arm=rig.chains['arm_r']['joints'][0]
    p=Plan(rig=rig.name,fps=fps,beats=[Beat(f'f{i}',t=i/60,dur=0,ease='linear',
        root_offset=[0,.04*math.sin(math.pi*i/60),0],joints={arm:[20*math.sin(math.pi*i/60),0,0]}) for i in range(61)],
        markers=[MarkerSpec('f18','Contact','plant'),MarkerSpec('f42','Contact','release'),MarkerSpec('f30','VFX','x'),MarkerSpec('f30','VFX','x')],
        gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-.4])],
        foot_locks=[FootLock('left','f12','f48',fade_in=.1,fade_out=.1,ground_y=0,root_adjustment='vertical')])
    if pause:
        p.hit_pauses=[HitPause('f30',6)];p.beat('f30').tags=[f"effector:{rig.chains['arm_r']['effector']}"]
        p.markers.append(MarkerSpec('f30','Hit','2'))
    return p


def full_frames(c,program):
    return [i/8 for i in range((program.frames-1)*8+1) if c['start']<=i/8<=c['end'] and contact_fade(c,i/8,program.fps)>=1-1e-8]


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    lib=Library();cases=[];source=root/'exports/quality_upgrade/contact_fades/protocol_r3/grounded_fade'
    profile=read(source/'rig.json')
    for fps,fade in ((60,.2),(120,.3)):
        p=Plan.from_dict(read(source/'plan.json'));p.fps=fps
        cases.append((f'r6_grounded_{fps}',profile,p,fade,fade,False))
    cases.append(('r15_timing',lib.rig('r15_native').raw,basic(lib.rig('r15_native')),.3,.3,False))
    cases.append(('paused_fractional',lib.rig('r6_classic').raw,basic(lib.rig('r6_classic'),30,True),.075,.105,False))
    cases.append(('finite_long_fade',lib.rig('r6_classic').raw,basic(lib.rig('r6_classic')),1e308,0,True))
    for rig_name in ('r6_classic','r15_native'):
        rig=lib.rig(rig_name);study=build_study('weight_shift',rig,fps=30)
        p=assemble(rig_name+'_long_support',[dict(plan=study.to_dict(),repeat=10,transition=0)],lib,rig.name,fps=30)
        p.foot_locks=[FootLock(side,'f15','f885',fade_in=.5,fade_out=.5,ground_y=0,
            contact_point='support' if rig_name=='r6_classic' else 'sole') for side in ('left','right')]
        cases.append((rig_name+'_30_second_support',rig.raw,p,.75,.75,False))
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    rows=[]
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert "fade_placement='outside'" in catalog['lock_feet'].description
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            for label,profile,plan,lead,tail,huge in cases:
                rig=RigProfile.load(profile);lib._rigs[rig.name]=rig
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,fps=plan.fps,engine='fallback'))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(plan.to_dict()))
                await call('solve_animation',session_id=sid);before=read(out/'state'/(sid+'.json'))
                program=Program.from_dict(before['program']);bake=BakeResult.from_dict(before['bake'])
                contacts=[d['resolved_contact'] for d in bake.diagnostics if d.get('source')=='foot_lock']
                for bad in (dict(foot='left',from_beat=plan.beats[0].id,to_beat=plan.beats[-1].id,fade_placement='bad'),
                            dict(foot='left',from_beat=plan.beats[0].id,to_beat=plan.beats[-1].id,fade_placement='outside',fade_in=.1)):
                    rejected=await client.call_tool('lock_feet',dict(session_id=sid,spans=[bad]))
                    assert rejected.isError and read(out/'state'/(sid+'.json'))==before
                spans=[]
                for original,c in zip(plan.foot_locks,contacts):
                    item=asdict(original)
                    if huge:
                        item.update(from_beat=plan.beats[0].id,to_beat=plan.beats[-1].id,fade_in=lead,fade_out=tail,fade_placement='inside')
                    else:
                        first=c['start']+math.ceil(c['fade_in']*program.fps-1e-9)
                        last=c['end']-math.ceil(c['fade_out']*program.fps-1e-9)
                        def beat(frame,key):
                            return next(name for name,meta in program.beat_meta.items() if meta[key]==frame)
                        item.update(from_beat=beat(first,'start'),to_beat=beat(last,'end'),fade_in=lead,fade_out=tail,
                            fade_placement='outside',anchor=list(c['offset']),effector_offset=list(c['effector_offset']))
                    spans.append(item)
                changed=await call('lock_feet',session_id=sid,spans=spans,expected_revision=before['revision'])
                await call('solve_animation',session_id=sid);exported=await call('export_for_roblox',session_id=sid,serve=False)
                after=read(out/'state'/(sid+'.json'));current=Program.from_dict(after['program']);result=BakeResult.from_dict(after['bake'])
                new_contacts=[d['resolved_contact'] for d in result.diagnostics if d.get('source')=='foot_lock']
                assert after['revision']==before['revision']+1 and current.frames==program.frames and current.fps==program.fps
                for key in ('markers','hits','pauses','gameplay_root'):assert before['program'][key]==after['program'][key]
                legs={j for name in ('leg_l','leg_r') for j in (*rig.chains[name]['joints'],rig.chains[name]['effector'])}
                upper=max(K.q_angle_deg(a,b) for j in bake.joints if j not in legs for a,b in zip(bake.local_quats[j],result.local_quats[j]))
                assert upper<1e-5
                for window,c in zip(changed['resolved_windows'],new_contacts):
                    assert (window['start_frame'],window['end_frame'])==(c['start'],c['end'])
                    if huge:
                        assert window['full_strength_start_frame'] is None and window['full_strength_end_frame'] is None
                        assert c['anchor_frame']==current.frames-1
                    else:
                        assert (window['full_strength_start_frame'],window['full_strength_end_frame'])==(program.beat_meta[spans[0]['from_beat']]['start'],program.beat_meta[spans[0]['to_beat']]['end'])
                if not huge:
                    for a,b in zip(contacts,new_contacts):
                        assert a['offset']==b['offset'] and a['effector_offset']==b['effector_offset']
                        assert full_frames(a,program)==full_frames(b,current)
                plain=copy.deepcopy(program);plain.locks=[]
                engine=FallbackEngine();engine.new_scene(rig.raw,plain.fps);engine.solve(plain);base=engine.bake()
                comparison=dict(before=measure(rig,program,bake,base),after=measure(rig,current,result,base))
                for stage,state in [('before',before),('after',after)]:
                    for field in ('plan','program','bake'):write(out/label/stage/(field+'.json'),state[field])
                write(out/label/'rig.json',profile);write(out/label/'comparison.json',comparison)
                row=dict(label=label,session_id=sid,revision=after['revision'],source_hash=after['source_hash'],
                    seconds=(current.frames-1)/current.fps,frames=current.frames,fps=current.fps,locks=len(spans),
                    invalid_mutations_atomic=True,timing_cues_and_upper_body_preserved=True,
                    full_window_and_anchor_preserved=not huge,maximum_upper_body_rotation_change_deg=upper,
                    changed=changed,comparison=comparison,export=exported)
                rows.append(row);await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,status='passed',seconds=row['seconds'],windows=changed['resolved_windows'])),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            for row in rows:
                sid=row['session_id'];before=read(out/'state'/(sid+'.json'))
                unpack(await client.call_tool('get_plan',dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
                after=read(out/'state'/(sid+'.json'))
                for key in ('plan','program','bake','source_hash','revision','fps'):assert before[key]==after[key]
                unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),cases=rows,restart_restored=True,
        scope='Named plant windows, explicit adjacent transitions, captured anchors, clocks/cues and recovery. Longer fades can change partial-contact body motion and floor clearance; no new artistic or native playback acceptance.'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);asyncio.run(main(p.parse_args()))
