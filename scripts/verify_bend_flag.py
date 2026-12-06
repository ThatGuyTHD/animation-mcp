"""Reproduce the truthy-string bend bug in the preserved wheel, then verify rejection."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def child(installed,output):
    sys.path.insert(0,str(installed))
    from animation_mcp import kinematics as K
    from animation_mcp.compiler import compile_plan
    from animation_mcp.engine_fallback import FallbackEngine
    from animation_mcp.library import Library
    from animation_mcp.schemas import Plan,Beat
    lib=Library();rig=lib.rig('r15_native');chain=rig.chains['arm_l'];upper,lower=chain['joints']
    plan=Plan(rig=rig.name,fps=30,beats=[Beat('a',t=0,dur=0,joints={lower:[45,0,0]}),
        Beat('z',t=.1,dur=0,joints={lower:[45,0,0]})])
    engine=FallbackEngine();engine.new_scene(rig.raw,30);engine.solve(compile_plan(plan,lib));base=engine.bake()
    plan.objects={'guide':dict(position=list(K.vadd(base.world_pos[chain['effector']][0],[0,.1,0])))}
    results={}
    for label,value in [('false_bool',False),('true_bool',True),('false_string','false')]:
        plan.constraints=[dict(id='arm',kind='position',chain='arm_l',target_object='guide',from_beat='a',to_beat='z',
            effector_offset=[0,0,0],pole=[1,0,0],preserve_bend=value)]
        try:
            program=compile_plan(plan,lib);engine.solve(program);bake=engine.bake()
            results[label]=dict(status='solved',upper_quaternion=bake.local_quats[upper][0],diagnostics=bake.diagnostics)
        except ValueError as exc:
            results[label]=dict(status='rejected',error=str(exc))
    results['bool_pose_difference_degrees']=K.q_angle_deg(results['false_bool']['upper_quaternion'],results['true_bool']['upper_quaternion'])
    if results['false_string']['status']=='solved':
        results['string_matches_true']=results['false_string']['upper_quaternion']==results['true_bool']['upper_quaternion']
    output.write_text(json.dumps(results,indent=2),encoding='utf-8')


def main(args):
    import hashlib
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);cases={}
    for label,wheel in [('before',args.before.resolve()),('after',args.after.resolve())]:
        with tempfile.TemporaryDirectory(prefix='bend-wheel-',dir=out) as folder:
            installed=Path(folder).resolve();assert installed.is_relative_to(out)
            with zipfile.ZipFile(wheel) as archive:
                assert all((installed/p).resolve().is_relative_to(installed) for p in archive.namelist())
                archive.extractall(installed)
            report=out/(label+'.json')
            subprocess.run([sys.executable,'-I',str(Path(__file__).resolve()),'--child',str(installed),str(report)],
                cwd=installed,stdin=subprocess.DEVNULL,check=True,timeout=60)
            cases[label]=dict(wheel=str(wheel),sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),result=json.loads(report.read_text()))
    before,after=cases['before']['result'],cases['after']['result']
    assert before['string_matches_true'] and before['bool_pose_difference_degrees']>1
    assert after['false_string']['status']=='rejected' and 'preserve_bend must be a boolean' in after['false_string']['error']
    assert before['false_bool']==after['false_bool'] and before['true_bool']==after['true_bool']
    (out/'report.json').write_text(json.dumps(dict(status='passed',cases=cases,
        scope='Isolated preserved/current wheels on the same native R15 fixture. The old false string selects true behavior; the fixed package rejects it and preserves both actual boolean results.'),indent=2),encoding='utf-8')
    print(json.dumps(dict(status='passed',difference_degrees=before['bool_pose_difference_degrees'])),flush=True)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--child':child(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        p=argparse.ArgumentParser()
        for name in ('before','after','output'):p.add_argument('--'+name,type=Path,required=True)
        main(p.parse_args())
