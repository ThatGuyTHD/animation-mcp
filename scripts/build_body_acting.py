"""Editable landing and cast acting on the unchanged sourced mannequin."""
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
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_joint_motion_protocol import unpack


def read(path):return json.loads(path.read_text(encoding='utf-8'))


def write(path,value):
    if path.exists():raise FileExistsError(path)
    path.write_text(json.dumps(value,indent=2),encoding='utf-8')


def make_layers(rig,bake):
    def key(frame,joints=None,root=None,quats=None):
        result=dict(time=frame/120,ease='spline')
        if joints is not None:result['joints']=joints
        if root is not None:result['root_offset']=root
        if quats is not None:result['joint_quaternions']=quats
        return result
    landing_joints=('pelvis','spine_01','spine_02','spine_03','Head')
    zero={j:[0,0,0] for j in landing_joints}
    landing=[key(0,zero,[0,0,0]),key(368,zero,[0,0,0]),
        key(390,dict(pelvis=[-.5,0,0],spine_01=[-.5,0,0],spine_02=[-.5,0,0],spine_03=[0,0,0],Head=[0,0,0]),[0,-.02,0]),
        key(402,dict(pelvis=[-2,0,.5],spine_01=[-2,0,0],spine_02=[-2.5,0,-.5],spine_03=[-1.5,0,-.5],Head=[4,0,0]),[-.03,-.115,.012]),
        key(420,dict(pelvis=[0,0,0],spine_01=[-1,0,0],spine_02=[-1,0,0],spine_03=[-.5,0,0],Head=[2,0,0]),[-.008,-.035,.004]),
        key(440,dict(pelvis=[0,0,0],spine_01=[.5,0,0],spine_02=[.6,0,0],spine_03=[.4,0,0],Head=[-.5,0,0]),[0,0,0]),
        key(456,zero,[0,0,0]),key(750,zero,[0,0,0])]
    pose={j:qs[636] for j,qs in bake['local_quats'].items()}
    positions,rotations=world_transforms(rig,pose,bake['root_pos'][636])
    axes={}
    for side in ('l','r'):
        upper,lower,hand=('upperarm_'+side,'lowerarm_'+side,'hand_'+side)
        forearm=K.vsub(positions[hand],positions[lower]);toward_shoulder=K.vsub(positions[upper],positions[lower])
        axis=K.vnorm(K.vcross(forearm,toward_shoulder))
        assert K.vlen(axis)>.9
        axes[side]=K.qrot(K.qconj(rotations[lower]),axis)
    direction=K.vsub(positions['hand_l'],positions['pelvis']);direction=K.vnorm((direction[0],0,direction[2]))
    def arm_quats(left,right):
        result={}
        for side,angle in [('l',left),('r',right)]:
            q=K.q_axis_angle(axes[side],math.radians(angle));result['lowerarm_'+side]=list(q)
            if side=='l':
                hand=pose['hand_l']
                result['hand_l']=list(K.qmul(K.qmul(K.qconj(hand),K.qconj(q)),hand))
        return result
    body=('pelvis','spine_01','spine_02','spine_03')
    zero_body={j:[0,0,0] for j in body}
    def cast(frame,joints,along,lower,left,right):
        return key(frame,joints,[along*direction[0],lower,along*direction[2]],arm_quats(left,right))
    casting=[cast(0,zero_body,0,0,0,0),cast(568,zero_body,0,0,0,0),
        cast(608,dict(pelvis=[1,-1,-1],spine_01=[1,-2,-1],spine_02=[1,-3,-1.5],spine_03=[0,-2,-1.5]),-.025,-.02,8,10),
        cast(636,dict(pelvis=[1.5,-3,-2],spine_01=[2,-4,-3],spine_02=[2,-5,-4],spine_03=[1,-4,-3]),-.085,-.10,26,32),
        cast(650,dict(pelvis=[-1,3,1],spine_01=[-1.5,3,2],spine_02=[-2.5,5,3.5],spine_03=[-2,4,2.5]),.09,-.05,0,18),
        cast(666,dict(pelvis=[2,-1,-2],spine_01=[1,-2,-2],spine_02=[1.5,-3,-3],spine_03=[1,-4,-2]),-.025,-.02,10,26),
        cast(690,dict(pelvis=[0,0,0],spine_01=[0,1,0],spine_02=[-.5,1,0],spine_03=[-.5,1,0]),0,0,2,10),
        cast(714,zero_body,0,0,0,0),cast(750,zero_body,0,0,0,0)]
    gaze=[key(0,dict(neck_01=[0,0,0],Head=[0,0,0])),key(466,dict(neck_01=[0,0,0],Head=[0,0,0])),
        key(568,dict(neck_01=[0,6,0],Head=[0,12,0])),key(636,dict(neck_01=[0,10,0],Head=[2,22,3])),
        key(650,dict(neck_01=[0,1,0],Head=[0,5,0])),key(666,dict(neck_01=[0,8,0],Head=[1,18,1])),
        key(690,dict(neck_01=[0,4,0],Head=[0,10,0])),key(730,dict(neck_01=[0,0,0],Head=[0,0,0])),
        key(750,dict(neck_01=[0,0,0],Head=[0,0,0]))]
    return dict(layers=[dict(id='landing_compression',keys=landing),dict(id='cast_impulse',keys=casting),dict(id='cast_gaze',keys=gaze)],
        controls=dict(cast_direction=list(direction),elbow_flexion_axes=axes,landing_frame=392,compression_frame=402,release_frame=650),
        intent='Absorb the stopping footfall, anticipate and recoil through the torso, keep the head involved in the casting direction.',
        scope='Authored motion offsets on an existing unchanged sourced skin. Amounts are candidates for playback review, not an automatic quality guarantee.')


