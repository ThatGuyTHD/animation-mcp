"""Author measured head settling and reachable heel guides through public MCP.

The controls are explicit art direction, not a balance or passive-dynamics model.
The source model and editable performance remain intact in the baseline folder.
"""
import argparse
import asyncio
import copy
from datetime import timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.constraints import aim_rotation
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)


async def main(args):
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    source = args.source.resolve()
    profile = read(source / 'rig.json'); rig = RigProfile.load(profile)
    plan = read(source / 'plan.json'); old = read(source / 'bake.json')
    asset = profile['mesh_source']
    assert hashlib.sha256(Path(asset['path']).read_bytes()).hexdigest() == asset['sha256']
    controls = dict(head='Head', neck='neck_01', neck_start=4.25, neck_end=5.4,
                    head_drop=.12, reference_frame=179, foot_start=4.25, foot_full=5.,
                    extension=.997, clearance=.01, max_adjustment=.15,
                    tolerance=.002, iterations=10, subsamples=2,
                    remove_constraints=['attention'],
                    feet={'left': dict(chain='leg_l', joints=['foot_l', 'ball_l']),
                          'right': dict(chain='leg_r', joints=['foot_r', 'ball_r'])})
    if args.controls:
        controls.update(read(args.controls))
    write(out / 'controls.json', controls)
    binding = dict(plan=str(source / 'plan.json'), sha256=hashlib.sha256((source / 'plan.json').read_bytes()).hexdigest())
    plan['metadata'] = dict(source=binding, provenance=plan['metadata'].get('provenance', {}))
    fps = old['fps']; duration = (old['frames'] - 1) / fps
    assert 0 <= controls['reference_frame'] < old['frames']
    assert 0 <= controls['neck_start'] < controls['neck_end'] <= duration
    assert 0 <= controls['foot_start'] < controls['foot_full'] <= duration
    assert .9 <= controls['extension'] < 1 and 0 <= controls['head_drop'] <= .3
    regions = {'head': dict(joints=[controls['head']])}
    regions.update({name + '_heel': dict(joints=spec['joints']) for name, spec in controls['feet'].items()})
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(out / 'state'), 'ANIMMCP_EXPORT_DIR': str(out / 'exports')})
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()

            async def call(tool_name, **kw):
                return unpack(await client.call_tool(tool_name, kw))

            sid = (await call('create_rig_session', rig=rig.name, rig_profile=profile, fps=fps, engine='fallback'))['session_id']
            await call('set_plan', session_id=sid, plan_json=json.dumps(plan))

            async def save(variant):
                await call('solve_animation', session_id=sid)
                state = read(out / 'state' / (sid + '.json'))
                for k, v in [('rig', profile), ('plan', state['plan']), ('program', state['program']), ('bake', state['bake'])]:
                    write(out / 'lying' / variant / (k + '.json'), v)
                return state

            baseline = await save('baseline'); assert baseline['bake'] == old
            measurement = await call('inspect_model_regions', session_id=sid, regions=regions, subsamples=2, include_samples=True)
            write(out / 'baseline_regions.json', measurement)
            print(json.dumps(dict(stage='source_measured', session_id=sid)), flush=True)
            pose = {j: qs[controls['reference_frame']] for j, qs in old['local_quats'].items()}
            positions, rotations = world_transforms(rig, pose, old['root_pos'][controls['reference_frame']])
            head, neck = controls['head'], controls['neck']
            assert rig.parent(head) == neck, 'Select the measured immediate head parent'
            link = K.vsub(rig.pivot(head), rig.pivot(neck))
            source_direction = K.vsub(positions[head], positions[neck])
            desired = K.vadd(source_direction, (0, -controls['head_drop'], 0))
            neck_q, _, _ = aim_rotation(rotations[neck], desired, dict(aim_axis=link, up_axis=[0, 0, -1]))
            head_q, _, _ = aim_rotation(rotations[head], (0, 1, 0), dict(aim_axis=[0, 0, -1], up_axis=[0, 1, 0]))
            layer = dict(layer_id='supported_neck_rest', mode='override', rotation_space='world',
                         keys=[dict(time=0, joint_quaternions={neck: list(neck_q), head: list(head_q)})],
                         weight_keys=[dict(time=0, weight=0), dict(time=controls['neck_start'], weight=0),
                                      dict(time=controls['neck_end'], weight=1, ease='spline'), dict(time=duration, weight=1)])
            candidate = copy.deepcopy(baseline['plan'])
            candidate['constraints'] = [c for c in candidate['constraints'] if c['id'] not in controls['remove_constraints']]
            await call('set_plan', session_id=sid, plan_json=json.dumps(candidate))
            await call('add_pose_layer', session_id=sid, stage='before_contacts', **layer)
            foot_rotations = {}
            for name, spec in controls['feet'].items():
                if 'toe_direction' in spec:
                    effector = rig.chains[spec['chain']]['effector']
                    q, _, _ = aim_rotation(rotations[effector], spec['toe_direction'],
                                          dict(aim_axis=[0, 0, -1], up_axis=[0, 1, 0]))
                    foot_rotations[effector] = list(q)
            foot_layer = None
            if foot_rotations:
                foot_layer = dict(layer_id='supported_foot_rest', mode='override', rotation_space='world',
                    keys=[dict(time=0, joint_quaternions=foot_rotations)],
                    weight_keys=[dict(time=0, weight=0), dict(time=controls['foot_start'], weight=0),
                                 dict(time=controls['foot_full'], weight=1, ease='spline'), dict(time=duration, weight=1)])
                await call('add_pose_layer', session_id=sid, stage='before_contacts', **foot_layer)
            posture = await save('posture')
            posed = posture['bake']
            posed_measurement = await call('inspect_model_regions', session_id=sid, regions=regions, subsamples=2, include_samples=True)
            write(out / 'posture_regions.json', posed_measurement)
            candidate = copy.deepcopy(posture['plan'])
            supports = copy.deepcopy(read(source / 'plan.json')['metadata']['surface_support_fit']['supports'])
            guide_records = {}
            for name, spec in controls['feet'].items():
                chain = rig.chains[spec['chain']]; effector = chain['effector']; upper = chain['joints'][0]
                assert len(chain['joints']) == 2
                samples = {s['frame']: s for s in posed_measurement['regions'][name + '_heel']['samples']}
                keys = []; changes = []
                for f in range(old['frames']):
                    wp, wq = world_transforms(rig, {j: qs[f] for j, qs in posed['local_quats'].items()}, posed['root_pos'][f])
                    # Estimate the pivot height from the measured skin. Choose a
                    # reachable tangential point at a declared near-straight leg
                    # extension; the actual skin fitter remeasures the result.
                    target = K.vadd(wp[effector], (0, controls['clearance'] - samples[f]['minimum_distance'], 0))
                    height = target[1] - wp[upper][1]
                    reach = sum(chain['lengths']) * controls['extension']
                    horizontal = K.vsub(wp[effector], wp[upper]); horizontal = (horizontal[0], 0., horizontal[2])
                    if abs(height) < reach and K.vlen(horizontal) > 1e-8:
                        target = K.vadd(wp[upper], K.vadd(K.vscale(K.vnorm(horizontal), math.sqrt(reach**2-height**2)), (0, height, 0)))
                    else:
                        # These early frames have zero contact weight. Keeping
                        # them unmodified avoids invented unreachable guides.
                        assert f / fps < controls['foot_start']
                        target = wp[effector]
                    keys.append(dict(time=f/fps, position=list(target), quaternion=list(wq[effector]), ease='linear'))
                    changes.append(K.vdist(wp[effector], target))
                object_name = name + '_rest_heel_guide'; cid = name + '_rest_heel'
                candidate['objects'][object_name] = dict(keys=keys)
                candidate['constraints'].append(dict(id=cid, kind='grip', chain=spec['chain'], target_object=object_name,
                    from_beat=f"f{round(controls['foot_start']*fps)}", to_beat=f"f{old['frames']-1}",
                    fade_in=controls['foot_full']-round(controls['foot_start']*fps)/fps,
                    effector_offset=[0, 0, 0], blend_space='effector', preserve_bend=True,
                    tolerance=.003, orientation_tolerance_deg=.2))
                supports[name + '_heel'] = dict(constraint_id=cid, joints=spec['joints'], mode='contact', clearance=controls['clearance'])
                guide_records[name] = dict(maximum_target_change=max(changes[round(controls['foot_start']*fps):]),
                                           effector=effector, extension=controls['extension'])
            await call('set_plan', session_id=sid, plan_json=json.dumps(candidate))
            write(out / 'authored_controls.json', dict(layer=layer, foot_layer=foot_layer, guides=guide_records, supports=supports))
            authored = await save('authored')
            write(out / 'authored_diagnostics.json', authored['bake']['diagnostics'])
            before = await call('get_plan', session_id=sid)
            print(json.dumps(dict(stage='authored', diagnostics=[{k: d.get(k) for k in ('id', 'status', 'max_error')} for d in authored['bake']['diagnostics']])), flush=True)
            try:
                fit = await call('fit_model_supports', session_id=sid, supports=supports,
                                 **{k: controls[k] for k in ('max_adjustment', 'tolerance', 'iterations', 'subsamples')})
                fitted = await save('fitted')
                result_regions = await call('inspect_model_regions', session_id=sid, regions=regions, subsamples=2, include_samples=True)
                write(out / 'fitted_regions.json', result_regions)
                assert fitted['plan']['beats'] == baseline['plan']['beats']
                assert all(fitted['program'][k] == baseline['program'][k] for k in ('markers', 'gameplay_root'))
                assert all(d['status'] == 'passed' for d in fitted['bake']['diagnostics'])
                export = await call('export_for_roblox', session_id=sid, serve=False)
            except Exception as error:
                write(out / 'failure.json', dict(error=str(error), implementation_hash=IMPLEMENTATION_HASH,
                    fitter_preserved_plan=await call('get_plan', session_id=sid) == before))
                await call('release_session_engine', session_id=sid)
                raise
            await call('release_session_engine', session_id=sid)
            report = dict(status='passed', implementation_hash=IMPLEMENTATION_HASH, session_id=sid, revision=fitted['revision'],
                          source=binding, source_asset=asset, controls=controls, supports=supports, fit=fit, export=export,
                          source_bake_exact=True, authored_poses_retained=True, markers_and_gameplay_root_retained=True,
                          scope='Measured head/heel pose correction and actual original-skin fitting; no dynamics or artistic acceptance.')
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send) as client:
            await client.initialize()
            restored = unpack(await client.call_tool('get_plan', dict(session_id=sid)))
            assert restored['plan'] == fitted['plan'] and restored['revision'] == fitted['revision']
            report['restart_restored'] = True
    write(out / 'report.json', report)
    print(json.dumps(dict(status='passed', session_id=sid, fit=fit)), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--controls', type=Path)
    asyncio.run(main(parser.parse_args()))
