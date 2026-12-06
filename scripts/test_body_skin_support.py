"""Body-region fit bounds, existing-contact preservation and atomic failures."""
import copy
import unittest
from unittest.mock import patch

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade
from animation_mcp.library import Library, RigProfile
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.surface_support import fit_supports, root_fit_movement, support_specs
from test_surface_support import MeasurementOracle


class BodyOracle(MeasurementOracle):
    """Controlled feedback for orchestration; does not claim to measure real skin."""
    def __init__(self, break_other=False, **kw):
        super().__init__(**kw); self.break_other = break_other

    def bake(self):
        result = super().bake()
        constraint = next(c for c in self.program.constraints if c['id'] == 'body')
        track = ObjectTrack(self.program.objects[constraint['target_object']])
        result.root_pos = [list(K.vscale(track.sample(f, self.program.fps)[0], contact_fade(constraint, f, self.program.fps)))
                           for f in range(self.program.frames)]
        result.diagnostics.append(dict(id='existing_contact', status='failed' if self.break_other and self.solves > 1 else 'passed'))
        return result


class BodySkinSupportTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library(); raw = copy.deepcopy(self.lib.rig('r15_native').raw)
        raw['mesh_source'] = {'path': 'not_loaded_by_measurement_mock'}
        self.rig = RigProfile.load(raw); self.lib._rigs[self.rig.name] = self.rig
        self.plan = Plan(rig=self.rig.name, fps=30, beats=[Beat('a', t=0, dur=0),
            Beat('z', t=1, dur=0, joints={'Head': [15, 25, 0]})],
            objects={'guide': dict(position=[0, 0, 0])},
            constraints=[dict(id='body', kind='root_position', joint=self.rig.root_joint, target_object='guide',
                position_axes=['y'], from_beat='a', to_beat='z', fade_in=.1, fade_out=.1, max_root_adjustment=.2)],
            markers=[MarkerSpec('z', 'VFX', 'settle')]*2,
            gameplay_root_keys=[dict(time=0, position=[0, 0, 0]), dict(time=1, position=[1, 0, 0])])
        self.supports = {'back': dict(constraint_id='body', joints=['LowerTorso', 'UpperTorso'], clearance=.005)}

    def fit(self, oracle, **kw):
        with patch('animation_mcp.surface_support.BlenderEngine', return_value=oracle):
            return fit_supports(self.plan, compile_plan(self.plan, self.lib), self.rig, self.lib, self.supports, **kw)

    def test_body_surface_fit_moves_only_declared_root_and_retains_authored_source(self):
        source = self.plan.to_dict(); oracle = BodyOracle()
        fitted = self.fit(oracle, tolerance=.0001)
        report = fitted.metadata['surface_support_fit']; motion = report['root_movement']
        self.assertEqual(motion['policy'], 'bounded_body_placement')
        self.assertGreater(motion['maximum_displacement'], .05)
        self.assertLess(motion['maximum_displacement'], .15)
        self.assertEqual(motion['body_constraints'][0]['position_axes'], ['y'])
        self.assertEqual(oracle.bake().root_pos[0], [0, 0, 0])
        self.assertEqual(oracle.bake().root_pos[-1], [0, 0, 0])
        self.assertTrue(all(p[0] == p[2] == 0 for p in oracle.bake().root_pos))
        self.assertEqual(fitted.to_dict()['beats'], source['beats'])
        self.assertEqual(fitted.metadata['surface_support_source'], source)
        self.assertEqual(fitted.gameplay_root_keys, self.plan.gameplay_root_keys)
        self.assertEqual(compile_plan(fitted, self.lib).markers, compile_plan(self.plan, self.lib).markers)
        self.assertEqual(self.plan.to_dict(), source); self.assertTrue(oracle.closed)

    def test_body_region_validation_on_r6_r15_rejects_uncontrollable_plane_axes(self):
        for name in ('r6_classic', 'r15_native'):
            rig = self.lib.rig(name); plan = Plan.from_dict(self.plan.to_dict()); plan.rig = name
            plan.constraints[0]['joint'] = rig.root_joint
            supports = {'body': dict(constraint_id='body', joints=[rig.root_joint], plane_normal=[0, 3, 0])}
            specs = support_specs(supports, compile_plan(plan, self.lib), rig)
            self.assertEqual(specs['body']['plane_normal'], (0, 1, 0))
            self.assertEqual(specs['body']['position_axes'], ['y'])
            for change, message in [({'plane_normal': [1, 1, 0]}, 'plane-normal axis'),
                                    ({'tangent_anchor': {'mesh': 'original', 'vertex': 0}}, 'all three')]:
                with self.subTest(rig=name, change=change), self.assertRaisesRegex(ValueError, message):
                    support_specs({'body': {**supports['body'], **change}}, compile_plan(plan, self.lib), rig)
            plan.constraints[0]['position_axes'] = ['z', 'y', 'x']
            supports['body']['tangent_anchor'] = dict(mesh='original', vertex=0)
            self.assertIsNone(support_specs(supports, compile_plan(plan, self.lib), rig)['body']['anchor_position'])

    def test_root_bound_and_interval_axis_coverage_cannot_be_bypassed(self):
        specs = {'body': dict(constraint_id='body', constraint_kind='root_position', position_axes=['y'], active_start=1, active_end=2)}
        before = [(0, 0, 0)]*4
        valid = [(0, 0, 0), (0, .05, 0), (0, -.02, 0), (0, 0, 0)]
        self.assertEqual(root_fit_movement(specs, before, valid, .05)['maximum_displacement'], .05)
        for row, message in [([(0, .01, 0), *valid[1:]], 'axes or intervals'),
                             ([valid[0], (.01, .04, 0), *valid[2:]], 'axes or intervals'),
                             ([valid[0], (0, .051, 0), *valid[2:]], 'total root displacement'),
                             (valid[:-1], 'timeline')]:
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, message):
                root_fit_movement(specs, before, row, .05)
        with self.assertRaisesRegex(ValueError, 'move the root'):
            root_fit_movement({}, before, valid, .15)

    def test_two_body_supports_share_the_actual_root_displacement_bound(self):
        specs = {axis: dict(constraint_id=axis, constraint_kind='root_position', position_axes=[axis], active_start=0, active_end=1)
                 for axis in ('x', 'y')}
        before = [(0, 0, 0)]*2
        self.assertAlmostEqual(root_fit_movement(specs, before, [(0, 0, 0), (.03, .04, 0)], .05)['maximum_displacement'], .05)
        with self.assertRaisesRegex(ValueError, 'total root displacement'):
            root_fit_movement(specs, before, [(0, 0, 0), (.04, .04, 0)], .05)

    def test_rounded_blender_root_measurements_do_not_invent_locked_axis_motion(self):
        specs = {'body': dict(constraint_id='body', constraint_kind='root_position', position_axes=['y'], active_start=0, active_end=0)}
        before = [[.19962, -2.33306, 2.24069]]
        after = [[.19962, -2.35696, 2.24070]]
        result = root_fit_movement(specs, before, after, .1, measurement_tolerance=2e-5)
        self.assertEqual(result['measurement_tolerance'], 2e-5)
        self.assertLess(result['maximum_displacement'], .024)
        with self.assertRaisesRegex(ValueError, 'axes or intervals'):
            root_fit_movement(specs, before, [[.19962, -2.35696, 2.24079]], .1, measurement_tolerance=2e-5)
        with self.assertRaisesRegex(ValueError, 'total root displacement'):
            root_fit_movement(specs, before, [[.19962, -2.434, 2.24070]], .1, measurement_tolerance=2e-5)
        self.assertLess(root_fit_movement({}, before, [[.19962, -2.33306, 2.24070]], .1,
            measurement_tolerance=2e-5)['maximum_displacement'], 2e-5)

    def test_preserved_contacts_cannot_regress_even_when_fitted_region_passes(self):
        source = self.plan.to_dict(); oracle = BodyOracle(break_other=True)
        with self.assertRaisesRegex(ValueError, 'previously passing constraints: existing_contact'):
            self.fit(oracle)
        self.assertEqual(self.plan.to_dict(), source); self.assertTrue(oracle.closed)

    def test_unreachable_body_floor_intrusion_and_insufficient_budget_reject_atomically(self):
        source = self.plan.to_dict()
        for options, kw, message in [({'reachable': False}, {}, 'not reachable'),
                                      ({'new_penetration': True}, {}, 'additional floor'),
                                      ({}, {'max_adjustment': .01, 'iterations': 2}, 'did not converge')]:
            oracle = BodyOracle(**options)
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message): self.fit(oracle, **kw)
            self.assertEqual(self.plan.to_dict(), source); self.assertTrue(oracle.closed)

    def test_body_and_limb_guides_fit_together_without_mutating_other_channels(self):
        self.plan.objects['hand_guide'] = dict(position=[0, 0, 0])
        self.plan.constraints.append(dict(id='hand', kind='position', chain='arm_l', target_object='hand_guide',
            from_beat='a', to_beat='z', fade_in=.1, fade_out=.1))
        self.supports['hand'] = dict(constraint_id='hand', joints=['LeftHand'], clearance=.005)
        fitted = self.fit(BodyOracle(), tolerance=.0001)
        report = fitted.metadata['surface_support_fit']
        self.assertEqual(set(report['after']['regions']), {'back', 'hand'})
        self.assertEqual(len(report['root_movement']['body_constraints']), 1)
        self.assertEqual(fitted.constraints, self.plan.constraints)
        self.assertLess(max(row['max_error'] for row in report['history'][-1]['regions'].values()), .0001)


if __name__ == '__main__': unittest.main()
