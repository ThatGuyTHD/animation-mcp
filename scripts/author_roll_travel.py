"""Author world-space evasion over an unchanged sourced performance via public MCP."""
import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import sys
from datetime import timedelta

from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_root_travel_clock import RootTravelClockTests
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read,write,binding


def controls(rig,bake):
    frame=456;direction=K.qrot(bake['local_quats'][rig['root_joint']][frame],(0,0,-1))
    direction=K.vnorm((direction[0],0,direction[2]));distance=5.75
    return dict(intent='Move the airborne roll forward and arrive before foot landing; retain original rotations, vertical performance and cue timing.',
        reference_frame=frame,direction=list(direction),distance=distance,
        travel=dict(kind='drift',from_beat='f470',to_beat='f552',vector=list(K.vscale(direction,distance)),ease='sine_in_out',mode='both'),
        source_surface_evidence='combat_phrase/protocol_r2/combat/selected/plan.json metadata.surface_ground_fit.after: all skin above 0.08 at frame 470; low foot surfaces return near the floor at frame 554.',
        runtime_contract='Visual root and gameplay sidecar contain the same authored travel. Runtime integration must consume travel once; no body-mover is authored here.')


def export_error(exported,program):
    cfg=read(Path(exported['files']['combat_config_json']));rows=cfg['rootMotion']['samples'];expected=program['gameplay_root']
    assert len(rows)==len(expected)
    maximum=0.
    for row,(f,p) in zip(rows,expected):
        assert abs(row['time']-f/program['fps'])<5.1e-9
        maximum=max(maximum,K.vdist(row['offset'],p))
    assert maximum<1e-8
    return dict(samples=len(rows),maximum_serialized_position_error=maximum)


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=args.source.resolve();cases=[]
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize();catalog=(await client.list_tools()).tools;assert len(catalog)==78
            assert 'canonical world' in next(t for t in catalog if t.name=='set_root_motion').description
            async def call(tool,**kw):return unpack(await client.call_tool(tool,kw))
            async def saved(sid,label,variant,rig):
                await call('solve_animation',session_id=sid);state=read(out/'state'/(sid+'.json'))
                for key,value in [('rig',rig),*[(k,state[k]) for k in ('plan','program','bake')]]:write(out/label/variant/(key+'.json'),value)
                return state
            fixture=RootTravelClockTests();fixture.setUp()
            for name in ('r6_classic','r15_native'):
                p=fixture.source(name);p.beats[1].t=31/60
                from animation_mcp.schemas import HitPause
                p.hit_pauses=[HitPause('hit',2,0)];rig=fixture.lib.rig(name).raw
                sid=(await call('create_rig_session',rig=name,engine='fallback',fps=60))['session_id']
                await call('set_plan',session_id=sid,plan_json=json.dumps(p.to_dict()))
                await saved(sid,name,'baseline',rig)
                await call('set_root_motion',session_id=sid,kind='step',from_beat='a',to_beat='z',vector=[0,0,-6],ease='linear',mode='both')
                final=await saved(sid,name,'selected',rig);positions=final['bake']['root_pos'];g=dict(final['program']['gameplay_root'])
                assert positions[31]==positions[32]==positions[33] and g[31]==g[32]==g[33]
                assert positions[-1]==[0,0,-6] and final['bake']['frames']==63
                before=await call('get_plan',session_id=sid)
                bad=await client.call_tool('set_root_motion',dict(session_id=sid,kind='drift',from_beat='missing',to_beat='z',vector=[0,0,-1]))
                assert bad.isError and await call('get_plan',session_id=sid)==before
                exported=await call('export_for_roblox',session_id=sid,serve=False)
                precision=export_error(exported,final['program'])
                cases.append(dict(label=name,session_id=sid,revision=final['revision'],frames=63,fps=60,export=exported,
                    export_precision=precision,invalid_edit_preserved=True,visual_and_gameplay_pause_travel=0))
                await call('release_session_engine',session_id=sid)
                print(json.dumps(dict(stage='native_pause_and_export_passed',rig=name,**precision)),flush=True)
            rig=read(source/'rig.json');original=read(source/'plan.json');source_bake=read(source/'bake.json')
            # Preserve large upstream compositions once by exact file binding.
            original['metadata']=dict(source=binding(source/'plan.json'),provenance=rig.get('provenance',{}))
            sid=(await call('create_rig_session',rig=rig['name'],rig_profile=rig,engine='fallback',fps=120))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(original))
            baseline=await saved(sid,'combat','baseline',rig);assert baseline['bake']==source_bake
            editing=read(args.controls.resolve()) if args.controls else controls(rig,source_bake);write(out/'controls.json',editing)
            await call('set_root_motion',session_id=sid,**editing['travel'])
            authored=await saved(sid,'combat','authored',rig);a=authored['bake'];b=baseline['bake']
            assert a['local_quats']==b['local_quats'] and authored['program']['markers']==baseline['program']['markers']
            assert all(x[1]==y[1] for x,y in zip(a['root_pos'],b['root_pos']))
            assert authored['plan']['beats']==baseline['plan']['beats']
            max_error=max(K.vdist(K.vsub(a['root_pos'][f],b['root_pos'][f]),delta) for f,delta in authored['program']['gameplay_root'])
            assert max_error<1e-10
            expected=editing['travel']['vector']
            assert all(a['root_pos'][f]==b['root_pos'][f] for f in range(471))
            after=max(K.vdist(K.vsub(a['world_pos'][j][f],b['world_pos'][j][f]),expected)
                for j in a['world_pos'] for f in range(552,961))
            assert after<1e-10
            exported=await call('export_for_roblox',session_id=sid,serve=False);precision=export_error(exported,authored['program'])
            cases.append(dict(label='combat',session_id=sid,revision=authored['revision'],frames=961,fps=120,
                source=binding(source/'plan.json'),source_asset=rig['mesh_source'],source_bake_exact=True,export=exported,
                export_precision=precision,travel_distance=editing['distance'],maximum_visual_gameplay_difference=max_error,
                maximum_after_landing_translation_error=after,root_heights_exact=True,joint_rotations_exact=True,cues_exact=True))
            await call('release_session_engine',session_id=sid)
            print(json.dumps(dict(stage='travel_authored',distance=editing['distance'],max_error=max_error,after_landing_error=after)),flush=True)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize()
            for case in cases:
                current=unpack(await client.call_tool('get_plan',dict(session_id=case['session_id'])))
                folder='authored' if case['label']=='combat' else 'selected'
                assert current['revision']==case['revision'] and current['plan']==read(out/case['label']/folder/'plan.json')
                case['restart_restored']=True
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,tool_count=len(catalog),cases=cases,
        scope='Fresh public MCP, actual root displacement, paused native R6/R15 fixtures, source-pose preservation, full gameplay sample export and restart. No native gameplay or artistic acceptance.'))
    print(json.dumps(dict(status='passed',cases=len(cases))),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--controls',type=Path);asyncio.run(main(p.parse_args()))
