"""Describe the actual authored change without treating amplitude as quality."""
import argparse
import json
import math
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    root=args.source.resolve();data={name:json.loads((root/name/'bake.json').read_text(encoding='utf-8')) for name in ('baseline','guided','authored','fitted')}
    baseline,fitted=data['baseline'],data['fitted'];fps=fitted['fps']
    direction=json.loads((root/'layers.json').read_text(encoding='utf-8'))['controls']['cast_direction']
    def projection(bake,f):return K.vdot(bake['world_pos']['hand_l'][f],direction)
    def bend(bake,f,side):
        wp=bake['world_pos'];a=K.vnorm(K.vsub(wp['calf_'+side][f],wp['thigh_'+side][f]));b=K.vnorm(K.vsub(wp['foot_'+side][f],wp['calf_'+side][f]))
        return math.degrees(math.acos(max(-1,min(1,K.vdot(a,b)))))
    unchanged=[]
    for start,end in ((0,307),(730,750)):
        unchanged.append(dict(first_frame=start,last_frame=end,
            max_joint_position_difference=max(K.vdist(baseline['world_pos'][j][f],fitted['world_pos'][j][f]) for j in fitted['joints'] for f in range(start,end+1)),
            max_local_quaternion_component_difference=max(abs(a-b) for j in fitted['joints'] for f in range(start,end+1)
                for a,b in zip(baseline['local_quats'][j][f],fitted['local_quats'][j][f]))))
    report=dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,fps=fps,frames=fitted['frames'],
        source_only_guides_max_joint_difference=max(K.vdist(baseline['world_pos'][j][f],data['guided']['world_pos'][j][f]) for j in fitted['joints'] for f in range(fitted['frames'])),
        landing=dict(contact_frame=392,compression_frame=402,root_offset=K.vsub(fitted['root_pos'][402],baseline['root_pos'][402]),
            knee_bend_deg={label:{side:bend(bake,402,side) for side in ('l','r')} for label,bake in [('baseline',baseline),('fitted',fitted)]}),
        cast=dict(direction=direction,anticipation_frame=636,release_frame=650,
            hand_advance_toward_direction={label:projection(bake,650)-projection(bake,636) for label,bake in [('baseline',baseline),('fitted',fitted)]},
            maximum_hand_projection_frame=max(range(636,667),key=lambda f:projection(fitted,f)),
            sampled_projection={label:[dict(frame=f,value=projection(bake,f)) for f in range(568,715)] for label,bake in [('baseline',baseline),('fitted',fitted)]}),
        unchanged_windows=unchanged,
        scope='Canonical motion geometry only. Direction comes from the original casting hand, not a scene target. More bend, displacement or speed is not a quality score or balance proof.')
    for row in unchanged:assert row['max_joint_position_difference']<1e-10 and row['max_local_quaternion_component_difference']<1e-12
    assert abs(report['landing']['root_offset'][1]+.115)<1e-10
    assert report['cast']['hand_advance_toward_direction']['fitted']>.8
    assert not args.output.exists();args.output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({**report,'cast':{k:v for k,v in report['cast'].items() if k!='sampled_projection'}}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True);main(p.parse_args())
