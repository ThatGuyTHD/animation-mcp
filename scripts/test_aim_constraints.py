"""Target-driven aiming across measured rigid and articulated hierarchies."""
import copy
import math
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import direction_angle, interpolated_contact_errors
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.export_sampling import measurement_points
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.roblox_export import build_anim_json
from animation_mcp.schemas import Plan, Beat, MarkerSpec, FootLock


class AimConstraintTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()

    def plan(self, name='r15_native'):
        rig = self.lib.rig(name)
        pivot = rig.pivot('Head')
        return Plan(rig=name, fps=60, beats=[Beat('a', t=0, dur=0), Beat('b', t=.25, dur=0),
            Beat('c', t=.75, dur=0), Beat('z', t=1, dur=0)],
            objects={'attention': dict(position=K.vadd(pivot, (2, 1, -3)))},
            constraints=[dict(id='look', kind='aim', joint='Head', target_object='attention',
                from_beat='a', to_beat='z', fade_in=.25, fade_out=.25, max_angle_deg=100)],
            markers=[MarkerSpec('b', 'VFX', 'pulse'), MarkerSpec('b', 'VFX', 'pulse')])

    def solve(self, plan):
        rig = self.lib.rig(plan.rig)
        program = compile_plan(plan, self.lib)
        engine = FallbackEngine(); engine.new_scene(rig.raw, plan.fps); engine.solve(program)
        return rig, program, engine.bake()

    def test_r6_r15_aim_survives_turning_parent_and_moving_world_target(self):
        for name in ('r6_classic', 'r15_native'):
            with self.subTest(rig=name):
                plan = self.plan(name); rig = self.lib.rig(name)
                plan.beats[-1].joint_quaternions[rig.root_joint] = K.q_from_euler_deg((12, 40, 7))
                plan.beats[-1].root_offset = [.1, -.1, .2]
                plan.objects['attention'] = dict(keys=[dict(time=0, position=K.vadd(rig.pivot('Head'), (2, 1, -3))),
                                                       dict(time=1, position=K.vadd(rig.pivot('Head'), (-1, .3, -4)))])
                _, program, bake = self.solve(plan)
                diagnostic = bake.diagnostics[0]
                self.assertEqual(diagnostic['status'], 'passed')
                self.assertLess(diagnostic['max_orientation_error_deg'], 1e-6)
                self.assertLess(diagnostic['max_blend_error_deg'], 3e-6)
                self.assertEqual((diagnostic['full_strength_frames'], diagnostic['transition_frames']), (31, 30))
                self.assertEqual(len(program.markers), 2)
                source = copy.deepcopy(plan); source.constraints = []
                _, _, original = self.solve(source)
                self.assertEqual(bake.root_pos, original.root_pos)
                for joint in rig.joints:
                    if joint != 'Head': self.assertEqual(bake.local_quats[joint], original.local_quats[joint])
                for f in (0, 60): self.assertLess(K.q_angle_deg(bake.local_quats['Head'][f], original.local_quats['Head'][f]), 1e-6)

    def test_weight_and_fade_do_not_compound_across_coupling_iterations(self):
        plan = self.plan(); rig = self.lib.rig(plan.rig)
        plan.objects['attention']['position'] = K.vadd(rig.pivot('Head'), (2, 0, -2))
        plan.constraints[0].update(weight=.5, fade_in=.5, fade_out=0)
        _, _, bake = self.solve(plan)
        self.assertAlmostEqual(K.q_angle_deg(K.IDENTITY, bake.local_quats['Head'][15]), 11.25, places=5)
        self.assertAlmostEqual(K.q_angle_deg(K.IDENTITY, bake.local_quats['Head'][30]), 22.5, places=5)
        self.assertEqual(bake.diagnostics[0]['status'], 'failed')  # Remaining target angle is explicit.
        plan.constraints[0]['weight'] = 0
        _, _, disabled = self.solve(plan)
        self.assertTrue(all(q == K.IDENTITY for q in disabled.local_quats['Head']))
        self.assertEqual(disabled.diagnostics[0]['status'], 'disabled')

    def test_angle_cap_and_coincident_target_remain_explicit(self):
        plan = self.plan(); rig = self.lib.rig(plan.rig)
        plan.constraints[0].update(max_angle_deg=30, fade_in=0, fade_out=0)
        plan.objects['attention']['position'] = K.vadd(rig.pivot('Head'), (3, 0, 0))
        _, _, bake = self.solve(plan)
        self.assertAlmostEqual(bake.diagnostics[0]['max_applied_angle_deg'], 30, places=5)
        self.assertAlmostEqual(bake.diagnostics[0]['max_orientation_error_deg'], 60, places=5)
        self.assertEqual(bake.diagnostics[0]['unreachable_frames_count'], 61)
        plan.objects['attention']['position'] = rig.pivot('Head')
        _, _, bake = self.solve(plan)
        self.assertEqual(bake.diagnostics[0]['degenerate_frames_count'], 61)
        self.assertEqual(bake.diagnostics[0]['status'], 'failed')
        self.assertTrue(all(q == K.IDENTITY for q in bake.local_quats['Head']))

    def test_nonstandard_aim_axis_and_antipodal_turn_use_authored_frame(self):
        plan = self.plan(); rig = self.lib.rig(plan.rig)
        plan.constraints[0].update(aim_axis=[4, 0, 0], up_axis=[0, 3, 0], max_angle_deg=180, fade_in=0, fade_out=0)
        plan.objects['attention']['position'] = K.vadd(rig.pivot('Head'), (-3, 0, 0))
        _, _, bake = self.solve(plan)
        self.assertEqual(bake.diagnostics[0]['status'], 'passed')
        self.assertLess(direction_angle(K.qrot(bake.local_quats['Head'][0], (1, 0, 0)), (-1, 0, 0)), 1e-6)
        self.assertLess(K.vdist(K.qrot(bake.local_quats['Head'][0], (0, 1, 0)), (0, 1, 0)), 1e-6)
        # A minimal swing keeps the authored roll when the ray is already aligned.
        plan = self.plan(); plan.beats[0].joints['Head'] = [0, 0, 25]
        plan.objects['attention']['position'] = K.vadd(rig.pivot('Head'), (0, 0, -3))
        plan.constraints[0].update(fade_in=0, fade_out=0)
        _, _, bake = self.solve(plan)
        self.assertLess(K.q_angle_deg(bake.local_quats['Head'][0], K.q_from_euler_deg((0, 0, 25))), 1e-6)

    def test_aim_recomputes_after_body_contact_without_disturbing_feet(self):
        plan = self.plan(); rig = self.lib.rig(plan.rig)
        plan.constraints[0].update(fade_in=0, fade_out=0)
        plan.constraints.append(dict(id='body', kind='root_position', joint=rig.root_joint,
            from_beat='a', to_beat='z', offset=K.vadd(rig.pivot(rig.root_joint), (0, -.1, 0)), max_root_adjustment=.2, priority=10))
        plan.foot_locks = [FootLock(side, 'a', 'z', root_adjustment='none') for side in ('left', 'right')]
        _, _, bake = self.solve(plan)
        self.assertTrue(all(d['status'] == 'passed' for d in bake.diagnostics), bake.diagnostics)
        self.assertAlmostEqual(bake.root_pos[30][1], -.1, places=6)

    def test_attached_target_offsets_follow_another_joint_frame(self):
        plan = self.plan(); rig = self.lib.rig(plan.rig)
        plan.constraints[0].update(fade_in=0, fade_out=0)
        plan.objects['attention'] = dict(parent_joint=rig.root_joint, position=[2, 2, -3],
                                         quaternion=K.q_from_euler_deg((0, 90, 0)))
        plan.constraints[0]['offset'] = [.5, 0, 0]
        plan.beats[-1].joints[rig.root_joint] = [0, 25, 0]
        _, _, bake = self.solve(plan)
        self.assertEqual(bake.diagnostics[0]['status'], 'passed')
        for f in (0, 30, 60):
            wp, wq = world_transforms(rig, {j: qs[f] for j, qs in bake.local_quats.items()}, bake.root_pos[f])
            target = K.vadd(wp[rig.root_joint], K.qrot(wq[rig.root_joint], (2, 2, -3.5)))
            self.assertLess(direction_angle(K.qrot(wq['Head'], (0, 0, -1)), K.vsub(target, wp['Head'])), 1e-6)

    def test_invalid_axes_feedback_and_inapplicable_fields_are_atomic(self):
        source = self.plan(); before = source.to_dict()
        invalid = [dict(aim_axis=[0, 0, 0]), dict(up_axis=[0, 0, -1]), dict(aim_axis=[math.nan, 0, 1]),
                   dict(aim_axis=[True, 0, -1]), dict(max_angle_deg=-1), dict(max_angle_deg=181),
                   dict(max_angle_deg=math.inf), dict(max_angle_deg=True), dict(joint='missing'),
                   dict(chain='arm_r'), dict(quaternion=[0, 0, 0, 1]), dict(effector_offset=[0, 0, 1]),
                   dict(orientation_tolerance_deg=0)]
        for update in invalid:
            with self.subTest(update=update):
                plan = copy.deepcopy(source); plan.constraints[0].update(update)
                with self.assertRaises(ValueError): compile_plan(plan, self.lib)
                self.assertEqual(source.to_dict(), before)
        for aimed, target in [('Head', 'Head'), ('UpperTorso', 'Head')]:
            plan = copy.deepcopy(source)
            plan.constraints[0].update(joint=aimed, target_joint=target)
            plan.constraints[0].pop('target_object')
            with self.assertRaisesRegex(ValueError, 'descendants'): compile_plan(plan, self.lib)
            plan.constraints[0].pop('target_joint'); plan.constraints[0]['target_object'] = 'attention'
            plan.objects['attention']['parent_joint'] = target
            with self.assertRaisesRegex(ValueError, 'descendants'): compile_plan(plan, self.lib)

    def test_export_and_between_key_review_preserve_and_measure_ray_direction(self):
        plan = self.plan(); rig, program, bake = self.solve(plan)
        points = measurement_points(rig, program, bake)
        self.assertIn(('Head', (0., 0., -1.), None), points)
        result = build_anim_json(bake, program, plan, rig, .5, .002)
        self.assertTrue(result)
        interpolated = interpolated_contact_errors(rig, program, bake)
        self.assertEqual(interpolated[0]['unit'], 'degrees')
        self.assertLess(interpolated[0]['max_error'], 1e-6)
        mechanical = review(bake, program, plan, rig)
        self.assertFalse(any(f['gate'] == 'constraints' and f['severity'] == 'fail' for f in mechanical['findings']))
        plan.constraints[0]['max_angle_deg'] = 5
        rig, program, bake = self.solve(plan)
        mechanical = review(bake, program, plan, rig)
        messages = [f['message'] for f in mechanical['findings'] if f['gate'] == 'interpolated_contacts']
        self.assertTrue(any('degrees' in m and 'studs' not in m for m in messages))


if __name__ == '__main__': unittest.main()
