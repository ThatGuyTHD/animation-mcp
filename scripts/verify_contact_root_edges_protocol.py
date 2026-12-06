"""Exercise fade-boundary root fitting and unchanged broad motion workflows."""
import argparse
import asyncio
import copy
from contextlib import ExitStack
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import foot_contacts,rigid_support,trajectory_fairing
from animation_mcp import kinematics as K
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan,Beat,FootLock
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.timeline import carry_events
from probe_contact_root_edges import measure
from probe_melee_support import solve
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write,binding


def load_historical(root):
    modules={}
    for name in ('foot_contacts','rigid_support','trajectory_fairing'):
        path=root/'exports/quality_upgrade/contact_root_edges/baseline_source/server/animation_mcp'/f'{name}.py'
        namespace={'__name__':f'animation_mcp._old_{name}','__package__':'animation_mcp'}
        exec(compile(path.read_text(encoding='utf-8'),str(path),'exec'),namespace)
        modules[name]=namespace
    return modules


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/contact_fades/protocol_r3'
    lib=Library();cases=[];historical=load_historical(root)
    for kind,fps,fade,smooth in [('raw_fade',60,.1,.08),('grounded_fade',30,.1,.08),
            ('grounded_fade',60,.1,.08),('grounded_fade',120,.1,.08),
            ('grounded_fade',60,.2,.08),('grounded_fade',60,.3,.08),('grounded_fade',60,.1,.16)]:
        profile=read(source/kind/'rig.json');plan=Plan.from_dict(read(source/kind/'plan.json'));plan.fps=fps
        for lock in plan.foot_locks:lock.fade_in=lock.fade_out=fade;lock.root_smooth_seconds=smooth
        cases.append((f'{kind}_{fps}_{fade}_{smooth}',profile,plan,True))
    for kind in ('flat_fade','r15_fade'):
        cases.append((kind,read(source/kind/'rig.json'),Plan.from_dict(read(source/kind/'plan.json')),True))
    profile=read(source/'grounded_fade/rig.json')
    loop=Plan(name='faded_loop',rig=profile['name'],fps=60,loop=True,beats=[Beat('a',t=0,dur=0),
        Beat('middle',t=.5,dur=0,root_offset=[0,.12,0]),Beat('z',t=1,dur=0,root_offset=[0,0,0])],
        foot_locks=[FootLock('left','a','z',ground_y=profile['ground_y'],contact_point='support',
            root_adjustment='pose',max_root_adjustment=.4,fade_in=.2,fade_out=.2)])
    cases.append(('faded_loop',profile,loop,True))
    wide=root/'exports/quality_upgrade/contact_export/protocol_r1'
    for folder in sorted(wide.glob('*/plan.json')):
        cases.append((folder.parent.name,read(folder.parent/'rig.json'),Plan.from_dict(read(folder)),False))
    rows=[];selected=None
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert 'fixed zero-strength endpoints' in catalog['lock_feet'].description
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            for label,profile,plan,has_contacts in cases:
                rig=RigProfile.load(profile);lib._rigs[rig.name]=rig
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=plan.fps))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(plan.to_dict()))
                await call('solve_animation',session_id=sid)
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                state=read(out/'state'/(sid+'.json'))
                prog,after=solve(plan,rig,lib)
                assert json.loads(json.dumps(after.to_dict()))==state['bake']
                with ExitStack() as stack:
                    for module,name in [(foot_contacts,'adjust_rigid_root'),(rigid_support,'fair_rigid_translations'),
                            (trajectory_fairing,'fair_projected_vectors')]:
                        stack.enter_context(patch.object(module,name,historical[module.__name__.split('.')[-1]][name]))
                    before_program,before=solve(plan,rig,lib)
                assert before_program.to_dict()==prog.to_dict()
                for joint in ('Head',*rig.chains['arm_l']['joints'],*rig.chains['arm_r']['joints'],rig.root_joint):
                    assert before.local_quats[joint]==after.local_quats[joint]
                assert before.root_pos[0]==after.root_pos[0] and before.root_pos[-1]==after.root_pos[-1]
                comparison={}
                if has_contacts:
                    unlocked=copy.deepcopy(plan);unlocked.foot_locks=[];_,original=solve(unlocked,rig,lib)
                    for stage,bake in [('before',before),('after',after)]:
                        comparison[stage]=measure(rig,prog,bake,original)
                        assert max(v['baked_error'] for v in comparison[stage]['plants'])<1e-7
                    if label.startswith(('raw_fade','grounded_fade')):
                        assert comparison['after']['motion']['peak_acceleration']<comparison['before']['motion']['peak_acceleration']
                        span=prog.locks[0]
                        assert comparison['after']['maximum_adjustment']<=span.max_root_adjustment+1e-8
                        for f in range(after.frames):
                            if f<=span.start or f>=span.end:assert after.root_pos[f]==original.root_pos[f]
                    if label in ('flat_fade','r15_fade'):
                        assert before.root_pos==after.root_pos and before.local_quats==after.local_quats
                    if label=='faded_loop':assert K.vdist(after.root_pos[0],after.root_pos[-1])<1e-12
                else:
                    assert before.root_pos==after.root_pos and before.local_quats==after.local_quats
                    comparison=dict(authored_root_rotations_and_events_exact=True,frames=after.frames,
                        duration=(after.frames-1)/after.fps,markers=len(prog.markers))
                for name,value in [('rig',profile),('plan',state['plan']),('program',state['program']),
                        ('before_bake',before.to_dict()),('after_bake',after.to_dict()),('comparison',comparison)]:
                    write(out/label/(name+'.json'),value)
                rows.append(dict(label=label,session_id=sid,revision=state['revision'],source_hash=state['source_hash'],
                    contact_case=has_contacts,comparison=comparison,export=exported))
                if label=='grounded_fade_60_0.1_0.08':selected=(profile,plan,prog,before,after)
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,comparison=comparison)),flush=True)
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
    profile,plan,prog,before,after=selected
    frozen=Plan(name='before_root_edges',rig=plan.rig,fps=60,intent=plan.intent,priority=plan.priority)
    for f in range(before.frames):
        frozen.beats.append(Beat(id=f'f{f}',t=f/60,dur=0,ease='linear',root_offset=before.root_pos[f],
            joint_quaternions={j:before.local_quats[j][f] for j in before.joints}))
    carry_events(frozen,prog);frozen.gameplay_root_keys=[dict(time=f/60,position=list(p)) for f,p in prog.gameplay_root]
    contacts=[copy.deepcopy(d['resolved_contact']) for d in after.diagnostics if d.get('source')=='foot_lock']
    for c in contacts:
        c['sample_windows']=[[c['start']+c['fade_in']*60+n*(before.frames-1),
            c['end']-c['fade_out']*60+n*(before.frames-1)] for n in range(3)]
    write(out/'native_templates.json',dict(rig_profile=profile,plans={
        'before_root_edges':dict(plan=frozen.to_dict(),contacts=contacts,repeat=3),
        'after_root_edges':dict(plan=plan.to_dict(),contacts=contacts,repeat=3)}))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),
        cases=rows,restart_restored=True,historical_source=binding(root/'exports/quality_upgrade/contact_root_edges/baseline_source/binding.json'),
        scope='Identical-source comparisons through public MCP, cold restoration, contact motion and broad authored sequence preservation. No artistic acceptance.'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
