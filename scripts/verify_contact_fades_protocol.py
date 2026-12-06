"""Verify preserved contact blends through public authoring and native templates."""
import argparse
import asyncio
import copy
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K,rigid_swing
from animation_mcp.constraints import contact_fade
from animation_mcp.geometry import world_transforms,part_bottom
from animation_mcp.library import Library,RigProfile
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import Plan,Beat,FootLock,Program
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.timeline import carry_events
from probe_melee_support import solve,metrics
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write,binding


def solve_capture(plan,rig,lib,implementation):
    captured={}
    def capture(rig,prog,contacts,local,root,original_pos,original_rot,positions,rotations):
        captured.update(contacts=copy.deepcopy(contacts),rotations=copy.deepcopy(rotations),
            local=copy.deepcopy(local),root=copy.deepcopy(root))
        return implementation(rig,prog,contacts,local,root,original_pos,original_rot,positions,rotations)
    with patch.object(rigid_swing,'fit_swing_paths',side_effect=capture):prog,bake=solve(plan,rig,lib)
    return prog,bake,captured


def measure_blend(rig,bake,captured):
    poses=[world_transforms(rig,{j:bake.local_quats[j][f] for j in rig.order},bake.root_pos[f]) for f in range(bake.frames)]
    rows={}
    for c in captured['contacts']:
        eff=rig.chains[c['chain']]['effector'];samples=[];steps=[]
        for f in range(c['start'],c['end']+1):
            if 1e-10<contact_fade(c,f,bake.fps)<1-1e-8:
                expected=captured['rotations'][f][eff]
                actual=poses[f][1][eff]
                samples.append(dict(frame=f,angle=K.q_angle_deg(actual,expected),point=K.vdist(K.qrot(actual,c['effector_offset']),K.qrot(expected,c['effector_offset'])),
                    requested_clearance=part_bottom(rig,eff,poses[f][0][eff],expected)-rig.raw['ground_y'],
                    final_clearance=part_bottom(rig,eff,poses[f][0][eff],actual)-rig.raw['ground_y']))
            if f>c['start'] and (contact_fade(c,f,bake.fps)<1 or contact_fade(c,f-1,bake.fps)<1):
                steps.append(K.q_angle_deg(poses[f][1][eff],poses[f-1][1][eff]))
        rows[c['id']]=dict(samples=samples,max_blend_angle=max((s['angle'] for s in samples),default=0),
            max_blend_point=max((s['point'] for s in samples),default=0),max_transition_step=max(steps,default=0),
            max_clear_blend_angle=max((s['angle'] for s in samples if s['requested_clearance']>=-1e-8),default=0),
            intruding_reference_frames=[s['frame'] for s in samples if s['requested_clearance']<-1e-8])
    return rows


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    origin=root/'exports/quality_upgrade/support_acceleration/protocol_r1/R6_faded_support'
    profile=read(origin/'rig.json');lib=Library();rig=RigProfile.load(profile);lib._rigs[rig.name]=rig
    historical=root/'exports/quality_upgrade/root_continuity/checkpoint_snapshots/server/animation_mcp/rigid_swing.py'
    namespace={'__name__':'animation_mcp._historical_swing','__package__':'animation_mcp'}
    exec(compile(historical.read_text(encoding='utf-8'),str(historical),'exec'),namespace)
    previous=namespace['fit_swing_paths'];current=rigid_swing.fit_swing_paths;rows=[];selected=None
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert 'acquiring/releasing contact blend' in catalog['lock_feet'].description
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            flat=Plan(rig=rig.name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
                foot_locks=[FootLock(side,'a','z',ground_y=profile['ground_y'],contact_point='support',root_adjustment='pose',
                    max_root_adjustment=.65,swing_clearance=.01,fade_in=.4,fade_out=.4) for side in ('left','right')])
            r15=build_study('weight_shift',lib.rig('r15_native'),fps=60)
            for lock in r15.foot_locks:lock.fade_in=.3;lock.fade_out=.3
            cases=[('raw_fade',read(origin/'plan.json'),rig),('grounded_fade',None,rig),('flat_fade',flat.to_dict(),rig),('r15_fade',r15.to_dict(),lib.rig('r15_native'))]
            for label,plan_json,case_rig in cases:
                sid=(await call('create_rig_session',rig=case_rig.name,rig_profile=case_rig.raw,engine='fallback',fps=60))['session_id']
                if plan_json is None:
                    authored=await call('create_motion_study',session_id=sid,kind='melee',name=label)
                    lock=copy.deepcopy(read(origin/'plan.json')['foot_locks'][0]);lock.update(from_beat='f18',to_beat='f54')
                    await call('lock_feet',session_id=sid,spans=[lock])
                else:await call('set_plan',session_id=sid,plan_json=json.dumps(plan_json))
                await call('solve_animation',session_id=sid)
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                state=read(out/'state'/(sid+'.json'));plan=Plan.from_dict(state['plan'])
                lib._rigs[case_rig.name]=case_rig
                prog,bake,captured=solve_capture(plan,case_rig,lib,current)
                assert json.loads(json.dumps(bake.to_dict()))==state['bake']
                before_program,before,before_capture=solve_capture(plan,case_rig,lib,previous)
                assert before_program.to_dict()==prog.to_dict() and before.root_pos==bake.root_pos
                for joint in ('Head',*case_rig.chains['arm_l']['joints'],*case_rig.chains['arm_r']['joints']):
                    assert before.local_quats[joint]==bake.local_quats[joint]
                comparisons={}
                for stage,clip,cap in [('before',before,before_capture),('after',bake,captured)]:
                    measured=measure_blend(case_rig,clip,cap);floor=metrics(case_rig,clip,8)
                    comparisons[stage]=dict(contacts={k:{a:b for a,b in v.items() if a!='samples'} for k,v in measured.items()},
                        floor={k:v for k,v in floor.items() if k!='samples'})
                    for key,value in [('bake',clip.to_dict()),('requested_blend',cap),('blend_metrics',measured),('floor',floor)]:
                        write(out/label/stage/(key+'.json'),value)
                for key,value in [('rig',case_rig.raw),('plan',state['plan']),('program',state['program'])]:write(out/label/(key+'.json'),value)
                if label!='r15_fade':
                    assert max(v['max_clear_blend_angle'] for v in comparisons['after']['contacts'].values())<1e-4
                    assert all(s['final_clearance']>=-1.1e-8 for v in measured.values() for s in v['samples'])
                if label=='flat_fade':
                    assert max(v['max_blend_point'] for v in comparisons['before']['contacts'].values())>.2
                    assert all(d['max_error']<1e-8 for d in bake.diagnostics)
                if label=='r15_fade':assert before.local_quats==bake.local_quats
                if label=='grounded_fade':selected=(plan,prog,before,bake,captured)
                rows.append(dict(label=label,session_id=sid,revision=state['revision'],source_hash=state['source_hash'],comparison=comparisons,export=exported))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,status='verified',comparison=comparisons)),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            for row in rows:
                sid=row['session_id'];before=read(out/'state'/(sid+'.json'))
                unpack(await client.call_tool('get_plan',dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
                after=read(out/'state'/(sid+'.json'))
                for field in ('plan','program','bake','source_hash','revision'):assert before[field]==after[field]
                unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    plan,prog,before,after,captured=selected
    frozen=Plan(name='before_fade_blend',rig=plan.rig,fps=60,intent=plan.intent,priority=plan.priority)
    for f in range(before.frames):
        frozen.beats.append(Beat(id=f'f{f}',t=f/60,dur=0,ease='linear',root_offset=before.root_pos[f],joint_quaternions={j:before.local_quats[j][f] for j in before.joints}))
    carry_events(frozen,prog);frozen.gameplay_root_keys=[dict(time=f/60,position=list(p)) for f,p in prog.gameplay_root]
    contacts=copy.deepcopy(captured['contacts'])
    for c in contacts:
        c['sample_windows']=[[c['start']+c['fade_in']*60+n*(before.frames-1),c['end']-c['fade_out']*60+n*(before.frames-1)] for n in range(3)]
    write(out/'native_templates.json',dict(rig_profile=profile,plans={
        'before_fade_blend':dict(plan=frozen.to_dict(),contacts=contacts,repeat=3),
        'after_fade_blend':dict(plan=plan.to_dict(),contacts=contacts,repeat=3)}))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),cases=rows,
        restart_restored=True,historical_component=binding(historical),
        scope='Matched old/new clearance on identical public-authored source and root motion; intermediate blends, floor checks and cold restoration. Artistic acceptance remains separate.'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True,type=Path)
    asyncio.run(main(parser.parse_args()))
