"""Public tempo edits, rollback isolation, restart persistence and sourced braking."""
import argparse
import asyncio
import copy
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.schemas import Plan, Beat
from test_motion_retiming import MotionRetimingTests
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    fixture=MotionRetimingTests();fixture.setUp();rows=[];native_payload=[];native_receipts={}
    keys=[dict(time=0,source_time=0,speed=1),dict(time=1,source_time=.5,speed=0),
        dict(time=1.25,source_time=.5,speed=0),dict(time=2,source_time=1,speed=0)]
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label,rig_name in (('R6','r6_classic'),('R15','r15_native')):
                plan=fixture.fixture(rig_name)
                profile=fixture.lib.rig(rig_name).raw
                if args.studio_id:
                    profile=(await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                        name='retime_native_'+label,datamodel_type='Server'))['profile']
                    plan.rig=profile['name']
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                await call('set_plan',session_id=session['session_id'],plan_json=json.dumps(plan.to_dict()))
                changed=await call('retime_animation',session_id=session['session_id'],keys=keys)
                assert changed['frames']==121
                current=await call('get_plan',session_id=session['session_id'])
                hold=Plan(rig=profile['name'],fps=60,beats=[
                    Beat('a',t=0,dur=0,joints={profile['root_joint']:[0,60,0]}),Beat('z',t=1,dur=0)])
                await call('assemble_sequence',session_id=session['session_id'],name='retimed_brake_hold',clips=[
                    dict(plan=current['plan'],transition=0),dict(plan=hold.to_dict(),transition=.2,root_blend='velocity')])
                current=await call('get_plan',session_id=session['session_id'])
                invalid=copy.deepcopy(keys);invalid[-1]['source_time']=.2
                rejected=await client.call_tool('retime_animation',dict(session_id=session['session_id'],keys=invalid))
                assert rejected.isError
                after=await call('get_plan',session_id=session['session_id']);assert after==current
                exported=await call('export_for_roblox',session_id=session['session_id'],serve=False)
                row=dict(label=label,session_id=session['session_id'],revision=current['revision'],invalid_edit_preserved=True,
                    export=exported,retiming=changed['retiming'],velocity_blend=True)
                if args.studio_id:
                    landmarks={'facing':dict(joint=profile['root_joint'],offset=[0,0,-1])}
                    preview=await call('preview_motion_in_studio',studio_id=args.studio_id,session_id=session['session_id'],
                        expected_revision=current['revision'],model_path=['Workspace','AnimMCPQualityLab',label],
                        observed_joints=list(profile['joints']),observed_landmarks=landmarks)
                    (out/(label+'_pending.json')).write_text(json.dumps(preview,indent=2),encoding='utf-8')
                    while True:
                        await asyncio.sleep(2)
                        status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                        if status['status'] in ('complete','failed','cancelled'):break
                    assert status['status']=='complete',status
                    receipt=json.loads(Path(status['receipt']).read_text(encoding='utf-8'))
                    assert not receipt['missing_markers']
                    pulses=[m for m in receipt['markers'] if m['value']=='pulse']
                    assert len(pulses)==2 and all(abs(m['animation_time']-1)<.04 for m in pulses)
                    row['native_receipt']=status['receipt']
                    native_payload.append(dict(label=label,profile=profile,landmarks=landmarks,
                        animation=json.loads(Path(exported['files']['anim_json']).read_text(encoding='utf-8'))))
                    native_receipts[label]=receipt
                rows.append(row);await call('release_session_engine',session_id=session['session_id'])
                (out/'progress.json').write_text(json.dumps(dict(cases=rows),indent=2),encoding='utf-8')
                print(json.dumps(dict(label=label,status='passed')),flush=True)
            previous=json.loads((root/'exports/quality_upgrade/sequence_alignment/protocol_r2/matched/plan.json').read_text(encoding='utf-8'))
            profile=json.loads((root/'exports/quality_upgrade/sequence_alignment/protocol_r2/matched/rig.json').read_text(encoding='utf-8'))
            assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest()==profile['mesh_source']['sha256']
            specs=copy.deepcopy(previous['metadata']['composition']);specs[0]['repeat']=2;specs[2]['repeat']=1
            # Retiming the actual travelling walk keeps gait and declared root speed coupled.
            session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
            walk=await call('assemble_sequence',session_id=session['session_id'],name='approach_walk',clips=[specs[0]])
            tempo=[dict(time=0,source_time=0,speed=1),dict(time=100/60,source_time=100/60,speed=1),
                dict(time=190/60,source_time=160/60,speed=0)]
            changed=await call('retime_animation',session_id=session['session_id'],keys=tempo)
            braked=(await call('get_plan',session_id=session['session_id']))['plan']
            await call('release_session_engine',session_id=session['session_id'])
            variants={}
            for label in ('steady','velocity','braked'):
                clips=copy.deepcopy(specs)
                if label=='braked':clips[0]=dict(plan=braked,transition=0,root_alignment='relative',heading_alignment='preserve')
                if label!='steady':
                    for clip in clips:clip['root_blend']='velocity'
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                assembled=await call('assemble_sequence',session_id=session['session_id'],name='approach_cast_'+label,clips=clips)
                await call('solve_animation',session_id=session['session_id'])
                current=await call('get_plan',session_id=session['session_id'])
                saved=json.loads((out/'state'/(session['session_id']+'.json')).read_text(encoding='utf-8'))
                folder=out/label;folder.mkdir()
                for name,value in (('plan.json',current['plan']),('program.json',saved['program']),('bake.json',saved['bake']),('rig.json',profile)):
                    (folder/name).write_text(json.dumps(value,indent=2),encoding='utf-8')
                variants[label]=dict(folder=str(folder),frames=assembled['frames'],seconds=assembled['seconds'],boundaries=assembled['boundaries'],markers=saved['program']['markers'])
                await call('release_session_engine',session_id=session['session_id'])
                print(json.dumps(dict(label=label,frames=assembled['frames'],status='passed')),flush=True)
            for label in ('velocity','braked'):
                assert [(m['name'],m['value']) for m in variants['steady']['markers']]==[(m['name'],m['value']) for m in variants[label]['markers']]
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as client:
            await client.initialize()
            for row in rows:
                restored=unpack(await client.call_tool('get_plan',dict(session_id=row['session_id'])))
                assert restored['revision']==row['revision'] and restored['plan']['metadata']['composition'][0]['plan']['metadata']['retiming']==row['retiming']
                row['restart_restored']=True
    comparisons=compare(native_payload,native_receipts) if native_payload else {}
    for row in comparisons.values():assert row['max_joint_error']<.003 and row['max_landmark_error']<.003
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,native_comparison=comparisons,
        sourced_variants=variants,tempo=tempo,source_asset=profile['mesh_source'],
        scope='Public MCP tempo edit, cue/pose/root transport and restart; temporal shaping does not establish support, balancing or artistic acceptance')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',native_comparison=comparisons,variants={k:v['frames'] for k,v in variants.items()})),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id')
    asyncio.run(main(p.parse_args()))
