"""Measure the authored world rotation and trajectory changes, without a quality score."""
import argparse
import json
import math
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.library import RigProfile
from animation_mcp.sessions import IMPLEMENTATION_HASH


def read(path):return json.loads(path.read_text(encoding='utf-8'))


def orientations(bake, rig):
    result={j:[] for j in rig.order}
    for f in range(bake['frames']):
        for j in rig.order:
            parent=rig.parent(j)
            q=K.qmul(result[parent][f],bake['local_quats'][j][f]) if parent else bake['local_quats'][j][f]
            result[j].append(K.qnorm(q))
    return result


def signed_turn(before, after, axis):
    delta=K.qnorm(K.qmul(after,K.qconj(before)))
    if delta[3]<0:delta=tuple(-v for v in delta)
    return math.degrees(2*math.atan2(K.vdot(delta[:3],axis),delta[3]))


def measure(folder):
    controls=read(folder/'controls.json')
    variants={v:read(folder/'cast'/v/'bake.json') for v in ('baseline','authored','fitted')}
    rig=RigProfile.load(read(folder/'cast/fitted/rig.json'))
    original=variants['baseline'];old_rot=orientations(original,rig)
    axis=controls['rotation_axis'];direction=controls['direction'];rows={}
    for variant,bake in variants.items():
        world=orientations(bake,rig);joints={}
        for j in ('spine_01','spine_02','spine_03','clavicle_l','clavicle_r','Head','hand_l'):
            degrees=[signed_turn(old_rot[j][f],world[j][f],axis) for f in range(bake['frames'])]
            peak=max(range(650,742),key=lambda f:degrees[f])
            trajectory=[K.vdot(p,direction) for p in bake['world_pos'][j]]
            joints[j]=dict(max_world_rotation_change=max(K.q_angle_deg(a,b) for a,b in zip(old_rot[j],world[j])),
                peak_added_forward_turn=degrees[peak],peak_added_forward_frame=peak,
                at_release_turn=degrees[650],max_position_change=max(K.vdist(a,b) for a,b in zip(original['world_pos'][j],bake['world_pos'][j])),
                release_to_hold_travel=trajectory[666]-trajectory[650],
                samples=[dict(frame=f,time=f/bake['fps'],world_turn=degrees[f],forward_position=trajectory[f]) for f in range(568,751)])
        layer_peaks={}
        for layer in controls['layers']:
            j=next(iter(layer['keys'][0]['joint_quaternions']))
            magnitude=[K.q_angle_deg(a,b) for a,b in zip(original['local_quats'][j],bake['local_quats'][j])]
            frame=max(range(650,742),key=lambda f:magnitude[f])
            layer_peaks[j]=dict(frame=frame,time=frame/bake['fps'],local_rotation_change=magnitude[frame])
        rows[variant]=dict(joints=joints,layer_peaks=layer_peaks,
            max_root_change=max(K.vdist(a,b) for a,b in zip(original['root_pos'],bake['root_pos'])),
            foot_position_change={j:max(K.vdist(a,b) for a,b in zip(original['world_pos'][j],bake['world_pos'][j]))
                                  for j in ('foot_l','foot_r','ball_l','ball_r')},
            unchanged_windows=[dict(first=a,last=b,max_joint_position_change=max(K.vdist(original['world_pos'][j][f],bake['world_pos'][j][f])
                for j in rig.order for f in range(a,b+1))) for a,b in ((0,568),(744,750))])
    return dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,source=str(folder),rotation_axis=axis,direction=direction,
        variants=rows,scope='Actual world orientations and joint paths compared with the preserved source. Peak timing and rotation are geometry; more motion does not imply better acting or physical dynamics.')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();result=measure(args.source.resolve())
    with args.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,allow_nan=False)
    print(json.dumps({v:dict(layer_peaks=row['layer_peaks'],root=row['max_root_change'],feet=row['foot_position_change'],
        chest={k:x for k,x in row['joints']['spine_03'].items() if k!='samples'}) for v,row in result['variants'].items()}))
