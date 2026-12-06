"""Fit a sourced lying performance with measured back and forearm support."""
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
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as f: json.dump(data, f, indent=2, allow_nan=False)


async def main(args):
    root = Path(__file__).resolve().parents[1]; out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    source = root / 'exports/quality_upgrade/aiming/protocol_r3/lying/aimed'
    profile = read(source/'rig.json'); rig = RigProfile.load(profile); source_plan = read(source/'plan.json')
    old = read(source/'bake.json'); plan = copy.deepcopy(source_plan)
    asset = profile['mesh_source']; assert hashlib.sha256(Path(asset['path']).read_bytes()).hexdigest() == asset['sha256']
    controls = dict(body_start=4., body_fade=.5, hand_start=3.8, hand_fade=.2, clearance=.01,
        max_adjustment=.1, tolerance=.002, iterations=8, subsamples=2,
        body_joint='spine_03', body_region=['spine_02', 'spine_03'],
        scope='Measured back support during the late settle; hands retain clearance while the body shifts. Not balance or acting acceptance.')
    if args.controls:
        controls.update(read(args.controls))
    write(out/'controls.json', controls)
    params = StdioServerParameters(command=sys.executable, args=['-m','animation_mcp.server'], cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=600)) as client:
            await client.initialize()
            async def call(tool_name,**kw): return unpack(await client.call_tool(tool_name,kw))
            sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=plan['fps']))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            async def save(variant):
                await call('solve_animation',session_id=sid)
                state=read(out/'state'/(sid+'.json'))
                for key,value in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                    write(out/'lying'/variant/(key+'.json'),value)
                return state
            baseline=await save('baseline');assert baseline['bake']==old
            objects=copy.deepcopy(plan['objects']);constraints=copy.deepcopy(plan['constraints'])
            for name in ('back_guide','left_arm_guide','right_arm_guide'):objects[name]=dict(keys=[])
            for f in range(old['frames']):
                wp,wq=world_transforms(rig,{j:qs[f] for j,qs in old['local_quats'].items()},old['root_pos'][f])
                for target,joint in [('back_guide',controls['body_joint']),('left_arm_guide','hand_l'),('right_arm_guide','hand_r')]:
                    objects[target]['keys'].append(dict(time=f/old['fps'],position=list(wp[joint]),quaternion=list(wq[joint]),ease='linear'))
            constraints.append(dict(id='back_rest',kind='root_position',joint=controls['body_joint'],target_object='back_guide',
                position_axes=['y'],from_beat=f"f{round(controls['body_start']*old['fps'])}",to_beat=f"f{old['frames']-1}",
                fade_in=controls['body_fade'],priority=-10,max_root_adjustment=.15,tolerance=controls['tolerance']))
            for side,name in [('l','left'),('r','right')]:
                constraints.append(dict(id=name+'_arm_rest',kind='grip',chain='arm_'+side,target_object=name+'_arm_guide',
                    from_beat=f"f{round(controls['hand_start']*old['fps'])}",to_beat=f"f{old['frames']-1}",
                    fade_in=controls['hand_fade'],effector_offset=[0,0,0],blend_space='effector',
                    preserve_bend=True,tolerance=.003,orientation_tolerance_deg=.2))
            await call('set_object_constraints',session_id=sid,objects=objects,constraints=constraints)
            guided=await save('guided')
            supports={'back':dict(constraint_id='back_rest',joints=controls['body_region'],mode='contact',clearance=controls['clearance'])}
            for side,name in [('l','left'),('r','right')]:
                supports[name+'_arm']=dict(constraint_id=name+'_arm_rest',joints=['lowerarm_'+side,'hand_'+side],mode='clearance',clearance=controls['clearance'])
            write(out/'supports.json',supports)
            current=await call('get_plan',session_id=sid)
            invalid=copy.deepcopy(supports);invalid['back']['plane_normal']=[1,1,0]
            error=await client.call_tool('fit_model_supports',dict(session_id=sid,supports=invalid))
            assert error.isError and await call('get_plan',session_id=sid)==current
            write(out/'invalid_edit.json',dict(is_error=True,plan_preserved=True,error=[x.text for x in error.content if hasattr(x,'text')]))
            try:
                fit=await call('fit_model_supports',session_id=sid,supports=supports,
                    **{k:controls[k] for k in ('max_adjustment','tolerance','iterations','subsamples')})
            except Exception as error:
                write(out/'failure.json',dict(error=str(error),implementation_hash=IMPLEMENTATION_HASH,plan_preserved=await call('get_plan',session_id=sid)==current))
                await call('release_session_engine',session_id=sid)
                raise
            fitted=await save('fitted')
            for channel in ('markers','gameplay_root'):assert fitted['program'][channel]==baseline['program'][channel]
            assert fitted['plan']['beats']==baseline['plan']['beats']
            for a,b in zip(fitted['bake']['root_pos'],guided['bake']['root_pos']):assert a[0]==b[0] and a[2]==b[2]
            export=await call('export_for_roblox',session_id=sid,serve=False)
            await call('release_session_engine',session_id=sid)
            report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,revision=fitted['revision'],
                source=dict(plan=str(source/'plan.json'),sha256=hashlib.sha256((source/'plan.json').read_bytes()).hexdigest()),
                source_asset=asset,source_bake_exact=True,invalid_edit_preserved=True,controls=controls,supports=supports,
                fit=fit,export=export,authored_poses_retained=True,markers_and_gameplay_root_retained=True,
                scope='Actual original-skin body and limb support through fresh public MCP; not artistic or gameplay acceptance.')
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize();restored=unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            assert restored['plan']==fitted['plan'] and restored['revision']==fitted['revision']
            report['restart_restored']=True
    write(out/'report.json',report)
    print(json.dumps(dict(status='passed',session_id=sid,fit=fit)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--controls',type=Path)
    asyncio.run(main(p.parse_args()))
