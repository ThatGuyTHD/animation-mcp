"""Check a filtered lift envelope across measured native motion studies."""
import argparse
import copy
import json
import math
from pathlib import Path

from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import measure_part_ground
from animation_mcp.library import Library
from animation_mcp.motion_studies import KINDS,build_study
from animation_mcp.surface_ground import lift_from_measurements
from probe_ground_lift_smoothing import filtered_upper,refined_upper,stats


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);lib=Library();rows=[]
    for name in ('r6_classic','r15_native'):
        rig=lib.rig(name)
        for fps in (30,60,120):
            for kind in KINDS:
                plan=build_study(kind,rig,fps=fps);program=compile_plan(plan,lib)
                engine=FallbackEngine();engine.new_scene(rig.raw,fps);engine.solve(program);bake=engine.bake()
                measurement=measure_part_ground(rig,bake,4)
                old=lift_from_measurements(plan,program,bake,measurement,clearance=.002,smooth_seconds=.12)
                required=[0.]*bake.frames
                for s in measurement['samples']:
                    amount=max(0.,measurement['ground_y']+.002-s['minimum_y'])
                    for f in {math.floor(s['frame']),math.ceil(s['frame'])}:required[f]=max(required[f],amount)
                envelope=old.metadata['surface_ground_fit']['lifts']
                new=refined_upper(required,envelope,math.ceil(.12*fps/2),plan.loop) if args.refined else filtered_upper(required,math.ceil(.12*fps/2),plan.loop)
                before=stats(bake,measurement,old.metadata['surface_ground_fit']['lifts']);after=stats(bake,measurement,new)
                assert after['minimum_clearance']>=.002-1e-8
                assert after['peak_lift']<=max(required)+1e-12
                if plan.loop:assert new[0]==new[-1]
                candidate=copy.deepcopy(bake)
                candidate.root_pos=[(p[0],p[1]+d,p[2]) for p,d in zip(bake.root_pos,new)]
                dense=measure_part_ground(rig,candidate,8)
                dense_clearance=min(s['minimum_y']-dense['ground_y'] for s in dense['samples'])
                row=dict(label=f'{name}_{kind}_{fps}',fps=fps,frames=bake.frames,loop=plan.loop,
                    current=before,filtered=after,denser_minimum_clearance=dense_clearance)
                rows.append(row)
            print(json.dumps(dict(rig=name,fps=fps,completed=len(rows))),flush=True)
    report=dict(status='probe_complete',production_changed=False,method='refined' if args.refined else 'filtered',cases=rows,
        root_acceleration_regressions=[r['label'] for r in rows if r['filtered']['peak_vertical_acceleration']>r['current']['peak_vertical_acceleration']+1e-7],
        correction_acceleration_regressions=[r['label'] for r in rows if r['filtered']['peak_added_acceleration']>r['current']['peak_added_acceleration']+1e-7],
        denser_intrusions=[r['label'] for r in rows if r['denser_minimum_clearance']<0],
        scope='Nine procedural starting studies on two native profiles at three FPS values; floor-lift numerical behavior, not artistic acceptance.')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='cases'}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--refined',action='store_true');main(p.parse_args())
