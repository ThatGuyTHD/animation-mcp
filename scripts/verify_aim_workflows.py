"""Use public MCP aiming on preserved sitting, lying and VFX performances."""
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
from animation_mcp.constraints import direction_angle
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream: json.dump(data, stream, indent=2, allow_nan=False)


async def main(args):
    root = Path(__file__).resolve().parents[1]; out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(out/'state'), 'ANIMMCP_EXPORT_DIR': str(out/'exports')})
    sources = [dict(label='seated', job='6a790493c2824536940ff887f1d64a99'),
        dict(label='lying', folder=root/'exports/quality_upgrade/kimodo/lie_down/mannequin_r2'),
        dict(label='cast', folder=root/'exports/quality_upgrade/body_acting/protocol_r1/fitted')]
    sources = [source for source in sources if source['label'] in args.labels]
    rows = []
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=300)) as client:
            await client.initialize()
            async def call(tool, **kwargs): return unpack(await client.call_tool(tool, kwargs))
            for source in sources:
                label = source['label']; folder = out/label
                if source.get('job'):
                    adopted = await call('create_session_from_motion_asset', job_id=source['job'], engine='fallback')
                    sid = adopted['session_id']
                    state = read(out/'state'/(sid+'.json')); profile = state['rigs'][state['rig_name']]; plan = state['plan']
                    await call('assemble_sequence', session_id=sid, name='seated_attention',
                        clips=[dict(plan=plan, repeat=2, transition=0)])
                    binding = dict(import_job=source['job'], fidelity=adopted['fidelity'])
                else:
                    profile = read(source['folder']/'rig.json'); plan = read(source['folder']/'plan.json')
                    binding = dict(plan_file=str(source['folder']/'plan.json'), sha256=hashlib.sha256((source['folder']/'plan.json').read_bytes()).hexdigest())
                    plan['metadata'] = dict(source=binding, provenance=plan['metadata'].get('provenance', {}))
                    sid = (await call('create_rig_session', rig=profile['name'], rig_profile=profile, fps=plan['fps'], engine='fallback'))['session_id']
                    await call('set_plan', session_id=sid, plan_json=json.dumps(plan))
                rig = RigProfile.load(profile)
                async def save(variant):
                    await call('solve_animation', session_id=sid)
                    state = read(out/'state'/(sid+'.json'))
                    for name, value in [('rig', profile), ('plan', state['plan']), ('program', state['program']), ('bake', state['bake'])]:
                        write(folder/variant/(name+'.json'), value)
                    return state
                baseline = await save('baseline'); candidate = copy.deepcopy(baseline['plan'])
                duration = (baseline['bake']['frames']-1)/baseline['bake']['fps']; fps = baseline['bake']['fps']
                ref_frame = round((5.4166666667 if label == 'cast' else 4.6666666667 if label == 'lying' else duration/2)*fps)
                positions, rotations = world_transforms(rig,
                    {j: qs[ref_frame] for j, qs in baseline['bake']['local_quats'].items()}, baseline['bake']['root_pos'][ref_frame])
                head = positions['Head']; forward = K.qrot(rotations['Head'], (0, 0, -1)); right = K.qrot(rotations['Head'], (1, 0, 0))
                if label == 'cast':
                    candidate['pose_layers'] = [layer for layer in candidate['pose_layers'] if layer['id'] != 'cast_gaze']
                    direction = (-.5971936812480801, 0, .8020970683635281)
                    target = K.vadd(head, K.vadd(K.vscale(direction, 7), (0, .15, 0)))
                    target_track = dict(position=target)
                    start_time, fade_in, fade_out = 4.5, .45, .3
                elif label == 'lying':
                    target = K.vadd(head, K.vadd(K.vscale(forward, 4), K.vscale(right, 1.5)))
                    target_track = dict(position=target)
                    start_time, fade_in, fade_out = 4.2, .45, .35
                else:
                    center = K.vadd(head, K.vscale(forward, 4))
                    target_track = dict(keys=[dict(time=0, position=K.vadd(center, K.vscale(right, 2)), ease='spline'),
                        dict(time=duration*.5, position=K.vadd(center, K.vscale(right, -2)), ease='spline'),
                        dict(time=duration, position=center, ease='spline')])
                    start_time, fade_in, fade_out = 0., .4, .4
                from_beat = min(candidate['beats'], key=lambda b: abs((b['t'] or 0)-start_time))['id']
                control = dict(id='attention', kind='aim', joint='Head', target_object='attention_target',
                    aim_axis=[0, 0, -1], up_axis=[0, 1, 0], max_angle_deg=75,
                    from_beat=from_beat, to_beat=candidate['beats'][-1]['id'], fade_in=fade_in, fade_out=fade_out,
                    orientation_tolerance_deg=.2, priority=10)
                candidate['objects']['attention_target'] = target_track
                candidate['constraints'].append(control)
                await call('set_plan', session_id=sid, plan_json=json.dumps(candidate))
                before = await call('get_plan', session_id=sid)
                invalid = copy.deepcopy(candidate['constraints']); invalid[-1]['target_joint'] = 'Head'; invalid[-1].pop('target_object')
                rejected = await client.call_tool('set_object_constraints', dict(session_id=sid, objects=candidate['objects'], constraints=invalid))
                assert rejected.isError and await call('get_plan', session_id=sid) == before
                fitted = await save('aimed')
                diagnostic = next(d for d in fitted['bake']['diagnostics'] if d['id'] == 'attention')
                assert diagnostic['status'] == 'passed', diagnostic
                assert fitted['bake']['root_pos'] == baseline['bake']['root_pos']
                changed = [j for j in rig.joints if fitted['bake']['local_quats'][j] != baseline['bake']['local_quats'][j]]
                assert set(changed).issubset({'Head', 'neck_01'}), changed
                assert fitted['program']['markers'] == baseline['program']['markers']
                assert fitted['program']['gameplay_root'] == baseline['program']['gameplay_root']
                export = await call('export_for_roblox', session_id=sid, serve=False)
                write(folder/'controls.json', dict(objects={'attention_target':target_track}, constraint=control,
                    source=binding, intent='Attend to one explicit scene target while preserving the source body performance.'))
                rows.append(dict(label=label, session_id=sid, revision=fitted['revision'], source_hash=fitted['source_hash'],
                    source=binding, frames=fitted['bake']['frames'], fps=fps, duration=duration, changed_joints=changed,
                    diagnostic=diagnostic, invalid_edit_preserved=True, source_body_roots_cues_retained=True, export=export))
                await call('release_session_engine', session_id=sid)
                print(json.dumps({k: rows[-1][k] for k in ('label','frames','duration','diagnostic')}), flush=True)
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send) as client:
            await client.initialize()
            for row in rows:
                restored = unpack(await client.call_tool('get_plan', dict(session_id=row['session_id'])))
                assert restored['revision'] == row['revision'] and restored['source_hash'] == row['source_hash']
                assert restored['plan'] == read(out/row['label']/'aimed/plan.json')
    write(out/'report.json', dict(status='passed', implementation_hash=IMPLEMENTATION_HASH, cases=rows,
        restart_restored=True, scope='Public source adoption, editable aiming, failure isolation and export. Source motion/geometry remain attributed; no AAA or gameplay acceptance.'))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--labels', nargs='+', choices=['seated','lying','cast'], default=['seated','lying','cast'])
    asyncio.run(main(parser.parse_args()))
