"""Exercise sparse path edits, retiming and source performance through public MCP."""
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
from animation_mcp.library import Library
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import Plan,Beat,MarkerSpec
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read,write,binding
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    cases=[];library=Library()
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert 'position_offsets' in catalog['set_object_constraints'].description
            async def call(tool,**kw):return unpack(await client.call_tool(tool,kw))
            async def saved(sid,label,stage,profile):
                await call('solve_animation',session_id=sid)
                state=read(out/'state'/(sid+'.json'))
                for key,value in [('rig',profile),*[(key,state[key]) for key in ('plan','program','bake')]]:
                    write(out/label/stage/(key+'.json'),value)
                return state
            for name in ('r6_classic','r15_native'):
                rig=library.rig(name);plan=Plan(rig=name,fps=60,
                    beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
                    markers=[MarkerSpec('z','VFX','pulse')]*2,
                    objects={'guide':dict(position=list(rig.pivot(rig.root_joint))),
                        'attached':dict(parent_joint=rig.root_joint,position=[1,0,0],quaternion=list(K.q_from_euler_deg([0,90,0])))},
                    constraints=[dict(id='body',kind='root_position',joint=rig.root_joint,target_object='guide',
                        from_beat='a',to_beat='z',max_root_adjustment=.3,tolerance=.001)])
                sid=(await call('create_rig_session',rig=name,fps=60,engine='fallback'))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(plan.to_dict()))
                baseline=await saved(sid,name,'baseline',rig.raw)
                plan.objects['guide']['position_offsets']=[dict(time=0,offset=[0,0,0]),dict(time=1,offset=[.2,0,0],ease='quad_in')]
                plan.objects['attached']['position_offsets']=[dict(time=0,offset=[0,.1,0])]
                await call('set_object_constraints',session_id=sid,objects=plan.objects,constraints=plan.constraints)
                shaped=await saved(sid,name,'shaped',rig.raw)
                assert abs(shaped['bake']['root_pos'][30][0]-.05)<1e-10
                before=await call('get_plan',session_id=sid)
                bad=copy.deepcopy(plan.objects);bad['guide']['position_offsets'][0]['time']=True
                failure=await client.call_tool('set_object_constraints',dict(session_id=sid,objects=bad,constraints=plan.constraints))
                assert failure.isError and await call('get_plan',session_id=sid)==before
                points={'body':dict(joint=rig.root_joint,offset=[0,0,0])}
                contacts={'body':dict(landmark='body',target_object='guide',tolerance=.001)}
                measured=await call('inspect_motion_landmarks',session_id=sid,landmarks=points,contacts=contacts,subsamples=2)
                assert measured['scene_contacts']['body']['within_tolerance'];write(out/name/'shaped_metrics.json',measured)
                await call('retime_animation',session_id=sid,keys=[dict(time=0,source_time=0),dict(time=2,source_time=1)])
                retimed=await saved(sid,name,'retimed',rig.raw)
                for obj in retimed['plan']['objects'].values():assert 'position_offsets' not in obj
                assert retimed['plan']['metadata']['retime_source']['objects']==plan.objects
                assert abs(ObjectTrack(retimed['plan']['objects']['guide']).sample(30,60)[0][0]-.0125)<1e-10
                await call('assemble_sequence',session_id=sid,name=name+'_displaced_sequence',object_mode='match',
                    clips=[dict(plan=shaped['plan'],repeat=2,transition=.1,heading_offset_deg=90)])
                final=await saved(sid,name,'selected',rig.raw)
                assert len(final['program']['markers'])==4 and final['bake']['frames']==115
                assert all('position_offsets' not in obj for obj in final['plan']['objects'].values())
                metrics=await call('inspect_motion_landmarks',session_id=sid,landmarks=points,contacts=contacts,subsamples=2)
                assert metrics['scene_contacts']['body']['within_tolerance']
                write(out/name/'selected_metrics.json',metrics)
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                cases.append(dict(label=name,session_id=sid,revision=final['revision'],frames=115,fps=60,
                    invalid_edit_preserved=True,retime_offset_applied_once=True,sequence_offsets_applied_once=True,
                    metrics=metrics,export=exported))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(stage='native_passed',rig=name,revision=final['revision'])),flush=True)

            label='cast';source=args.source.resolve();expected=args.expected.resolve()
            profile=read(source/'rig.json');plan=read(source/'plan.json');editing=read(args.controls.resolve())
            plan['metadata']=dict(source=binding(source/'plan.json'),provenance=plan.get('metadata',{}).get('provenance',{}))
            assert binding(Path(profile['mesh_source']['path']))['sha256']==profile['mesh_source']['sha256']
            sid=(await call('create_rig_session',rig=profile['name'],rig_profile=profile,fps=120,engine='fallback'))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            baseline=await saved(sid,label,'baseline',profile);assert baseline['bake']==read(source/'bake.json')
            objects={**plan['objects'],**editing['objects']};constraints=[*plan['constraints'],editing['constraint']]
            await call('set_object_constraints',session_id=sid,objects=objects,constraints=constraints)
            final=await saved(sid,label,'selected',profile)
            assert final['bake']==read(expected/'bake.json')
            assert final['plan']['beats']==baseline['plan']['beats'] and final['plan']['pose_layers']==baseline['plan']['pose_layers']
            assert final['bake']['root_pos']==baseline['bake']['root_pos'] and final['program']['markers']==baseline['program']['markers']
            changed=[j for j,qs in baseline['bake']['local_quats'].items() if qs!=final['bake']['local_quats'][j]]
            assert set(changed)=={'upperarm_l','lowerarm_l','hand_l'}
            before=await call('get_plan',session_id=sid)
            bad=copy.deepcopy(constraints);bad[-1]['preserve_bend']='false'
            failure=await client.call_tool('set_object_constraints',dict(session_id=sid,objects=objects,constraints=bad))
            assert failure.isError and await call('get_plan',session_id=sid)==before
            points={side:dict(joint='hand_'+side,offset=[0,0,0]) for side in ('l','r')}
            contacts={side:dict(landmark=side,target_object=target,tolerance=.002)
                for side,target in [('l','cast_path_guide'),('r','charge_support_guide')]}
            metrics=await call('inspect_motion_landmarks',session_id=sid,landmarks=points,contacts=contacts,
                start_time=3.65,end_time=5.0,subsamples=2,include_samples=True)
            assert all(row['within_tolerance'] for row in metrics['scene_contacts'].values())
            assert await call('get_plan',session_id=sid)==before
            write(out/label/'selected_metrics.json',metrics)
            exported=await call('export_for_roblox',session_id=sid,serve=False)
            cases.append(dict(label=label,session_id=sid,revision=final['revision'],frames=727,fps=120,
                source=binding(source/'plan.json'),controls=binding(args.controls.resolve()),source_asset=profile['mesh_source'],
                baseline_bake_exact=True,prototype_bake_exact=True,changed_local_channels=changed,
                original_beats_preserved=True,supporting_hand_layers_preserved=True,root_exact=True,cues_exact=True,
                invalid_edit_preserved=True,read_only_preserved=True,metrics=metrics,export=exported))
            await call('release_session_engine',session_id=sid)
            print(json.dumps(dict(stage='cast_passed',revision=final['revision'],
                errors={side:row['peak_position_error'] for side,row in metrics['scene_contacts'].items()})),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize()
            for case in cases:
                restored=unpack(await client.call_tool('get_plan',dict(session_id=case['session_id'])))
                assert restored['revision']==case['revision'] and restored['plan']==read(out/case['label']/'selected/plan.json')
                case['restart_restored']=True
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tool_count=len(catalog),cases=cases,
        scope='Fresh public path edits, native R6/R15 fixtures, sourced cast, retiming, assembly, export and restart. Offline technical evidence; no native gameplay or artistic acceptance.'))
    print(json.dumps(dict(status='passed',cases=len(cases))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('source','expected','controls','output'):p.add_argument('--'+name,type=Path,required=True)
    asyncio.run(main(p.parse_args()))
