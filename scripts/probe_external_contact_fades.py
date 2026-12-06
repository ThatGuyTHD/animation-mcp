"""Test longer contact transitions without moving anchors or shrinking plants."""
import argparse
import copy
import json
import math
from pathlib import Path

from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan
from animation_mcp import kinematics as K
from probe_contact_root_edges import measure
from verify_sequence_objects_protocol import read,write


def solve(program,rig):
    engine=FallbackEngine();engine.new_scene(rig.raw,program.fps);engine.solve(program)
    return engine.bake()


def full_frames(contact,fps,frames):
    return [i/8 for i in range((frames-1)*8+1) if contact['start']<=i/8<=contact['end'] and contact_fade(contact,i/8,fps)>=1-1e-8]


def main(args):
    root=Path(__file__).resolve().parents[1];out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    source=root/'exports/quality_upgrade/contact_fades/protocol_r3';rows=[]
    for kind,fps in [('grounded_fade',30),('grounded_fade',60),('grounded_fade',120),('raw_fade',60),('flat_fade',60),('r15_fade',60)]:
        label=f'{kind}_{fps}';rig=RigProfile.load(read(source/kind/'rig.json'));lib=Library();lib._rigs[rig.name]=rig
        plan=Plan.from_dict(read(source/kind/'plan.json'));plan.fps=fps
        program=compile_plan(plan,lib);original=copy.deepcopy(program);original.locks=[]
        base=solve(original,rig);before=solve(program,rig)
        contacts=[d['resolved_contact'] for d in before.diagnostics if d.get('source')=='foot_lock']
        variants={'before':measure(rig,program,before,base)};retained={}
        for seconds in (.2,.3,.4):
            candidate=copy.deepcopy(program);valid=True
            for task,c in zip(candidate.locks,contacts):
                full_start=c['start']+math.ceil(c['fade_in']*fps-1e-9)
                full_end=c['end']-math.ceil(c['fade_out']*fps-1e-9)
                fade=math.ceil(seconds*fps-1e-9)
                task.start=full_start-fade;task.end=full_end+fade
                task.fade_in=task.fade_out=fade/fps
                task.anchor=tuple(c['offset']);task.effector_offset=tuple(c['effector_offset'])
                valid=valid and 0<=task.start<=task.end<program.frames
            if not valid:continue
            after=solve(candidate,rig);name=f'outside_{seconds:g}'
            new_contacts=[d['resolved_contact'] for d in after.diagnostics if d.get('source')=='foot_lock']
            assert candidate.frames==program.frames and candidate.markers==program.markers and candidate.gameplay_root==program.gameplay_root
            for a,b in zip(contacts,new_contacts):
                assert K.vdist(a['offset'],b['offset'])<1e-12
                assert full_frames(a,fps,before.frames)==full_frames(b,fps,after.frames)
            variants[name]=measure(rig,candidate,after,base)
            retained[name]=dict(anchors_exact=True,full_strength_sample_times_exact=True,
                locks=[dict(start=c['start'],end=c['end'],fade_in=c['fade_in'],fade_out=c['fade_out']) for c in new_contacts])
            write(out/label/name/'program.json',candidate.to_dict());write(out/label/name/'bake.json',after.to_dict())
        write(out/label/'rig.json',rig.raw);write(out/label/'plan.json',plan.to_dict());write(out/label/'before_bake.json',before.to_dict())
        row=dict(label=label,variants=variants,retained=retained);rows.append(row)
        print(json.dumps(dict(label=label,variants={name:dict(acceleration=m['motion']['peak_acceleration'],speed=m['motion']['peak_speed'],
            floor=m['floor']['minimum_clearance'],plant=max(p['sampled_full_plant_error'] for p in m['plants']),leg_step=m['floor']['maximum_leg_step_deg']) for name,m in variants.items()})),flush=True)
    write(out/'report.json',dict(status='probe_complete',production_changed=False,cases=rows,
        scope='Transitions are extended around identical full-strength windows and captured anchors; root/leg trajectories may change. Numerical evaluation, no artistic acceptance.'))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);main(p.parse_args())
