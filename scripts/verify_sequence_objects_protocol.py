"""Exercise shared scenes through fresh MCP sessions, exports and restart."""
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
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_sequence_objects import SequenceObjectTests
from verify_joint_motion_protocol import unpack


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)


def binding(path):
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


async def main(args):
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(out / 'state'), 'ANIMMCP_EXPORT_DIR': str(out / 'exports')})
    fixtures = SequenceObjectTests(); fixtures.setUp(); cases = []
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()
            catalog = {t.name: t for t in (await client.list_tools()).tools}
            assert catalog['assemble_sequence'].inputSchema['properties']['object_mode']['default'] == 'reject'

            async def call(tool_name, **kw):
                return unpack(await client.call_tool(tool_name, kw))

            async def saved(sid, path, profile):
                await call('solve_animation', session_id=sid)
                state = read(out / 'state' / (sid + '.json'))
                for key, value in [('rig', profile), ('plan', state['plan']), ('program', state['program']), ('bake', state['bake'])]:
                    write(path / (key + '.json'), value)
                return state

            for rig_name in ('r6_classic', 'r15_native'):
                source = fixtures.plan(rig_name, fps=60); profile = fixtures.lib.rig(rig_name).raw
                sid = (await call('create_rig_session', rig=rig_name, fps=60, engine='fallback'))['session_id']
                await call('set_plan', session_id=sid, plan_json=json.dumps(source.to_dict()))
                before = await call('get_plan', session_id=sid)
                clips = [dict(plan=source.to_dict(), start_time=.2, end_time=.8, speed=2,
                              repeat=2, transition=0, heading_offset_deg=90)]
                default = await client.call_tool('assemble_sequence', dict(session_id=sid, name='explicit_choice', clips=clips))
                assert default.isError and await call('get_plan', session_id=sid) == before
                result = await call('assemble_sequence', session_id=sid, name='shared_scene_' + rig_name,
                                    clips=clips, object_mode='match')
                current = await call('get_plan', session_id=sid)
                wrong = copy.deepcopy(clips); wrong.append(copy.deepcopy(wrong[0]))
                wrong[-1]['plan']['objects']['held']['parent_joint'] = 'Head'
                rejected = await client.call_tool('assemble_sequence', dict(session_id=sid, name='invalid', clips=wrong, object_mode='match'))
                assert rejected.isError and await call('get_plan', session_id=sid) == current
                state = await saved(sid, out / rig_name / 'assembled', profile)
                assert result['frames'] == state['bake']['frames'] == 37
                assert state['program']['objects'] == state['plan']['objects']
                target = ObjectTrack(state['plan']['objects']['target'])
                # The end of the second staged occurrence includes the eased
                # source target's Z offset (cubic_in_out at source time .8).
                original, q = ObjectTrack(source.objects['target']).sample(.8*source.fps, source.fps)
                expected = K.vadd((1.8, 0, 3.6), K.qrot(K.q_from_euler_deg([0,90,0]), K.vsub(original, (3,0,3.6))))
                assert K.vdist(target.sample(36,60)[0], expected) < 1e-8
                assert ObjectTrack(state['plan']['objects']['held']).sample(36,60)[0] == (.2,-.4,0.)
                exported = await call('export_for_roblox', session_id=sid, serve=False)
                cases.append(dict(label=rig_name, session_id=sid, revision=state['revision'], frames=37,
                    objects=result['objects'], export=exported, explicit_choice_preserved=True, invalid_edit_preserved=True,
                    final_target=target.sample(36,60)[0]))
                await call('release_session_engine', session_id=sid)
                print(json.dumps(dict(stage='native_profile_passed', rig=rig_name)), flush=True)

            sources = {
                'supported_cast': root / 'exports/quality_upgrade/world_layers/protocol_r1/cast/fitted',
                'long_performance': root / 'exports/quality_upgrade/sequence_alignment/protocol_r2/matched',
            }
            for label, source_folder in sources.items():
                profile = read(source_folder / 'rig.json'); plan = read(source_folder / 'plan.json')
                old_bake = read(source_folder / 'bake.json'); source_ref = binding(source_folder / 'plan.json')
                asset = profile['mesh_source']
                assert hashlib.sha256(Path(asset['path']).read_bytes()).hexdigest() == asset['sha256']
                plan['metadata'] = dict(source=source_ref, provenance=plan.get('metadata', {}).get('provenance', {}))
                if label == 'long_performance':
                    assert not plan['objects']
                    # These are editable control transforms, not newly authored geometry.
                    plan['objects'] = {'release_anchor': dict(parent_joint='hand_r', position=[0,0,0]),
                                       'focus_target': dict(position=[0,1.5,-4])}
                fps = old_bake['fps']; frames = old_bake['frames']; duration = (frames-1)/fps
                sid = (await call('create_rig_session', rig=profile['name'], rig_profile=profile, fps=fps, engine='fallback'))['session_id']
                await call('set_plan', session_id=sid, plan_json=json.dumps(plan))
                baseline = await saved(sid, out / label / 'baseline', profile)
                assert baseline['bake'] == old_bake
                cuts = [0, round((frames-1)/3), round(2*(frames-1)/3), frames-1]
                clips = [dict(plan=plan, start_time=a/fps, end_time=b/fps, transition=0, root_alignment='absolute')
                         for a,b in zip(cuts,cuts[1:])]
                assembled = await call('assemble_sequence', session_id=sid, name=label + '_shared_scene', clips=clips, object_mode='match')
                state = await saved(sid, out / label / 'assembled', profile)
                bake = state['bake']; assert bake['frames'] == frames
                root_error = max(K.vdist(a,b) for a,b in zip(old_bake['root_pos'],bake['root_pos']))
                world_error = max(K.vdist(a,b) for j in old_bake['world_pos'] for a,b in zip(old_bake['world_pos'][j],bake['world_pos'][j]))
                angle_error = max(K.q_angle_deg(a,b) for j in old_bake['local_quats'] for a,b in zip(old_bake['local_quats'][j],bake['local_quats'][j]))
                assert root_error < 1e-10 and world_error < 1e-8 and angle_error < 1e-5
                object_errors = {}
                for name,obj in plan['objects'].items():
                    original = ObjectTrack(obj, loop=plan['loop']); final = ObjectTrack(state['plan']['objects'][name])
                    errors = [(K.vdist(original.sample(f,fps)[0],final.sample(f,fps)[0]),
                               K.q_angle_deg(original.sample(f,fps)[1],final.sample(f,fps)[1])) for f in range(frames)]
                    object_errors[name] = dict(position=max(e[0] for e in errors), rotation_deg=max(e[1] for e in errors))
                    assert object_errors[name]['position'] < 1e-8 and object_errors[name]['rotation_deg'] < 1e-5
                # Shared endpoint events belong to both inclusive windows; the
                # explicit source timeline below is the expected event mapping.
                expected_cues = [(m['frame'],m['name'],m['value']) for a,b in zip(cuts,cuts[1:])
                                 for m in baseline['program']['markers'] if a <= m['frame'] <= b]
                actual_cues = [(m['frame'],m['name'],m['value']) for m in state['program']['markers']]
                assert sorted(actual_cues) == sorted(expected_cues)
                exported = await call('export_for_roblox', session_id=sid, serve=False)
                row = dict(label=label, source=source_ref, source_asset=asset, session_id=sid, revision=state['revision'],
                    frames=frames, fps=fps, seconds=duration, cuts=cuts, source_bake_exact=True,
                    reconstruction=dict(root_error=root_error, world_error=world_error, rotation_error_deg=angle_error),
                    object_errors=object_errors, objects=assembled['objects'], expected_cues=expected_cues, export=exported)
                if label == 'long_performance':
                    assert duration > 20
                    row['added_controls'] = plan['objects']
                cases.append(row)
                await call('release_session_engine', session_id=sid)
                print(json.dumps(dict(stage='sourced_scene_passed', label=label, seconds=duration, objects=len(object_errors), world_error=world_error)), flush=True)
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send) as client:
            await client.initialize()
            for case in cases:
                result = unpack(await client.call_tool('get_plan', dict(session_id=case['session_id'])))
                saved_plan = read(out / case['label'] / 'assembled/plan.json')
                assert result['revision'] == case['revision'] and result['plan'] == saved_plan
                case['restart_restored'] = True
    report = dict(status='passed', implementation_hash=IMPLEMENTATION_HASH, tool_count=len(catalog), cases=cases,
        scope='Fresh public MCP assembly, object curves, character exports and restart. Native profiles are offline fixtures, not Studio playback. Sourced performances are reconstructed, not new artistic revisions. Object playback is not added to Roblox character exports.')
    write(out / 'report.json', report)
    print(json.dumps(dict(status='passed', cases=len(cases))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
