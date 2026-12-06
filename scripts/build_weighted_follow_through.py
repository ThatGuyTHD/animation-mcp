"""Author an editable recovery over the original sourced casting performance."""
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
from verify_joint_motion_protocol import unpack


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream: json.dump(value, stream, indent=2, allow_nan=False)


def controls(bake):
    body = ['pelvis', 'spine_01', 'spine_02', 'spine_03']
    arm = ['clavicle_l', 'upperarm_l', 'lowerarm_l', 'hand_l']
    def pose(frame, amount):
        target = {j: list(K.qslerp(bake['local_quats'][j][650], bake['local_quats'][j][714], amount)) for j in body+arm}
        root = list(K.vlerp(bake['root_pos'][650], bake['root_pos'][714], amount))
        return dict(time=frame/120, joint_quaternions=target, root_offset=root, ease='spline')
    keys = [pose(0, 0), pose(650, 0), pose(666, .06), pose(690, .45), pose(714, 1)]
    keys.append(dict(time=750/120, joint_quaternions={j:bake['local_quats'][j][750] for j in body+arm},
                     root_offset=bake['root_pos'][750], ease='spline'))
    return dict(layer_id='cast_follow_through', mode='override', weight=1., keys=keys,
                weight_keys=[dict(time=f/120, weight=w, ease='spline') for f,w in [(0,0),(650,0),(660,1),(700,1),(730,0),(750,0)]],
                intent='Retain release, slow the immediate backward recoil, and ease into the existing recovery pose.',
                source_pose_frames=[650,714,750], scope='Authored replacement of selected canonical rotations and visual-root motion. No inferred physics or artistic score.')


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/aiming/protocol_r2/cast/aimed'
    profile=read(source/'rig.json');plan=read(source/'plan.json');original=read(source/'bake.json')
    source_ref=dict(plan=str(source/'plan.json'),sha256=hashlib.sha256((source/'plan.json').read_bytes()).hexdigest())
    plan['metadata']=dict(source=source_ref,provenance=plan['metadata'].get('provenance',{}))
    layer=read(args.controls) if args.controls else controls(original)
    write(out/'controls.json',layer)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            sid=(await call('create_rig_session',rig=profile['name'],rig_profile=profile,fps=120,engine='fallback'))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            async def save(variant):
                await call('solve_animation',session_id=sid)
                state=read(out/'state'/(sid+'.json'))
                for name,value in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                    write(out/'cast'/variant/(name+'.json'),value)
                return state
            baseline=await save('baseline');assert baseline['bake']==original
            settings={k:v for k,v in layer.items() if k in ('keys','layer_id','mode','weight','weight_keys')}
            added=await call('add_pose_layer',session_id=sid,stage='before_contacts',**settings)
            # Changing keys alone must retain the explicit blend settings.
            updated=await call('add_pose_layer',session_id=sid,stage='before_contacts',layer_id=layer['layer_id'],keys=layer['keys'])
            before=await call('get_plan',session_id=sid)
            invalid=await client.call_tool('add_pose_layer',dict(session_id=sid,stage='before_contacts',
                layer_id=layer['layer_id'],keys=layer['keys'],weight_keys=[dict(time=99,weight=1)]))
            assert invalid.isError and await call('get_plan',session_id=sid)==before
            write(out/'invalid_edit.json',dict(is_error=True,source_unchanged=True,source_hash=before['source_hash']))
            authored=await save('authored')
            assert authored['plan']['pose_layers'][-1]==dict(id=layer['layer_id'],**{k:v for k,v in settings.items() if k!='layer_id'})
            assert authored['plan']['beats']==baseline['plan']['beats']
            assert authored['plan']['constraints']==baseline['plan']['constraints']
            supports=copy.deepcopy(read(root/'exports/quality_upgrade/body_acting/protocol_r1/report.json')['supports'])
            fit=await call('fit_model_supports',session_id=sid,supports=supports,max_adjustment=.15,tolerance=.001,iterations=10,subsamples=2)
            fitted=await save('fitted')
            assert fitted['plan']['pose_layers']==authored['plan']['pose_layers']
            assert fitted['bake']['root_pos']==authored['bake']['root_pos']
            assert fitted['program']['markers']==baseline['program']['markers']
            assert fitted['program']['gameplay_root']==baseline['program']['gameplay_root']
            exported=await call('export_for_roblox',session_id=sid,serve=False)
            report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,revision=fitted['revision'],
                source=source_ref,source_asset=profile['mesh_source'],source_bake_exactly_reproduced=True,
                editable_layer=layer,settings_preserved=True,invalid_edit_preserved=True,markers_and_gameplay_root_retained=True,
                supports=supports,fit=fit,export=exported,
                scope='Weighted replacement and original-skin support fit through fresh public MCP. Artistic and gameplay acceptance remain unproven.')
            await call('release_session_engine',session_id=sid)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize()
            restored=unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            assert restored['plan']==fitted['plan'] and restored['revision']==report['revision']
            report['restart_restored']=True
    write(out/'report.json',report)
    print(json.dumps(dict(status='passed',revision=report['revision'],source_hash=exported['source_hash'],
        layer_keys=len(layer['keys']),weights=len(layer['weight_keys']),minimum_skin_clearance=fit['minimum_ground_clearance'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--controls',type=Path)
    asyncio.run(main(p.parse_args()))
