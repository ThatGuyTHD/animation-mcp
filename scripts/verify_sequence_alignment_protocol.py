"""Exercise heading alignment and a sourced long performance over a fresh MCP connection."""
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
from animation_mcp.schemas import MarkerSpec, Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_sequence_alignment import SequenceAlignmentTests
from verify_joint_motion_protocol import unpack


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    rows=[];fixture=SequenceAlignmentTests();fixture.setUp()
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            for rig in ('r6_classic','r15_native'):
                turn,walk=fixture.clips(rig)
                session=await call('create_rig_session',rig=rig,engine='fallback',fps=60);sid=session['session_id']
                clips=[dict(plan=turn.to_dict(),transition=0),dict(plan=walk.to_dict(),transition=.2,heading_alignment='match')]
                assembled=await call('assemble_sequence',session_id=sid,name='turn_then_travel',clips=clips,expected_revision=session['revision'])
                current=await call('get_plan',session_id=sid)
                invalid=copy.deepcopy(clips)
                # Use a JSON-safe invalid type to verify the actual MCP edit boundary.
                invalid[1]['heading_offset_deg']='ninety'
                rejected=await client.call_tool('assemble_sequence',dict(session_id=sid,name='invalid',clips=invalid))
                assert rejected.isError
                after=await call('get_plan',session_id=sid)
                assert after['revision']==current['revision'] and after['plan']==current['plan']
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                saved=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'));bake=saved['bake']
                root_joint=fixture.lib.rig(rig).root_joint
                assert K.q_angle_deg(bake['local_quats'][root_joint][-1],K.q_from_euler_deg([0,90,0]))<1e-5
                assert K.vdist(bake['root_pos'][-1],[-2,0,0])<1e-8
                assert len(saved['program']['markers'])==3
                rows.append(dict(rig=rig,session_id=sid,revision=current['revision'],boundaries=assembled['boundaries'],export=exported,
                    invalid_edit_preserved=True,final_root=bake['root_pos'][-1]))
                await call('release_session_engine',session_id=sid)
            source_root=root/'exports/quality_upgrade/sourced/r2/quaternius_mannequin'
            data=json.loads((root/'exports/.jobs/fa709aca21354da786c34611a8541951/result.json').read_text(encoding='utf-8'))
            profile=data['rig'];mesh=profile['mesh_source'];asset=Path(mesh['path'])
            assert hashlib.sha256(asset.read_bytes()).hexdigest()==mesh['sha256']
            actions=['Walk_Loop','Spell_Simple_Enter','Spell_Simple_Idle_Loop','Spell_Simple_Shoot','Spell_Simple_Exit']
            clips=[];provenance=[]
            for index,action in enumerate(actions):
                path=source_root/action/'plan.json';plan=Plan.from_dict(json.loads(path.read_text(encoding='utf-8')))
                if action=='Walk_Loop':
                    # Source stance-foot travel suggests about 2.9 studs/s.
                    # This is a declared locomotion speed for the example, not
                    # an automatic gait fit or new source animation geometry.
                    for beat in plan.beats:beat.root_offset[2]-=2.9*beat.t
                    plan.gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=plan.beats[-1].t,position=[0,0,-2.9*plan.beats[-1].t])]
                    for f,foot in ((0,'left'),(40,'right')):plan.markers.append(MarkerSpec('f'+str(f),'Footstep',foot))
                elif action=='Spell_Simple_Enter':plan.markers.append(MarkerSpec(plan.beats[0].id,'VFX','charge_start'))
                elif action=='Spell_Simple_Shoot':
                    plan.markers.extend([MarkerSpec(plan.beats[0].id,'VFX','release'),MarkerSpec(plan.beats[0].id,'VFX','release')])
                elif action=='Spell_Simple_Exit':plan.markers.append(MarkerSpec(plan.beats[-1].id,'VFX','charge_stop'))
                clips.append(dict(plan=plan.to_dict(),repeat=3 if index==0 else 8 if index==2 else 1,
                    transition=0 if index in (0,2) else .1,heading_alignment='match',heading_offset_deg=90 if index==0 else 0))
                # The 90 degree stage orientation is applied only on the first
                # clip; repeated walks must keep it instead of turning each lap.
                if index==0:clips[0]['heading_alignment']='preserve'
                provenance.append(dict(action=action,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
            variants={}
            for label in ('preserve','matched'):
                session=await call('create_rig_session',rig=profile['name'],rig_profile=profile,engine='fallback',fps=60)
                variant=copy.deepcopy(clips)
                if label=='preserve':
                    for clip in variant:clip['heading_alignment']='preserve'
                assembled=await call('assemble_sequence',session_id=session['session_id'],name='approach_charge_release_'+label,clips=variant)
                await call('solve_animation',session_id=session['session_id'])
                current=await call('get_plan',session_id=session['session_id'])
                saved=json.loads((out/'state'/(session['session_id']+'.json')).read_text(encoding='utf-8'))
                folder=out/label;folder.mkdir()
                for name,value in (('plan.json',current['plan']),('program.json',saved['program']),('bake.json',saved['bake']),('rig.json',profile)):
                    (folder/name).write_text(json.dumps(value,indent=2),encoding='utf-8')
                assert assembled['seconds']>20
                variants[label]=dict(session_id=session['session_id'],frames=assembled['frames'],seconds=assembled['seconds'],
                    boundaries=assembled['boundaries'],markers=saved['program']['markers'],folder=str(folder))
                await call('release_session_engine',session_id=session['session_id'])
            assert variants['preserve']['markers']==variants['matched']['markers']
            assert sum(m['value']=='release' for m in variants['matched']['markers'])==2
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as client:
            await client.initialize()
            for row in rows:
                result=unpack(await client.call_tool('get_plan',dict(session_id=row['session_id'])))
                assert result['revision']==row['revision'];row['restart_restored']=True
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,cases=rows,long_performance=variants,
        source_asset=mesh,source_actions=provenance,
        scope='MCP assembly/edit/export/restart and sourced long-timeline checks; source adaptation and transition contacts need visual and native review')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',cases=len(rows),long_frames=variants['matched']['frames'],long_seconds=variants['matched']['seconds'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);asyncio.run(main(p.parse_args()))
