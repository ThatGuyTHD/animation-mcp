"""Preserve editable arm-clearance candidates; keep the fixed scene and lower-body fit."""
import argparse
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(args):
    args.output.mkdir(parents=True,exist_ok=False)
    plan=Plan.from_dict(json.loads((args.source/'plan.json').read_text(encoding='utf-8')))
    plan.name='r15_arm_contact_candidate';lib=Library();rig=lib.rig(plan.rig)
    for beat in plan.beats:
        u=max(0.,min(1.,(beat.t-.4)/.5));u=u*u*(3-2*u)
        if 'UpperTorso' in beat.joint_quaternions:
            beat.joint_quaternions['UpperTorso']=list(K.qmul(beat.joint_quaternions['UpperTorso'],K.q_from_euler_deg([-args.chest_forward*u,0,0])))
        for side,sign in (('Left',-1),('Right',1)):
            j=side+'UpperArm'
            if j in beat.joint_quaternions:
                beat.joint_quaternions[j]=list(K.qmul(beat.joint_quaternions[j],K.q_from_euler_deg([args.shoulder_forward,0,sign*args.abduction])))
    for contact in plan.constraints:
        if contact['kind']!='grip':continue
        side='Left' if contact['chain']=='arm_l' else 'Right';sign=-1 if side=='Left' else 1
        contact['offset'][0]=sign*args.lap_out
        contact['offset'][1]=-args.lap_forward
        contact['offset'][2]-=args.palm_margin
        contact['pole']=[sign,0,args.pole_z]
        if args.effector_blend:
            contact.update(blend_space='effector',approach_offset=[sign*args.approach_out,-args.approach_forward,-args.approach_lift],pole_joint='UpperTorso')
    plan.metadata['arm_contact_controls']={k:getattr(args,k) for k in ('abduction','shoulder_forward','lap_out','lap_forward','palm_margin','pole_z','chest_forward','effector_blend','approach_lift','approach_out','approach_forward')}
    program=compile_plan(plan,lib);engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(program);bake=engine.bake()
    report=review(bake,program,plan,rig)
    for name,data in (('plan.json',plan.to_dict()),('program.json',program.to_dict()),('rig.json',rig.raw),('bake.json',bake.to_dict()),
                      ('report.json',dict(implementation_hash=IMPLEMENTATION_HASH,mechanical=report,diagnostics=bake.diagnostics))):
        (args.output/name).write_text(json.dumps(data,indent=2),encoding='utf-8')
    print(json.dumps(dict(mechanical=report['mechanical_status'],contacts=[{k:d.get(k) for k in ('id','status','max_error','unreachable_frames')} for d in bake.diagnostics])),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,default=Path('exports/quality_upgrade/body_contact/probe_r7/r15_aligned_fitted'))
    p.add_argument('--output',type=Path,required=True)
    for name,value in dict(abduction=15.,shoulder_forward=0.,lap_out=.1,lap_forward=.65,palm_margin=.05,pole_z=-1.,chest_forward=0.).items():
        p.add_argument('--'+name.replace('_','-'),type=float,default=value)
    p.add_argument('--effector-blend',action='store_true');p.add_argument('--approach-lift',type=float,default=.3)
    p.add_argument('--approach-out',type=float,default=0.);p.add_argument('--approach-forward',type=float,default=0.)
    main(p.parse_args())
