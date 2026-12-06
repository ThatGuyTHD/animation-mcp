"""Preserve controlled seated-contact candidates against one fixed sourced bench."""
import argparse
import copy
import hashlib
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import part_bottom, world_transforms
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import FootLock, MarkerSpec, Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main(output):
    root=Path(__file__).resolve().parents[1]
    output.mkdir(parents=True,exist_ok=False)
    bench=Path('C:/AI/Local-3D-Models/Kenney-Furniture-Kit/source/Models/GLTF format/benchCushionLow.glb')
    scene=dict(asset=str(bench),source='https://kenney.nl/assets/furniture-kit',license='CC0-1.0',
               sha256=hashlib.sha256(bench.read_bytes()).hexdigest(),scale=5.,translation=[-1.,0.,1.15],
               measured_local_bounds=[[-.01,0,-.21],[.41,.2,.01]],
               seat_y=1.,contact=[0,1.,.55],note='Uniform scene scale fixed before adapting motion; source geometry unchanged')
    (output/'scene.json').write_text(json.dumps(scene,indent=2),encoding='utf-8')
    lib=Library();reports=[]
    for rig_name in ('r15_native','r6_classic'):
        rig=lib.rig(rig_name)
        if rig_name=='r15_native':
            source=root/'exports/quality_upgrade/sourced/r4/r15_native/Sitting_Enter/plan.json'
            plan=Plan.from_dict(json.loads(source.read_text(encoding='utf-8')))
            contact_from,contact_to='f24','f78'
            fade_in=.7
            for beat in plan.beats:
                if beat.root_offset is not None:beat.root_offset[2]-=.5
            point=[0,-.5,0]
        else:
            plan=build_study('sit',rig,fps=60)
            source=None
            contact_from,contact_to=plan.beats[0].id,plan.beats[-1].id
            fade_in=1.45
            for beat in plan.beats:
                if beat.root_offset is not None:beat.root_offset[2]-=.5
            point=[0,-1.5,0]
        for fitted in (False,True):
            current=copy.deepcopy(plan)
            current.name=rig_name+('_fixed_bench' if fitted else '_before_bench')
            if fitted:
                current.objects['bench_support']=dict(position=scene['contact'])
                current.constraints.append(dict(id='body_on_bench',kind='root_position',joint=rig.root_joint,
                    effector_offset=point,target_object='bench_support',offset=[0,0,0],priority=-10,
                    from_beat=contact_from,to_beat=contact_to,fade_in=fade_in,max_root_adjustment=1.7,tolerance=.015))
                if rig_name=='r15_native':
                    current.foot_locks=[FootLock(s,current.beats[0].id,current.beats[-1].id,root_adjustment='none') for s in ('left','right')]
                current.markers.append(MarkerSpec(contact_to,'Contact','bench'))
                current.metadata['scene_support']=scene
                current.metadata['support_intent']='R15 feet stay planted; R6 legs remain rigid and extend forward above ground'
            prog=compile_plan(current,lib);engine=FallbackEngine();engine.new_scene(rig.raw,current.fps);engine.solve(prog);bake=engine.bake()
            floor=[];contacts=[]
            for f in range(bake.frames):
                wp,wq=world_transforms(rig,{j:bake.local_quats[j][f] for j in rig.joints},bake.root_pos[f])
                floor.append(min(part_bottom(rig,j,wp[j],wq[j]) for j in rig.raw['parts']))
                contacts.append(K.vdist(K.vadd(wp[rig.root_joint],K.qrot(wq[rig.root_joint],point)),scene['contact']))
            folder=output/current.name;folder.mkdir()
            for filename,data in (('plan.json',current.to_dict()),('bake.json',bake.to_dict()),('rig.json',rig.raw),('program.json',prog.to_dict())):
                (folder/filename).write_text(json.dumps(data,indent=2),encoding='utf-8')
            report=dict(rig=rig_name,fitted=fitted,source_plan=str(source) if source else 'editable sit study',
                directory=str(folder),mechanical=review(bake,prog,current,rig),final_body_contact_error=contacts[-1],
                minimum_part_ground_y=min(floor),diagnostics=bake.diagnostics)
            reports.append(report)
    data=dict(status='candidate_diagnostics',implementation_hash=IMPLEMENTATION_HASH,scene=scene,rows=reports,
              limitations=['Body contact is one support point, not full mesh collision, balance, acting or AAA acceptance.'])
    (output/'report.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
    print(json.dumps([dict(rig=r['rig'],fitted=r['fitted'],point_error=r['final_body_contact_error'],
        floor=r['minimum_part_ground_y'],diagnostics=[{k:d.get(k) for k in ('id','status','max_error','max_root_adjustment')} for d in r['diagnostics']],
        mechanical=r['mechanical']['mechanical_status']) for r in reports],indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    main(args.output.resolve())
