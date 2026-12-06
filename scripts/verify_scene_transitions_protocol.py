"""Shared-object search, measured joins, cues and persistence via fresh public MCP."""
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
from animation_mcp.schemas import MarkerSpec
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_scene_transitions import SceneTransitionTests
from verify_sequence_objects_protocol import read, write, binding
from verify_joint_motion_protocol import unpack


async def main(args):
    root = Path(__file__).resolve().parents[1]; out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(out/'state'), 'ANIMMCP_EXPORT_DIR': str(out/'exports')})
    cases = []; fixtures = SceneTransitionTests(); fixtures.setUp()
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()
            catalog = {t.name: t for t in (await client.list_tools()).tools}
            for name in ('find_motion_transition', 'evaluate_motion_transitions'):
                assert catalog[name].inputSchema['properties']['object_mode']['default'] == 'reject'
            for name in ('inspect_motion_landmarks', 'evaluate_motion_transitions'):
                assert 'contacts' in catalog[name].inputSchema['properties']

            async def call(tool, **kw):
                return unpack(await client.call_tool(tool, kw))

            async def saved(sid, label, stage, profile):
                await call('solve_animation', session_id=sid)
                state = read(out/'state'/(sid+'.json'))
                for key, value in [('rig', profile), *[(k, state[k]) for k in ('plan', 'program', 'bake')]]:
                    write(out/label/stage/(key+'.json'), value)
                return state

            for name in ('r6_classic', 'r15_native'):
                source, points, contacts = fixtures.fixture(name); incoming = copy.deepcopy(source)
                p = incoming.objects['target']['position']
                incoming.objects['target'] = dict(keys=[dict(time=0, position=list(K.vadd(p, [1, 0, 0]))),
                    dict(time=.5, position=p), dict(time=1, position=p)])
                for plan in (source, incoming):
                    plan.objects['held'] = dict(parent_joint=points['hand']['joint'], position=[1, 0, 0])
                contacts['held'] = dict(landmark='hand', target_object='held', tolerance=1e-10)
                incoming.markers = [MarkerSpec('z', 'VFX', 'release'), MarkerSpec('z', 'VFX', 'release')]
                profile = fixtures.lib.rig(name).raw
                sid = (await call('create_rig_session', rig=name, fps=source.fps, engine='fallback'))['session_id']
                await call('set_plan', session_id=sid, plan_json=json.dumps(source.to_dict()))
                await saved(sid, name, 'baseline', profile)
                before = await call('get_plan', session_id=sid)
                search_args = dict(session_id=sid, incoming_plan=incoming.to_dict(), outgoing_range=[.75, .75],
                    incoming_range=[0, .5], landmarks=points, transition=.1, sample_step_frames=15, top_k=2)
                failure = await client.call_tool('find_motion_transition', search_args)
                assert failure.isError and await call('get_plan', session_id=sid) == before
                search = await call('find_motion_transition', **search_args, object_mode='match')
                assert [r['cost'] for r in search['candidates']] == [0, 0]
                evaluation = await call('evaluate_motion_transitions', session_id=sid, incoming_plan=incoming.to_dict(),
                    candidates=search['candidates'], landmarks=points, contacts=contacts, **search['assembly_settings'])
                assert evaluation['all_evaluated']
                bad, good = evaluation['candidates']
                assert not bad['metrics']['scene_contacts']['grip']['within_tolerance']
                assert good['metrics']['scene_contacts']['grip']['within_tolerance']
                assert all(r['metrics']['scene_contacts']['held']['within_tolerance'] for r in evaluation['candidates'])
                assert await call('get_plan', session_id=sid) == before
                failure = await client.call_tool('inspect_motion_landmarks', dict(session_id=sid, landmarks=points,
                    contacts={'invalid': dict(landmark='hand', target_object='absent')}))
                assert failure.isError and await call('get_plan', session_id=sid) == before
                write(out/name/'search.json', search); write(out/name/'evaluation.json', evaluation)
                write(out/name/'incoming.json', incoming.to_dict())
                await call('assemble_sequence', session_id=sid, name=name+'_chosen_grip', clips=[
                    dict(plan=source.to_dict(), transition=0, **good['outgoing_settings']),
                    dict(plan=incoming.to_dict(), **good['incoming_settings'])], **good['assembly_settings'])
                final = await saved(sid, name, 'selected', profile)
                metrics = await call('inspect_motion_landmarks', session_id=sid, landmarks=points, contacts=contacts,
                    start_time=good['metrics']['start_time'], end_time=good['metrics']['end_time'])
                assert {k: metrics[k] for k in good['metrics']} == good['metrics']
                assert metrics['revision'] == final['revision']
                assert len(final['program']['markers']) == 2
                assert all(m['frame'] == final['bake']['frames']-1 for m in final['program']['markers'])
                exported = await call('export_for_roblox', session_id=sid, serve=False)
                write(out/name/'selected_metrics.json', metrics)
                cases.append(dict(label=name, session_id=sid, revision=final['revision'],
                    frames=final['bake']['frames'], fps=source.fps, selected=good['label'],
                    read_only_preserved=True, invalid_preserved=True, metrics=metrics, export=exported))
                await call('release_session_engine', session_id=sid)
                print(json.dumps(dict(stage='native_scene_passed', rig=name, frames=final['bake']['frames'])), flush=True)

            label = 'cast'; folder = root/'exports/quality_upgrade/world_layers/protocol_r1/cast/fitted'
            profile = read(folder/'rig.json'); source = read(folder/'plan.json'); brief = read(args.brief.resolve())
            source_ref = binding(folder/'plan.json'); source['metadata'] = dict(source=source_ref,
                provenance=source.get('metadata', {}).get('provenance', {}))
            assert binding(Path(profile['mesh_source']['path']))['sha256'] == profile['mesh_source']['sha256']
            sid = (await call('create_rig_session', rig=profile['name'], rig_profile=profile, fps=source['fps'], engine='fallback'))['session_id']
            await call('set_plan', session_id=sid, plan_json=json.dumps(source))
            baseline = await saved(sid, label, 'baseline', profile)
            assert baseline['bake'] == read(folder/'bake.json')
            before = await call('get_plan', session_id=sid)
            search = await call('find_motion_transition', session_id=sid, incoming_plan=source,
                outgoing_range=[4.95, 5.05], incoming_range=[5.05, 5.2], landmarks=brief['points'], transition=.2,
                heading_alignment='preserve', sample_step_frames=3, top_k=5, object_mode='match')
            assert [(r['outgoing_end_time'], r['incoming_start_time']) for r in search['candidates']] == [
                (r['outgoing_end_time'], r['incoming_start_time']) for r in brief['source_search']['candidates']]
            evaluation = await call('evaluate_motion_transitions', session_id=sid, incoming_plan=source,
                candidates=brief['candidates'], landmarks=brief['points'], contacts=brief['contacts'],
                object_mode='match', context_seconds=.1, subsamples=2)
            assert evaluation['all_evaluated'] and len(evaluation['candidates']) == 5
            assert all(abs(r['seconds']-brief['desired_seconds']) < 1e-10 for r in evaluation['candidates'])
            assert await call('get_plan', session_id=sid) == before
            write(out/label/'search.json', search); write(out/label/'evaluation.json', evaluation)
            # This is an explicit technical preference for this brief, not an
            # artistic score: preserve contacts, then minimize worst foot drift.
            eligible = [r for r in evaluation['candidates'] if all(c['within_tolerance'] for c in r['metrics']['scene_contacts'].values())]
            assert eligible, 'No candidate satisfies the declared point tolerance'
            selected = min(eligible, key=lambda r: max(c['peak_position_error'] for c in r['metrics']['scene_contacts'].values()))
            write(out/label/'selection.json', dict(candidate=selected,
                rule='Among equal-duration candidates meeting both explicit foot-pivot tolerances, prefer the smallest worst contact error. This selects a technical working candidate only; original skin and continuous playback still require inspection.',
                brief=binding(args.brief.resolve()), artistic_acceptance=False))
            await call('assemble_sequence', session_id=sid, name='cast_shorter_anticipation', clips=[
                dict(plan=source, transition=0, **selected['outgoing_settings']),
                dict(plan=source, **selected['incoming_settings'])], **selected['assembly_settings'])
            final = await saved(sid, label, 'selected', profile)
            metrics = await call('inspect_motion_landmarks', session_id=sid, landmarks=brief['points'], contacts=brief['contacts'],
                start_time=selected['metrics']['start_time'], end_time=selected['metrics']['end_time'], subsamples=2)
            assert {k: metrics[k] for k in selected['metrics']} == selected['metrics']
            assert metrics['revision'] == final['revision']
            expected_cues = [dict(m, frame=m['frame']-(24 if m['frame'] >= 650 else 0)) for m in baseline['program']['markers']]
            assert final['program']['markers'] == expected_cues and len(expected_cues) == 10
            assert final['bake']['frames'] == 727 and len(final['plan']['objects']) == 6
            exported = await call('export_for_roblox', session_id=sid, serve=False)
            write(out/label/'selected_metrics.json', metrics)
            cases.append(dict(label=label, session_id=sid, revision=final['revision'], source=source_ref,
                source_asset=profile['mesh_source'], source_bake_exact=True, frames=727, fps=120,
                seconds=6.05, selected=selected['label'], expected_cues=expected_cues,
                read_only_preserved=True, metrics=metrics, export=exported))
            await call('release_session_engine', session_id=sid)
            print(json.dumps(dict(stage='sourced_cast_passed', selected=selected['label'], seconds=6.05,
                contact_errors={n:r['peak_position_error'] for n,r in metrics['scene_contacts'].items()})), flush=True)
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send) as client:
            await client.initialize()
            for c in cases:
                restored = unpack(await client.call_tool('get_plan', dict(session_id=c['session_id'])))
                assert restored['revision'] == c['revision'] and restored['plan'] == read(out/c['label']/'selected/plan.json')
                c['restart_restored'] = True
    write(out/'report.json', dict(status='passed', implementation_hash=IMPLEMENTATION_HASH, tool_count=len(catalog), cases=cases,
        scope='Fresh public MCP, actual assembled measurements, duplicate cues, character exports and restart. R6/R15 are offline fixtures. Sourced cast is a technical working candidate; no native runtime or artistic acceptance.'))
    print(json.dumps(dict(status='passed', cases=len(cases))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--brief', type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
