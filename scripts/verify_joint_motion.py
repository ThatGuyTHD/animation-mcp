"""Replay measured external motion and render its native-rig adaptations."""
import argparse
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.mechanical_review import review
from animation_mcp.motion_data import load_joint_motion
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--motion',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--render-targets',nargs='*',default=[])
    args=parser.parse_args()
    directory=Path(args.output).resolve(); directory.mkdir(parents=True,exist_ok=True)
    data=load_joint_motion(args.motion)
    lib=Library();source=RigProfile.load(data['rig']);lib._rigs[source.name]=source
    plan=Plan.from_dict(data['plan'])
    def solve(p):
        prog=compile_plan(p,lib);engine=FallbackEngine();engine.new_scene(lib.rig(p.rig).raw,p.fps);engine.solve(prog)
        return prog,engine
    prog,engine=solve(plan);bake=engine.bake()
    candidates=[plan]+[retarget(plan,bake,source,lib.rig(target),ground_mode='prevent_penetration',program=prog)
                       for target in ('r6_classic','r15_native')]
    rows=[];blender=None
    try:
        for candidate in candidates:
            output=directory/candidate.rig;output.mkdir(parents=True,exist_ok=True)
            program, fallback=solve(candidate);observed=fallback.bake();rig=lib.rig(candidate.rig)
            (output/'plan.json').write_text(json.dumps(candidate.to_dict()),encoding='utf-8')
            (output/'rig.json').write_text(json.dumps(rig.raw),encoding='utf-8')
            (output/'bake.json').write_text(json.dumps(observed.to_dict()),encoding='utf-8')
            previews=fallback.preview(str(output/'preview'),mode='both')
            row=dict(rig=rig.name,source_fidelity=data['fidelity'],frames=observed.frames,fps=observed.fps,
                     duration_seconds=(observed.frames-1)/observed.fps,mechanical=review(observed,program,candidate,rig),
                     preview=previews,implementation_hash=IMPLEMENTATION_HASH,
                     visual_review='pending; independent critic rounds exhausted',runtime_review='pending')
            if rig.name in args.render_targets:
                blender=blender or BlenderEngine()
                blender.new_scene(rig.raw,program.fps);blender.solve(program)
                rendered=blender.bake()
                row['blender_joint_error']=max(K.vdist(observed.world_pos[j][f],rendered.world_pos[j][f])
                                               for j in observed.joints for f in range(observed.frames))
                row['render']=blender.preview(str(output/'render'),mode='both',size=448)
                blender.save_blend(str(output/'editable.blend'))
            rows.append(row)
            (directory/'report.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
            print(json.dumps({k:row[k] for k in ('rig','frames','duration_seconds','source_fidelity')}),flush=True)
    finally:
        if blender: blender.close()


if __name__=='__main__':main()
