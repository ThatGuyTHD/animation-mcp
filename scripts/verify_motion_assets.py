"""Reproducible integration exercise using a user-supplied, licensed motion asset.

The Quaternius Standard GLB is supported by the default action selection. The
script never downloads models or claims visual acceptance from numerical checks.
"""
import argparse
import json
import time
from pathlib import Path
from animation_mcp import blender_jobs as jobs, kinematics as K
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan, MarkerSpec
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.motion_assets import imported_result
from animation_mcp.retarget import retarget
from animation_mcp.loop_conditioning import condition
from animation_mcp.sequence_authoring import assemble
from animation_mcp.mechanical_review import review
from animation_mcp.sessions import IMPLEMENTATION_HASH


DEFAULT_ACTIONS=['Walk_Loop','Punch_Cross','Sitting_Enter','Sitting_Idle_Loop','Sitting_Exit',
                 'Spell_Simple_Enter','Spell_Simple_Idle_Loop','Spell_Simple_Shoot','Spell_Simple_Exit',
                 'Death01','Roll','Swim_Fwd_Loop','Fixing_Kneeling','Sprint_Loop']


def solve(plan,lib):
    prog=compile_plan(plan,lib)
    engine=FallbackEngine();engine.new_scene(lib.rig(plan.rig).raw,plan.fps);engine.solve(prog)
    return prog,engine.bake()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--asset',required=True)
    parser.add_argument('--output',default='exports/quality_upgrade/sourced/r2')
    parser.add_argument('--actions',nargs='+',default=DEFAULT_ACTIONS)
    parser.add_argument('--render',nargs='*',default=[])
    args=parser.parse_args()
    output=Path(args.output).resolve();output.mkdir(parents=True,exist_ok=True)
    lib=Library();reports=[];plans={};blender=None
    try:
        for action in args.actions:
            settings=dict(path=str(Path(args.asset).resolve()),action_name=action,rig_name='quaternius_mannequin',
                root_bone='pelvis',units_scale=3.,fps=60,loop=action.endswith('_Loop'),
                provenance=dict(source_page='https://quaternius.itch.io/universal-animation-library',
                    author='Quaternius and Gonzalo Furnier',license='CC0-1.0',
                    license_url='https://creativecommons.org/publicdomain/zero/1.0/'))
            receipt=jobs.submit(None,'from motion_assets import extract\nresult=extract(**'+repr(settings)+')',
                                'Integration import: '+action,operation='animation')
            while jobs.status(receipt['job_id'])['status']=='running':time.sleep(.2)
            data=imported_result(receipt['job_id'])
            source=RigProfile.load(data['rig']);lib._rigs[source.name]=source
            original=Plan.from_dict(data['plan']);prog,bake=solve(original,lib)
            source_error=max(K.vdist(bake.world_pos[j][f],data['source_positions'][j][f]) for j in bake.joints for f in range(bake.frames))
            if source_error>.005:raise AssertionError('Imported joint replay differs from evaluated source')
            original.metadata['import_job_id']=receipt['job_id']
            candidates=[original]
            adapted_source=condition(original,prog,bake,.12) if original.loop and bake.frames>20 and K.vdist(bake.root_pos[0],bake.root_pos[-1])<.01 else original
            adapted_prog,adapted_bake=solve(adapted_source,lib)
            for target in ('r6_classic','r15_blocky'):
                candidates.append(retarget(adapted_source,adapted_bake,source,lib.rig(target),ground_mode='prevent_penetration'))
            for plan in candidates:
                rig=lib.rig(plan.rig);prog,bake=solve(plan,lib);plans[(plan.rig,action)]=plan
                directory=output/plan.rig/action;directory.mkdir(parents=True,exist_ok=True)
                result=review(bake,prog,plan,rig)
                row=dict(action=action,rig=plan.rig,frames=bake.frames,seconds=(bake.frames-1)/bake.fps,
                         import_job_id=receipt['job_id'],source_replay_max_error=source_error,
                         mechanical=result,implementation_hash=IMPLEMENTATION_HASH,
                         visual_review='pending',runtime_review='pending',directory=str(directory))
                (directory/'plan.json').write_text(json.dumps(plan.to_dict()),encoding='utf-8')
                (directory/'bake.json').write_text(json.dumps(bake.to_dict()),encoding='utf-8')
                if action in args.render or 'all' in args.render:
                    blender=blender or BlenderEngine()
                    blender.new_scene(rig.raw,plan.fps);blender.solve(prog)
                    observed=blender.bake()
                    row['solver_render_joint_error']=max(K.vdist(bake.world_pos[j][f],observed.world_pos[j][f]) for j in bake.joints for f in range(bake.frames))
                    row['renders']=blender.preview(str(directory/'render'),mode='both',size=448)
                    blender.save_blend(str(directory/'editable.blend'))
                (directory/'report.json').write_text(json.dumps(row,indent=2),encoding='utf-8')
                reports.append(row)
                (output/'report.json').write_text(json.dumps(reports,indent=2),encoding='utf-8')
                print(json.dumps(dict(action=action,rig=plan.rig,frames=bake.frames,fails=result['fails'],warns=result['warns'])),flush=True)
        names=['Spell_Simple_Enter','Spell_Simple_Idle_Loop','Spell_Simple_Shoot','Spell_Simple_Exit']
        if all(('quaternius_mannequin',n) in plans for n in names):
            for rig_name in ('quaternius_mannequin','r6_classic','r15_blocky'):
                clips=[dict(plan=plans[(rig_name,n)].to_dict(),repeat=8 if 'Idle' in n else 1,
                            transition=0 if 'Idle' in n else .18) for n in names]
                plan=assemble('boss_charge_release',clips,lib,rig_name,60)
                # Exact frame cues from the composition, ready for the existing shared timeline.
                shoot=next(b for b in plan.metadata['boundaries'] if b['clip']==2)
                plan.markers=[MarkerSpec('f0','VFX','charge_start'),
                    MarkerSpec(f"f{shoot['start_frame']}",'VFX','release'),
                    MarkerSpec(f"f{len(plan.beats)-1}",'VFX','cleanup')]
                prog,bake=solve(plan,lib);directory=output/rig_name/'boss_charge_release';directory.mkdir(parents=True,exist_ok=True)
                row=dict(rig=rig_name,action='boss_charge_release',frames=bake.frames,seconds=(bake.frames-1)/60,
                         mechanical=review(bake,prog,plan,lib.rig(rig_name)),visual_review='pending',runtime_review='pending',directory=str(directory))
                (directory/'plan.json').write_text(json.dumps(plan.to_dict()),encoding='utf-8')
                if 'boss_charge_release' in args.render or 'all' in args.render:
                    blender=blender or BlenderEngine();blender.new_scene(lib.rig(rig_name).raw,60);blender.solve(prog)
                    row['renders']=blender.preview(str(directory/'render'),mode='both',size=448);blender.save_blend(str(directory/'editable.blend'))
                reports.append(row);print(json.dumps({k:row[k] for k in ('rig','action','frames','seconds')}),flush=True)
            (output/'report.json').write_text(json.dumps(reports,indent=2),encoding='utf-8')
    finally:
        if blender:blender.close()


if __name__=='__main__':main()
