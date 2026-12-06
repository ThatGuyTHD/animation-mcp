"""Compare final floor fitting to the preserved wheel across native studies."""
import argparse
import importlib.util
import json
from pathlib import Path
import zipfile

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import measure_part_ground
from animation_mcp.library import Library
from animation_mcp.motion_studies import KINDS,build_study
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.surface_ground import fit_surface_ground
from verify_sequence_objects_protocol import read,write,binding


def metrics(bake,lifts,loop):
    def peaks(values):
        velocities=[(values[i+1]-values[i])*bake.fps for i in range(len(values)-1)]
        pairs=list(zip(velocities,velocities[1:]))
        if loop and velocities:pairs.append((velocities[-1],velocities[0]))
        return max(map(abs,velocities),default=0.),max((abs(b-a)*bake.fps for a,b in pairs),default=0.)
    speed,acceleration=peaks([p[1] for p in bake.root_pos]);_,added=peaks(lifts)
    return dict(peak_vertical_speed=speed,peak_vertical_acceleration=acceleration,peak_added_acceleration=added)


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    previous=root/'exports/quality_upgrade/current_retarget/package_r2/report.json';package=read(previous)
    wheel=Path(package['wheel']);assert binding(wheel)['sha256']==package['sha256']
    with zipfile.ZipFile(wheel) as archive:source=archive.read('animation_mcp/surface_ground.py')
    baseline_file=out/'baseline_surface_ground.py';baseline_file.write_bytes(source)
    spec=importlib.util.spec_from_file_location('animation_mcp.ground_lift_baseline',baseline_file)
    baseline=importlib.util.module_from_spec(spec);spec.loader.exec_module(baseline)
    lib=Library();rows=[]
    def solve(plan,rig):
        program=compile_plan(plan,lib);e=FallbackEngine();e.new_scene(rig.raw,program.fps);e.solve(program)
        return program,e.bake()
    for name in ('r6_classic','r15_native'):
        rig=lib.rig(name)
        for fps in (30,60,120):
            for kind in KINDS:
                label=f'{name}_{kind}_{fps}';plan=build_study(kind,rig,fps=fps);program,bake=solve(plan,rig)
                measurement=measure_part_ground(rig,bake,4)
                old=baseline.lift_from_measurements(plan,program,bake,measurement,clearance=.002,smooth_seconds=.12)
                new=fit_surface_ground(plan,program,bake,rig,lib,clearance=.002,smooth_seconds=.12,subsamples=4)
                _,old_bake=solve(old,rig);new_program,new_bake=solve(new,rig)
                ground=new.metadata['surface_ground_fit'];smoothing=ground['smoothing']
                before=metrics(old_bake,old.metadata['surface_ground_fit']['lifts'],plan.loop)
                after=metrics(new_bake,ground['lifts'],plan.loop)
                for key,value in before.items():assert after[key]<=value+1e-8*max(1.,value),label
                assert new_program.frames==program.frames and new_program.markers==program.markers
                assert max(K.q_angle_deg(a,b) for j in bake.joints for a,b in zip(bake.local_quats[j],new_bake.local_quats[j]))<1e-5
                assert max(abs(a[i]-b[i]) for a,b in zip(bake.root_pos,new_bake.root_pos) for i in (0,2))<1e-12
                assert [f for f,_ in program.gameplay_root]==[f for f,_ in new_program.gameplay_root]
                assert max((K.vdist(a,b) for (_,a),(_,b) in zip(program.gameplay_root,new_program.gameplay_root)),default=0.)<1e-12
                assert max(ground['lifts'])<=max(old.metadata['surface_ground_fit']['lifts'])+1e-12
                if plan.loop:assert ground['lifts'][0]==ground['lifts'][-1]
                dense=measure_part_ground(rig,new_bake,8);dense_min=min(s['minimum_y']-dense['ground_y'] for s in dense['samples'])
                assert dense_min>=0,label
                row=dict(label=label,fps=fps,frames=bake.frames,loop=plan.loop,
                    old=before,new=after,smoothing=smoothing,minimum_clearance=ground['minimum_clearance'],
                    denser_minimum_clearance=dense_min,mean_floor_gap=sum(s['minimum_y']-dense['ground_y'] for s in dense['samples'])/len(dense['samples']),
                    rotations_cues_horizontal_and_gameplay_preserved=True)
                rows.append(row)
            print(json.dumps(dict(rig=name,fps=fps,cases=len(rows))),flush=True)
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,baseline_wheel=binding(wheel),
        cases=rows,filtered_cases=sum(r['smoothing']['method']=='filtered_envelope' for r in rows),
        retained_cases=[r['label'] for r in rows if r['smoothing'].get('rejected_metrics')],
        scope='54 numerical native studies with independent evaluated rotation/path/marker and denser part-bound checks. Selection guards peak scalar root motion, including seams; no artistic or native runtime acceptance.'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);main(p.parse_args())
