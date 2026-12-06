"""Public post-blend metrics, native point transport and original-skin comparisons."""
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
from animation_mcp.foot_contacts import sole_geometry
from animation_mcp.library import RigProfile
from animation_mcp.schemas import MarkerSpec
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_motion_metrics import MotionMetricsTests
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    fixture=MotionMetricsTests();fixture.setUp();rows=[];payload=[];receipts={}
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label,rig_name in (('R6','r6_classic'),('R15','r15_native')):
                profile=fixture.lib.rig(rig_name).raw
                if args.studio_id:
                    profile=(await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                        name='blend_metric_native_'+label,datamodel_type='Server'))['profile']
                    fixture.lib._rigs[profile['name']]=RigProfile.load(profile)
                source,target,_=fixture.pair(profile['name']);rig=fixture.lib.rig(profile['name'])
                chain=rig.chains['arm_l'];offset,_=sole_geometry(rig,chain)
                points={'hand_tip':dict(joint=chain['effector'],offset=list(offset))}
                source.markers=[MarkerSpec('z','VFX','pulse'),MarkerSpec('z','VFX','pulse')]
                target.markers=[MarkerSpec('z','VFX','finish')]
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                sid=session['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(source.to_dict()))
                before=await call('get_plan',session_id=sid)
                candidates=[dict(label='short',incoming_settings=dict(transition=.1)),
                    dict(label='long',incoming_settings=dict(transition=.3)),
                    dict(label='invalid',outgoing_settings=dict(end_time=-1))]
                evaluated=await call('evaluate_motion_transitions',session_id=sid,incoming_plan=target.to_dict(),
                    candidates=candidates,landmarks=points,subsamples=2)
                assert evaluated['evaluated_count']==2 and not evaluated['all_evaluated']
                a,b=evaluated['candidates'][:2]
                assert b['metrics']['aggregate']['peak_acceleration']<a['metrics']['aggregate']['peak_acceleration']*.3
                assert await call('get_plan',session_id=sid)==before
                changed=await call('assemble_sequence',session_id=sid,name='blend_measured_'+label,clips=[
                    dict(plan=source.to_dict(),transition=0),dict(plan=target.to_dict(),transition=.3)])
                assert changed['frames']==103
                current=await call('get_plan',session_id=sid)
                measured=await call('inspect_motion_landmarks',session_id=sid,landmarks=points,
                    start_time=b['metrics']['start_time'],end_time=b['metrics']['end_time'],subsamples=2,include_samples=True)
                assert abs(measured['aggregate']['peak_acceleration']-b['metrics']['aggregate']['peak_acceleration'])<1e-8
                assert await call('get_plan',session_id=sid)==current
                invalid=await client.call_tool('inspect_motion_landmarks',dict(session_id=sid,landmarks=points,subsamples=0))
                assert invalid.isError and await call('get_plan',session_id=sid)==current
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                row=dict(label=label,session_id=sid,revision=current['revision'],read_only_checks=True,
                    invalid_edit_preserved=True,evaluation=evaluated,measurement=measured,export=exported)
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
                    assert len(pulses)==2 and all(abs(m['animation_time']-1)<.04 for m in pulses)
                    row['native_receipt']=status['receipt'];receipts[label]=receipt
                    payload.append(dict(label=label,profile=profile,landmarks=points,
                        animation=json.loads(Path(exported['files']['anim_json']).read_text(encoding='utf-8'))))
                rows.append(row);await call('release_session_engine',session_id=sid)
                (out/'progress.json').write_text(json.dumps(dict(cases=rows),indent=2),encoding='utf-8')
                print(json.dumps(dict(label=label,status='passed')),flush=True)

            base=root/'exports/quality_upgrade/phase_selection/protocol_r1/baseline'
            profile=json.loads((base/'rig.json').read_text(encoding='utf-8'))
            assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest()==profile['mesh_source']['sha256']
            previous=json.loads((base/'unfitted_plan.json').read_text(encoding='utf-8'))
            clips=copy.deepcopy(previous['metadata']['composition'])
            session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
            sid=session['session_id']
            await call('assemble_sequence',session_id=sid,name='source_walk',clips=[clips[0]])
            before=await call('get_plan',session_id=sid)
            points={j:dict(joint=j,weight=w) for j,w in [('foot_l',2),('foot_r',2),('ball_l',1),('ball_r',1)]}
            candidates=[dict(label=label,outgoing_settings=dict(end_time=160/60),incoming_settings=dict(
                transition=duration,heading_alignment='match',root_blend='velocity')) for label,duration in [('baseline',.1),('medium',.2),('long',.3)]]
            evaluated=await call('evaluate_motion_transitions',session_id=sid,incoming_plan=clips[1]['plan'],
                candidates=candidates,landmarks=points,subsamples=2)
            assert evaluated['all_evaluated'] and evaluated['evaluated_count']==3
            assert await call('get_plan',session_id=sid)==before
            await call('release_session_engine',session_id=sid)
            variants={}
            for item in evaluated['candidates']:
                label=item['label'];candidate=copy.deepcopy(clips);candidate[1].update(item['incoming_settings'])
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                sid=session['session_id']
                changed=await call('assemble_sequence',session_id=sid,name='blended_'+label,clips=candidate)
                await call('solve_animation',session_id=sid)
                unfit=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'))
                fitted=await call('fit_model_ground',session_id=sid,clearance=.005,smooth_seconds=.12,subsamples=2)
                await call('solve_animation',session_id=sid)
                current=await call('get_plan',session_id=sid)
                measured=await call('inspect_motion_landmarks',session_id=sid,landmarks=points,
                    start_time=item['metrics']['start_time'],end_time=item['metrics']['end_time'],subsamples=2)
                saved=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'))
                assert saved['program']['markers']==unfit['program']['markers']
                folder=out/label;folder.mkdir()
                for name,value in (('rig.json',profile),('plan.json',current['plan']),('program.json',saved['program']),
                    ('bake.json',saved['bake']),('unfitted_plan.json',unfit['plan']),('unfitted_program.json',unfit['program']),('unfitted_bake.json',unfit['bake'])):
                    (folder/name).write_text(json.dumps(value,indent=2),encoding='utf-8')
                variants[label]=dict(folder=str(folder),frames=changed['frames'],seconds=changed['seconds'],boundaries=changed['boundaries'],
                    markers=saved['program']['markers'],fit=fitted,fitted_metrics=measured)
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,frames=changed['frames'],fit=fitted['minimum_clearance'],status='passed')),flush=True)
            cues=lambda row:[(m['name'],m['value']) for m in row['markers']]
            assert cues(variants['baseline'])==cues(variants['medium'])==cues(variants['long'])
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as client:
            await client.initialize()
            for row in rows:
                restored=unpack(await client.call_tool('get_plan',dict(session_id=row['session_id'])))
                assert restored['revision']==row['revision'] and restored['plan']['metadata']['composition'][1]['transition']==.3
                row['restart_restored']=True
    comparisons=compare(payload,receipts) if payload else {}
    assert all(r['max_joint_error']<.003 and r['max_landmark_error']<.003 for r in comparisons.values())
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,native_comparison=comparisons,
        source_asset=profile['mesh_source'],evaluation=evaluated,variants=variants,
        scope='Read-only actual-blend evaluation and point inspection, partial invalid rows, source-cache reuse, restart, native point transport and original-skin fitting. Metrics do not confer artistic acceptance.')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',native=comparisons,frames={k:v['frames'] for k,v in variants.items()})),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id')
    asyncio.run(main(p.parse_args()))
