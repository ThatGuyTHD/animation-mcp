"""Author the supporting-hand phrase and measure its skin through fresh public MCP."""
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
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from build_charge_gesture import controls
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read, write, binding


async def main(args):
    root = Path(__file__).resolve().parents[1]
    source, expected, out = args.source.resolve(), args.expected.resolve(), args.output.resolve()
    inspected = read(args.inspection.resolve())
    assert inspected['status'] == 'measured', 'Complete the skin inspection before this dependent verification'
    out.mkdir(parents=True, exist_ok=False)
    profile = read(source/'rig.json'); source_plan = read(source/'plan.json')
    source_ref = binding(source/'plan.json')
    source_plan['metadata'] = dict(source=source_ref, provenance=source_plan.get('metadata', {}).get('provenance', {}))
    editing = read(args.controls.resolve())
    default = controls(RigProfile.load(profile), (read(source/'bake.json')['frames']-1)/source_plan['fps'])
    # The supplied control document may add prose evidence, but the shipped
    # default must produce these same editable animation controls.
    for key in ('objects', 'constraint', 'layers'):
        assert editing[key] == default[key], key
    assert binding(Path(profile['mesh_source']['path']))['sha256'] == profile['mesh_source']['sha256']
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(out/'state'), 'ANIMMCP_EXPORT_DIR': str(out/'exports')})
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()
            catalog = {t.name: t for t in (await client.list_tools()).tools}
            assert 'regions' in catalog['inspect_mesh_contacts'].inputSchema['properties']
            assert 'contacts' in catalog['inspect_motion_landmarks'].inputSchema['properties']
            async def call(tool, **kw):
                return unpack(await client.call_tool(tool, kw))
            async def saved(stage):
                await call('solve_animation', session_id=sid)
                state = read(out/'state'/(sid+'.json'))
                for key, value in [('rig', profile), *[(k, state[k]) for k in ('plan', 'program', 'bake')]]:
                    write(out/stage/(key+'.json'), value)
                return state

            sid = (await call('create_rig_session', rig=profile['name'], rig_profile=profile,
                              fps=source_plan['fps'], engine='fallback'))['session_id']
            await call('set_plan', session_id=sid, plan_json=json.dumps(source_plan))
            baseline = await saved('baseline')
            assert baseline['bake'] == read(source/'bake.json')
            await call('set_object_constraints', session_id=sid,
                objects={**source_plan['objects'], **editing['objects']},
                constraints=[*source_plan['constraints'], editing['constraint']])
            for layer in editing['layers']:
                await call('add_pose_layer', session_id=sid, stage='before_contacts', **layer)
            final = await saved('authored')
            assert final['bake'] == read(expected/'bake.json')
            assert final['plan']['beats'] == baseline['plan']['beats']
            assert all(final['plan']['objects'][k] == v for k,v in baseline['plan']['objects'].items())
            assert len(final['plan']['pose_layers']) == 4 and len(final['plan']['objects']) == 7
            assert final['bake']['root_pos'] == baseline['bake']['root_pos']
            assert final['program']['markers'] == baseline['program']['markers']
            assert len(final['program']['markers']) == 10
            foot_error = max(K.vdist(a,b) for j in ('foot_l','foot_r')
                for a,b in zip(final['bake']['world_pos'][j], baseline['bake']['world_pos'][j]))
            assert foot_error < 1e-10
            assert all(final['bake']['local_quats'][j] == baseline['bake']['local_quats'][j]
                for j in ('thigh_l','calf_l','foot_l','thigh_r','calf_r','foot_r'))
            before = await call('get_plan', session_id=sid)
            failure = await client.call_tool('add_pose_layer', dict(session_id=sid,
                stage='before_contacts', layer_id='bad_edit', keys=[dict(time=0,joints={'absent':[1,2,3]})]))
            assert failure.isError and await call('get_plan', session_id=sid) == before
            metrics = await call('inspect_motion_landmarks', session_id=sid,
                landmarks={'palm':dict(joint='hand_r',offset=[0,0,0])},
                contacts={'cup':dict(landmark='palm',target_object='charge_support_guide',tolerance=.002)},
                start_time=3.65, end_time=5.5, subsamples=2, include_samples=True, part_bounds=False)
            assert metrics['scene_contacts']['cup']['within_tolerance']
            assert await call('get_plan', session_id=sid) == before
            write(out/'contact_metrics.json', metrics)
            exported = await call('export_for_roblox', session_id=sid, serve=False)
            write(out/'export.json', exported)
            await call('release_session_engine', session_id=sid)
            print(json.dumps(dict(stage='authored',session_id=sid,revision=final['revision'],
                max_subframe_contact_error=metrics['scene_contacts']['cup']['peak_position_error'])),flush=True)

            full = read(Path(inspected['result_file']))
            regions = {name:{k:v for k,v in row.items() if k in ('object','vertex_groups','min_weight')}
                       for name,row in full['contacts']['regions'].items()}
            pairs = [r['objects'] for r in full['contacts']['pairs']]
            mesh_before = binding(Path(inspected['blend']))
            bad_regions = copy.deepcopy(regions); bad_regions['right_hand']['min_weight'] = 0
            failure = await client.call_tool('inspect_mesh_contacts', dict(blend_file=inspected['blend'],
                pairs=pairs, frames=[400], regions=bad_regions))
            assert failure.isError
            # Include the entire previously intersecting window and later phrase.
            frames = [400+i/2 for i in range(19)] + [480,600,626,700]
            job = await call('inspect_mesh_contacts', blend_file=inspected['blend'],
                pairs=pairs, frames=frames, regions=regions)
            write(out/'mesh_job.json', job)
            while True:
                terminal = await call('get_blender_job', job_id=job['job_id'])
                if terminal['status'] != 'running': break
                await asyncio.sleep(.5)
            write(out/'mesh_terminal.json', terminal)
            assert terminal['status'] == 'complete', terminal
            mesh = read(Path(terminal['result_file'])); write(out/'mesh_measurements.json', mesh)
            assert all(not r['intersection_frames'] for r in mesh['pairs'])
            assert mesh_before == binding(Path(inspected['blend']))
            assert await call('get_plan', session_id=sid) == before
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send) as client:
            await client.initialize()
            restored = unpack(await client.call_tool('get_plan', dict(session_id=sid)))
            assert restored['revision'] == final['revision'] and restored['plan'] == final['plan']
    write(out/'report.json', dict(status='passed', implementation_hash=IMPLEMENTATION_HASH,
        tool_count=len(catalog), session_id=sid, revision=final['revision'], source=source_ref,
        controls=binding(args.controls.resolve()), inspection=binding(args.inspection.resolve()),
        source_asset=profile['mesh_source'], frames=727,fps=120,seconds=6.05,
        original_beats_exact=True, original_objects_exact=True, root_exact=True,
        leg_local_channels_exact=True, maximum_foot_world_difference=foot_error,
        cues_exact=True,cue_count=10,editable_pose_layers=4,editable_object_tracks=7,
        default_controls_match=True, invalid_edit_preserved=True,read_only_preserved=True,
        max_subframe_contact_error=metrics['scene_contacts']['cup']['peak_position_error'],
        export=exported, mesh_job_id=job['job_id'], mesh_samples=len(frames),
        original_blend_preserved=True,restart_restored=True,artistic_acceptance=False,
        scope='Public editable authoring, export, restart and weighted skin inspection on the original model. No native runtime or independent artistic acceptance.'))
    print(json.dumps(dict(status='passed',revision=final['revision'],mesh_samples=len(frames))),flush=True)


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    for name in ('source','expected','controls','inspection','output'):
        p.add_argument('--'+name,type=Path,required=True)
    asyncio.run(main(p.parse_args()))
