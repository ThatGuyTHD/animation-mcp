"""Author an editable supporting-hand phrase on the unchanged sourced cast.

The guide uses chest-relative positions, a measured palm/finger basis and an
explicit elbow direction. All generated curves remain ordinary Plan controls.
No geometry or inferred physical dynamics are introduced.
"""
import argparse
import copy
import json
import math
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.pose_layers import edit_contact_layer
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


def controls(rig, duration):
    finger = K.vnorm(K.vsub(rig.pivot('middle_01_r'), rig.pivot('hand_r')))
    across = K.vsub(rig.pivot('index_01_r'), rig.pivot('pinky_01_r'))
    palm = K.vnorm(K.vcross(across, finger))
    assert K.vlen(palm) > .99
    cup = K.quat_from_dir_and_hint(finger, (-1, .3, -.1), palm, (0, .7, -.7))
    release = K.quat_from_dir_and_hint(finger, (-.8, -.2, -.3), palm, (0, .9, -.2))
    body_bow = [.15, 0, -.3]
    # approach_offset is in the guide's rotated frame, not the chest frame.
    approach = list(K.qrot(K.qconj(cup), body_bow))
    guide = dict(parent_joint='spine_03', keys=[dict(time=t, position=p, quaternion=list(q), ease='spline')
        for t, p, q in [(0, [.45, -.3, -.85], cup), (3.4, [.45, -.3, -.85], cup),
            (4.1, [.25, .03, -.65], cup), (4.55, [.15, .13, -.65], cup),
            (5.025, [.4, .1, -.5], cup), (5.22, [.8, -.18, -.4], release),
            (5.5, [.8, -.2, -.45], release), (duration, [.8, -.2, -.45], release)]])
    constraint = dict(id='charge_support_hand', kind='grip', chain='arm_r', target_object='charge_support_guide',
        from_beat='f360', to_beat='f714', fade_in=.65, fade_out=.45,
        blend_space='effector', approach_offset=approach, effector_offset=[0, 0, 0],
        pole_joint='spine_03', pole=[1, -.5, .25], tolerance=.002, orientation_tolerance_deg=.1)
    layers = []; axes = {}
    phrase = [(0, 0), (3.0, 0), (3.85, 1), (4.45, .8), (5.0, 1.25), (5.22, -.2), (5.55, .2), (5.85, 0)]
    for i, name in enumerate(('index', 'middle', 'ring', 'pinky')):
        joint_axes = {}
        for n in (1, 2, 3):
            joint, following = f'{name}_0{n}_r', f'{name}_0{n+1}_r' if n < 3 else f'{name}_04_leaf_r'
            forward = K.vnorm(K.vsub(rig.pivot(following), rig.pivot(joint)))
            joint_axes[joint] = list(K.vnorm(K.vcross(forward, palm)))
        axes[name] = joint_axes; delay = .025*i
        keys = [dict(time=t+delay if t else 0, joint_quaternions={j:list(K.q_axis_angle(axis,
            math.radians(amount*gain))) for (j, axis), gain in zip(joint_axes.items(), (12, 20, 8))}, ease='spline')
            for t, amount in phrase]
        keys.append(dict(time=duration, joint_quaternions={j:list(K.IDENTITY) for j in joint_axes}, ease='spline'))
        layers.append(dict(layer_id='charge_curl_'+name, keys=keys, mode='additive', rotation_space='local'))
    return dict(intent='Bring the supporting hand to a cupped pose near the chest while charge builds; draw it back and open it as the primary hand releases, then settle. Preserve the main cast and all foot motion.',
        measured_basis=dict(finger_forward=list(finger), palm_normal=list(palm), curl_axes=axes),
        approach_design=dict(body_relative_bow=body_bow, target_local_bow=approach,
            reason='Bow acquisition outward and forward around the torso; validate the actual skin through the whole transition.'),
        objects=dict(charge_support_guide=guide), constraint=constraint, layers=layers,
        scope='An authored working phrase on this measured rig. Guide positions and curl amounts are editable choices; no geometry generation, physical inference or artistic acceptance.')


def build(source, out, editing=None):
    out.mkdir(parents=True, exist_ok=False)
    raw = read(source/'rig.json'); rig = RigProfile.load(raw); original = read(source/'plan.json')
    original['metadata'] = dict(source=binding(source/'plan.json'), provenance=original.get('metadata', {}).get('provenance', {}))
    plan = Plan.from_dict(original); lib = Library(); lib._rigs[rig.name] = rig
    program = compile_plan(plan, lib); engine = FallbackEngine(); engine.new_scene(raw, plan.fps); engine.solve(program)
    baseline = engine.bake(); assert json.loads(json.dumps(baseline.to_dict())) == read(source/'bake.json')
    for k, v in [('rig', raw), ('plan', plan.to_dict()), ('program', program.to_dict()), ('bake', baseline.to_dict())]:
        write(out/'baseline'/(k+'.json'), v)
    editing = editing or controls(rig, (baseline.frames-1)/baseline.fps); write(out/'controls.json', editing)
    plan.objects.update(copy.deepcopy(editing['objects'])); plan.constraints.append(copy.deepcopy(editing['constraint']))
    for layer in editing['layers']:
        plan, _ = edit_contact_layer(plan, layer['keys'], lib, layer['layer_id'], mode=layer['mode'], rotation_space=layer['rotation_space'])
    final_program = compile_plan(plan, lib); engine.solve(final_program); final = engine.bake()
    for k, v in [('rig', raw), ('plan', plan.to_dict()), ('program', final_program.to_dict()), ('bake', final.to_dict())]:
        write(out/'authored'/(k+'.json'), v)
    assert final.root_pos == baseline.root_pos and final_program.markers == program.markers
    foot_error = max(K.vdist(a,b) for j in ('foot_l', 'foot_r')
                     for a,b in zip(final.world_pos[j], baseline.world_pos[j]))
    assert foot_error < 1e-10
    assert all(final.local_quats[j] == baseline.local_quats[j] for j in ('thigh_l','calf_l','foot_l','thigh_r','calf_r','foot_r'))
    write(out/'report.json', dict(status='authored', implementation_hash=IMPLEMENTATION_HASH, source=binding(source/'plan.json'),
        frames=final.frames, fps=final.fps, diagnostics=final.diagnostics, visual_root_exact=True,
        leg_local_channels_exact=True, maximum_foot_world_difference=foot_error,
        cues_exact=True, maximum_hand_change=max(K.vdist(a,b) for a,b in zip(final.world_pos['hand_r'], baseline.world_pos['hand_r'])),
        artistic_acceptance=False))
    print(json.dumps(dict(status='authored', diagnostics=final.diagnostics, controls=str(out/'controls.json'))), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True); p.add_argument('--controls', type=Path)
    args = p.parse_args(); build(args.source.resolve(), args.output.resolve(), read(args.controls.resolve()) if args.controls else None)
