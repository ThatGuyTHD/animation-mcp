"""Scene joins and explicit contact measurements against independent known motion."""
import copy
import math
import unittest
from unittest.mock import patch

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_matching import find_transition
from animation_mcp.motion_metrics import inspect_landmarks, evaluate_transitions
from animation_mcp.schemas import Plan, Beat
from animation_mcp.sequence_authoring import assemble


class SceneTransitionTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()

    def solve(self, plan):
        program = compile_plan(plan, self.lib); engine = FallbackEngine()
        engine.new_scene(self.lib.rig(plan.rig).raw, plan.fps); engine.solve(program)
        return program, engine.bake()

    def fixture(self, name='r6_classic', fps=30):
        rig = self.lib.rig(name); joint = rig.chains['arm_l']['joints'][-1]
        plan = Plan(rig=name, fps=fps, beats=[Beat('a', t=0, dur=0), Beat('z', t=1, dur=0)])
        points = dict(hand=dict(joint=joint, offset=[1, 0, 0]))
        plan.objects = dict(target=dict(position=list(K.vadd(rig.pivot(joint), [1, 0, 0]))))
        contacts = dict(grip=dict(landmark='hand', target_object='target', tolerance=.01))
        return plan, points, contacts

    def inspect(self, plan, points, contacts, **kw):
        program, bake = self.solve(plan)
        return inspect_landmarks(self.lib.rig(plan.rig), bake, points, objects=program.objects,
                                 contacts=contacts, loop=plan.loop, **kw)

    def test_static_and_translating_world_target_have_known_relative_speed_and_distance(self):
        for rig_name in ('r6_classic', 'r15_native'):
            plan, points, contacts = self.fixture(rig_name)
            static = self.inspect(plan, points, contacts)['scene_contacts']['grip']
            self.assertEqual(static['peak_position_error'], 0)
            self.assertTrue(static['within_tolerance'])
            p = plan.objects['target']['position']
            plan.objects['target'] = dict(keys=[dict(time=0, position=p),
                dict(time=1, position=list(K.vadd(p, [0, 0, -2])), ease='linear')])
            result = self.inspect(plan, points, contacts, include_samples=True)
            row = result['scene_contacts']['grip']
            self.assertAlmostEqual(row['peak_position_error'], 2)
            self.assertAlmostEqual(row['peak_relative_speed'], 2)
            self.assertAlmostEqual(row['rms_relative_speed'], 2)
            self.assertAlmostEqual(row['max_relative_displacement_from_start'], 2)
            self.assertEqual(row['peak_position_error_time'], 1)
            self.assertFalse(row['within_tolerance'])
            self.assertEqual(result['landmarks']['hand']['peak_speed'], 0)
            self.assertEqual(row['samples'][-1]['relative_position'], [0, 0, 2])

    def test_rotating_target_offset_uses_object_local_frame_and_subframes(self):
        plan, points, contacts = self.fixture(); rig = self.lib.rig(plan.rig)
        pivot = list(rig.pivot(points['hand']['joint']))
        plan.objects['target'] = dict(keys=[dict(time=0, position=pivot),
            dict(time=1, position=pivot, quaternion=list(K.q_from_euler_deg([0, 90, 0])), ease='linear')])
        contacts['grip']['target_offset'] = [1, 0, 0]
        result = self.inspect(plan, points, contacts, subsamples=4, include_samples=True)
        row = result['scene_contacts']['grip']
        self.assertAlmostEqual(row['peak_position_error'], math.sqrt(2), places=10)
        self.assertAlmostEqual(row['peak_relative_speed'], 2*math.sin(math.pi/4/120)*120, places=9)
        self.assertEqual(row['sample_count'], 121)
        for sample in row['samples']:
            angle = math.pi/2*sample['time']
            expected = [math.cos(angle), 0, math.sin(angle)]
            self.assertLess(K.vdist(sample['relative_position'], expected), 1e-10)

    def test_joint_attachment_keeps_nonzero_grip_offset_through_turns_and_travel(self):
        for rig_name in ('r6_classic', 'r15_native'):
            plan, points, contacts = self.fixture(rig_name); rig = self.lib.rig(rig_name)
            joint = points['hand']['joint']; p = [.2, -.4, .1]; q = K.q_from_euler_deg([20, 40, -10])
            offset = [.1, .3, -.2]
            points['hand']['offset'] = list(K.vadd(p, K.qrot(q, offset)))
            plan.objects['target'] = dict(parent_joint=joint, position=p, quaternion=list(q))
            contacts['grip'].update(target_offset=offset, tolerance=1e-10)
            plan.beats[-1].root_offset = [2, .5, -3]
            plan.beats[-1].joints = {rig.root_joint: [0, 100, 0], joint: [40, 0, 20]}
            plan.beats[-1].ease = 'linear'
            result = self.inspect(plan, points, contacts, part_bounds=False, include_samples=True)
            row = result['scene_contacts']['grip']
            self.assertLess(row['peak_position_error'], 1e-12)
            self.assertLess(row['peak_relative_speed'], 1e-10)
            self.assertTrue(row['within_tolerance'])
            self.assertGreater(result['landmarks']['hand']['peak_speed'], 1)
            self.assertIsNone(result['part_bounds'])

    def test_eased_target_sampling_and_optional_tolerance_are_explicit(self):
        plan, points, contacts = self.fixture(); p = plan.objects['target']['position']
        contacts['grip'].pop('tolerance')
        plan.objects['target'] = dict(keys=[dict(time=0, position=p),
            dict(time=1, position=list(K.vadd(p, [1, 0, 0])), ease='cubic_in_out')])
        result = self.inspect(plan, points, contacts, start_time=.2, end_time=.8, include_samples=True)
        row = result['scene_contacts']['grip']
        self.assertNotIn('within_tolerance', row)
        # Cubic in/out has x=.032 at .2 and x=.968 at .8.
        self.assertAlmostEqual(row['start_position_error'], .032)
        self.assertAlmostEqual(row['end_position_error'], .968)
        self.assertEqual(row['peak_position_error_time'], .8)
        self.assertAlmostEqual(row['max_relative_displacement_from_start'], .936)

    def test_search_returns_consumable_shared_scene_settings_without_source_mutation(self):
        for name in ('r6_classic', 'r15_native'):
            plan, points, contacts = self.fixture(name); inc = copy.deepcopy(plan)
            program, bake = self.solve(plan); before = (plan.to_dict(), inc.to_dict(), bake.to_dict())
            with self.assertRaisesRegex(ValueError, 'object_mode'):
                find_transition(plan, program, bake, inc, self.lib, [.5, .6], [0, .1], points)
            result = find_transition(plan, program, bake, inc, self.lib, [.5, .6], [0, .1], points,
                                     object_mode='match', top_k=2)
            self.assertEqual(result['assembly_settings'], dict(object_mode='match'))
            evaluated = evaluate_transitions(plan, program, bake, inc, self.lib, result['candidates'], points,
                                            **result['assembly_settings'], contacts=contacts)
            self.assertTrue(evaluated['all_evaluated'])
            for row in evaluated['candidates']:
                self.assertTrue(row['metrics']['scene_contacts']['grip']['within_tolerance'])
            self.assertEqual(before, (plan.to_dict(), inc.to_dict(), bake.to_dict()))

    def test_shared_object_identity_and_candidate_assembly_mode_must_agree(self):
        plan, points, contacts = self.fixture(); program, bake = self.solve(plan)
        for edit in (dict(), dict(target=dict(parent_joint='Head')), dict(target=dict(kind='different'))):
            inc = copy.deepcopy(plan); inc.objects = edit
            for method, args in ((find_transition, ([.5, .5], [0, 0], points)),
                                 (evaluate_transitions, ([{}], points))):
                with self.assertRaisesRegex(ValueError, 'same named|parent_joint'):
                    method(plan, program, bake, inc, self.lib, *args, object_mode='match')
        with self.assertRaisesRegex(ValueError, 'object_mode'):
            evaluate_transitions(plan, program, bake, plan, self.lib, [{}], points)
        rows = evaluate_transitions(plan, program, bake, plan, self.lib, [
            dict(assembly_settings=dict(object_mode='reject')), dict(assembly_settings=None), {}], points,
            object_mode='match')['candidates']
        self.assertEqual([r['status'] for r in rows], ['not_evaluated', 'not_evaluated', 'evaluated'])
        self.assertIn('must match', rows[0]['reason'])

    def test_equal_body_cost_does_not_hide_bad_contact_in_actual_blend(self):
        plan, points, contacts = self.fixture(); inc = copy.deepcopy(plan)
        p = inc.objects['target']['position']
        inc.objects['target'] = dict(keys=[dict(time=0, position=list(K.vadd(p, [1, 0, 0]))),
            dict(time=.5, position=p), dict(time=1, position=p)])
        program, bake = self.solve(plan)
        result = find_transition(plan, program, bake, inc, self.lib, [.75, .75], [0, .5], points,
            transition=.1, sample_step_frames=15, object_mode='match', top_k=2)
        self.assertEqual([r['cost'] for r in result['candidates']], [0, 0])
        measured = evaluate_transitions(plan, program, bake, inc, self.lib, result['candidates'], points,
            object_mode='match', contacts=contacts)
        bad, good = [r['metrics']['scene_contacts']['grip'] for r in measured['candidates']]
        self.assertFalse(bad['within_tolerance']); self.assertTrue(good['within_tolerance'])
        self.assertGreater(bad['peak_position_error'], .5)
        self.assertEqual(good['peak_position_error'], 0)

    def test_evaluator_matches_separate_full_assembly_with_rates_heading_velocity_and_attachments(self):
        for name in ('r6_classic', 'r15_native'):
            plan, points, contacts = self.fixture(name, fps=24); inc = copy.deepcopy(plan); inc.fps = 30
            joint = points['hand']['joint']
            plan.objects['held'] = dict(parent_joint=joint, position=[1, 0, 0])
            inc.objects['held'] = copy.deepcopy(plan.objects['held'])
            contacts['held'] = dict(landmark='hand', target_object='held', tolerance=1e-10)
            inc.beats[-1].root_offset = [0, 0, -2]; inc.beats[-1].joints = {joint: [45, 0, 0]}
            program, bake = self.solve(plan)
            candidate = dict(outgoing_settings=dict(end_time=11/24),
                incoming_settings=dict(start_time=2/30, transition=.12, heading_offset_deg=25, root_blend='velocity'))
            evaluated = evaluate_transitions(plan, program, bake, inc, self.lib, [candidate], points,
                fps=60, object_mode='match', contacts=contacts)
            row = evaluated['candidates'][0]; self.assertEqual(row['status'], 'evaluated')
            assembled = assemble('independent', [dict(plan=plan.to_dict(), transition=0, **candidate['outgoing_settings']),
                dict(plan=inc.to_dict(), **candidate['incoming_settings'])], self.lib, name, fps=60, object_mode='match')
            expected = self.inspect(assembled, points, contacts, start_time=row['metrics']['start_time'],
                                    end_time=row['metrics']['end_time'])
            self.assertEqual(row['metrics'], expected)
            self.assertTrue(expected['scene_contacts']['held']['within_tolerance'])

    def test_contact_validation_and_combined_sample_budgets_reject_before_sampling(self):
        plan, points, contacts = self.fixture(); program, bake = self.solve(plan); rig = self.lib.rig(plan.rig)
        bad = [{}, [], {'': contacts['grip']}, {'a': dict(landmark='absent', target_object='target')},
            {'a': dict(landmark='hand', target_object='absent')},
            {'a': dict(contacts['grip'], target_offset=[0, 0, math.inf])},
            {'a': dict(contacts['grip'], tolerance=True)}, {'a': dict(contacts['grip'], tolerance=-1)},
            {'a': dict(contacts['grip'], tolerance=math.nan)}, {'a': dict(contacts['grip'], invented=0)}]
        for invalid in bad:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                inspect_landmarks(rig, bake, points, objects=program.objects, contacts=invalid)
        many = {str(i): contacts['grip'] for i in range(64)}
        more_points = {str(i): points['hand'] for i in range(32)}; more_points.update(points)
        with patch('animation_mcp.scene_contact_metrics.ContactMeasurements.sample', side_effect=AssertionError('Budget checked too late')):
            with self.assertRaisesRegex(ValueError, '20000'):
                inspect_landmarks(rig, bake, more_points, objects=program.objects, contacts=many, include_samples=True, subsamples=8)
            huge = copy.deepcopy(bake); huge.frames = 100000
            with self.assertRaisesRegex(ValueError, 'two million'):
                inspect_landmarks(rig, huge, points, objects=program.objects, contacts=many, subsamples=8)
        with self.assertRaisesRegex(ValueError, 'finite measurement range'):
            inspect_landmarks(rig, bake, points, objects=program.objects,
                              contacts={'grip': dict(contacts['grip'], target_offset=[1e308, 0, 0])})


if __name__ == '__main__':
    unittest.main(verbosity=2)
