"""Isolate root-stop and export defects using the preserved and current wheels."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def child(installed,output):
    sys.path.insert(0,str(installed))
    from animation_mcp.schemas import Plan,Beat,HitPause,RootMotionSeg
    from animation_mcp.compiler import compile_plan
    from animation_mcp.library import Library
    from animation_mcp.engine_fallback import FallbackEngine
    from animation_mcp.roblox_export import build_combat_config
    lib=Library();cases=[]
    for name in ('r6_classic','r15_native'):
        p=Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('hit',t=.5,dur=0),Beat('z',t=1,dur=0)],
            root_motion=[RootMotionSeg('step','a','z',(0,0,-6),'linear','both')])
        e=FallbackEngine();e.new_scene(lib.rig(name).raw,60);plain=compile_plan(p,lib);e.solve(plain);unchanged=e.bake()
        p.hit_pauses=[HitPause('hit',6,0)];prog=compile_plan(p,lib);e.solve(prog);b=e.bake();a,z=prog.pauses[0]
        p.smooth_root=True;smoothed=compile_plan(p,lib);e.solve(smoothed);smooth_bake=e.bake()
        p.hit_pauses=[];smooth_plain=compile_plan(p,lib);e.solve(smooth_plain);smooth_unchanged=e.bake()
        # This existing keyed pause isolates export thinning from segment timing.
        keyed=Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=62/60,dur=0)],gameplay_root_keys=[
            dict(time=t/60,position=[0,0,v]) for t,v in ((0,0),(31,-3.1),(33,-3.1),(62,-6))])
        kp=compile_plan(keyed,lib);rows=build_combat_config(kp,keyed,lib)['rootMotion']['samples'];t=31/60
        for first,last in zip(rows,rows[1:]):
            if first['time']<=t<=last['time']:
                u=(t-first['time'])/(last['time']-first['time']);value=first['offset'][2]+u*(last['offset'][2]-first['offset'][2]);break
        cases.append(dict(rig=name,frames=b.frames,visual_pause_travel=b.root_pos[z][2]-b.root_pos[a][2],
            gameplay_pause_travel=dict(prog.gameplay_root)[z][2]-dict(prog.gameplay_root)[a][2],
            keyed_export_error=abs(value+3.1),keyed_export_samples=len(rows),compiled_samples=len(kp.gameplay_root),
            smoothed_pause_travel=smooth_bake.root_pos[z][2]-smooth_bake.root_pos[a][2],
            unchanged_smoothed_without_holds=smooth_unchanged.to_dict(),
            unchanged_without_holds=unchanged.to_dict(),unchanged_gameplay=plain.gameplay_root))
    output.write_text(json.dumps(cases,indent=2),encoding='utf-8')


def main(args):
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);cases={}
    for label,wheel in [('before',args.before.resolve()),('after',args.after.resolve())]:
        with tempfile.TemporaryDirectory(prefix='root-travel-',dir=out) as folder:
            installed=Path(folder).resolve();assert installed.is_relative_to(out)
            with zipfile.ZipFile(wheel) as archive:
                assert all((installed/p).resolve().is_relative_to(installed) for p in archive.namelist())
                archive.extractall(installed)
            target=out/(label+'.json')
            subprocess.run([sys.executable,'-I',str(Path(__file__).resolve()),'--child',str(installed),str(target)],
                cwd=installed,stdin=subprocess.DEVNULL,check=True,timeout=60)
            cases[label]=dict(wheel=str(wheel),sha256=hashlib.sha256(wheel.read_bytes()).hexdigest(),results=json.loads(target.read_text()))
    for before,after in zip(cases['before']['results'],cases['after']['results']):
        assert abs(before['visual_pause_travel'])>.5 and abs(before['gameplay_pause_travel'])>.5
        assert after['visual_pause_travel']==after['gameplay_pause_travel']==0
        assert before['keyed_export_error']>.06 and after['keyed_export_error']<1e-6
        assert after['keyed_export_samples']==after['compiled_samples']==63
        assert before['unchanged_without_holds']==after['unchanged_without_holds']
        assert before['unchanged_gameplay']==after['unchanged_gameplay']
        assert abs(before['smoothed_pause_travel'])>.5 and after['smoothed_pause_travel']==0
        assert before['unchanged_smoothed_without_holds']==after['unchanged_smoothed_without_holds']
    report=dict(status='passed',cases=cases,scope='Isolated preserved/current packages. Segment travel through a hold and thinning of an independently keyed pause are separate reproductions. Unpaused native R6/R15 motion stays exact.')
    (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(dict(status='passed',rigs=2)),flush=True)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--child':child(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        p=argparse.ArgumentParser()
        for name in ('before','after','output'):p.add_argument('--'+name,type=Path,required=True)
        main(p.parse_args())
