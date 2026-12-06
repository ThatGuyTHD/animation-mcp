"""Inspect generated motion on the existing CC0 Quaternius mannequin skin.

This explicit map is for the inspected Standard UAL3 skeleton, not a general
bone-name guesser. The original model, weights and materials are reused.
"""
import argparse
import json
from pathlib import Path

from animation_mcp.compiler import compile_plan
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_assets import imported_result
from animation_mcp.motion_data import load_joint_motion
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--motion',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--model-job',required=True)
    parser.add_argument('--fit-ground',action='store_true')
    args=parser.parse_args()
    out=Path(args.output).resolve();out.mkdir(parents=True,exist_ok=True)
    data=load_joint_motion(args.motion)
    source=RigProfile.load(data['rig']);original=Plan.from_dict(data['plan'])
    model_data=imported_result(args.model_job);target=RigProfile.load(model_data['rig'])
    mapping={'pelvis':'Hips','spine_01':'Spine1','spine_02':'Spine2','spine_03':'Chest','neck_01':'Neck2','Head':'Head'}
    for suffix,side in [('l','Left'),('r','Right')]:
        for a,b in [('clavicle','Shoulder'),('upperarm','Arm'),('lowerarm','ForeArm'),('hand','Hand'),
                    ('thigh','Leg'),('calf','Shin'),('foot','Foot'),('ball','ToeBase'),('ball_leaf','ToeEnd')]:
            mapping[a+'_'+suffix]=side+b
        for finger in ['index','middle','pinky','ring','thumb']:
            for n in (1,2,3):
                mapping[f'{finger}_{n:02d}_{suffix}']=side+'Hand'+finger.capitalize()+str(n)
            mapping[f'{finger}_04_leaf_{suffix}']=side+'Hand'+finger.capitalize()+'End'
    if set(mapping)!=set(target.joints) or set(mapping.values())-set(source.joints):
        raise ValueError('The inspected rig layout changed; update and review the exact mapping')
    lib=Library();lib._rigs[source.name]=source;lib._rigs[target.name]=target
    program=compile_plan(original,lib);engine=FallbackEngine();engine.new_scene(source.raw,original.fps);engine.solve(program)
    plan=retarget(original,engine.bake(),source,target,joint_map=mapping,torso_mode='bone',program=program)
    plan.metadata['target_model_provenance']=model_data['rig'].get('provenance')
    if args.fit_ground:
        from animation_mcp.surface_ground import fit_surface_ground
        compiled=compile_plan(plan,lib);engine.new_scene(target.raw,plan.fps);engine.solve(compiled)
        plan=fit_surface_ground(plan,compiled,engine.bake(),target,lib)
    (out/'plan.json').write_text(json.dumps(plan.to_dict()),encoding='utf-8')
    (out/'rig.json').write_text(json.dumps(target.raw),encoding='utf-8')
    (out/'joint_map.json').write_text(json.dumps(mapping,indent=2),encoding='utf-8')
    program=compile_plan(plan,lib);blender=BlenderEngine()
    try:
        blender.new_scene(target.raw,plan.fps);blender.solve(program)
        renders=blender.preview(str(out/'render'),mode='both',size=640)
        blender.save_blend(str(out/'editable.blend'))
        result=dict(rig=target.name,source_motion=str(Path(args.motion).resolve()),source_fidelity=data['fidelity'],
                    original_model_job=args.model_job,render=renders,implementation_hash=IMPLEMENTATION_HASH,
                    surface_ground_fit=plan.metadata.get('surface_ground_fit'),
                    limits=['Target proportions and fingers differ; contact placement and skin deformation need inspection.',
                            'Surface floor fitting does not establish stable support or hand contact.' if args.fit_ground
                            else 'No target mesh ground correction was applied.'],
                    visual_review='Pending self-inspection; independent critic rounds exhausted',runtime_review='not tested')
        (out/'report.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps(dict(rig=target.name,render=renders.get('mp4'),
            ground_fit={k:plan.metadata['surface_ground_fit'][k] for k in ('max_lift','minimum_clearance')}
            if args.fit_ground else None)),flush=True)
    finally: blender.close()


if __name__=='__main__':main()
