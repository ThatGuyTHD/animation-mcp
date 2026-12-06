"""Verify exported turning/travel on the actual owned R6 and R15 Studio rigs."""
import argparse
import asyncio
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from test_sequence_alignment import SequenceAlignmentTests
from verify_joint_motion_protocol import unpack


async def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    root=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    fixture=SequenceAlignmentTests();fixture.setUp();rows=[];payload=[];receipts={}
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for label,rig_name in (('R6','r6_classic'),('R15','r15_native')):
                measured=await call('inspect_rig',studio_id=args.studio_id,model_path=['Workspace','AnimMCPQualityLab',label],
                    name='sequence_native_'+label,datamodel_type='Server')
                profile=measured['profile'];original=fixture.lib.rig(rig_name)
                assert set(profile['joints'])==set(original.joints)
                shift=K.vsub(profile['joints'][profile['root_joint']]['pivot'],original.pivot(original.root_joint))
                assert max(K.vdist(info['pivot'],K.vadd(original.pivot(j),shift)) for j,info in profile['joints'].items())<.0001
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                turn,walk=fixture.clips(rig_name);turn.rig=walk.rig=profile['name']
                result=await call('assemble_sequence',session_id=session['session_id'],name='turn_then_travel',clips=[
                    dict(plan=turn.to_dict(),transition=0),dict(plan=walk.to_dict(),transition=.2,heading_alignment='match')])
                export=await call('export_for_roblox',session_id=session['session_id'],serve=False)
                landmarks={'facing':dict(joint=profile['root_joint'],offset=[0,0,-1])}
                for name in ('arm_l','arm_r'):
                    chain=profile['chains'][name]
                    landmarks[name]=dict(joint=chain['effector'],offset=chain.get('effector_offset',[0,0,0]))
                preview=await call('preview_motion_in_studio',studio_id=args.studio_id,session_id=session['session_id'],
                    expected_revision=result['revision'],
                    model_path=['Workspace','AnimMCPQualityLab',label],observed_joints=list(profile['joints']),observed_landmarks=landmarks)
                (out/(label+'_pending.json')).write_text(json.dumps(preview,indent=2),encoding='utf-8')
                while True:
                    await asyncio.sleep(2)
                    status=await call('get_studio_motion_preview',studio_id=args.studio_id,job_id=preview['job_id'])
                    if status['status'] in ('complete','failed','cancelled'):break
                assert status['status']=='complete',status
                receipt=json.loads(Path(status['receipt']).read_text(encoding='utf-8'))
                assert not receipt['missing_markers'],receipt['missing_markers']
                payload.append(dict(label=label,profile=profile,landmarks=landmarks,
                    animation=json.loads(Path(export['files']['anim_json']).read_text(encoding='utf-8'))))
                receipts[label]=receipt
                rows.append(dict(label=label,session_id=session['session_id'],receipt=status['receipt'],export=export,
                    boundaries=result['boundaries'],markers=receipt['markers'],missing_markers=receipt['missing_markers']))
                await call('release_session_engine',session_id=session['session_id'])
                print(json.dumps(dict(label=label,status='passed')),flush=True)
    comparison=compare(payload,receipts)
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,comparison=comparison,
        scope='Native exported pose, facing landmark, translation and duplicate cue telemetry; the simple fixture is not a locomotion quality sample')
    for result in comparison.values():
        assert result['max_joint_error']<.003 and result['max_landmark_error']<.003,result
    (out/'payload.json').write_text(json.dumps(payload),encoding='utf-8')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--studio-id',required=True)
    asyncio.run(main(p.parse_args()))
