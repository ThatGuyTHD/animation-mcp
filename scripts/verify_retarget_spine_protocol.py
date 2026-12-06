"""Public retargeting fidelity, reduced-rig compatibility and cold restoration."""
import argparse
import asyncio
from datetime import timedelta
import importlib.util
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_assets import imported_result
from animation_mcp.motion_data import load_joint_motion
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_motion_retargeting import solve, comparison
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read, write, binding


async def main(args):
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    legacy_path = root/'exports/quality_upgrade/retarget_spine/before/source_retarget.py'
    spec = importlib.util.spec_from_file_location('animation_mcp._retarget_spine_previous', legacy_path)
    legacy = importlib.util.module_from_spec(spec); spec.loader.exec_module(legacy)
    lib = Library(); cases = []; rows = []
    for row in read(root/'exports/quality_upgrade/retarget_spine/before/report.json')['cases']:
        if row['import_job_id']:
            data = imported_result(row['import_job_id'])
            profile = data['rig']; source_rig = RigProfile.load(profile)
            source_plan = Plan.from_dict(data['plan'])
            cases.append((row['label'], source_rig, source_plan, profile,
                          dict(job_id=row['import_job_id']), True))
            if row['label'] in ('Punch_Cross', 'Roll'):
                for name in ('r6_classic', 'r15_native'):
                    cases.append((row['label']+'_'+name, source_rig, source_plan, lib.rig(name).raw,
                                  dict(job_id=row['import_job_id']), False))
    # The interchange receives actual compiled pose samples and duplicated cues.
    # This checks the supplied motion's fidelity, not unsupported source semantics.
    for path in sorted((root/'exports/quality_upgrade/contact_export/protocol_r1').glob('*/plan.json')):
        profile = read(path.parent/'rig.json'); rig = RigProfile.load(profile)
        plan = Plan.from_dict(read(path)); program, bake = solve(plan, rig, lib)
        motion = dict(schema='animmcp-joint-motion/1', coordinates='right-handed,+Y-up,-Z-forward',
                      name=plan.name, rig=profile, fps=bake.fps, loop=plan.loop,
                      root_positions=bake.world_pos[rig.root_joint], local_quaternions=bake.local_quats,
                      world_positions={j:bake.world_pos[j] for j in rig.order},
                      cues=[dict(frame=m.frame, name=m.name, value=m.value) for m in program.markers],
                      provenance=dict(source_plan=binding(path), scope='Offline measured-rig numerical fixture'))
        file = out/'inputs'/(path.parent.name+'.json'); write(file, motion)
        data = load_joint_motion(file)
        cases.append((path.parent.name, rig, Plan.from_dict(data['plan']), profile,
                      dict(motion_file=str(file), expected_sha256=binding(file)['sha256']), True))

    params = StdioServerParameters(command=sys.executable, args=['-m','animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR':str(out/'state'), 'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            catalog = {t.name:t for t in (await client.list_tools()).tools}
            assert 'complete spine mapping' in catalog['retarget_motion_asset'].description
            async def call(name, **kwargs):
                return unpack(await client.call_tool(name, kwargs))
            for label, source, plan, profile, input_args, same_rig in cases:
                target = RigProfile.load(profile); program, source_bake = solve(plan, source, lib)
                sid = (await call('create_rig_session', rig=target.name, rig_profile=profile,
                                  fps=plan.fps, engine='fallback'))['session_id']
                before = read(out/'state'/(sid+'.json'))
                bad = await client.call_tool('retarget_motion_asset', dict(input_args, session_id=sid,
                    joint_map={target.root_joint:'nonexistent_source_joint'}, root_scale=1))
                assert bad.isError and read(out/'state'/(sid+'.json')) == before
                result = await call('retarget_motion_asset', **input_args, session_id=sid, root_scale=1,
                                    expected_revision=before['revision'])
                await call('solve_animation', session_id=sid)
                exported = await call('export_for_roblox', session_id=sid, serve=False)
                state = read(out/'state'/(sid+'.json')); current = Plan.from_dict(state['plan'])
                current_program, after = solve(current, target, lib)
                assert json.loads(json.dumps(after.to_dict())) == state['bake']
                assert after.frames == source_bake.frames and after.fps == source_bake.fps
                assert [(m.frame, m.name, m.value) for m in current_program.markers] == [
                    (m.frame, m.name, m.value) for m in program.markers]
                assert state['revision'] == before['revision']+1
                assert current.metadata['source_plan'] == json.loads(json.dumps(plan.to_dict()))
                if same_rig:
                    measured = comparison(source, source_bake, target, after)
                    assert measured['rotation_error_deg'] < 1e-5 and measured['world_position_error'] < 1e-8
                    assert measured['root_error'] < 1e-10
                    assert result['adaptation']['torso_adaptation']['reason'] == 'complete_spine_mapping'
                else:
                    previous = legacy.retarget(plan, source_bake, source, target, root_scale=1, program=program)
                    _, previous_bake = solve(previous, target, lib)
                    measured = comparison(target, previous_bake, target, after)
                    assert measured['rotation_error_deg'] < 1e-5 and measured['world_position_error'] < 1e-8
                    assert json.loads(json.dumps(previous.to_dict()['beats'])) == current.to_dict()['beats']
                    assert result['adaptation']['torso_adaptation']['reason'] == 'reduced_spine_mapping'
                for name, value in [('rig', profile), ('plan', state['plan']), ('program', state['program']),
                                    ('bake', state['bake']), ('comparison', measured)]:
                    write(out/label/(name+'.json'), value)
                rows.append(dict(label=label, session_id=sid, same_rig=same_rig, frames=after.frames, fps=after.fps,
                    seconds=(after.frames-1)/after.fps, source=input_args, source_mesh=source.raw.get('mesh_source'),
                    comparison=measured, comparison_reference='source' if same_rig else 'previous_reduced_retarget',
                    cues=len(current_program.markers), revision=state['revision'], source_hash=state['source_hash'],
                    invalid_map_atomic=True, adaptation=result['adaptation']['torso_adaptation'], export=exported))
                await call('release_session_engine', session_id=sid)
                print(json.dumps(dict(label=label, frames=after.frames, comparison=measured)), flush=True)
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=180)) as client:
            await client.initialize()
            for row in rows:
                sid = row['session_id']; previous = read(out/'state'/(sid+'.json'))
                unpack(await client.call_tool('get_plan', dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation', dict(session_id=sid)))
                restored = read(out/'state'/(sid+'.json'))
                for key in ('plan','program','bake','fps','revision','source_hash'):
                    assert previous[key] == restored[key]
                unpack(await client.call_tool('release_session_engine', dict(session_id=sid)))
    write(out/'report.json', dict(status='passed', implementation_hash=IMPLEMENTATION_HASH,
        tools=len(catalog), cases=rows, restart_restored=True,
        scope='Fresh public retarget/solve/export, atomic invalid mappings and exact cold restoration. '
              'Source fidelity and reduced-rig compatibility; no new artistic or native playback acceptance.'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
