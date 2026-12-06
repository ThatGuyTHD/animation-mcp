"""Measure a replacement's follow-through without rating its animation quality."""
import argparse
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    source=args.source.resolve();variants={name:json.loads((source/'cast'/name/'bake.json').read_text(encoding='utf-8'))
                                         for name in args.variants}
    direction=(-.5971936812480801,0,.8020970683635281);rows={}
    for name,bake in variants.items():
        channels={'visual_root':bake['root_pos'],**{j:bake['world_pos'][j] for j in ('pelvis','spine_03','hand_l')}}
        metrics={}
        for joint,positions in channels.items():
            values=[K.vdot(p,direction) for p in positions]
            metrics[joint]=dict(at_release=values[650],at_666=values[666],
                backward_distance_by_680=values[650]-min(values[650:681]),
                maximum_forward_frame=max(range(636,681),key=lambda f:values[f]),
                samples=[dict(frame=f,time=f/bake['fps'],projection=values[f]) for f in range(636,731)])
        rows[name]=metrics
    baseline=variants['baseline'];unchanged={}
    for name,bake in variants.items():
        if name=='baseline':continue
        unchanged[name]=[]
        for start,end in [(0,650),(730,750)]:
            unchanged[name].append(dict(first=start,last=end,
                max_joint_position_difference=max(K.vdist(baseline['world_pos'][j][f],bake['world_pos'][j][f])
                    for j in bake['joints'] for f in range(start,end+1)),
                max_root_difference=max(K.vdist(baseline['root_pos'][f],bake['root_pos'][f]) for f in range(start,end+1))))
    result=dict(status='measured',implementation_hash=IMPLEMENTATION_HASH,direction=direction,
                variants=rows,unchanged_windows=unchanged,
                scope='Actual canonical world-point projection over the release/recovery. Lower recoil is the authored intent, not a quality score or physics/balance proof.')
    with args.output.open('x',encoding='utf-8') as stream:json.dump(result,stream,indent=2)
    print(json.dumps({**result,'variants':{v:{j:{k:n for k,n in data.items() if k!='samples'} for j,data in row.items()} for v,row in rows.items()}}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--variants',nargs='+',default=['baseline','authored','fitted']);main(p.parse_args())
