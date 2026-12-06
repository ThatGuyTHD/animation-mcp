"""Reject incomplete geometry evidence and report the actual floor regression."""
import copy
import math
import unittest
from unittest.mock import patch

from animation_mcp.compiler import compile_plan
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Beat, Plan
from animation_mcp.surface_support import check_ground_fit, fit_supports
from test_surface_support import MeasurementOracle


def measurement(heights, ground=0.):
    return dict(ground_y=ground, samples=[dict(frame=k/2, minimum_y=y,
        lowest_point=dict(mesh='OriginalSkin', vertex=40+k, position=[0, y, 0])) for k, y in enumerate(heights)])


class SurfaceGroundGuardTests(unittest.TestCase):
    def test_lowering_above_floor_and_improving_existing_penetration_are_allowed(self):
        before = measurement([.2, .02, -.03, .001, .05])
        after = measurement([.01, .002, -.01, -.001, .002])
        check_ground_fit(before, after, 3, 30, 2, .002)

    def test_failure_names_worst_new_penetration_frame_time_and_original_vertex(self):
        before = measurement([.1, -.2, .1, .1, .1])
        after = measurement([.1, -.201, .1, -.02, -.008])
        with self.assertRaises(ValueError) as error:
            check_ground_fit(before, after, 3, 30, 2, .002)
        message = str(error.exception)
        self.assertIn('frame 1.5 (0.050000s)', message)
        self.assertIn("mesh 'OriginalSkin' vertex 43", message)
        self.assertIn('clearance -0.020000 studs, source 0.100000', message)
        self.assertIn('additional penetration 0.020000', message)
        self.assertIn('original plan remains unchanged', message)

    def test_missing_duplicate_reordered_or_extra_samples_cannot_bypass_guard(self):
        good = measurement([.01]*5)
        for label in ('before', 'after'):
            for mutate in (lambda s: [], lambda s: s[:-1], lambda s: s[1:],
                           lambda s: list(reversed(s)), lambda s: s+[s[-1]], lambda s: s[:2]+s[1:4]):
                a, b = copy.deepcopy(good), copy.deepcopy(good)
                selected = a if label == 'before' else b
                selected['samples'] = mutate(selected['samples'])
                with self.subTest(label=label, samples=selected['samples']), self.assertRaisesRegex(ValueError, 'complete ordered'):
                    check_ground_fit(a, b, 3, 30, 2, .002)

    def test_nonfinite_or_missing_heights_cannot_make_comparisons_pass(self):
        good = measurement([.01]*5)
        for key in ('ground_y', 'minimum_y'):
            for value in (math.nan, math.inf, -math.inf, None, True):
                for side in ('before', 'after'):
                    a, b = copy.deepcopy(good), copy.deepcopy(good)
                    selected = a if side == 'before' else b
                    if key == 'ground_y': selected[key] = value
                    else: selected['samples'][-1][key] = value
                    with self.subTest(key=key, value=value, side=side), self.assertRaisesRegex(ValueError, 'finite'):
                        check_ground_fit(a, b, 3, 30, 2, .002)

    def test_different_ground_planes_or_timeline_metadata_are_rejected(self):
        good = measurement([.01]*5)
        for key, value in [('ground_y', .01), ('frames', 4), ('fps', 60), ('subsamples', 1)]:
            changed = copy.deepcopy(good); changed[key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'different ground|mismatched'):
                check_ground_fit(good, changed, 3, 30, 2, .002)

    def test_incomplete_floor_measurement_rejects_the_full_fit_atomically(self):
        class IncompleteFloor(MeasurementOracle):
            def call(self, name, **kwargs):
                result = super().call(name, **kwargs)
                if name == 'measure_surface_ground' and self.solves > 1:
                    result['samples'] = []
                return result
        lib = Library(); raw = copy.deepcopy(lib.rig('r15_native').raw)
        raw['mesh_source'] = {'path': 'mock_only_no_geometry_loaded'}
        rig = RigProfile.load(raw); lib._rigs[rig.name] = rig
        plan = Plan(rig=rig.name, fps=30, beats=[Beat('a', t=0, dur=0), Beat('z', t=1, dur=0)],
            objects={'guide': dict(position=[0, 0, 0])}, constraints=[dict(id='left', kind='position',
                chain='leg_l', target_object='guide', from_beat='a', to_beat='z')])
        source = plan.to_dict(); oracle = IncompleteFloor()
        with patch('animation_mcp.surface_support.BlenderEngine', return_value=oracle), self.assertRaisesRegex(ValueError, 'complete ordered fitted'):
            fit_supports(plan, compile_plan(plan, lib), rig, lib,
                         {'left': dict(constraint_id='left', joints=['LeftFoot'])})
        self.assertEqual(plan.to_dict(), source)
        self.assertTrue(oracle.closed)


if __name__ == '__main__':
    unittest.main()
