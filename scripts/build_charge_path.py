"""Keep the source casting trajectory and art-direct its displacement separately."""
import argparse
import copy
import json
import math
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


def capture_guide(rig,bake,joint,parent,offset=(0,0,0)):
    keys=[]
    for f in range(bake.frames):
        wp,wq=world_transforms(rig,{j:qs[f] for j,qs in bake.local_quats.items()},bake.root_pos[f])
        inverse=K.qconj(wq[parent])
        point=K.vadd(wp[joint],K.qrot(wq[joint],offset))
        keys.append(dict(time=f/bake.fps,position=list(K.qrot(inverse,K.vsub(point,wp[parent]))),
            quaternion=list(K.qmul(inverse,wq[joint])),ease='linear'))
    return dict(parent_joint=parent,keys=keys)


def controls(rig,bake):
    guide=capture_guide(rig,bake,'hand_l','spine_03')
    guide['position_offsets']=[dict(time=t,offset=p,ease='spline') for t,p in [
        (0,[0,0,0]),(3.35,[0,0,0]),(3.75,[.14,-.10,0]),(4.1,[.25,-.17,-.06]),
        (4.4,[.21,-.14,-.10]),(4.65,[.36,-.22,-.12]),(4.95,[.22,-.10,-.10]),
        (5.15,[0,0,0]),((bake.frames-1)/bake.fps,[0,0,0])]]
    return dict(intent='Allow the casting elbow to bend progressively as charge accumulates, then return to the source release. Preserve the source hand trajectory underneath and keep the supporting-hand phrase.',
        objects={'cast_path_guide':guide},constraint=dict(id='cast_path_shape',kind='grip',chain='arm_l',
            target_object='cast_path_guide',from_beat='f402',to_beat='f618',fade_in=.15,fade_out=.15,
            blend_space='effector',preserve_bend=True,effector_offset=[0,0,0],tolerance=.002,orientation_tolerance_deg=.1),
        scope='Measured original joint path in chest axes with sparse editable position offsets. Confine IK to the edited interval: zero guide displacement alone need not preserve the entire limb pose. No model geometry or automated artistic acceptance.')


def elbow_flexion(bake,f):
    a=K.vnorm(K.vsub(bake.world_pos['lowerarm_l'][f],bake.world_pos['upperarm_l'][f]))
    b=K.vnorm(K.vsub(bake.world_pos['hand_l'][f],bake.world_pos['lowerarm_l'][f]))
    return math.degrees(math.acos(max(-1.,min(1.,K.vdot(a,b)))))


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    raw=read(source/'rig.json');rig=RigProfile.load(raw);lib=Library();lib._rigs[rig.name]=rig
    original=read(source/'plan.json')
    original['metadata']=dict(source=binding(source/'plan.json'),provenance=original.get('metadata',{}).get('provenance',{}))
    plan=Plan.from_dict(original);program=compile_plan(plan,lib);engine=FallbackEngine()
    engine.new_scene(raw,plan.fps);engine.solve(program);baseline=engine.bake()
    assert json.loads(json.dumps(baseline.to_dict()))==read(source/'bake.json')
    for key,value in [('rig',raw),('plan',plan.to_dict()),('program',program.to_dict()),('bake',baseline.to_dict())]:
        write(out/'baseline'/(key+'.json'),value)
    editing=read(args.controls.resolve()) if args.controls else controls(rig,baseline)
    write(out/'controls.json',editing)
    plan.objects.update(copy.deepcopy(editing['objects']));plan.constraints.append(copy.deepcopy(editing['constraint']))
    final_program=compile_plan(plan,lib);engine.solve(final_program);final=engine.bake()
    for key,value in [('rig',raw),('plan',plan.to_dict()),('program',final_program.to_dict()),('bake',final.to_dict())]:
        write(out/'authored'/(key+'.json'),value)
    assert final.root_pos==baseline.root_pos and final_program.markers==program.markers
    changed=[j for j,qs in baseline.local_quats.items() if qs!=final.local_quats[j]]
    assert set(changed)<={'upperarm_l','lowerarm_l','hand_l'}
    foot_error=max(K.vdist(a,b) for j in ('foot_l','foot_r') for a,b in zip(final.world_pos[j],baseline.world_pos[j]))
    assert foot_error<1e-10 and all(r['status']=='passed' for r in final.diagnostics)
    samples=[dict(frame=f,time=f/plan.fps,baseline=elbow_flexion(baseline,f),authored=elbow_flexion(final,f))
        for f in (402,450,492,528,558,594,618,626,660)]
    write(out/'report.json',dict(status='authored',implementation_hash=IMPLEMENTATION_HASH,source=binding(source/'plan.json'),
        frames=final.frames,fps=final.fps,changed_local_channels=changed,maximum_foot_world_difference=foot_error,
        root_exact=True,cues_exact=True,supporting_hand_layers_preserved=True,elbow_flexion_degrees=samples,
        diagnostics=final.diagnostics,artistic_acceptance=False))
    print(json.dumps(dict(status='authored',diagnostics=final.diagnostics,elbow_flexion_degrees=samples)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--controls',type=Path);main(p.parse_args())
