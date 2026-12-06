"""Adapt edited contact/VFX/long performances through the public MCP boundary."""
import argparse
import asyncio
import copy
from datetime import timedelta
import importlib.util
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp.library import Library, RigProfile
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Plan, Program, BakeResult, Beat, MarkerSpec
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_current_retarget import edited_fixture
from test_motion_retargeting import solve, comparison
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read, write, binding


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    previous=root/'exports/quality_upgrade/retarget_spine/validation.json';old=read(previous)
    for row in old['artifacts']:
        path=root/row['path'];assert path.stat().st_size==row['size_bytes'] and binding(path)['sha256']==row['sha256'],path
    lib=Library();cases=[];rows=[]
    for name in ('r6_classic','r15_native'):
        source=lib.rig(name);profile=copy.deepcopy(source.raw);profile['name']='adapted_'+name
        cases.append((name+'_edited',source.raw,edited_fixture(source),profile,True))
    source=lib.rig('r15_native')
    cases.append(('r15_to_r6',source.raw,edited_fixture(source),lib.rig('r6_classic').raw,False))
    same_name=copy.deepcopy(lib.rig('r6_classic').raw);same_name['name']=source.name
    cases.append(('same_name_different_rig',source.raw,edited_fixture(source),same_name,False))
    swapped=edited_fixture(source)
    swapped.beats.append(Beat('left',t=.4,dur=0,tags=['effector:LeftHand']))
    swapped.markers=[MarkerSpec('strike','Hit','1'),MarkerSpec('strike','Hit','1'),MarkerSpec('left','Hit','2')]
    cases.append(('duplicate_swapped_hits',source.raw,swapped,source.raw,False))
    sources={'recovery':'recovery_contacts/protocol_r3/fitted',
             'layered_cast':'world_layers/protocol_r1/cast/fitted',
             'long_performance':'sequence_alignment/protocol_r2/matched'}
    for label,folder in sources.items():
        directory=root/'exports/quality_upgrade'/folder
        profile=read(directory/'rig.json');plan=Plan.from_dict(read(directory/'plan.json'))
        assert binding(Path(profile['mesh_source']['path']))['sha256']==profile['mesh_source']['sha256']
        target=copy.deepcopy(profile);target['name']='adapted_'+label
        cases.append((label,profile,plan,target,True))
        if label=='layered_cast':
            for name in ('r6_classic','r15_native'):
                cases.append((label+'_'+name,profile,plan,lib.rig(name).raw,False))
    # Reproduce the old exact-bone hit bug from the immutable preceding checkpoint.
    legacy_path=previous.parent/'checkpoint_snapshots/server/animation_mcp/retarget.py'
    spec=importlib.util.spec_from_file_location('animation_mcp._current_retarget_previous',legacy_path)
    legacy=importlib.util.module_from_spec(spec);spec.loader.exec_module(legacy)
    old_plan=edited_fixture(source);program,bake=solve(old_plan,source,lib)
    old_result=legacy.retarget(old_plan,bake,source,lib.rig('r6_classic'),root_scale=1,program=program)
    old_program,_=solve(old_result,lib.rig('r6_classic'),lib)
    assert old_program.hits[0]['effector']=='RightHand'
    assert 'RightHand' not in lib.rig('r6_classic').joints and 'RightHand' not in lib.rig('r6_classic').raw['effector_chain']
    write(out/'reproduction.json',dict(previous_checkpoint=binding(previous),verified_artifacts=len(old['artifacts']),
        prior_tool_count=old['tools'],prior_current_retarget_tool=False,source_hit=program.hits[0],invalid_previous_hit=old_program.hits[0]))
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=240)) as client:
            await client.initialize();catalog={t.name:t for t in (await client.list_tools()).tools}
            assert catalog['retarget_animation'].inputSchema['properties']['object_mode']['default']=='reject'
            assert 'effector_map' in catalog['retarget_motion_asset'].inputSchema['properties']
            async def call(tool,**kw):return unpack(await client.call_tool(tool,kw))
            for label,profile,plan,target_profile,preserve in cases:
                rig=RigProfile.load(profile);target=RigProfile.load(target_profile)
                sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=plan.fps))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(plan.to_dict()))
                await call('solve_animation',session_id=sid)
                before=read(out/'state'/(sid+'.json'))
                program=Program.from_dict(before['program']);bake=BakeResult.from_dict(before['bake'])
                for invalid in (dict(rig=target.name,rig_profile=target_profile,joint_map={'Head':'missing_source'}),
                                dict(rig='wrong_profile_name',rig_profile=target_profile),
                                dict(rig=target.name,rig_profile=target_profile,effector_map={'RightHand':'missing_target'})):
                    rejected=await client.call_tool('retarget_animation',dict(invalid,session_id=sid,object_mode='bake'))
                    assert rejected.isError and read(out/'state'/(sid+'.json'))==before
                if plan.objects:
                    rejected=await client.call_tool('retarget_animation',dict(session_id=sid,rig=target.name,rig_profile=target_profile))
                    assert rejected.isError and read(out/'state'/(sid+'.json'))==before
                mapping={'LeftHand':'RightHand','RightHand':'LeftHand'} if label=='duplicate_swapped_hits' else None
                result=await call('retarget_animation',session_id=sid,rig=target.name,rig_profile=target_profile,joint_map=mapping,
                                  root_scale=1,object_mode='bake',expected_revision=before['revision'])
                await call('solve_animation',session_id=sid)
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                state=read(out/'state'/(sid+'.json'));current=Plan.from_dict(state['plan'])
                actual,after=solve(current,target,lib)
                assert json.loads(json.dumps(after.to_dict()))==state['bake']
                assert current.metadata['source_plan']==before['plan']
                assert current.metadata['retarget_source_rig']==before['rigs'][rig.name]
                assert current.metadata['retarget_source_session']=={k:before[k] for k in ('session_id','revision','source_hash')}
                assert state['rig_name']==target.name and state['revision']==before['revision']+1
                assert after.frames==bake.frames and after.fps==bake.fps and not current.objects
                assert json.loads(json.dumps(actual.pauses))==program.pauses
                assert [(m.frame,m.name,m.value) for m in actual.markers]==[(m.frame,m.name,m.value) for m in program.markers]
                if preserve:
                    measured=comparison(rig,bake,target,after)
                else:
                    character=copy.deepcopy(plan);character.objects={}
                    expected=retarget(character,bake,rig,target,root_scale=1,program=program,joint_map=mapping)
                    _,expected_bake=solve(expected,target,lib)
                    measured=comparison(target,expected_bake,target,after)
                assert measured['rotation_error_deg']<1e-5 and measured['world_position_error']<1e-8
                if label in ('r15_to_r6','same_name_different_rig'):
                    config=read(Path(exported['files']['combat_config_json']))
                    assert config['hits'][0]['effector']=='Right Arm'
                if label=='duplicate_swapped_hits':
                    config=read(Path(exported['files']['combat_config_json']))
                    assert [h['effector'] for h in config['hits']]==['LeftHand','LeftHand','RightHand']
                for name,value in [('rig',target_profile),('plan',state['plan']),('program',state['program']),('bake',state['bake']),
                                   ('source_rig',profile),('source_plan',before['plan']),('source_bake',before['bake']),('comparison',measured)]:
                    write(out/label/(name+'.json'),value)
                restored=(await call('create_rig_session',rig=rig.name,rig_profile=current.metadata['retarget_source_rig'],
                                     engine='fallback',fps=plan.fps))['session_id']
                await call('set_plan',session_id=restored,plan_json=json.dumps(current.metadata['source_plan']))
                await call('solve_animation',session_id=restored)
                assert read(out/'state'/(restored+'.json'))['bake']==before['bake']
                await call('release_session_engine',session_id=restored)
                rows.append(dict(label=label,session_id=sid,reconstruction_session=restored,source_fps=plan.fps,
                    seconds=(bake.frames-1)/bake.fps,frames=bake.frames,cues=len(program.markers),hits=actual.hits,
                    source_pose_layers=len(plan.pose_layers),source_constraints=len(plan.constraints),
                    source_objects=list(plan.objects),preserved_source=preserve,comparison=measured,
                    invalid_mutations_atomic=True,reconstructed_source_exact=True,adaptation=result['adaptation'],export=exported))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(label=label,frames=bake.frames,source_layers=len(plan.pose_layers),
                    source_constraints=len(plan.constraints),comparison=measured)),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=240)) as client:
            await client.initialize()
            for row in rows:
                for sid in (row['session_id'],row['reconstruction_session']):
                    before=read(out/'state'/(sid+'.json'))
                    unpack(await client.call_tool('get_plan',dict(session_id=sid)))
                    unpack(await client.call_tool('solve_animation',dict(session_id=sid)))
                    after=read(out/'state'/(sid+'.json'))
                    for key in ('plan','program','bake','rigs','rig_name','fps','revision','source_hash'):assert before[key]==after[key]
                    unpack(await client.call_tool('release_session_engine',dict(session_id=sid)))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tools=len(catalog),cases=rows,
        restart_restored=True,scope='Edited source retention, explicit object baking, destination hit bindings, public export and full source reconstruction. '
        'Baked contact behavior on a changed rig still needs refitting; no new artistic or native playback acceptance.'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    asyncio.run(main(parser.parse_args()))
