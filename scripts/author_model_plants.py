"""Fit explicit planted intervals on an existing skin through public MCP.

Controls name measured limb chains, weighted regions, beat spans and fades.
The helper keeps source performance, guide paths and surface-fit controls editable.
"""
import argparse
import asyncio
import copy
from datetime import timedelta
import json
import math
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.surface_support import support_specs
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import binding, read, write


def guide_controls(profile, bake, plan, settings):
    rig = RigProfile.load(profile)
    objects = copy.deepcopy(plan['objects']); constraints = copy.deepcopy(plan['constraints'])
    regions = {}; supports = {}; chains = set()
    for name, spec in settings['plants'].items():
        chain = rig.chains[spec['chain']]
        chains.update(chain['joints']); chains.add(chain['effector'])
        target = name + '_plant_guide'; constraint = name + '_plant'
        assert target not in objects and all(c['id'] != constraint for c in constraints), 'Choose unused plant names'
        objects[target] = dict(keys=[])
        constraints.append(dict(id=constraint, kind='grip', chain=spec['chain'], target_object=target,
            from_beat=spec['from_beat'], to_beat=spec['to_beat'], fade_in=spec['fade_in'], fade_out=spec['fade_out'],
            effector_offset=[0, 0, 0], blend_space='effector', preserve_bend=True, tolerance=settings['tolerance']))
        region = dict(joints=spec['joints'], min_weight=spec.get('min_weight', .5),
            plane_point=spec.get('plane_point', [0, profile['ground_y'], 0]),
            plane_normal=spec.get('plane_normal', [0, 1, 0]))
        regions[name] = region
        supports[name] = dict(region, constraint_id=constraint, clearance=spec.get('clearance', .005), mode='contact')
    for f in range(bake['frames']):
        wp, wq = world_transforms(rig, {j: qs[f] for j, qs in bake['local_quats'].items()}, bake['root_pos'][f])
        for name, spec in settings['plants'].items():
            effector = rig.chains[spec['chain']]['effector']
            objects[name + '_plant_guide']['keys'].append(dict(time=f/bake['fps'],
                position=list(wp[effector]), quaternion=list(wq[effector]), ease='linear'))
    candidate = copy.deepcopy(plan); candidate.update(objects=objects, constraints=constraints)
    library = Library(); library._rigs[rig.name] = rig
    parsed = Plan.from_dict(candidate); compiled = compile_plan(parsed, library)
    resolved = support_specs(supports, compiled, rig)
    return objects, constraints, regions, supports, resolved, chains


def metrics(measurement, first, last, anchor):
    samples = [s for s in measurement['samples'] if first <= s['frame'] <= last]
    normal = K.vnorm(measurement['plane_normal'])
    def tangent(p):
        delta = K.vsub(p, anchor)
        return K.vlen(K.vsub(delta, K.vscale(normal, K.vdot(delta, normal))))
    return dict(first_frame=first, last_frame=last, sample_count=len(samples),
        minimum_clearance=min(s['minimum_distance'] for s in samples),
        maximum_clearance=max(s['minimum_distance'] for s in samples),
        maximum_tangent_drift=max(tangent(s['tracked_point']) for s in samples))


def transition_metrics(measurement, spec):
    result = {}
    for phase, first, last in [('acquire', spec['active_start'], spec['start_frame']),
                               ('release', spec['end_frame'], spec['active_end'])]:
        samples = [s for s in measurement['samples'] if first <= s['frame'] <= last]
        anchor = samples[0]['tracked_point']
        result[phase] = metrics(measurement, first, last, anchor)
        normal = K.vnorm(measurement['plane_normal'])
        def tangent_length(delta):
            return K.vlen(K.vsub(delta, K.vscale(normal, K.vdot(delta, normal))))
        result[phase]['endpoint_tangent_travel'] = tangent_length(K.vsub(samples[-1]['tracked_point'], anchor))
        result[phase]['tangent_path_length'] = sum(tangent_length(K.vsub(b['tracked_point'], a['tracked_point']))
            for a,b in zip(samples, samples[1:]))
    return result


