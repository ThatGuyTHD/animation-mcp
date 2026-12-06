"""Public transition search, source-window edits, native transport and sourced fitting."""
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
from animation_mcp.library import RigProfile
from animation_mcp.schemas import MarkerSpec
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_motion_matching import MotionMatchingTests
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    fixture=MotionMatchingTests();fixture.setUp();rows=[];payload=[];receipts={}
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label,rig_name in (('R6','r6_classic'),('R15','r15_native')):
                profile=fixture.lib.rig(rig_name).raw
                if args.studio_id:
                    profile=(await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                        name='phase_native_'+label,datamodel_type='Server'))['profile']
                    fixture.lib._rigs[profile['name']]=RigProfile.load(profile)
                source,target,points=fixture.fixture(profile['name'])
                source.markers=[MarkerSpec('b','VFX','pulse'),MarkerSpec('b','VFX','pulse'),MarkerSpec('z','VFX','omitted')]
                target.markers=[MarkerSpec('z','VFX','finish')]
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                sid=session['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(source.to_dict()))
                before=await call('get_plan',session_id=sid)
                found=await call('find_motion_transition',session_id=sid,incoming_plan=target.to_dict(),
                    outgoing_range=[.25,.75],incoming_range=[0,0],landmarks=points,transition=0,velocity_weight=0)
                assert await call('get_plan',session_id=sid)==before
                best=found['candidates'][0];assert best['outgoing_end_time']==.5 and best['position_rms']<1e-8
                changed=await call('assemble_sequence',session_id=sid,name='phase_selected_'+label,clips=[
                    dict(plan=source.to_dict(),transition=0,**best['outgoing_settings']),
                    dict(plan=target.to_dict(),**best['incoming_settings'])])
                assert changed['frames']==91 and changed['boundaries'][0]['omitted_markers']==[dict(frame=60,name='VFX',value='omitted')]
                current=await call('get_plan',session_id=sid)
                invalid=await client.call_tool('assemble_sequence',dict(session_id=sid,name='invalid_window',
                    clips=[dict(plan=source.to_dict(),start_time=.75,end_time=.5)]))
                assert invalid.isError and await call('get_plan',session_id=sid)==current
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                row=dict(label=label,session_id=sid,revision=current['revision'],read_only_search=True,
                    invalid_edit_preserved=True,search=found,boundaries=changed['boundaries'],export=exported)
                if args.studio_id:
                    preview=await call('preview_motion_in_studio',studio_id=args.studio_id,session_id=sid,
                        expected_revision=current['revision'],model_path=['Workspace','AnimMCPQualityLab',label],
                        observed_joints=list(profile['joints']),observed_landmarks=points)
                    (out/(label+'_pending.json')).write_text(json.dumps(preview,indent=2),encoding='utf-8')
                    while True:
                        await asyncio.sleep(2)
                        status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                        if status['status'] in ('complete','failed','cancelled'):break
                    assert status['status']=='complete',status
                    receipt=json.loads(Path(status['receipt']).read_text(encoding='utf-8'))
                    assert not receipt['missing_markers']
                    pulses=[m for m in receipt['markers'] if m['value']=='pulse']
                    assert len(pulses)==2 and all(abs(m['animation_time']-.5)<.04 for m in pulses)
                    assert not any(m['value']=='omitted' for m in receipt['markers'])
                    row['native_receipt']=status['receipt'];receipts[label]=receipt
                    payload.append(dict(label=label,profile=profile,landmarks=points,
                        animation=json.loads(Path(exported['files']['anim_json']).read_text(encoding='utf-8'))))
                rows.append(row);await call('release_session_engine',session_id=sid)
                (out/'progress.json').write_text(json.dumps(dict(cases=rows),indent=2),encoding='utf-8')
                print(json.dumps(dict(label=label,status='passed')),flush=True)

            base=root/'exports/quality_upgrade/motion_retiming/protocol_r3/velocity'
            profile=json.loads((base/'rig.json').read_text(encoding='utf-8'))
            assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest()==profile['mesh_source']['sha256']
            previous=json.loads((base/'plan.json').read_text(encoding='utf-8'))
            clips=copy.deepcopy(previous['metadata']['composition'])
            session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
            sid=session['session_id']
            await call('assemble_sequence',session_id=sid,name='source_walk',clips=[clips[0]])
            current=await call('get_plan',session_id=sid);walk=current['plan']
            points={j:dict(joint=j,weight=w) for j,w in [('foot_l',2),('foot_r',2),('ball_l',1),('ball_r',1),('hand_l',.2),('hand_r',.2)]}
            request=dict(session_id=sid,incoming_plan=clips[1]['plan'],incoming_range=[0,0],landmarks=points,transition=.1)
            found=await call('find_motion_transition',**request,outgoing_range=[80/60,160/60])
            baseline=await call('find_motion_transition',**request,outgoing_range=[160/60,160/60],top_k=1)
            assert await call('get_plan',session_id=sid)==current
            await call('release_session_engine',session_id=sid)
            best=found['candidates'][0];assert best['cost']<baseline['candidates'][0]['cost']
            variants={}
            for label in ('baseline','matched'):
                candidate=copy.deepcopy(clips)
                if label=='matched':
                    candidate[0]=dict(plan=walk,transition=0,**best['outgoing_settings'])
                    candidate[1].update(best['incoming_settings'])
                for clip in candidate:clip['root_blend']='velocity'
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                sid=session['session_id']
                changed=await call('assemble_sequence',session_id=sid,name='phase_'+label,clips=candidate)
                await call('solve_animation',session_id=sid)
                unfit=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'))
                # The earlier walk penetrated the floor; fit both comparison
                # variants on the original skin under the same requested margin.
                fitted=await call('fit_model_ground',session_id=sid,clearance=.005,smooth_seconds=.12,subsamples=2)
                await call('solve_animation',session_id=sid)
                current=await call('get_plan',session_id=sid)
                saved=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'))
                assert saved['program']['markers']==unfit['program']['markers']
                folder=out/label;folder.mkdir()
                for name,value in (('rig.json',profile),('plan.json',current['plan']),('program.json',saved['program']),
                    ('bake.json',saved['bake']),('unfitted_plan.json',unfit['plan']),('unfitted_program.json',unfit['program']),('unfitted_bake.json',unfit['bake'])):
                    (folder/name).write_text(json.dumps(value,indent=2),encoding='utf-8')
                variants[label]=dict(folder=str(folder),frames=changed['frames'],seconds=changed['seconds'],
                    boundaries=changed['boundaries'],markers=saved['program']['markers'],fit=fitted)
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,frames=changed['frames'],fit=fitted['minimum_clearance'],status='passed')),flush=True)
            assert [m for m in variants['baseline']['markers'] if m['name']=='VFX'][-1]['value']=='charge_stop'
            assert [(m['name'],m['value']) for m in variants['baseline']['markers'] if m['name']=='VFX']==[(m['name'],m['value']) for m in variants['matched']['markers'] if m['name']=='VFX']
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as client:
            await client.initialize()
            for row in rows:
                restored=unpack(await client.call_tool('get_plan',dict(session_id=row['session_id'])))
                assert restored['revision']==row['revision'] and restored['plan']['metadata']['boundaries']==row['boundaries']
                row['restart_restored']=True
    comparisons=compare(payload,receipts) if payload else {}
    assert all(r['max_joint_error']<.003 and r['max_landmark_error']<.003 for r in comparisons.values())
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,native_comparison=comparisons,
        source_asset=profile['mesh_source'],search=found,baseline_search=baseline,variants=variants,
        scope='Public read-only search, explicit source cuts, omitted cue reporting, restart, native curve transport and original-skin fitting. Lower search cost is not a foot plant, balancing step or artistic approval.')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',native=comparisons,frames={k:v['frames'] for k,v in variants.items()})),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id')
    asyncio.run(main(p.parse_args()))