async def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/skin_anchors/protocol_r1/fitted'
    profile=read(source/'rig.json');rig=RigProfile.load(profile);bake=read(source/'bake.json')
    source_hash=hashlib.sha256((source/'plan.json').read_bytes()).hexdigest()
    plan=read(source/'plan.json');plan['metadata']=dict(source_plan_file=str(source/'plan.json'),source_plan_sha256=source_hash,
        intent='Body acting over the preserved anchored stopping performance; original model and cue timing retained.')
    layers=read(args.layers.resolve()) if args.layers else make_layers(rig,bake)
    write(out/'layers.json',layers)
    params=StdioServerParameters(command=sys.executable,args=['-m','animation_mcp.server'],cwd=str(root),
        env={**os.environ,'ANIMMCP_STATE_DIR':str(out/'state'),'ANIMMCP_EXPORT_DIR':str(out/'exports')})
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send,read_timeout_seconds=timedelta(seconds=900)) as client:
            await client.initialize()
            async def call(name,**kw):return unpack(await client.call_tool(name,kw))
            sid=(await call('create_rig_session',rig=rig.name,rig_profile=profile,engine='fallback',fps=120))['session_id']
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            async def save(label):
                await call('solve_animation',session_id=sid)
                state=read(out/'state'/(sid+'.json'));folder=out/label;folder.mkdir()
                for name,data in [('rig',profile),('plan',state['plan']),('program',state['program']),('bake',state['bake'])]:write(folder/(name+'.json'),data)
                return state
            baseline=await save('baseline');assert baseline['bake']==bake
            # Foot guides replay the original ankle paths during the cast. Their
            # sparse semantic contact spans remain independent of the acting keys.
            plan=copy.deepcopy(baseline['plan'])
            guides={side:[] for side in ('l','r')}
            for f in range(bake['frames']):
                p,q=world_transforms(rig,{j:qs[f] for j,qs in bake['local_quats'].items()},bake['root_pos'][f])
                for side in ('l','r'):guides[side].append(dict(time=f/120,position=list(p['foot_'+side]),quaternion=list(q['foot_'+side]),ease='linear'))
            for side in ('l','r'):
                identifier=side+'_cast'
                plan['objects'][identifier+'_guide']=dict(keys=guides[side])
                plan['constraints'].append(dict(id=identifier,kind='grip',chain='leg_'+side,target_object=identifier+'_guide',
                    from_beat='f270',to_beat='f363',fade_in=.15,fade_out=.15,blend_space='effector',
                    preserve_bend=True,tolerance=.002,effector_offset=[0,0,0]))
            await call('set_plan',session_id=sid,plan_json=json.dumps(plan))
            guided=await save('guided')
            results=[]
            for layer in layers['layers']:
                results.append(await call('add_pose_layer',session_id=sid,stage='before_contacts',layer_id=layer['id'],keys=layer['keys']))
            # Replacement must retain order; invalid edits must preserve revision.
            results.append(await call('add_pose_layer',session_id=sid,stage='before_contacts',
                layer_id=layers['layers'][0]['id'],keys=layers['layers'][0]['keys']))
            before=await call('get_plan',session_id=sid)
            invalid=await client.call_tool('add_pose_layer',dict(session_id=sid,stage='before_contacts',layer_id='invalid',keys=[dict(time=99)]))
            after=await call('get_plan',session_id=sid)
            assert invalid.isError and before==after
            write(out/'invalid_edit.json',dict(is_error=True,source_unchanged=True,source_hash=before['source_hash'],
                error=[c.text for c in invalid.content if hasattr(c,'text')]))
            authored=await save('authored')
            assert authored['plan']['beats']==guided['plan']['beats']
            assert authored['plan']['constraints']==guided['plan']['constraints']
            assert authored['program']['markers']==baseline['program']['markers']
            assert authored['program']['gameplay_root']==baseline['program']['gameplay_root']
            print(json.dumps(dict(stage='authored',layers=results,diagnostics=authored['bake']['diagnostics'])),flush=True)
            supports=copy.deepcopy(read(source.parent/'report.json')['supports'])
            for side,vertex in [('l',308),('r',2048)]:
                supports[side+'_cast']=dict(joints=['foot_'+side,'ball_'+side,'ball_leaf_'+side],constraint_id=side+'_cast',
                    clearance=.005,mode='contact',tangent_anchor=dict(mesh='Mannequin',vertex=vertex))
            fit=await call('fit_model_supports',session_id=sid,supports=supports,max_adjustment=.15,tolerance=.001,iterations=10,subsamples=2)
            fitted=await save('fitted')
            assert fitted['plan']['pose_layers']==authored['plan']['pose_layers']
            assert fitted['plan']['beats']==authored['plan']['beats']
            assert fitted['bake']['root_pos']==authored['bake']['root_pos']
            assert fitted['program']['gameplay_root']==baseline['program']['gameplay_root']
            assert fitted['program']['markers']==baseline['program']['markers']
            measured={}
            for label,span,names in [('landing',(320,428),('l','r')),('cast',(558,708),('l_cast','r_cast'))]:
                regions={name:copy.deepcopy(supports[name]) for name in names}
                for spec in regions.values():
                    if 'tangent_anchor' in spec:spec['track_vertex']={k:spec['tangent_anchor'][k] for k in ('mesh','vertex')}
                measured[label]=await call('inspect_model_regions',session_id=sid,regions=regions,
                    start_time=span[0]/120,end_time=span[1]/120,include_samples=True)
            exported=await call('export_for_roblox',session_id=sid,serve=False)
            report=dict(status='authored_fitted',implementation_hash=IMPLEMENTATION_HASH,session_id=sid,revision=fitted['revision'],
                source_plan_file=str(source/'plan.json'),source_plan_sha256=source_hash,source_asset=profile['mesh_source'],
                source_bake_exactly_reproduced=True,sparse_layers_retained=True,markers_and_gameplay_root_retained=True,
                invalid_edit_preserved=True,supports=supports,fit=fit,measurements=measured,export=exported,
                scope='Public MCP editable pre-contact acting layers and actual original-skin support fit. Artistic and gameplay acceptance remain separate.')
            await call('release_session_engine',session_id=sid)
    async with stdio_client(params) as (recv,send):
        async with ClientSession(recv,send) as client:
            await client.initialize();restored=unpack(await client.call_tool('get_plan',dict(session_id=sid)))
            assert restored['plan']==fitted['plan'] and restored['revision']==report['revision']
            report['restart_restored']=True
    write(out/'report.json',report)
    print(json.dumps(dict(status=report['status'],fit=fit)),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);parser.add_argument('--layers',type=Path)
    asyncio.run(main(parser.parse_args()))
