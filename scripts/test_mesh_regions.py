"""Validate selected skin contact requests before launching Blender."""
import copy
import json
import math
import unittest
from unittest.mock import patch

from animation_mcp.mesh_regions import normalize_regions
from test_workbench import call


class MeshRegionTests(unittest.TestCase):
    def setUp(self):
        self.regions = dict(hand=dict(object='Actor', vertex_groups=['hand', 'index'], min_weight=.6),
                            prop=dict(object='Prop'))
        self.pairs = [['hand', 'prop']]

    def test_weighted_and_whole_mesh_selections_preserve_explicit_identity(self):
        before = copy.deepcopy(self.regions)
        result = normalize_regions(self.regions, self.pairs)
        self.assertEqual(result, self.regions)
        result['hand']['vertex_groups'].append('changed')
        self.assertEqual(before, self.regions)
        self.regions['hand'].pop('min_weight')
        self.assertEqual(normalize_regions(self.regions, self.pairs)['hand']['min_weight'], .5)
        self.assertIsNone(normalize_regions(None, [['Actor', 'Prop']]))

    def test_invalid_region_data_and_ambiguous_pairs_reject(self):
        invalid = [{}, [], dict(hand=dict(object='Actor', vertex_groups=[]), prop=dict(object='Prop')),
            dict(hand=dict(object='Actor', vertex_groups=['hand', 'hand']), prop=dict(object='Prop')),
            dict(hand=dict(object='Actor', min_weight=.5), prop=dict(object='Prop')),
            dict(hand=dict(object='', vertex_groups=['hand']), prop=dict(object='Prop'))]
        for weight in (0, -1, 1.1, True, math.nan, math.inf):
            item = copy.deepcopy(self.regions); item['hand']['min_weight'] = weight; invalid.append(item)
        extra = copy.deepcopy(self.regions); extra['hand']['automatic'] = True; invalid.append(extra)
        invalid.append({str(i): dict(object='Actor') for i in range(17)})
        for regions in invalid:
            with self.subTest(regions=regions), self.assertRaises(ValueError):
                normalize_regions(regions, self.pairs)
        for pairs in ([], ['hand'], [['hand', 'hand']], [['Actor', 'prop']], [['hand', 1]], [['hand', 'prop']]*65):
            with self.subTest(pairs=pairs), self.assertRaises(ValueError):
                normalize_regions(self.regions, pairs)

    def test_public_tool_transports_regions_and_rejects_invalid_before_job_dispatch(self):
        with patch('animation_mcp.blender_jobs.submit', return_value=dict(job_id='test')) as submit:
            result = call('inspect_mesh_contacts', blend_file='not_opened.blend', pairs=self.pairs,
                          regions=self.regions, frames=[0, .5])
            self.assertEqual(result, dict(job_id='test'))
            code = submit.call_args.args[1]
            # Execute the transport envelope with a fake measurement consumer;
            # this confirms exact arguments rather than searching escaped text.
            import types, sys
            module = types.ModuleType('contact_inspection')
            module.measure_mesh_contacts = lambda **kw: kw
            with patch.dict(sys.modules, contact_inspection=module):
                scope = {}; exec(code, scope)
            self.assertEqual(scope['result']['regions'], self.regions)
            self.assertEqual(scope['result']['frames'], [0, .5])
            submit.reset_mock()
            with self.assertRaises(ValueError):
                call('inspect_mesh_contacts', blend_file='not_opened.blend', pairs=[['Actor', 'prop']], regions=self.regions)
            submit.assert_not_called()

    def test_legacy_object_pair_transport_keeps_regions_optional(self):
        with patch('animation_mcp.blender_jobs.submit', return_value=dict(job_id='legacy')) as submit:
            self.assertEqual(call('inspect_mesh_contacts', blend_file='not_opened.blend', pairs=[['Hand', 'Weapon']]), dict(job_id='legacy'))
            self.assertIn('"regions": null', submit.call_args.args[1])


if __name__ == '__main__':
    unittest.main(verbosity=2)
