"""Compare conservative floor-lift curves without changing production code."""
import argparse
import copy
import json
import math
from pathlib import Path

from animation_mcp.geometry import measure_part_ground
from animation_mcp.library import RigProfile
from animation_mcp.schemas import BakeResult


def filtered_upper(required, radius, loop=False):
    values=list(required)
    if loop and len(values)>1:
        values[0]=max(values[0],values[-1]);values=values[:-1]
    n=len(values)
    def at(i):return i % n if loop else min(n-1,max(0,i))
    dilated=[max(values[at(i+d)] for d in range(-radius,radius+1)) for i in range(n)]
    weights=[(1-(d/(radius+1))**2)**3 for d in range(-radius,radius+1)]
    denominator=math.fsum(weights)
    smoothed=[max(values[i],math.fsum(w*dilated[at(i+d)] for d,w in zip(range(-radius,radius+1),weights))/denominator) for i in range(n)]
    return smoothed+[smoothed[0]] if loop and len(required)>1 else smoothed


def filter_curve(curve, radius, loop=False):
    values=list(curve[:-1] if loop and len(curve)>1 else curve);n=len(values)
    def at(i):return i % n if loop else min(n-1,max(0,i))
    weights=[(1-(d/(radius+1))**2)**3 for d in range(-radius,radius+1)]
    denominator=math.fsum(weights)
    result=[math.fsum(w*values[at(i+d)] for d,w in zip(range(-radius,radius+1),weights))/denominator for i in range(n)]
    return result+[result[0]] if loop and len(curve)>1 else result


def refined_upper(required, envelope, radius, loop=False):
    base=filter_curve(envelope,radius,loop)
    correction=filtered_upper([max(0.,a-b) for a,b in zip(required,base)],radius,loop)
    peak=max(required)
    result=[max(r,min(peak,a+b)) for r,a,b in zip(required,base,correction)]
    if loop and len(result)>1:result[0]=result[-1]=max(result[0],result[-1])
    return result


def stats(bake, measurement, lifts):
    n=bake.frames;y=[p[1]+d for p,d in zip(bake.root_pos,lifts)]
    gaps=[]
    for s in measurement['samples']:
        f=s['frame'];i=int(f);j=min(n-1,i+1);u=f-i
        gaps.append(s['minimum_y']-measurement['ground_y']+(1-u)*lifts[i]+u*lifts[j])
    return dict(minimum_clearance=min(gaps),maximum_clearance=max(gaps),mean_clearance=math.fsum(gaps)/len(gaps),
        peak_lift=max(lifts),mean_lift=math.fsum(lifts)/n,
        peak_vertical_speed=max(abs(b-a)*bake.fps for a,b in zip(y,y[1:])),
        peak_vertical_acceleration=max(abs(c-2*b+a)*bake.fps**2 for a,b,c in zip(y,y[1:],y[2:])),
        peak_added_acceleration=max(abs(c-2*b+a)*bake.fps**2 for a,b,c in zip(lifts,lifts[1:],lifts[2:])))


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    base=root/'exports/quality_upgrade/current_retarget'
    state=json.loads(next((base/'ground_fit_r1/state').glob('*.json')).read_text(encoding='utf-8'))
    profile=json.loads((base/'protocol_r3/layered_cast_r6_classic/rig.json').read_text(encoding='utf-8'))
    bake=BakeResult.from_dict(json.loads((base/'protocol_r3/layered_cast_r6_classic/bake.json').read_text(encoding='utf-8')))
    fit=state['plan']['metadata']['surface_ground_fit'];measurement=fit['before'];clearance=fit['clearance']
    required=[0.]*bake.frames
    for s in measurement['samples']:
        amount=max(0.,measurement['ground_y']+clearance-s['minimum_y'])
        for f in {math.floor(s['frame']),math.ceil(s['frame'])}:required[f]=max(required[f],amount)
    curves={'source':[0.]*bake.frames,'current':fit['lifts']}
    for multiplier in (.5,1,2):
        curves[f'filtered_{multiplier:g}']=filtered_upper(required,math.ceil(fit['smooth_seconds']*bake.fps*multiplier))
        curves[f'refined_{multiplier:g}']=refined_upper(required,fit['lifts'],math.ceil(fit['smooth_seconds']*bake.fps*multiplier))
    rows={name:stats(bake,measurement,curve) for name,curve in curves.items()}
    for name in curves:
        if name=='source':continue
        assert rows[name]['minimum_clearance']>=clearance-1e-8
    # Independently recompute FK and oriented bounds for the middle candidate.
    candidate=copy.deepcopy(bake)
    candidate.root_pos=[(p[0],p[1]+d,p[2]) for p,d in zip(bake.root_pos,curves['filtered_1'])]
    measured=measure_part_ground(RigProfile.load(profile),candidate,subsamples=4)
    fk_clearance=min(s['minimum_y']-measured['ground_y'] for s in measured['samples'])
    assert abs(fk_clearance-rows['filtered_1']['minimum_clearance'])<1e-9
    report=dict(status='probe_complete',production_changed=False,case='layered_cast_r6_classic',fps=bake.fps,frames=bake.frames,
        clearance=clearance,smooth_seconds=fit['smooth_seconds'],measurements=rows,independent_fk_clearance=fk_clearance,
        scope='Scalar root-lift curves with preserved rotations and horizontal motion. Smoothing can raise feet further above the floor; no support, grip or artistic acceptance.')
    for name,data in [('report',report),('curves',curves)]:
        (out/(name+'.json')).write_text(json.dumps(data,indent=2),encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);main(p.parse_args())
