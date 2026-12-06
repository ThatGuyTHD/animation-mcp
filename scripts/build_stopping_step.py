"""Author a measured stopping bridge on the unchanged Quaternius source skin.

This is a bounded editable motion study, not a generic automatic gait generator.
All contact guides and the original source performance remain in saved metadata.
"""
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
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.sequence_authoring import root_heading
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.timeline import carry_events
from verify_joint_motion_protocol import unpack


def write(path,value):
    assert not path.exists(),f'Preserve existing evidence: {path}'
    path.write_text(json.dumps(value,indent=2),encoding='utf-8')


def make_bridge(rig,walk,walk_program,enter,heel,lib):
    compiled=compile_plan(enter,lib);engine=FallbackEngine();engine.new_scene(rig.raw,60);engine.solve(compiled);source=engine.bake()
    last=walk['frames']-1;start_pose={j:tuple(qs[last]) for j,qs in walk['local_quats'].items()}
    initial_root=tuple(walk['root_pos'][last]);start_pos,start_rot=world_transforms(rig,start_pose,initial_root)
    intended_heading=root_heading(start_pose[rig.root_joint])
    delta=intended_heading-root_heading(source.local_quats[rig.root_joint][-1])
    yaw=K.q_from_euler_deg([0,delta,0]);end_pose={j:qs[-1] for j,qs in source.local_quats.items()}
    end_pose[rig.root_joint]=K.qmul(yaw,end_pose[rig.root_joint])
    unshifted,end_rot=world_transforms(rig,end_pose,(0,0,0))
    heel_offset=tuple(heel['offset']);heel_anchor=tuple(heel['world_point'])
    left_final=K.vsub(heel_anchor,K.qrot(end_rot['foot_l'],heel_offset))
    final_root=K.vsub(left_final,unshifted['foot_l'])
    right_final=K.vadd(unshifted['foot_r'],final_root);right_initial=start_pos['foot_r']
    apex=K.vlerp(right_initial,right_final,.52);apex=(apex[0],max(right_initial[1],right_final[1])+.65,apex[2])
    duration=.75;frames=round(duration*60)+1;stop_seconds=40/60
    velocity=K.vscale(K.vsub(initial_root,walk['root_pos'][last-1]),60)
    def root_at(t):
        u=min(1,t/stop_seconds)
        return tuple((2*u**3-3*u*u+1)*a+(u**3-2*u*u+u)*stop_seconds*v+(-2*u**3+3*u*u)*b
                     for a,b,v in zip(initial_root,final_root,velocity))
    plan=Plan(name='measured_walk_stop_cast_bridge',rig=rig.name,fps=60,loop=False,
        intent='general',priority=enter.priority,export_target=enter.export_target)
    gameplay_initial=tuple(walk_program['gameplay_root'][-1][1])
    for f in range(frames):
        t=f/(frames-1)*(source.frames-1);a=int(t);b=min(a+1,source.frames-1);u=t-a
        pose={j:K.qslerp(qs[a],qs[b],u) for j,qs in source.local_quats.items()}
        pose[rig.root_joint]=K.qmul(yaw,pose[rig.root_joint])
        amount=min(1,f/12);amount=amount**3*(10+amount*(-15+6*amount))
        pose={j:K.qslerp(start_pose[j],q,amount) for j,q in pose.items()}
        root=root_at(f/60)
        plan.beats.append(Beat(f'f{f}',t=f/60,dur=0,ease='linear',joint_quaternions=pose,root_offset=root))
        plan.gameplay_root_keys.append(dict(time=f/60,position=[gameplay_initial[0]+root[0]-initial_root[0],
            gameplay_initial[1],gameplay_initial[2]+root[2]-initial_root[2]]))
    def key(frame,position,quaternion):return dict(time=frame/60,position=list(position),quaternion=list(quaternion),ease='spline')
    future_shift=K.vsub(initial_root,walk['root_pos'][0])
    future_pos,future_rot=world_transforms(rig,{j:qs[8] for j,qs in walk['local_quats'].items()},K.vadd(walk['root_pos'][8],future_shift))
    plan.objects={
        'left_heel':dict(keys=[key(0,heel_anchor,start_rot['foot_l']),key(12,heel_anchor,end_rot['foot_l']),key(45,heel_anchor,end_rot['foot_l'])]),
        'right_step':dict(keys=[key(0,right_initial,start_rot['foot_r']),key(8,future_pos['foot_r'],future_rot['foot_r']),
            key(18,apex,end_rot['foot_r']),key(36,right_final,end_rot['foot_r']),key(45,right_final,end_rot['foot_r'])])}
    for side,target,offset in (('l','left_heel',heel_offset),('r','right_step',(0,0,0))):
        plan.constraints.append(dict(id=target,kind='grip',chain='leg_'+side,target_object=target,
            from_beat='f0',to_beat='f45',effector_offset=list(offset),blend_space='effector',
            pole=[0,0,-1],pole_joint=rig.root_joint,tolerance=.02,orientation_tolerance_deg=.5))
    plan.markers=[MarkerSpec('f0','Footstep','left'),MarkerSpec('f0','VFX','charge_start'),MarkerSpec('f36','Footstep','right')]
    plan.metadata=dict(stopping_study=dict(duration=duration,root_stop_seconds=stop_seconds,initial_root=initial_root,
        final_root=final_root,initial_root_velocity=velocity,root_heading_target_deg=intended_heading,
        incoming_heading_offset_deg=delta,heel_measurement=heel,
        note='Left guide is a point fitted to measured heel-region skin at the source contact; skin weights can deform away from this bone-attached proxy. Right guide controls the ankle path; actual skin/contact must be measured.'),
        source_enter=enter.to_dict(),source_skin=copy.deepcopy(rig.raw['mesh_source']))
    return plan


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    previous=root/'exports/quality_upgrade/blended_transitions/protocol_r1/medium'
    profile=json.loads((previous/'rig.json').read_text(encoding='utf-8'));rig=RigProfile.load(profile)
    assert hashlib.sha256(Path(profile['mesh_source']['path']).read_bytes()).hexdigest()==profile['mesh_source']['sha256']
    original=json.loads((previous/'unfitted_plan.json').read_text(encoding='utf-8'));clips=original['metadata']['composition']
    lib=Library();lib._rigs[rig.name]=rig
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (read,send):
        async with ClientSession(read,send,read_timeout_seconds=timedelta(seconds=240)) as client:
            await client.initialize()
            async def call(tool_name,**kw):return unpack(await client.call_tool(tool_name,kw))
            async def create():return (await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=60))['session_id']
            async def save(sid,label):
                await call('solve_animation',session_id=sid)
                data=json.loads((out/'state'/(sid+'.json')).read_text(encoding='utf-8'));folder=out/label;folder.mkdir(exist_ok=False)
                for name,value in [('rig',profile),('plan',data['plan']),('program',data['program']),('bake',data['bake'])]:write(folder/(name+'.json'),value)
                return data
            if args.reuse_walk:
                folder=args.reuse_walk.resolve();assert json.loads((folder/'rig.json').read_text(encoding='utf-8'))==profile
                walked={name:json.loads((folder/(name+'.json')).read_text(encoding='utf-8')) for name in ('plan','program','bake')}
                assert walked['plan']['metadata']['composition']==[clips[0]]
                (out/'walk').mkdir()
                for name,value in [('rig',profile),*walked.items()]:write(out/'walk'/(name+'.json'),value)
                walk_fit=dict(reused_from=str(folder),plan_sha256=hashlib.sha256((folder/'plan.json').read_bytes()).hexdigest(),
                    report=walked['plan']['metadata']['surface_ground_fit']['minimum_clearance'])
            else:
                sid=await create()
                await call('assemble_sequence',session_id=sid,name='walk_to_heel_strike',clips=[clips[0]])
                walk_fit=await call('fit_model_ground',session_id=sid,clearance=.005,smooth_seconds=.12,subsamples=2)
                walked=await save(sid,'walk');await call('release_session_engine',session_id=sid)
            print(json.dumps(dict(stage='walk_fitted',fit=walk_fit)),flush=True)
            code='''import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
import bpy_ops
folder=Path(INPUT_FOLDER)
raw=json.loads((folder/'rig.json').read_text(encoding='utf-8'))
program=json.loads((folder/'program.json').read_text(encoding='utf-8'))
expected=json.loads((folder/'bake.json').read_text(encoding='utf-8'))
bpy_ops.new_scene(raw,program['fps']);bpy_ops.solve(program)
bpy.context.scene.frame_set(program['frames']-1)
rig=RigProfile.load(raw);frame=program['frames']-1
pos,rot=world_transforms(rig,{j:q[frame] for j,q in expected['local_quats'].items()},expected['root_pos'][frame])
vertices=[]
for name in bpy_ops.G['source_meshes']:
    obj=bpy.data.objects[name]
    groups={g.index for g in obj.vertex_groups if g.name in ('foot_l','ball_l','ball_leaf_l')}
    ids={v.index for v in obj.data.vertices if sum(g.weight for g in v.groups if g.group in groups)>=.5}
    evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh()
    try:
        assert len(mesh.vertices)==len(obj.data.vertices)
        for index in ids:
            point=tuple(bpy_ops.from_bl_v(evaluated.matrix_world@mesh.vertices[index].co))
            weights={obj.vertex_groups[g.group].name:g.weight for g in obj.data.vertices[index].groups if g.weight>0}
            vertices.append(dict(mesh=name,vertex=index,point=point,weights=weights))
    finally:evaluated.to_mesh_clear()
minimum=min(v['point'][1] for v in vertices)
chosen=[v for v in vertices if v['point'][1]<=minimum+.001]
point=tuple(sum(v['point'][i] for v in chosen)/len(chosen) for i in range(3))
offset=K.qrot(K.qconj(rot['foot_l']),K.vsub(point,pos['foot_l']))
result=dict(joint='foot_l',offset=offset,world_point=point,vertices=chosen,
    eligible_vertices=len(vertices),minimum_y=minimum,frame=frame,source_asset=raw['mesh_source'],
    scope='Lowest foot-region vertices with at least 0.5 total weight on foot_l, ball_l and ball_leaf_l, on the unchanged evaluated source skin at heel strike. Bone-attached proxy offset requires a separate actual-skin drift measurement.')
'''.replace('INPUT_FOLDER',repr(str(out/'walk')))
            job=await call('submit_blender_job',code=code,description='Measure the existing source heel at the stopping contact',timeout_seconds=240)
            write(out/'heel_job.json',job)
            while True:
                await asyncio.sleep(1);status=await call('get_blender_job',job_id=job['job_id'])
                if status['status']!='running':break
            assert status['status']=='complete',status
            heel=json.loads(Path(status['result_file']).read_text(encoding='utf-8'));write(out/'heel_measurement.json',heel)
            bridge=make_bridge(rig,walked['bake'],walked['program'],Plan.from_dict(clips[1]['plan']),heel,lib)
            sid=await create();await call('set_plan',session_id=sid,plan_json=json.dumps(bridge.to_dict()))
            authored=await save(sid,'bridge_authored')
            print(json.dumps(dict(stage='bridge_solved',diagnostics=authored['bake']['diagnostics'],settings=bridge.metadata['stopping_study'])),flush=True)
            assert all(d['status']=='passed' for d in authored['bake']['diagnostics']),'Bridge contact targets remain unreachable; preserve the saved candidate and revise its motion before assembly'
            baked=Plan(name=bridge.name,rig=rig.name,fps=60,priority=bridge.priority,intent=bridge.intent,export_target=bridge.export_target)
            b=authored['bake'];prog=compile_plan(bridge,lib)
            for f in range(b['frames']):baked.beats.append(Beat(f'f{f}',t=f/60,dur=0,ease='linear',
                joint_quaternions={j:qs[f] for j,qs in b['local_quats'].items()},root_offset=b['root_pos'][f]))
            carry_events(baked,prog);baked.gameplay_root_keys=copy.deepcopy(bridge.gameplay_root_keys)
            baked.metadata=dict(source_authoring=bridge.to_dict(),control_policy='Contact guides were explicitly baked into character poses before sequence assembly; original editable controls are retained here.')
            await call('release_session_engine',session_id=sid)
            sequence=[dict(plan=walked['plan'],transition=0),dict(plan=baked.to_dict(),transition=0,root_alignment='absolute')]+copy.deepcopy(clips[2:])
            sid=await create();change=await call('assemble_sequence',session_id=sid,name='measured_stop_and_cast',clips=sequence)
            unfit=await save(sid,'stopped_unfitted')
            fit=await call('fit_model_ground',session_id=sid,clearance=.005,smooth_seconds=.12,subsamples=2)
            stopped=await save(sid,'stopped')
            points={'left_heel':dict(joint='foot_l',offset=heel['offset']),'right_toe':dict(joint='ball_r')}
            measured=await call('inspect_motion_landmarks',session_id=sid,landmarks=points,start_time=172/60,end_time=205/60,subsamples=2)
            assert stopped['program']['markers']==unfit['program']['markers']
            export=await call('export_for_roblox',session_id=sid,serve=False)
            await call('release_session_engine',session_id=sid)
            folder=out/'baseline';folder.mkdir()
            for name in ('rig','plan','program','bake'):(folder/(name+'.json')).write_bytes((previous/(name+'.json')).read_bytes())
            report=dict(status='authored_and_measured',implementation_hash=IMPLEMENTATION_HASH,source_asset=profile['mesh_source'],
                walk_fit=walk_fit,heel=heel,bridge_diagnostics=authored['bake']['diagnostics'],sequence=change,fit=fit,
                planted_window=measured,export=export,markers=stopped['program']['markers'],
                settings=bridge.metadata['stopping_study'],
                scope='Editable original-skin stopping bridge authored through public Animation MCP controls. Numerical completion does not establish visual or AAA acceptance.')
            write(out/'report.json',report)
            print(json.dumps(dict(stage='complete',frames=change['frames'],fit=fit,heel_drift=measured['landmarks']['left_heel']['max_displacement_from_start'])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--reuse-walk',type=Path)
    asyncio.run(main(p.parse_args()))
