"""Fit the original mannequin's stopping foot using public measured-skin controls."""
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
from animation_mcp.geometry import world_transforms
from animation_mcp import kinematics as K
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path): return json.loads(path.read_text(encoding='utf-8'))


async def main(args):
    root = Path(__file__).resolve().parents[1]; out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    previous = root / 'exports/quality_upgrade/stopping_step/source_r3/stopped'
    profile = read(previous / 'rig.json'); rig = RigProfile.load(profile)
    assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest() == profile['mesh_source']['sha256']
    plan = read(previous / 'plan.json'); bake = read(previous / 'bake.json')
    plan['fps'] = args.fps
    def settle(time):
        frame=time*60
        u=min(1,max(0,(frame-154)/6),max(0,(212-frame)/6))
        return args.root_settle*u*u*u*(10+u*(-15+6*u))
    if args.root_settle:
        for beat in plan['beats']:
            if beat.get('root_offset') is not None:
                beat['root_offset'][1]-=settle(beat['t'])
        for frame,position in enumerate(bake['root_pos']):position[1]-=settle(frame/bake['fps'])
    # Keep the existing large provenance tree in its immutable source file. The
    # authored motion is unchanged, and an AI can inspect the guide edit without
    # receiving tens of megabytes of repeated historical pose arrays.
    plan['metadata'] = dict(source_plan_file=str(previous/'plan.json'),
        source_plan_sha256=hashlib.sha256((previous/'plan.json').read_bytes()).hexdigest(),
        body_settle=dict(maximum_lowering=args.root_settle,source_fps=60,start_frame=154,full_frames=[160,206],end_frame=212,
                         purpose='Explicit small body settle supplies measured leg reach at heel strike; not an automatic fitter root change.'),
        intent='Refit the measured stopping support with an explicit body settle, preserving the other source pose and travel controls.')
    objects = {side + '_surface_guide': dict(keys=[]) for side in ('l', 'r')}
    for frame in range(round((bake['frames']-1)/bake['fps']*args.fps)+1):
        t=frame/args.fps*bake['fps'];a=int(t);b=min(a+1,bake['frames']-1);u=t-a
        positions, rotations = world_transforms(rig, {j:K.qslerp(qs[a],qs[b],u) for j,qs in bake['local_quats'].items()},
                                               K.vlerp(bake['root_pos'][a],bake['root_pos'][b],u))
        for side in ('l', 'r'):
            objects[side + '_surface_guide']['keys'].append(dict(time=frame/args.fps,
                position=list(positions['foot_' + side]), quaternion=list(rotations['foot_' + side]), ease='linear'))
    constraints = [dict(id=side + '_surface', kind='grip', chain='leg_' + side, target_object=side + '_surface_guide',
        from_beat='f154', to_beat=f'f{args.support_release_frame}', fade_in=.1, fade_out=.1, effector_offset=[0,0,0],
        blend_space='effector', pole=[0,0,-1], pole_joint=rig.root_joint, tolerance=.002) for side in ('l', 'r')]
    regions = {side:dict(joints=['foot_' + side, 'ball_' + side, 'ball_leaf_' + side], min_weight=.5,
        plane_point=[0,profile['ground_y'],0], plane_normal=[0,1,0]) for side in ('l','r')}
    supports = {side:dict(regions[side], constraint_id=side + '_surface', clearance=.005,
                         mode='contact' if side=='l' else 'clearance') for side in regions}
    params = StdioServerParameters(command=sys.executable, args=['-m','animation_mcp.server'], cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=600)) as client:
            await client.initialize()
            async def call(tool_name, **kw): return unpack(await client.call_tool(tool_name, kw))
            sid = (await call('create_rig_session', rig=rig.name, rig_profile=profile, engine='fallback', fps=args.fps))['session_id']
            await call('set_plan',session_id=sid, plan_json=json.dumps(plan))
            baseline = await call('inspect_model_regions',session_id=sid, regions=regions, start_time=160/60, end_time=206/60, include_samples=True)
            (out/'baseline_measurement.json').write_text(json.dumps(baseline,indent=2),encoding='utf-8')
            await call('set_object_constraints',session_id=sid, objects=objects, constraints=constraints)
            async def save(label):
                await call('solve_animation', session_id=sid)
                state = read(out/'state'/(sid+'.json')); folder=out/label; folder.mkdir(exist_ok=False)
                for name,data in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:
                    (folder/(name+'.json')).write_text(json.dumps(data,indent=2),encoding='utf-8')
                return state
            original = await save('guided_before')
            current = await call('get_plan', session_id=sid)
            invalid = copy.deepcopy(supports);invalid['l']['plane_normal']=[0,0,0]
            failed = await client.call_tool('fit_model_supports', dict(session_id=sid, supports=invalid))
            after_invalid = await call('get_plan',session_id=sid)
            (out/'invalid_edit.json').write_text(json.dumps(dict(is_error=failed.isError,
                error=[b.text for b in failed.content if hasattr(b,'text')], plan_preserved=after_invalid['plan']==current['plan'],
                source_hash_before=current['source_hash'],source_hash_after=after_invalid['source_hash']),indent=2),encoding='utf-8')
            assert failed.isError and after_invalid==current
            before = await call('inspect_model_regions',session_id=sid, regions=regions, start_time=160/60, end_time=206/60, include_samples=True)
            assert await call('get_plan',session_id=sid)==current
            print(json.dumps(dict(stage='before',region_ranges={k:[v['minimum_distance'],v['maximum_distance']] for k,v in before['regions'].items()})),flush=True)
            result = await call('fit_model_supports',session_id=sid, supports=supports, max_adjustment=.12,
                                tolerance=.002, iterations=8, subsamples=2)
            fitted = await save('fitted')
            after = await call('inspect_model_regions',session_id=sid, regions=regions, start_time=160/60, end_time=206/60, include_samples=True)
            assert [(m['frame'],m['name'],m['value']) for m in fitted['program']['markers']] == [(m['frame'],m['name'],m['value']) for m in original['program']['markers']]
            assert fitted['bake']['root_pos']==original['bake']['root_pos']
            assert fitted['program']['gameplay_root']==original['program']['gameplay_root']
            assert fitted['plan']['metadata']['surface_support_source']==original['plan']
            exported = await call('export_for_roblox',session_id=sid,serve=False)
            await call('release_session_engine',session_id=sid)
            for label in ('baseline',):
                folder=out/label;folder.mkdir()
                for name in ('rig','plan','program','bake'):(folder/(name+'.json')).write_bytes((previous/(name+'.json')).read_bytes())
            report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,revision=fitted['revision'],
                source_fps=bake['fps'],fitted_fps=args.fps,frames=fitted['bake']['frames'],
                body_settle=plan['metadata']['body_settle'],
                support_release_source_frame=args.support_release_frame,
                baseline=baseline,before=before,after=after,fit=result,supports=supports,export=exported,
                source_asset=profile['mesh_source'],invalid_edit_preserved=True,read_only_inspection=True,
                poses_and_roots='Root and gameplay tracks retained exactly; limb joints change under the fitted guides.',
                scope='Actual-skin support fit and public MCP behavior; not visual or gameplay acceptance.')
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize()
            restored=unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            assert restored['revision']==report['revision'] and restored['plan']==fitted['plan']
            report['restart_restored']=True
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',fit=report['fit'])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--fps',type=int,default=60,choices=[60,120,240])
    parser.add_argument('--root-settle',type=float,default=0)
    parser.add_argument('--support-release-frame',type=int,default=212)
    asyncio.run(main(parser.parse_args()))
