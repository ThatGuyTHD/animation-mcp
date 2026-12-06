"""Fit a preserved sourced entry to a fixed bench with explicit scene/contact controls."""
import argparse
import copy
import hashlib
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms, part_bottom
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.schemas import Plan, FootLock
from animation_mcp.sessions import IMPLEMENTATION_HASH


def solve(plan,lib,rig):
    program=compile_plan(plan,lib)
    engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(program)
    return program,engine.bake()


def surfaces(folder,rig):
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    result={}
    for row in manifest['parts']:
        file=Path(row['file'])
        assert hashlib.sha256(file.read_bytes()).hexdigest()==row['sha256']
        data=json.loads(file.read_text(encoding='utf-8'));j=row['name'];part=rig.raw['parts'][j]
        assert max(abs(a-b) for a,b in zip(data['size'],part['size']))<1e-7
        rest=part['rest_cframe'];q=K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]])
        result[j]=[K.vadd(K.vsub(part['center'],rig.pivot(j)),K.qrot(q,v)) for v in data['vertices']]
    return result


def measure(bake,rig,verts):
    rows=[]
    for step in range((bake.frames-1)*4+1):
        f,u=divmod(step,4);u/=4;next_frame=min(bake.frames-1,f+1)
        pose={j:K.qslerp(bake.local_quats[j][f],bake.local_quats[j][next_frame],u) for j in rig.joints}
        root=K.vlerp(bake.root_pos[f],bake.root_pos[next_frame],u)
        wp,wq=world_transforms(rig,pose,root)
        low=min((min(K.vadd(wp[j],K.qrot(wq[j],v))[1] for v in vertices),j) for j,vertices in verts.items())
        box=min((part_bottom(rig,j,wp[j],wq[j]),j) for j in rig.raw['parts'])
        rows.append(dict(frame=f+u,minimum_mesh_y=low[0],mesh_part=low[1],minimum_bound_y=box[0],bound_part=box[1]))
    return dict(minimum_mesh=min(rows,key=lambda r:r['minimum_mesh_y']),
        minimum_bound=min(rows,key=lambda r:r['minimum_bound_y']),samples=rows,
        scope='Original static surfaces at quarter-frame intervals; unavailable Head excluded from mesh measurement and retained in bounds.')


def main(args):
    args.output.mkdir(parents=True,exist_ok=False)
    lib=Library();rig=lib.rig('r15_native');verts=surfaces(args.surfaces,rig)
    source=args.source
    plan=Plan.from_dict(json.loads((source/'r15_native_before_bench'/'plan.json').read_text(encoding='utf-8')))
    scene=json.loads((source/'scene.json').read_text(encoding='utf-8'))
    if args.seat_z is not None:
        scene['contact'][2]=args.seat_z
        scene['contact_note']='Authored support location on the existing cushion; the prop transform and geometry remain fixed.'
    _,before=solve(plan,lib,rig)
    point=[0,-args.pelvis_clearance,0]
    wp,wq=world_transforms(rig,{j:before.local_quats[j][-1] for j in rig.joints},before.root_pos[-1])
    contact=K.vadd(wp[rig.root_joint],K.qrot(wq[rig.root_joint],point))
    shift=[scene['contact'][0]-contact[0],0,scene['contact'][2]-contact[2]]
    for beat in plan.beats:
        if beat.root_offset is not None:
            beat.root_offset=list(K.vadd(beat.root_offset,shift))
            u=min(1.,max(0.,beat.t/.4))
            blend=u*u*u*(10+u*(-15+6*u))
            beat.root_offset[2]-=args.approach_clearance*(1-blend)
    plan.metadata['scene_placement']=dict(translation=shift,approach_clearance=args.approach_clearance,
        reason='Place the complete entry horizontally, with a small editable approach offset released before seat acquisition.')
    results=[]
    for fitted in (False,True):
        candidate=copy.deepcopy(plan);candidate.name='r15_aligned_'+('fitted' if fitted else 'source')
        if fitted:
            candidate.objects['bench_support']=dict(position=scene['contact'])
            candidate.constraints.append(dict(id='body_on_bench',kind='root_position',joint=rig.root_joint,
                effector_offset=point,target_object='bench_support',priority=-10,from_beat='f24',to_beat='f78',
                fade_in=args.contact_fade,max_root_adjustment=.5,tolerance=.015))
            candidate.foot_locks=[
                FootLock('left','f0','f78',fade_in=.2,ground_y=args.foot_margin,root_adjustment='vertical',max_root_adjustment=.1),
                FootLock('right','f24','f78',fade_in=.15,ground_y=args.foot_margin,root_adjustment='vertical',max_root_adjustment=.1)]
            candidate.metadata['scene_support']=dict(pelvis_clearance=args.pelvis_clearance,
                foot_margin=args.foot_margin,scene=scene,scope='Authoring controls calibrated against original thigh surfaces, not automatic mesh collision.')
        program,bake=solve(candidate,lib,rig)
        folder=args.output/candidate.name;folder.mkdir()
        geometry=measure(bake,rig,verts)
        for name,data in (('plan.json',candidate.to_dict()),('program.json',program.to_dict()),('bake.json',bake.to_dict()),('rig.json',rig.raw),('geometry.json',geometry)):
            (folder/name).write_text(json.dumps(data,indent=2),encoding='utf-8')
        row=dict(name=candidate.name,directory=str(folder),mechanical=review(bake,program,candidate,rig),
                 minimum_mesh=geometry['minimum_mesh'],minimum_bound=geometry['minimum_bound'],diagnostics=bake.diagnostics)
        results.append(row)
        print(json.dumps(dict(name=candidate.name,mesh_min=row['minimum_mesh'],bound_min=row['minimum_bound'],
            mechanical=row['mechanical']['mechanical_status'],diagnostics=[{k:d.get(k) for k in ('id','status','max_error','max_root_adjustment','unreachable_frames')} for d in bake.diagnostics])),flush=True)
    (args.output/'scene.json').write_text(json.dumps(scene,indent=2),encoding='utf-8')
    (args.output/'report.json').write_text(json.dumps(dict(implementation_hash=IMPLEMENTATION_HASH,placement=shift,rows=results),indent=2),encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,default=Path('exports/quality_upgrade/body_contact/probe_r1'))
    parser.add_argument('--surfaces',type=Path,default=Path('C:/AI/Local-3D-Models/Roblox-Native-R15/snapshot-20260913-r2'))
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--pelvis-clearance',type=float,default=.5)
    parser.add_argument('--foot-margin',type=float,default=0.)
    parser.add_argument('--seat-z',type=float)
    parser.add_argument('--contact-fade',type=float,default=.7)
    parser.add_argument('--approach-clearance',type=float,default=0.)
    main(parser.parse_args())
