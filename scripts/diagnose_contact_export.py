"""Separate source interpolation, export reduction and actual native transport."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch
from animation_mcp import kinematics as K
from animation_mcp import export_sampling
from animation_mcp.curves import Curve
from animation_mcp.geometry import world_transforms,part_bottom
from animation_mcp.library import RigProfile
from animation_mcp.rigid_support import part_vertices
from animation_mcp.roblox_export import build_anim_json
from animation_mcp.schemas import Plan,Program,BakeResult
from verify_sequence_objects_protocol import read,write


def measure(rig,bake,animation,contact=None,subsamples=8):
    curves={j:Curve([(k['t'],k['q'],'linear',0) for k in rows],rotation=True) for j,rows in animation['keys'].items()}
    rootcurve=Curve([(k['t'],k['p'],'linear',0) for k in animation['keys'][rig.root_joint]])
    eff=rig.chains[contact['chain']]['effector'] if contact else None;basis=rig.joints[rig.root_joint]['basis_quaternion']
    vertices={j:part_vertices(rig,j) for j in rig.raw['parts']}
    rows=[]
    for n in range((bake.frames-1)*subsamples+1):
        f=n/subsamples;a=int(f);b=min(a+1,bake.frames-1);u=f-a;t=f/bake.fps
        source={j:K.qslerp(q[a],q[b],u) for j,q in bake.local_quats.items()}
        p,q=world_transforms(rig,source,K.vlerp(bake.root_pos[a],bake.root_pos[b],u))
        exported={j:K.qmul(K.qmul(rig.joints[j]['basis_quaternion'],curves[j].sample(t)),K.qconj(rig.joints[j]['basis_quaternion'])) for j in rig.order}
        ep,eq=world_transforms(rig,exported,K.qrot(basis,rootcurve.sample(t)))
        corner=max(K.vdist(K.vadd(p[j],K.qrot(q[j],v)),K.vadd(ep[j],K.qrot(eq[j],v))) for j,vs in vertices.items() for v in vs)
        row=dict(frame=f,all_corner_reduction_error=corner,minimum_clearance=min(part_bottom(rig,j,ep[j],eq[j])-rig.raw['ground_y'] for j in vertices))
        if contact:
            expected=K.vadd(p[eff],K.qrot(q[eff],contact['effector_offset']))
            actual=K.vadd(ep[eff],K.qrot(eq[eff],contact['effector_offset']))
            row.update(source_contact_error=K.vdist(expected,contact['offset']),exported_contact_error=K.vdist(actual,contact['offset']),contact_reduction_error=K.vdist(expected,actual))
        rows.append(row)
    result=dict(samples=rows,maximum_corner_reduction=max(r['all_corner_reduction_error'] for r in rows),
        minimum_clearance=min(r['minimum_clearance'] for r in rows),total_keys=animation['stats']['total_keys'])
    if contact:result.update(maximum_source_contact=max(r['source_contact_error'] for r in rows),
        maximum_export_contact=max(r['exported_contact_error'] for r in rows),
        maximum_contact_reduction=max(r['contact_reduction_error'] for r in rows))
    return result


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/root_continuity/native_r3/R6_after_default'
    rig=RigProfile.load(read(source/'rig.json'));bake=BakeResult.from_dict(read(source/'bake.json'))
    plan=Plan.from_dict(read(source/'plan.json'));prog=Program.from_dict(read(source/'program.json'))
    item=read(source/'report.json');original=read(Path(item['export']['files']['anim_json']))
    contact=read(root/'exports/quality_upgrade/root_continuity/protocol_r3/R6_melee_0.08/bake.json')['diagnostics'][-1]['resolved_contact']
    current_points=export_sampling.measurement_points(rig,prog,bake)
    original_points=export_sampling.measurement_points
    def corners(rig,prog,bake=None):
        points=original_points(rig,prog,bake)
        return list(dict.fromkeys([*points,*[(j,tuple(v),None) for j in rig.raw['parts'] for v in part_vertices(rig,j)]]))
    candidates={'previous_export':original}
    for tolerance in (.002,.001,.0005):
        with patch.object(export_sampling,'measurement_points',side_effect=corners):
            candidates[f'part_bounds_{tolerance}']=build_anim_json(bake,prog,plan,rig,position_tolerance=tolerance)
    results={}
    for name,animation in candidates.items():
        measured=measure(rig,bake,animation,contact)
        write(out/name/'animation.json',animation);write(out/name/'measurement.json',measured)
        results[name]={k:v for k,v in measured.items() if k!='samples'}
    write(out/'report.json',dict(contact_missing_from_composed_measurement=(rig.chains[contact['chain']]['effector'],tuple(contact['effector_offset']),None) not in current_points,
        previous_point_count=len(current_points),results=results))
    print(json.dumps(read(out/'report.json'),indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True)
    main(p.parse_args())
