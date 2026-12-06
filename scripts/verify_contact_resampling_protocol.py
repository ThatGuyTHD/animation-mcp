"""Public contact resampling, export and cold restoration on varied source motion."""
import argparse
import asyncio
import copy
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from probe_melee_support import solve
from probe_contact_root_edges import measure
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read, write


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/contact_fades/protocol_r3';cases=[];rows=[]
    for kind,source_fps,fps in [('grounded_fade',30,60),('grounded_fade',30,120),('raw_fade',30,120),('r15_fade',60,120)]:
        plan=Plan.from_dict(read(source/kind/'plan.json'));plan.fps=source_fps
        cases.append((f'{kind}_{source_fps}_to_{fps}',read(source/kind/'rig.json'),plan,fps))
    for folder in sorted((root/'exports/quality_upgrade/contact_export/protocol_r1').glob('*/plan.json')):
        plan=Plan.from_dict(read(folder));cases.append((folder.parent.name,read(folder.parent/'rig.json'),plan,plan.fps*2))
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    native=None
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert 'fps' in catalog['resample_animation'].inputSchema['properties']
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            for label,profile,plan,fps in cases:
                rig=RigProfile.load(profile);lib=Library();lib._rigs[rig.name]=rig
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=plan.fps))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(plan.to_dict()))
                await call('solve_animation',session_id=sid)
                old_review=await call('critique_motion',session_id=sid)
                previous=read(out/'state'/(sid+'.json'))
                invalid=await client.call_tool('resample_animation',dict(session_id=sid,fps=plan.fps+1))
                assert invalid.isError and read(out/'state'/(sid+'.json'))==previous
                changed=await call('resample_animation',session_id=sid,fps=fps,expected_revision=previous['revision'])
                await call('solve_animation',session_id=sid)
                new_review=await call('critique_motion',session_id=sid)
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                state=read(out/'state'/(sid+'.json'));result=Plan.from_dict(state['plan'])
                program,before=solve(plan,rig,lib);after_program,after=solve(result,rig,lib)
                assert json.loads(json.dumps(after.to_dict()))==state['bake']
                ratio=fps//plan.fps
                assert after.frames==(before.frames-1)*ratio+1
                assert [(m.frame,m.name,m.value) for m in after_program.markers]==[(m.frame*ratio,m.name,m.value) for m in program.markers]
                assert after_program.pauses==[(a*ratio,b*ratio) for a,b in program.pauses]
                assert [(h['frame'],h['effector'],h['index']) for h in after_program.hits]==[(h['frame']*ratio,h['effector'],h['index']) for h in program.hits]
                assert state['fps']==fps and state['revision']==previous['revision']+1
                assert result.metadata['resampling_source']==previous['plan']
                assert result.objects==program.objects
                if program.gameplay_root:
                    game=dict(after_program.gameplay_root)
                    assert max(K.vdist(p,game[f*ratio]) for f,p in program.gameplay_root)<1e-8
                contact_case=bool(program.locks or program.constraints);comparison={}
                if program.locks:
                    for stage,source_plan,p,b in [('before',plan,program,before),('after',result,after_program,after)]:
                        unlocked=copy.deepcopy(source_plan);unlocked.foot_locks=[]
                        _,base=solve(unlocked,rig,lib);comparison[stage]=measure(rig,p,b,base)
                    for first,second in zip(comparison['before']['plants'],comparison['after']['plants']):
                        assert second['baked_error']<1e-7
                        if label.startswith(('grounded','raw')):assert second['sampled_full_plant_error']<first['sampled_full_plant_error']
                    old=[d['resolved_contact'] for d in before.diagnostics if d.get('source')=='foot_lock']
                    new=[d['resolved_contact'] for d in after.diagnostics if d.get('source')=='foot_lock']
                    assert all(K.vdist(a['offset'],b['offset'])<1e-12 and K.vdist(a['effector_offset'],b['effector_offset'])<1e-12 for a,b in zip(old,new))
                else:
                    rotation=max(K.q_angle_deg(q,after.local_quats[j][f*ratio]) for j,qs in before.local_quats.items() for f,q in enumerate(qs))
                    position=max(K.vdist(p,after.root_pos[f*ratio]) for f,p in enumerate(before.root_pos))
                    assert rotation<1e-5 and position<1e-8
                    comparison=dict(source_rotation_error_deg=rotation,source_root_error=position,
                        duration=(after.frames-1)/fps,frames=after.frames,markers=len(after_program.markers))
                for name,value in [('rig',profile),('before_plan',previous['plan']),('after_plan',state['plan']),
                        ('before_program',previous['program']),('after_program',state['program']),
                        ('before_bake',previous['bake']),('after_bake',state['bake']),('before_review',old_review),
                        ('after_review',new_review),('comparison',comparison)]:write(out/label/(name+'.json'),value)
                rows.append(dict(label=label,session_id=sid,revision=state['revision'],source_hash=state['source_hash'],
                    source_fps=plan.fps,fps=fps,contact_case=contact_case,comparison=comparison,export=exported,
                    invalid_rate_atomic=True,timing_preserved=True))
                if label=='grounded_fade_30_to_120':
                    native=dict(rig_profile=profile,plans={
                        'before_30':dict(plan=plan.to_dict(),contacts=old,repeat=8),
                        'after_120':dict(plan=result.to_dict(),contacts=new,repeat=8)})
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
                for key in ('plan','program','bake','fps','revision','source_hash'):assert before[key]==after[key]
                unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    write(out/'native_templates.json',native)
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),
        cases=rows,restart_restored=True,scope='Exact timing, public mutations/exports/restoration and numerical contact comparison; no artistic acceptance.'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
