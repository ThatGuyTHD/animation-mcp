"""Editable multi-action choreography from unchanged licensed motion sources."""
import argparse
import copy
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library,RigProfile
from animation_mcp.schemas import Plan,Beat,MarkerSpec
from animation_mcp.sequence_authoring import assemble
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read,write,binding


PHRASE=[
    dict(id='read_opponent',action='guard',duration=.7,transition=0),
    dict(id='first_jab',action='Punch_Jab',end_time=.75,transition=.12),
    dict(id='first_cross',action='Punch_Cross',end_time=.85,speed=1.05,transition=.14),
    dict(id='second_jab',action='Punch_Jab',end_time=.75,speed=1.15,transition=.14),
    dict(id='second_cross',action='Punch_Cross',transition=.14),
    dict(id='read_counter',action='guard',duration=.5,transition=.16),
    dict(id='counter_hit',action='Hit_Chest',speed=.9,transition=.08),
    dict(id='evade',action='Roll',transition=.18),
    dict(id='reorient',action='guard',duration=.75,transition=.22),
    dict(id='return_jab',action='Punch_Jab',end_time=.8,speed=1.12,transition=.12),
    dict(id='return_cross',action='Punch_Cross',speed=1.05,transition=.14),
    dict(id='recover_guard',action='guard',duration=1.0,transition=.22)]


def solve(plan,lib):
    program=compile_plan(plan,lib);engine=FallbackEngine();engine.new_scene(lib.rig(plan.rig).raw,plan.fps)
    engine.solve(program);return program,engine.bake()


def make_clips(sources,phrase,alignment):
    rig=RigProfile.load(read(sources/'Punch_Jab/rig.json'));lib=Library();lib._rigs[rig.name]=rig
    source_plans={action:Plan.from_dict(read(sources/action/'plan.json')) for action in ('Punch_Jab','Punch_Cross','Hit_Chest','Roll')}
    clips=[];bindings={action:binding(sources/action/'plan.json') for action in source_plans}
    for row in phrase:
        if row['action']=='guard':
            first=copy.deepcopy(source_plans['Punch_Jab'].beats[0]);first.id='start';first.t=0;first.dur=0
            last=copy.deepcopy(first);last.id='end';last.t=row['duration']
            plan=Plan(name=row['id'],rig=rig.name,fps=120,beats=[first,last],priority='Action',intent='general',export_target='roblox_game')
        else:
            plan=Plan.from_dict(source_plans[row['action']].to_dict());plan.name=row['id'];plan.loop=False
        plan.metadata=dict(source_action=row['action'],source_plan=bindings.get(row['action'],bindings['Punch_Jab']),phase=row['id'])
        plan.markers=[MarkerSpec(plan.beats[0].id,'Phase',row['id'])]
        if row['action'] in ('Punch_Jab','Punch_Cross'):
            # Explicit source-frame anchors chosen from measured extension poses.
            f=29 if row['action']=='Punch_Jab' else 53
            plan.markers.append(MarkerSpec(plan.beats[f].id,'Combat',row['id']+':extension'))
        spec={k:v for k,v in row.items() if k not in ('id','action','duration')}
        spec.update(plan=plan.to_dict(),root_alignment=alignment,heading_alignment='preserve',root_blend='velocity')
        clips.append(spec)
    return rig,lib,clips


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    phrase=read(args.phrase.resolve()) if args.phrase else PHRASE
    rig,lib,clips=make_clips(source,phrase,args.alignment)
    plan=assemble('combat_counter_and_recovery',clips,lib,rig.name,fps=120)
    program,bake=solve(plan,lib)
    write(out/'phrase.json',phrase)
    for name,value in [('rig',rig.raw),('plan',plan.to_dict()),('program',program.to_dict()),('bake',bake.to_dict())]:write(out/(name+'.json'),value)
    spans=[]
    for row,span in zip(phrase,plan.metadata['boundaries']):
        source_plan=Plan.from_dict(clips[span['clip']]['plan']);_,raw=solve(source_plan,lib)
        last=span['end_frame'];owned=min(last,plan.metadata['boundaries'][span['clip']+1]['start_frame'] if span['clip']+1<len(phrase) else last)
        spans.append(dict(phase=row['id'],action=row['action'],start_frame=span['start_frame'],end_frame=last,
            last_unblended_frame=owned,source_final_y=raw.root_pos[span['source_end_frame']][1],
            assembled_end_y=bake.root_pos[last][1],source_initial_y=raw.root_pos[0][1]))
    source_end=Plan.from_dict(clips[-1]['plan']).beats[-1].root_offset[1]
    write(out/'report.json',dict(status='assembled',implementation_hash=IMPLEMENTATION_HASH,alignment=args.alignment,
        frames=bake.frames,fps=bake.fps,seconds=(bake.frames-1)/bake.fps,phase_count=len(phrase),cue_count=len(program.markers),
        final_root_y=bake.root_pos[-1][1],source_guard_y=source_end,final_guard_height_error=bake.root_pos[-1][1]-source_end,
        spans=spans,source_asset=rig.raw['mesh_source'],diagnostics=bake.diagnostics,artistic_acceptance=False))
    print(json.dumps(dict(status='assembled',frames=bake.frames,seconds=(bake.frames-1)/bake.fps,
        final_guard_height_error=bake.root_pos[-1][1]-source_end)),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--phrase',type=Path);p.add_argument('--alignment',default='planar');main(p.parse_args())
