"""Rebuild targeted candidates without changing earlier source or review evidence."""
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan,MarkerSpec
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.motion_assets import imported_result
from animation_mcp.retarget import retarget
from animation_mcp.loop_conditioning import condition
from animation_mcp.geometry import ground_correction
from animation_mcp.pose_layers import apply_pose_layer
from animation_mcp.mechanical_review import review
from animation_mcp.sessions import IMPLEMENTATION_HASH

ROOT=Path('exports/quality_upgrade/sourced/r4').resolve()
rows=json.loads(Path('exports/quality_upgrade/sourced/r2/report.json').read_text())
lib=Library()


def solve(plan):
    prog=compile_plan(plan,lib)
    engine=FallbackEngine();engine.new_scene(lib.rig(plan.rig).raw,plan.fps);engine.solve(prog)
    return prog,engine.bake()


def source(action):
    row=next(r for r in rows if r['rig']=='quaternius_mannequin' and r['action']==action)
    data=imported_result(row['import_job_id']);rig=RigProfile.load(data['rig']);lib._rigs[rig.name]=rig
    plan=Plan.from_dict(data['plan']);prog,bake=solve(plan)
    if plan.loop:
        plan=condition(plan,prog,bake,.12);prog,bake=solve(plan)
    return plan,bake,rig


def boss():
    plan=Plan.from_dict(json.loads(Path('exports/quality_upgrade/sourced/r2/r6_classic/boss_charge_release/plan.json').read_text()))
    prog,bake=solve(plan)
    keys=[]
    phases=[(0,0,35,25,0),(1.5,8,35,30,-.1),(4,-4,95,60,.06),(8,-8,145,30,.4),
            (11,-12,165,15,.65),(13.7,-13,167,16,.68),(15.9,-16,173,12,.72),
            (16.35,-12,160,16,.65),(16.62,10,102,9,.08),(16.78,20,78,14,-.15),
            (17.05,14,65,25,-.1),(17.5,3,30,25,0),(17.9,0,5,5,0)]
    for t,torso,arm,spread,lift in phases:
        f=round(t*bake.fps)
        desired={'Torso':[torso,0,0],'Head':[-torso*.75,0,0],
                 'Left Arm':[arm,-5,-spread],'Right Arm':[arm,5,spread]}
        # Feet counter the torso while the character deliberately levitates.
        desired['Left Leg']=[-torso,0,-5];desired['Right Leg']=[-torso,0,5]
        offsets={j:list(K.qmul(K.qconj(bake.local_quats[j][f]),K.q_from_euler_deg(e))) for j,e in desired.items()}
        keys.append(dict(time=t,joint_quaternions=offsets,root_offset=[-bake.root_pos[f][0],lift-bake.root_pos[f][1],-bake.root_pos[f][2]],ease='spline'))
    plan=apply_pose_layer(plan,prog,bake,keys,lib);rig=lib.rig(plan.rig)
    for b in plan.beats:
        b.root_offset[1]+=max(0,ground_correction(rig,b.joint_quaternions,b.root_offset,list(rig.raw['parts'])))
    plan.markers=[MarkerSpec('f90','VFX','gather'),MarkerSpec('f240','VFX','charge_rise'),
        MarkerSpec('f660','VFX','charge_peak'),MarkerSpec('f1001','VFX','release'),
        MarkerSpec('f1023','VFX','decay'),MarkerSpec('f1074','VFX','cleanup')]
    plan.metadata['intent_notes']='Gather, expand, levitate, overhead tension, forward release, recoil and settle; no rendered VFX yet'
    return plan


def main():
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--stills-only',action='store_true');p.add_argument('--boss-only',action='store_true');args=p.parse_args()
    candidates=[]
    if not args.boss_only:
        for rn,action in [('r6_classic','Walk_Loop'),('r6_classic','Punch_Cross'),('r15_native','Walk_Loop'),('r15_native','Sitting_Enter')]:
            plan,bake,rig=source(action)
            plan=retarget(plan,bake,rig,lib.rig(rn),ground_mode='prevent_penetration')
            if action=='Sitting_Enter':
                target=lib.rig(rn)
                for side,sign in [('Left',-1),('Right',1)]:
                    hand,leg=side+'Hand',side+'UpperLeg'
                    part=target.raw['parts'][hand]
                    palm=list(K.vsub(part['center'],target.pivot(hand)));palm[1]-=part['size'][1]/2
                    plan.constraints.append(dict(id=side+'_hand_on_lap',kind='grip',chain='arm_'+('l' if sign<0 else 'r'),
                        from_beat='f24',to_beat='f78',fade_in=.65,target_joint=leg,
                        offset=[0,-.35,-target.raw['parts'][leg]['size'][2]/2-.015],
                        effector_offset=palm,quaternion=list(K.q_from_euler_deg([-90,0,0])),
                        pole=[sign,0,1],tolerance=.025))
                plan.markers=[MarkerSpec('f72','Contact','hands_on_lap')]
                plan.metadata['environment']={'required_prop':'existing chair fitted to measured seated bounds','source':'https://kenney.nl/assets/furniture-kit'}
            candidates.append((action,plan))
    candidates.append(('boss_charge_release',boss()))
    reports=[];engine=BlenderEngine()
    try:
        for action,plan in candidates:
            directory=ROOT/plan.rig/action;directory.mkdir(parents=True,exist_ok=True)
            prog,bake=solve(plan);rig=lib.rig(plan.rig)
            (directory/'plan.json').write_text(json.dumps(plan.to_dict()))
            (directory/'bake.json').write_text(json.dumps(bake.to_dict()))
            engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
            renders=engine.preview(str(directory/'render'),mode='contact_sheet' if args.stills_only else 'both',size=448)
            engine.save_blend(str(directory/'editable.blend'))
            report=dict(rig=plan.rig,action=action,directory=str(directory),renders=renders,
                mechanical=review(bake,prog,plan,rig),implementation_hash=IMPLEMENTATION_HASH)
            reports.append(report);print(json.dumps(dict(rig=plan.rig,action=action,fails=report['mechanical']['fails'],warns=report['mechanical']['warns'])),flush=True)
            (ROOT/'report.json').write_text(json.dumps(reports,indent=2))
    finally:engine.close()


if __name__=='__main__':main()
