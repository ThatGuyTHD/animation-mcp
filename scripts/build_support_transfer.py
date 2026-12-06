"""Direct a sourced cast between its measured supports while retaining its crouch."""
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
    rear, lead = [tuple(bake['world_pos'][j][650][k] if k != 1 else 0. for k in range(3))
                  for j in ('foot_r', 'foot_l')]
    hip = tuple(bake['world_pos']['pelvis'][650][k] if k != 1 else 0. for k in range(3))
    axis = K.vsub(lead, rear)
    along = K.vdot(K.vsub(hip, rear), axis) / K.vdot(axis, axis)
    across = K.vsub(hip, K.vadd(rear, K.vscale(axis, along)))
    return dict(rear_support=list(rear), leading_support=list(lead), transverse_offset=list(across),
                reference_frame=650, body_joint='pelvis',
                keys=[dict(time=f/120, support_fraction=w) for f, w in
                      ((568, .50), (608, .46), (636, .43), (650, .65), (666, .63), (690, .60), (714, .52), (730, .49))],
                from_beat='f284', to_beat='f365', fade_in=.2, fade_out=.2, max_root_adjustment=.25,
                intent='Load toward the rear support, transfer toward the leading foot at release, and gradually settle back.',
                scope='Horizontal pelvis placement between measured ankle points; fractions describe geometry, not mass or physical load.')


def author(settings):
    keys=[]
    for key in settings['keys']:
        p=K.vadd(K.vlerp(settings['rear_support'],settings['leading_support'],key['support_fraction']),settings['transverse_offset'])
        keys.append(dict(time=key['time'],position=list(p),ease='spline'))
    c=dict(id='cast_support_transfer',kind='root_position',joint=settings['body_joint'],
           position_axes=['x','z'],target_object='cast_body_guide',priority=-10,tolerance=.002,
           **{k:settings[k] for k in ('from_beat','to_beat','fade_in','fade_out','max_root_adjustment')})
    return dict(keys=keys),c


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/layer_blending/protocol_r1/cast/fitted'
    profile=read(source/'rig.json');plan=read(source/'plan.json');original=read(source/'bake.json')
    source_ref=dict(plan=str(source/'plan.json'),sha256=hashlib.sha256((source/'plan.json').read_bytes()).hexdigest())
    plan['metadata']=dict(source=source_ref,provenance=plan['metadata'].get('provenance',{}))
    settings=read(args.controls.resolve()) if args.controls else controls(original)
    guide,constraint=author(settings);write(out/'controls.json',settings)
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
            objects=copy.deepcopy(plan['objects']);objects['cast_body_guide']=guide
            constraints=copy.deepcopy(plan['constraints'])+[constraint]
            added=await call('set_object_constraints',session_id=sid,objects=objects,constraints=constraints)
            before=await call('get_plan',session_id=sid)
            invalid_constraints=copy.deepcopy(constraints);invalid_constraints[-1]['position_axes']=[]
            invalid=await client.call_tool('set_object_constraints',dict(session_id=sid,objects=objects,constraints=invalid_constraints))
            assert invalid.isError and await call('get_plan',session_id=sid)==before
            write(out/'invalid_edit.json',dict(is_error=True,source_unchanged=True,source_hash=before['source_hash']))
            steered=await save('steered')
            assert steered['plan']['beats']==baseline['plan']['beats']
            assert steered['plan']['pose_layers']==baseline['plan']['pose_layers']
            assert [p[1] for p in steered['bake']['root_pos']]==[p[1] for p in baseline['bake']['root_pos']]
            print(json.dumps(dict(stage='steered',session_id=sid,diagnostics=steered['bake']['diagnostics'])),flush=True)
            supports=copy.deepcopy(read(root/'exports/quality_upgrade/body_acting/protocol_r1/report.json')['supports'])
            fit=await call('fit_model_supports',session_id=sid,supports=supports,max_adjustment=.15,tolerance=.001,iterations=10,subsamples=2)
            fitted=await save('fitted')
            assert fitted['plan']['pose_layers']==steered['plan']['pose_layers']
            assert fitted['bake']['root_pos']==steered['bake']['root_pos']
            assert fitted['program']['markers']==baseline['program']['markers']
            assert fitted['program']['gameplay_root']==baseline['program']['gameplay_root']
            diagnostic=next(d for d in fitted['bake']['diagnostics'] if d['id']==constraint['id'])
            assert diagnostic['status']=='passed' and diagnostic['position_axes']==['x','z']
            exported=await call('export_for_roblox',session_id=sid,serve=False)
            report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,revision=fitted['revision'],
                source=source_ref,source_asset=profile['mesh_source'],source_bake_exactly_reproduced=True,
                controls=settings,body_constraint=constraint,body_guide=guide,body_diagnostic=diagnostic,
                crouch_height_retained=True,editable_layers_retained=True,invalid_edit_preserved=True,
                markers_and_gameplay_root_retained=True,supports=supports,fit=fit,export=exported,
                scope='Selected-axis body steering and original-skin support fit through fresh public MCP. Artistic and gameplay acceptance remain unproven.')
            await call('release_session_engine',session_id=sid)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize();restored=unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            assert restored['plan']==fitted['plan'] and restored['revision']==report['revision']
            report['restart_restored']=True
    write(out/'report.json',report)
    print(json.dumps(dict(status='passed',revision=report['revision'],source_hash=exported['source_hash'],
        body_error=diagnostic['max_error'],fit_iterations=fit['iterations'],minimum_skin_clearance=fit['minimum_ground_clearance'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--controls',type=Path)
    asyncio.run(main(p.parse_args()))
