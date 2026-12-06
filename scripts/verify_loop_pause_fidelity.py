"""Compare loop fixes with the preserved wheel on real R6/R15 baked channels."""
import argparse
from pathlib import Path
import types
import zipfile

from animation_mcp import kinematics as K
from animation_mcp.foot_contacts import correction_motion
from animation_mcp.loop_conditioning import condition
from animation_mcp.motion_studies import build_study
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_loop_pause_fidelity import fixture,LoopPauseFidelityTests,velocity_error
from verify_sequence_objects_protocol import read,write,binding


def measure(source,program,bake,current):
    held={f for a,z in program.pauses for f in range(a,z+1)}
    return dict(pause_rotation_error_deg=max((K.q_angle_deg(bake.local_quats[j][f],current.local_quats[j][f])
        for f in held for j in bake.joints),default=0),
        pause_root_error=max((K.vdist(bake.root_pos[f],current.root_pos[f]) for f in held),default=0),
        velocity_seam=velocity_error(current),frames=current.frames,fps=current.fps)


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    prior=read(root/'exports/quality_upgrade/contact_windows/validation.json');wheel=Path(prior['wheel']['path'])
    assert binding(wheel)['sha256']==prior['wheel']['sha256']
    baseline=types.ModuleType('animation_mcp.baseline_loop_conditioning');baseline.__package__='animation_mcp'
    with zipfile.ZipFile(wheel) as z:source=z.read('animation_mcp/loop_conditioning.py')
    (out/'baseline_loop_conditioning.py').write_bytes(source);exec(compile(source,str(wheel)+'!loop_conditioning.py','exec'),baseline.__dict__)
    tests=LoopPauseFidelityTests();tests.setUp();rows=[];unpaused=[]
    for rig in ('r6_classic','r15_native'):
        for fps in (30,60,120):
            for pauses in (('hold',),('tail',),('a',),('end',),('hold','tail'),('a','end')):
                label=f'{rig}_{fps}_'+ '_'.join(pauses);plan=fixture(rig,fps,pauses)
                if pauses==('a','end'):plan.style.overrides['vibration']=0
                p,b=tests.solve(plan);old=baseline.condition(plan,p,b,.2);_,before=tests.solve(old)
                result=condition(plan,p,b,.2);q,after=tests.solve(result)
                tests.assert_preserved(plan,p,b,result,q,after,round(.2*fps))
                comparison=dict(label=label,before=measure(plan,p,b,before),after=measure(plan,p,b,after))
                rows.append(comparison)
                # Keep complete reconstructable examples for each measured rig
                # at each rate; other variants are exactly defined by this file.
                if pauses==('hold',):
                    for stage,a,c,d in [('source',plan,p,b),('before',old,p,before),('after',result,q,after)]:
                        write(out/label/stage/'plan.json',a.to_dict());write(out/label/stage/'bake.json',d.to_dict())
                    write(out/label/'rig.json',tests.lib.rig(rig).raw)
            for kind in ('walk','run','idle','weight_shift'):
                plan=build_study(kind,tests.lib.rig(rig),fps=fps);p,b=tests.solve(plan)
                _,before=tests.solve(baseline.condition(plan,p,b,.12));_,after=tests.solve(condition(plan,p,b,.12))
                rotation=max(K.q_angle_deg(a,c) for j in before.joints for a,c in zip(before.local_quats[j],after.local_quats[j]))
                delta=max(K.vdist(a,c) for a,c in zip(before.root_pos,after.root_pos))
                assert rotation<1e-5 and delta<1e-12
                unpaused.append(dict(rig=rig,fps=fps,kind=kind,rotation_difference_deg=rotation,root_difference=delta))
    original=[(0,0,0)]*61;adjusted=[(0,4*(i/60)*(1-i/60),0) for i in range(61)]
    metrics=dict(before=correction_motion(original,adjusted,60,0,60),after=correction_motion(original,adjusted,60,0,60,True))
    write(out/'report.json',dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,baseline_wheel=binding(wheel),
        paused_cases=rows,unpaused_cases=unpaused,contact_diagnostic_example=metrics,
        scope='Preservation of authored hit-pause samples and repeated seam velocities; unchanged no-pause fitting. Original R6/R15 profiles, no new geometry or visual acceptance.',aaa_accepted=False))
    print(dict(status='passed',paused_cases=len(rows),unpaused_cases=len(unpaused),
        max_old_pause_rotation_error=max(r['before']['pause_rotation_error_deg'] for r in rows),
        max_new_pause_rotation_error=max(r['after']['pause_rotation_error_deg'] for r in rows)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);main(p.parse_args())
