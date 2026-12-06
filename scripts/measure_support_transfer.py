"""Measure pelvis placement along the support line, not physical load or artistic quality."""
import argparse
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def measure(folder):
    controls=read(folder/'controls.json')
    rear,lead=controls['rear_support'],controls['leading_support']
    axis=K.vsub(lead,rear);length2=K.vdot(axis,axis);length=length2**.5
    data={v:read(folder/'cast'/v/'bake.json') for v in ('baseline','steered','fitted')}
    base=data['baseline'];rows={}
    for variant,bake in data.items():
        ps=bake['world_pos']['pelvis']
        fractions=[K.vdot(K.vsub(p,rear),axis)/length2 for p in ps]
        rows[variant]=dict(samples=[dict(frame=f,time=f/bake['fps'],support_fraction=fractions[f],
                         pelvis_position=ps[f]) for f in range(552,751)],
                         anticipation_fraction=fractions[636],release_fraction=fractions[650],
                         hold_fraction=fractions[666],late_hold_fraction=fractions[690],
                         anticipation_to_release_distance=(fractions[650]-fractions[636])*length,
                         max_visual_root_change=max(K.vdist(a,b) for a,b in zip(bake['root_pos'],base['root_pos'])),
                         max_vertical_root_change=max(abs(a[1]-b[1]) for a,b in zip(bake['root_pos'],base['root_pos'])),
                         foot_pivot_change={side:max(K.vdist(bake['world_pos']['foot_'+side][f],base['world_pos']['foot_'+side][f])
                                                    for f in range(558,709)) for side in ('l','r')},
                         unchanged_windows=[dict(first=a,last=b,max_root_change=max(K.vdist(bake['root_pos'][f],base['root_pos'][f])
                                                    for f in range(a,b+1))) for a,b in ((0,568),(730,750))])
    return dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,source=str(folder),support_line_length=length,
                rear_support=rear,leading_support=lead,variants=rows,
                scope='Pelvis projection on the horizontal line between measured ankle supports. A geometric placement fraction is not a center of mass, physical load estimate, balance certificate or quality score.')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();result=measure(args.source.resolve())
    with args.output.open('x',encoding='utf-8') as stream:json.dump(result,stream,indent=2,allow_nan=False)
    print(json.dumps({**result,'variants':{name:{k:v for k,v in row.items() if k!='samples'} for name,row in result['variants'].items()}}))
