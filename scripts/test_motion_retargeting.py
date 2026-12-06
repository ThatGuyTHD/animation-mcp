"""Retarget complete torso articulation without flattening the performance."""
import copy
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_studies import build_study
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Beat, Plan


def solve(plan, rig, library=None):
    library = library or Library()
    library._rigs[rig.name] = rig
    program = compile_plan(plan, library)
    engine = FallbackEngine()
    engine.new_scene(rig.raw, plan.fps)
    engine.solve(program)
    return program, engine.bake()


def reproduction(rig):
    chest = 'Torso' if 'Torso' in rig.joints else 'UpperTorso'
    poses = [{rig.root_joint: [0, 25, 0], chest: [45, 15, 20]},
             {rig.root_joint: [80, -55, 30], chest: [-60, 25, -35]},
             {rig.root_joint: [170, 10, 0], chest: [25, -20, 10]}]
    return Plan(rig=rig.name, fps=30, beats=[
        Beat(str(i), t=i*.3, dur=0, joints=pose, root_offset=[i*.2, -.2*i, -.3*i])
        for i, pose in enumerate(poses)])


def comparison(source, before, target, after):
    angular = max(K.q_angle_deg(q, after.local_quats[j][f])
                  for j, values in before.local_quats.items() for f, q in enumerate(values))
    world = 0.
    for f in range(before.frames):
        p, _ = world_transforms(source, {j:before.local_quats[j][f] for j in source.order}, before.root_pos[f])
        q, _ = world_transforms(target, {j:after.local_quats[j][f] for j in target.order}, after.root_pos[f])
        world = max(world, *(K.vdist(p[j], q[j]) for j in source.order))
    return dict(rotation_error_deg=angular, world_position_error=world,
                root_error=max(K.vdist(a, b) for a, b in zip(before.root_pos, after.root_pos)))


class MotionRetargetingTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()

    def assert_same_performance(self, plan, rig):
        program, before = solve(plan, rig, self.lib)
        result = retarget(plan, before, rig, rig, root_scale=1, program=program)
        _, after = solve(result, rig, self.lib)
        measured = comparison(rig, before, rig, after)
        self.assertLess(measured['rotation_error_deg'], 1e-5)
        self.assertLess(measured['world_position_error'], 1e-8)
        self.assertLess(measured['root_error'], 1e-10)
        self.assertEqual(result.metadata['retarget']['torso_adaptation']['reason'], 'complete_spine_mapping')

    def test_same_measured_rig_preserves_crouch_turn_and_inversion(self):
        for name in ('r6_classic', 'r15_blocky', 'r15_native'):
            with self.subTest(rig=name):
                rig = self.lib.rig(name)
                self.assert_same_performance(reproduction(rig), rig)

    def test_varied_native_performances_keep_complete_spine_acting(self):
        for name in ('r6_classic', 'r15_native'):
            for kind in ('walk', 'melee', 'sit', 'lie_down', 'boss_cast'):
                with self.subTest(rig=name, kind=kind):
                    rig = self.lib.rig(name)
                    self.assert_same_performance(build_study(kind, rig, fps=30), rig)

    def test_explicit_renamed_complete_spine_preserves_world_rotations(self):
        source = self.lib.rig('r15_native')
        raw = copy.deepcopy(source.raw)
        rename = {j:'custom_' + j for j in source.order}
        raw.update(name='renamed_destination', root_joint=rename[source.root_joint], parts={},
                   anchors={}, landmarks={}, limits_deg={})
        raw['joints'] = {rename[j]:dict(info, parent=rename.get(info.get('parent'))) for j, info in source.joints.items()}
        raw['chains'] = {name:dict(chain, joints=[rename[j] for j in chain['joints']],
                                  effector=rename[chain['effector']]) for name, chain in source.chains.items()}
        raw['effector_chain'] = {chain['effector']:name for name, chain in raw['chains'].items()}
        target = RigProfile.load(raw)
        plan = reproduction(source); program, before = solve(plan, source, self.lib)
        # Only joints missing from the semantic chain proposal need a supplied name.
        result = retarget(plan, before, source, target, joint_map={rename['Head']:'Head'},
                          root_scale=1, program=program)
        _, after = solve(result, target, self.lib)
        for j in source.order:
            self.assertLess(max(K.q_angle_deg(a, b) for a, b in
                                zip(before.local_quats[j], after.local_quats[rename[j]])), 1e-5, j)
        self.assertEqual(result.metadata['retarget']['torso_adaptation']['reason'], 'complete_spine_mapping')

    def test_tilted_measured_rest_spine_stays_at_rest(self):
        raw = copy.deepcopy(self.lib.rig('r6_classic').raw)
        raw.update(name='tilted_rest', parts={})
        turn = K.q_from_euler_deg([20, 0, 12])
        for info in raw['joints'].values():
            info['pivot'] = list(K.qrot(turn, info['pivot']))
            if info.get('leaf_tail'):
                info['leaf_tail'] = list(K.qrot(turn, info['leaf_tail']))
        for chain in raw['chains'].values():
            chain['effector_offset'] = list(K.qrot(turn, chain['effector_offset']))
        rig = RigProfile.load(raw)
        self.assert_same_performance(Plan(rig=rig.name, beats=[Beat('a', t=0, dur=0), Beat('b', t=.2, dur=0)]), rig)

    def test_reduced_r6_still_fits_the_visible_spine_span(self):
        source = self.lib.rig('r15_native'); target = self.lib.rig('r6_classic')
        plan = reproduction(source); program, bake = solve(plan, source, self.lib)
        result = retarget(plan, bake, source, target, root_scale=1, program=program)
        for f, beat in enumerate(result.beats):
            p, _ = world_transforms(source, {j:bake.local_quats[j][f] for j in source.order}, bake.root_pos[f])
            shoulder = K.vscale(K.vadd(p['LeftUpperArm'], p['RightUpperArm']), .5)
            expected = K.vnorm(K.vsub(shoulder, p[source.root_joint]))
            actual = K.qrot(beat.joint_quaternions['Torso'], (0, 1, 0))
            self.assertLess(K.vdist(expected, actual), 1e-8)
        self.assertEqual(result.metadata['retarget']['torso_adaptation']['reason'], 'reduced_spine_mapping')

    def test_requested_bone_mode_and_explicit_chest_mapping_remain_authoritative(self):
        source = self.lib.rig('r15_native'); target = self.lib.rig('r6_classic')
        plan = reproduction(source); program, bake = solve(plan, source, self.lib)
        for settings in (dict(torso_mode='bone'), dict(joint_map={'Torso':source.root_joint})):
            with self.subTest(settings=settings):
                result = retarget(plan, bake, source, target, root_scale=1, program=program, **settings)
                for f, beat in enumerate(result.beats):
                    _, q = world_transforms(source, {j:bake.local_quats[j][f] for j in source.order}, bake.root_pos[f])
                    mapped = result.metadata['retarget']['joint_map']['Torso']
                    self.assertLess(K.q_angle_deg(q[mapped], beat.joint_quaternions['Torso']), 1e-5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
