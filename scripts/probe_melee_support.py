"""Compare rigid melee supports before choosing a default authoring change."""
import copy
import argparse
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms,part_bottom
from animation_mcp.library import Library,RigProfile
from animation_mcp.mechanical_review import review
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import FootLock
from verify_sequence_objects_protocol import read,write


def solve(plan,rig,lib):
    prog=compile_plan(plan,lib);engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
    return prog,engine.bake()


def metrics(rig,bake,subsamples=4):
    feet=[rig.chains[s]['effector'] for s in ('leg_l','leg_r')]
    minimum=1e10;highest=0.;worst=None;rows=[]
    for n in range((bake.frames-1)*subsamples+1):
        f=n/subsamples;lo=int(f);hi=min(lo+1,bake.frames-1);u=f-lo
        pose={j:K.qslerp(q[lo],q[hi],u) for j,q in bake.local_quats.items()}
        root=K.vlerp(bake.root_pos[lo],bake.root_pos[hi],u);p,q=world_transforms(rig,pose,root)
        floors={j:part_bottom(rig,j,p[j],q[j])-rig.raw['ground_y'] for j in feet}
        bottom=min(floors.values());lowest=min(part_bottom(rig,j,p[j],q[j])-rig.raw['ground_y'] for j in rig.raw['parts'])
        if lowest<minimum:minimum=lowest;worst=f
        highest=max(highest,bottom);rows.append(dict(frame=f,feet=floors,minimum=lowest))
    return dict(minimum_clearance=minimum,worst_frame=worst,maximum_lowest_foot_clearance=highest,samples=rows,
        maximum_root_step=max(K.vdist(a,b) for a,b in zip(bake.root_pos,bake.root_pos[1:])),
        maximum_leg_step_deg=max(K.q_angle_deg(a,b) for j in feet for a,b in zip(bake.local_quats[j],bake.local_quats[j][1:])))


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    lib=Library();rig=RigProfile.load(read(root/'exports/quality_upgrade/native_studies/protocol_r6/R6_melee/rig.json'));lib._rigs[rig.name]=rig
    base=build_study('melee',rig);results={}
    for mode in args.modes:
        plan=copy.deepcopy(base)
        if mode!='baseline':
            sides=[mode.split('_')[0]] if '_' in mode else ['left','right']
            fitting=mode.split('_')[-1]
            plan.foot_locks=[FootLock(side,'guard','settle',ground_y=rig.raw['ground_y'],
                contact_point='support',root_adjustment=fitting,max_root_adjustment=.65,tolerance=.002,
                swing_clearance=.005 if fitting=='pose' else 0) for side in sides]
        prog,bake=solve(plan,rig,lib);measured=metrics(rig,bake);critique=review(bake,prog,plan,rig)
        folder=out/mode
        for name,value in [('rig',rig.raw),('plan',plan.to_dict()),('program',prog.to_dict()),('bake',bake.to_dict()),('metrics',measured),('review',critique)]:write(folder/(name+'.json'),value)
        results[mode]=dict(mechanical_status=critique['mechanical_status'],findings=critique['findings'],
            metrics={k:v for k,v in measured.items() if k!='samples'},diagnostics=bake.diagnostics)
    write(out/'report.json',results)
    print(json.dumps({k:{'status':row['mechanical_status'],'metrics':row['metrics'],
        'findings':[f['message'] for f in row['findings']]} for k,row in results.items()},indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    p.add_argument('--modes',nargs='+',default=['baseline','left_pose','right_pose'])
    main(p.parse_args())
