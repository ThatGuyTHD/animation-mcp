"""Build a reproducible cross-discipline animation evidence pack; optional Blender renders."""
import argparse
import hashlib
import json
from pathlib import Path
from animation_mcp.motion_studies import build_study, KINDS
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.roblox_export import build_anim_json
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp import kinematics as K


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--render',nargs='*',default=[])
    parser.add_argument('--revision',default='r1')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]/'exports'/'quality_upgrade'/'studies'/args.revision
    root.mkdir(parents=True,exist_ok=True)
    lib=Library()
    reports=[]
    blender=None
    try:
        for rig_name in ('r6_classic','r15_blocky'):
            rig=lib.rig(rig_name)
            for kind in KINDS:
                plan=build_study(kind,rig)
                prog=compile_plan(plan,lib)
                engine=FallbackEngine()
                engine.new_scene(rig.raw,plan.fps)
                engine.solve(prog)
                bake=engine.bake()
                folder=root/plan.name
                folder.mkdir(exist_ok=True)
                data=build_anim_json(bake,prog,plan,rig,tol_deg=.2)
                source=hashlib.sha256(json.dumps(plan.to_dict(),sort_keys=True).encode()).hexdigest()
                data['provenance']=dict(source_hash=source,revision=1,session_id='quality_studies',implementation_hash=IMPLEMENTATION_HASH)
                for filename,value in [('plan.json',plan.to_dict()),('animation.json',data),('bake.json',bake.to_dict())]:
                    (folder/filename).write_text(json.dumps(value),encoding='utf-8')
                result=review(bake,prog,plan,rig)
                (folder/'mechanical.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
                renders=engine.preview(str(folder/'skeleton'),mode='both',every_n=2)
                if plan.name in args.render or 'all' in args.render:
                    if blender is None:
                        blender=BlenderEngine()
                    blender.new_scene(rig.raw,plan.fps)
                    blender.solve(prog)
                    observed=blender.bake()
                    result['blender_parity']={
                        'max_position_error':max(K.vdist(bake.world_pos[j][f],observed.world_pos[j][f]) for j in bake.joints for f in range(bake.frames)),
                        'max_angle_error_deg':max(K.q_angle_deg(bake.local_quats[j][f],observed.local_quats[j][f]) for j in bake.joints for f in range(bake.frames))}
                    renders.update(blender.preview(str(folder/'blender'),mode='both',size=448))
                    blender.save_blend(str(folder/'editable.blend'))
                reports.append(dict(name=plan.name,source_hash=source,implementation_hash=IMPLEMENTATION_HASH,folder=str(folder),
                                    seconds=(bake.frames-1)/bake.fps,mechanical=result,renders=renders,
                                    visual_review='pending',runtime_review='pending'))
                print(json.dumps(dict(name=plan.name,frames=bake.frames,fails=result['fails'],warns=result['warns'],parity=result.get('blender_parity'))),flush=True)
                (root/'report.json').write_text(json.dumps(reports,indent=2),encoding='utf-8')
    finally:
        if blender:
            blender.close()


if __name__=='__main__':
    main()
