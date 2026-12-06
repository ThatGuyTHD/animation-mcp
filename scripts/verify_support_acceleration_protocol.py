"""Verify acceleration-aware support and prepare an unchanged-source native comparison."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.library import Library
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import Plan,Beat,Program
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.timeline import carry_events
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/root_continuity/protocol_r3/R6_melee_0.08'
    profile=read(source/'rig.json');lib=Library();rows=[];selected=None
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert 'added velocity and acceleration' in catalog['lock_feet'].description
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            cases=[]
            for strength in (0,.08,.16):
                plan=read(source/'plan.json');plan['foot_locks'][0]['root_smooth_seconds']=strength
                cases.append((f'R6_melee_{strength}',plan,profile))
            fast=read(source/'plan.json');fast['fps']=120
            cases.append(('R6_melee_120',fast,profile))
            faded=read(source/'plan.json');lock=faded['foot_locks'][0]
            lock.update(from_beat='anticipation',to_beat='recover',fade_in=.1,fade_out=.1)
            cases.append(('R6_faded_support',faded,profile))
            shift=build_study('weight_shift',lib.rig('r6_classic'),fps=60)
            for lock in shift.foot_locks:lock.root_adjustment='pose'
            cases.append(('R6_weight_shift',shift.to_dict(),lib.rig('r6_classic').raw))
            r15=build_study('weight_shift',lib.rig('r15_native'),fps=60)
            cases.append(('R15_vertical_support',r15.to_dict(),lib.rig('r15_native').raw))
            for label,plan,rig in cases:
                sid=(await call('create_rig_session',rig=plan['rig'],rig_profile=rig,fps=plan['fps'],engine='fallback'))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
                await call('lock_feet',session_id=sid,spans=plan['foot_locks'])
                before=await call('get_plan',session_id=sid)
                for bad in (-.1,.51,True):
                    spans=json.loads(json.dumps(plan['foot_locks']));spans[0]['root_smooth_seconds']=bad
                    rejected=await client.call_tool('lock_feet',dict(session_id=sid,spans=spans))
                    assert rejected.isError and await call('get_plan',session_id=sid)==before
                await call('solve_animation',session_id=sid)
                critique=await call('critique_motion',session_id=sid)
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                state=read(out/'state'/(sid+'.json'));folder=out/label
                for name,value in [('rig',rig),('plan',state['plan']),('program',state['program']),('bake',state['bake']),('critique',critique)]:
                    write(folder/(name+'.json'),value)
                supports=[d for d in state['bake']['diagnostics'] if d.get('source')=='foot_lock']
                assert supports and all(d['max_error']<1e-8 for d in supports)
                assert all('root_correction_motion' in d for d in supports)
                if label.startswith('R6_melee_') and plan['fps']==60:
                    baseline=read(source/'bake.json');base_program=read(source/'program.json')
                    assert state['program']['markers']==base_program['markers']
                    assert state['program']['gameplay_root']==base_program['gameplay_root']
                    for joint in ('Torso','Head','Left Arm','Right Arm'):assert state['bake']['local_quats'][joint]==baseline['local_quats'][joint]
                if label=='R6_melee_0.08':
                    selected=state
                    assert supports[0]['root_correction_motion']['peak_acceleration']<150
                    assert not any(f['gate']=='contact_root_motion' for f in critique['findings'])
                if label=='R6_melee_120':
                    assert supports[0]['root_correction_motion']['peak_acceleration']<400
                    assert any(f['gate']=='contact_root_motion' for f in critique['findings'])
                rows.append(dict(label=label,session_id=sid,revision=state['revision'],source_hash=state['source_hash'],
                    supports=supports,export=exported,invalid_changes_preserved=True))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,status='verified',revision=state['revision'])),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            for row in rows:
                sid=row['session_id'];before=read(out/'state'/(sid+'.json'))
                unpack(await client.call_tool('get_plan',dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
                after=read(out/'state'/(sid+'.json'))
                for key in ('plan','program','bake','source_hash','revision'):assert after[key]==before[key]
                unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    old=read(source/'bake.json');original=read(source/'plan.json')
    frozen=Plan(name='before_acceleration',rig=original['rig'],fps=old['fps'],intent=original['intent'],priority=original['priority'])
    for f in range(old['frames']):
        frozen.beats.append(Beat(id=f'f{f}',t=f/old['fps'],dur=0,ease='linear',root_offset=old['root_pos'][f],
            joint_quaternions={j:old['local_quats'][j][f] for j in old['joints']}))
    old_program=Program.from_dict(read(source/'program.json'));carry_events(frozen,old_program)
    frozen.gameplay_root_keys=[dict(time=f/old_program.fps,position=list(p)) for f,p in old_program.gameplay_root]
    old_contact=next(d['resolved_contact'] for d in old['diagnostics'] if d.get('source')=='foot_lock')
    new_contact=next(d['resolved_contact'] for d in selected['bake']['diagnostics'] if d.get('source')=='foot_lock')
    write(out/'native_templates.json',dict(rig_profile=profile,plans={
        'before_acceleration':dict(plan=frozen.to_dict(),contacts=[old_contact],repeat=3),
        'after_default':dict(plan=selected['plan'],contacts=[new_contact],repeat=3)}))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),cases=rows,
        restart_restored=True,scope='Public support acceleration checks, 120-FPS residual warning, contact fades, periodic R6 and R15 support, and exact cold restoration; artistic acceptance remains separate'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
