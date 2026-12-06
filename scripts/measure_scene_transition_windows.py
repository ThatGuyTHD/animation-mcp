"""Compare equal-duration joins over one fixed window and verify unaffected motion."""
import argparse
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_metrics import inspect_landmarks
from animation_mcp.schemas import Plan, Program, BakeResult
from animation_mcp.sequence_authoring import assemble
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


def main(args):
    source = args.source.resolve(); out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    profile = read(source/'baseline/rig.json'); original = read(source/'baseline/plan.json')
    lib = Library(); lib._rigs[profile['name']] = RigProfile.load(profile); rig = lib.rig(profile['name'])
    choice = read(source/'selection.json')['candidate']; metrics = choice['metrics']
    brief = read(args.brief.resolve()); first = brief['candidates'][0]
    cache = {json.dumps(original, sort_keys=True, separators=(',', ':')):
        (Program.from_dict(read(source/'baseline/program.json')), BakeResult.from_dict(read(source/'baseline/bake.json')))}
    short = assemble('cast_short_blend_comparison', [dict(plan=original, transition=0, **first['outgoing_settings']),
        dict(plan=original, **first['incoming_settings'])], lib, profile['name'], fps=120,
        object_mode='match', source_cache=cache)
    compiled = compile_plan(short, lib); engine = FallbackEngine(); engine.new_scene(profile, 120); engine.solve(compiled)
    short_bake = engine.bake(); chosen_bake = BakeResult.from_dict(read(source/'selected/bake.json'))
    rows = {}
    for label, plan, program, bake in [('short', short, compiled, short_bake),
            ('selected', Plan.from_dict(read(source/'selected/plan.json')),
             Program.from_dict(read(source/'selected/program.json')), chosen_bake)]:
        rows[label] = inspect_landmarks(rig, bake, brief['points'], contacts=brief['contacts'], objects=program.objects,
            start_time=metrics['start_time'], end_time=metrics['end_time'], subsamples=2)
        assert bake.frames == 727 and program.markers == compiled.markers
        if label == 'short':
            for key, value in [('rig', profile), ('plan', plan.to_dict()), ('program', program.to_dict()), ('bake', bake.to_dict())]:
                write(out/label/(key+'.json'), value)
    assert rows['selected'] == metrics
    intervals = [(0, 570), (606, 726)]
    unaffected = [dict(first=a, last=b, maximum_world_difference=max(
        K.vdist(short_bake.world_pos[j][f], chosen_bake.world_pos[j][f])
        for j in short_bake.world_pos for f in range(a, b+1))) for a, b in intervals]
    assert all(r['maximum_world_difference'] < 1e-10 for r in unaffected)
    worst = {label: max(r['peak_position_error'] for r in value['scene_contacts'].values()) for label, value in rows.items()}
    report = dict(status='measured', implementation_hash=IMPLEMENTATION_HASH,
        source=binding(source/'selected/plan.json'), brief=binding(args.brief.resolve()),
        window=[metrics['start_time'], metrics['end_time']], fps=120, subsamples=2,
        measurements=rows, unaffected_intervals=unaffected,
        worst_contact_error=worst, contact_error_reduction_percent=100*(1-worst['selected']/worst['short']),
        scope='Same duration, point definitions, FPS, subdivisions and measurement window. Both joins keep all cues and identical motion outside the larger overlap. Distances and sampled accelerations are technical comparisons, not skin contact or artistic acceptance.')
    write(out/'report.json', report)
    print(json.dumps({k: v for k, v in report.items() if k != 'measurements'}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True); parser.add_argument('--brief', type=Path, required=True)
    main(parser.parse_args())
