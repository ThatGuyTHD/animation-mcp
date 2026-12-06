"""Fit observed walking plants on measured target rigs and save honest evidence."""
import argparse
import copy
import hashlib
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.foot_contacts import contact_metrics
from animation_mcp.geometry import world_transforms,part_bottom
from animation_mcp.library import Library, RigProfile
from animation_mcp.mechanical_review import review
from animation_mcp.motion_data import load_joint_motion
from animation_mcp.retarget import retarget
from animation_mcp.roblox_export import export_all
from animation_mcp.schemas import Plan, FootLock
from animation_mcp.sessions import IMPLEMENTATION_HASH


def observed_spans(observations, fps, frames):
    """This experiment explicitly aligns matching source/target frames at 30 FPS.

    Require both heel/ankle and toes to indicate contact; a rolling toe alone is
    not a flat-foot plant. Pad acquisition/release outside the observed plateau.
    """
    result = []
    for foot, side in [('left', 'Left'), ('right', 'Right')]:
        samples = [a and b for a,b in zip(observations[side+'Foot'], observations[side+'ToeEnd'])]
        assert len(samples) == frames
        start = None
        for f, active in enumerate([*samples, False]):
            if active and start is None:
                start = f
            if not active and start is not None:
                end = f-1
                if end-start+1 >= 4:
                    before, after = max(0, start-3), min(frames-1, end+3)
                    result.append(dict(foot=foot, from_beat=f'f{before}', to_beat=f'f{after}',
                        fade_in=(start-before)/fps, fade_out=(after-end)/fps,
                        ground_y=0, root_adjustment='vertical', max_root_adjustment=.65))
                start = None
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    parser.add_argument('--render', nargs='*', default=[])
    parser.add_argument('--rigid-support',action='store_true')
    parser.add_argument('--pose-support',action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out/'report.json').exists():
        raise ValueError('Choose a new output revision; preserve earlier candidates')
    path = root/'exports/quality_upgrade/kimodo/walk/joint_motion_r1.json'
    raw = json.loads(path.read_text())
    data = load_joint_motion(path)
    lib = Library()
    source = RigProfile.load(data['rig']); lib._rigs[source.name] = source
    original = Plan.from_dict(data['plan'])

    def solve(plan):
        prog = compile_plan(plan, lib)
        e = FallbackEngine(); e.new_scene(lib.rig(plan.rig).raw, plan.fps); e.solve(prog)
        return prog, e

    source_prog, engine = solve(original)
    source_bake = engine.bake()
    spans = observed_spans(raw['contact_observations'], original.fps, source_bake.frames)
    report = dict(implementation_hash=IMPLEMENTATION_HASH, source=str(path),
        source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), spans=spans, targets={},
        scope='Destination point-contact fitting, not gait synthesis, mass-balance certification or visual acceptance')
    blender = None
    try:
        for target in ('r15_native', 'r6_classic'):
            rig = lib.rig(target)
            plan = retarget(original, source_bake, source, rig, program=source_prog,
                            ground_mode='prevent_penetration')
            base_prog, base_engine = solve(plan); base_bake = base_engine.bake()
            base_plan = copy.deepcopy(plan)
            plan.foot_locks = [FootLock(**s) for s in spans]
            if (args.rigid_support or args.pose_support) and target=='r6_classic':
                for lock in plan.foot_locks:
                    lock.root_adjustment='pose' if args.pose_support else 'translate'
                    lock.contact_point='support'
            plan.metadata['foot_contact_observations_used'] = dict(source_sha256=report['source_sha256'],
                fps=plan.fps, mapping={'left':['LeftFoot','LeftToeEnd'], 'right':['RightFoot','RightToeEnd']},
                rule='Both source observations true, minimum four frames, three-frame acquisition/release padding',
                timing='Source and destination share exact frame count/FPS; no resampling or sequence edits')
            prog, engine = solve(plan); bake = engine.bake()
            contacts = [d['resolved_contact'] for d in bake.diagnostics if d.get('source') == 'foot_lock']
            before = contact_metrics(rig, prog, base_bake, contacts)
            checked = review(bake, prog, plan, rig)
            subframe_low=(float('inf'),None,None)
            for f in range(bake.frames-1):
                for t in (.25,.5,.75):
                    wp,wq=world_transforms(rig,{j:K.qslerp(bake.local_quats[j][f],bake.local_quats[j][f+1],t) for j in rig.order},
                        K.vlerp(bake.root_pos[f],bake.root_pos[f+1],t))
                    for j in rig.raw.get('parts',{}):
                        height=part_bottom(rig,j,wp[j],wq[j])-rig.raw.get('ground_y',0)
                        if height<subframe_low[0]:subframe_low=(height,f+t,j)
            assert base_prog.frames == prog.frames == 180
            assert [(m.frame,m.name,m.value) for m in base_prog.markers] == [(m.frame,m.name,m.value) for m in prog.markers]
            target_out = out/target; target_out.mkdir(parents=True, exist_ok=True)
            for name, value in [('before_plan',base_plan.to_dict()), ('before_bake',base_bake.to_dict()),
                                ('plan',plan.to_dict()), ('program',prog.to_dict()), ('bake',bake.to_dict()), ('rig',rig.raw)]:
                (target_out/(name+'.json')).write_text(json.dumps(value), encoding='utf-8')
            row = dict(before_contacts=before, after=checked,
                before_max_contact_error=max(c['max_error'] for c in before),
                after_max_contact_error=max(c['max_error'] for c in checked['stats']['foot_contacts']),
                peak_root_correction=max(K.vdist(a,b) for a,b in zip(base_bake.root_pos,bake.root_pos)),
                peak_root_height_correction=max(abs(a[1]-b[1]) for a,b in zip(base_bake.root_pos,bake.root_pos)),
                quarter_frame_ground_clearance={'minimum':subframe_low[0],'frame':subframe_low[1],'joint':subframe_low[2]},
                preview=engine.preview(str(target_out/'preview'), mode='both'),
                export=export_all(str(target_out/'export'),bake,prog,plan,lib,rig),
                independent_visual_review='Not reviewed; three-round cap exhausted', native_runtime='Not tested')
            if target in args.render:
                blender = blender or BlenderEngine()
                blender.new_scene(rig.raw, plan.fps); blender.solve(prog)
                rendered = blender.bake()
                row['blender_joint_error'] = max(K.vdist(bake.world_pos[j][f], rendered.world_pos[j][f])
                    for j in bake.joints for f in range(bake.frames))
                row['render'] = blender.preview(str(target_out/'render'), mode='both', size=480)
                blender.save_blend(str(target_out/'editable.blend'))
            report['targets'][target] = row
            (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
            print(json.dumps(dict(rig=target,before=row['before_max_contact_error'],after=row['after_max_contact_error'],
                root_correction=row['peak_root_correction'],mechanical=checked['mechanical_status'],
                fails=checked['fails'],warns=checked['warns'])),flush=True)
    finally:
        if blender: blender.close()


if __name__ == '__main__': main()