async def main(args):
    root = Path(__file__).resolve().parents[1]; out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    source = args.source.resolve(); settings = read(args.controls.resolve()); write(out/'controls.json', settings)
    profile = read(source/'rig.json'); original = read(source/'plan.json'); source_bake = read(source/'bake.json')
    assert profile.get('mesh_source'), 'Use an imported existing skin; native part rigs use lock_feet'
    assert binding(Path(profile['mesh_source']['path']))['sha256'] == profile['mesh_source']['sha256']
    original['metadata'] = dict(source=binding(source/'plan.json'), provenance=profile.get('provenance', {}))
    objects, constraints, regions, supports, specs, changed_chains = guide_controls(profile, source_bake, original, settings)
    write(out/'derived_guides.json', dict(objects=objects, constraints=constraints, supports=supports, specs=specs))
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR':str(out/'state'), 'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    before = {}; after = {}; anchors = {}; source_metrics = {}; fitted_metrics = {}
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=1200)) as client:
            await client.initialize()
            async def call(name, **kw): return unpack(await client.call_tool(name, kw))
            sid = (await call('create_rig_session', rig=profile['name'], rig_profile=profile, engine='fallback', fps=source_bake['fps']))['session_id']
            await call('set_plan', session_id=sid, plan_json=json.dumps(original))
            async def save(label):
                await call('solve_animation', session_id=sid)
                state = read(out/'state'/(sid+'.json'))
                for k, v in [('rig', profile), *[(k, state[k]) for k in ('plan', 'program', 'bake')]]:
                    write(out/label/(k+'.json'), v)
                return state
            baseline = await save('baseline'); assert baseline['bake'] == source_bake
            groups = {}
            for name, spec in specs.items():
                key = (spec['active_start'], spec['active_end'])
                groups.setdefault(key, {})[name] = regions[name]
            for (first, last), group in groups.items():
                sampled = await call('inspect_model_regions', session_id=sid, regions=group,
                    start_time=first/source_bake['fps'], end_time=last/source_bake['fps'], subsamples=settings['subsamples'], include_samples=True)
                write(out/f'witnesses_{first}_{last}.json', sampled)
                for name, region in sampled['regions'].items():
                    witness = next(s['witness'] for s in region['samples'] if s['frame'] == specs[name]['start_frame'])
                    vertex = settings['plants'][name].get('vertex', {k:witness[k] for k in ('mesh','vertex')})
                    group[name]['track_vertex'] = vertex
                tracked = await call('inspect_model_regions', session_id=sid, regions=group,
                    start_time=first/source_bake['fps'], end_time=last/source_bake['fps'], subsamples=settings['subsamples'], include_samples=True)
                for name, region in tracked['regions'].items():
                    before[name] = region
                    anchor = next(s['tracked_point'] for s in region['samples'] if s['frame'] == specs[name]['start_frame'])
                    anchors[name] = dict(**group[name]['track_vertex'], position=anchor)
                    supports[name]['tangent_anchor'] = anchors[name]
                    source_metrics[name] = metrics(region, specs[name]['start_frame'], specs[name]['end_frame'], anchor)
            write(out/'before_regions.json', before); write(out/'anchors.json', anchors)
            print(json.dumps(dict(stage='source_measured', metrics=source_metrics)), flush=True)
            await call('set_object_constraints', session_id=sid, objects=objects, constraints=constraints)
            guided = await save('guided')
            neutral = max(K.vdist(p, source_bake['world_pos'][j][f]) for j, ps in guided['bake']['world_pos'].items() for f,p in enumerate(ps))
            assert neutral < .0001, neutral
            print(json.dumps(dict(stage='neutral_guides', maximum_world_change=neutral)), flush=True)
            fit = await call('fit_model_supports', session_id=sid, supports=supports, max_adjustment=settings['max_adjustment'],
                tolerance=settings['tolerance'], iterations=settings['iterations'], subsamples=settings['subsamples'])
            fitted = await save('fitted'); write(out/'fit.json', fit)
            for (first, last), group in groups.items():
                measured = await call('inspect_model_regions', session_id=sid, regions=group,
                    start_time=first/source_bake['fps'], end_time=last/source_bake['fps'], subsamples=settings['subsamples'], include_samples=True)
                for name, region in measured['regions'].items():
                    after[name] = region
                    fitted_metrics[name] = metrics(region, specs[name]['start_frame'], specs[name]['end_frame'], anchors[name]['position'])
                    assert fitted_metrics[name]['maximum_tangent_drift'] <= settings['tolerance']
            write(out/'after_regions.json', after)
            assert fitted['bake']['root_pos'] == baseline['bake']['root_pos']
            assert fitted['program']['gameplay_root'] == baseline['program']['gameplay_root']
            assert fitted['program']['markers'] == baseline['program']['markers']
            assert fitted['plan']['beats'] == baseline['plan']['beats']
            unaffected_angle = max(K.q_angle_deg(q, baseline['bake']['local_quats'][j][f])
                for j, qs in fitted['bake']['local_quats'].items() if j not in changed_chains for f,q in enumerate(qs))
            assert unaffected_angle < .00001, unaffected_angle
            exported = await call('export_for_roblox', session_id=sid, serve=False)
            await call('release_session_engine', session_id=sid)
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send) as client:
            await client.initialize(); restored = unpack(await client.call_tool('get_plan', dict(session_id=sid)))
            assert restored['plan'] == fitted['plan'] and restored['revision'] == fitted['revision']
    report = dict(status='passed', implementation_hash=IMPLEMENTATION_HASH, session_id=sid, revision=fitted['revision'],
        source=binding(source/'plan.json'), source_asset=profile['mesh_source'], settings=settings, supports=supports,
        frames=source_bake['frames'], fps=source_bake['fps'], before=source_metrics, after=fitted_metrics, fit=fit,
        transitions={name:dict(before=transition_metrics(before[name],specs[name]),
                              after=transition_metrics(after[name],specs[name])) for name in specs},
        maximum_neutral_guide_world_change=neutral, maximum_unaffected_rotation_error_deg=unaffected_angle,
        root_and_gameplay_exact=True, cues_exact=True, source_beats_exact=True, restart_restored=True, export=exported,
        scope='Public MCP actual weighted-skin plants with explicit intervals; no whole-foot rigidity, balance, artistic or gameplay acceptance.')
    write(out/'report.json', report)
    print(json.dumps(dict(status='passed', before=source_metrics, after=fitted_metrics)), flush=True)


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    for name in ('source','controls','output'):p.add_argument('--'+name,type=Path,required=True)
    asyncio.run(main(p.parse_args()))
