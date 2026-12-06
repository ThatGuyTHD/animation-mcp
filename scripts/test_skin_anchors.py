"""Stable weighted-vertex identity and bounded plane/tangent fitting behavior."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from animation_mcp.compiler import compile_plan
from animation_mcp.library import Library, RigProfile
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.surface_support import (corrected_objects, fit_supports, regions_for_rig,
    resolve_anchors, support_errors, support_specs, tangent)
from animation_mcp import kinematics as K


class AnchorOracle:
    """Analytic response for orchestration tests; no substitute mesh is generated."""
    def __init__(self):
        self.closed = False
        self.programs = []

    def new_scene(self, raw, fps): pass

    def solve(self, program):
        self.program = program
        self.programs.append(program)

    def bake(self):
        return SimpleNamespace(root_pos=[[0,0,0] for _ in range(self.program.frames)],
            diagnostics=[dict(id=c['id'], status='passed') for c in self.program.constraints])

    def call(self, method, **kwargs):
        n = kwargs['subsamples']
        if method == 'measure_surface_ground':
            return dict(ground_y=0, samples=[dict(frame=f/n, minimum_y=.005)
                for f in range((self.program.frames-1)*n+1)])
        result = {}
        for label, spec in kwargs['regions'].items():
            track = ObjectTrack(self.program.objects[spec['target_object']])
            samples = []
            for k in range((spec['end_frame']-spec['start_frame'])*n+1):
                frame = spec['start_frame']+k/n
                p, _ = track.sample(frame, self.program.fps)
                samples.append(dict(frame=frame, minimum_distance=.06+.8*p[1],
                    tracked_point=[.12+.001*frame+.8*p[0], .2+p[1], .03+.002*frame+.8*p[2]]))
            result[label] = dict(samples=samples, eligible_vertices=1)
        return dict(regions=result, subsamples=n)

    def close(self): self.closed = True


class SkinAnchorTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        raw = copy.deepcopy(self.lib.rig('r15_native').raw)
        raw['mesh_source'] = {'path':'measurement_oracle_only'}
        self.rig = RigProfile.load(raw); self.lib._rigs[self.rig.name] = self.rig
        self.plan = Plan(rig=self.rig.name, fps=30,
            beats=[Beat('a',t=0,dur=0), Beat('z',t=1,dur=0)],
            objects={'guide':dict(keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,0])])},
            constraints=[dict(id='left',kind='grip',chain='leg_l',target_object='guide',from_beat='a',to_beat='z',fade_in=.1,fade_out=.1)],
            markers=[MarkerSpec('z','VFX','pulse')]*2)
        self.program = compile_plan(self.plan,self.lib)
        self.supports = {'l':dict(constraint_id='left',joints=['LeftFoot'],clearance=.005,
            tangent_anchor=dict(mesh='Original',vertex=7))}

    def test_original_vertex_selector_rejects_malformed_or_conflicting_identity(self):
        for value in (None,{},dict(mesh='',vertex=7),dict(mesh='Original',vertex=True),
                      dict(mesh='Original',vertex=1.5),dict(mesh='Original',vertex=-1)):
            with self.subTest(value=value),self.assertRaises(ValueError):
                regions_for_rig({'l':dict(joints=['LeftFoot'],track_vertex=value)},self.rig)
        wrong = copy.deepcopy(self.supports)
        wrong['l']['track_vertex'] = dict(mesh='Original',vertex=8)
        with self.assertRaisesRegex(ValueError,'same original vertex'):
            support_specs(wrong,self.program,self.rig)
        wrong = copy.deepcopy(self.supports);wrong['l']['tangent_anchor']['position']=[0,float('inf'),0]
        with self.assertRaises(ValueError):support_specs(wrong,self.program,self.rig)

    def test_implicit_anchor_is_captured_once_without_changing_request(self):
        specs = support_specs(self.supports,self.program,self.rig)
        measured = dict(regions={'l':dict(samples=[dict(frame=3,tracked_point=[1,2,3])])})
        resolve_anchors(specs,measured)
        measured['regions']['l']['samples'][0]['tracked_point']=[7,8,9]
        resolve_anchors(specs,measured)
        self.assertEqual(specs['l']['anchor_position'],(1,2,3))
        self.assertNotIn('position',self.supports['l']['tangent_anchor'])

    def test_explicit_anchor_normal_component_does_not_override_region_clearance(self):
        self.supports['l']['tangent_anchor']['position']=[.123,500,.036]
        oracle = AnchorOracle()
        with patch('animation_mcp.surface_support.BlenderEngine',return_value=oracle):
            result = fit_supports(self.plan,self.program,self.rig,self.lib,self.supports,tolerance=.0001)
        measured = result.metadata['surface_support_fit']['history'][-1]['regions']['l']
        self.assertLess(measured['max_plane_error'],.0001)
        self.assertLess(measured['max_tangent_error'],.0001)
        self.assertEqual(measured['anchor_position'],[.123,500,.036])

    def test_plane_and_tangent_feedback_converge_preserving_source_timing_and_rotations(self):
        source = self.plan.to_dict(); oracle = AnchorOracle()
        with patch('animation_mcp.surface_support.BlenderEngine',return_value=oracle):
            result = fit_supports(self.plan,self.program,self.rig,self.lib,self.supports,tolerance=.0001)
        fit = result.metadata['surface_support_fit']
        self.assertGreater(fit['iterations'],1)
        self.assertLess(fit['history'][-1]['regions']['l']['max_error'],.0001)
        self.assertEqual(fit['resolved']['l']['anchor_position'],(.123,.2,.036))
        self.assertEqual(result.metadata['surface_support_source'],source)
        self.assertEqual(self.plan.to_dict(),source)
        self.assertTrue(oracle.closed)
        self.assertEqual(result.to_dict()['beats'],source['beats'])
        self.assertEqual(result.markers,self.plan.markers)
        self.assertTrue(all(k['quaternion']==[0,0,0,1] for k in result.objects['guide']['keys']))

    def test_combined_vector_cap_cannot_be_exceeded_by_separate_axes_or_iterations(self):
        source = self.plan.to_dict();oracle = AnchorOracle()
        with patch('animation_mcp.surface_support.BlenderEngine',return_value=oracle),self.assertRaisesRegex(ValueError,'did not converge'):
            fit_supports(self.plan,self.program,self.rig,self.lib,self.supports,max_adjustment=.04,iterations=6)
        for program in oracle.programs:
            for key in program.objects['guide']['keys']:
                self.assertLessEqual(K.vlen(key['position']),.040000000001)
        self.assertEqual(self.plan.to_dict(),source)
        self.assertTrue(oracle.closed)

    def test_missing_or_incomplete_anchor_samples_do_not_silently_succeed(self):
        specs=support_specs(self.supports,self.program,self.rig)
        with self.assertRaises(ValueError):resolve_anchors(specs,dict(regions={'l':dict(samples=[])}))
        with self.assertRaises(ValueError):resolve_anchors(specs,dict(regions={'l':dict(samples=[dict(frame=3)])}))
        specs['l']['anchor_position']=(0,0,0)
        samples=[dict(frame=k/2,minimum_distance=.005) for k in range(6,55)]
        with self.assertRaises(ValueError):support_errors(dict(subsamples=2,regions={'l':dict(samples=samples,eligible_vertices=1)}),specs)

    def test_tilted_plane_anchor_corrections_use_the_plane_tangents(self):
        self.supports['l']['plane_normal']=[1,1,1]
        specs=support_specs(self.supports,self.program,self.rig);spec=specs['l']
        spec['anchor_position']=(0,0,0)
        samples=[dict(frame=k/2,minimum_distance=.005,tracked_point=[.01,-.02,.01]) for k in range(6,55)]
        objects,maximum=corrected_objects(self.program,self.plan.objects,specs,
            dict(subsamples=2,regions={'l':dict(samples=samples,eligible_vertices=1)}),.12)
        self.assertAlmostEqual(maximum,math_sqrt(.0006))
        point=objects['guide']['keys'][15]['position']
        self.assertAlmostEqual(K.vdot(point,spec['plane_normal']),0)
        self.assertLess(K.vlen(K.vadd(point,(.01,-.02,.01))),1e-12)
        self.assertLess(K.vlen(tangent(spec['plane_normal'],spec['plane_normal'])),1e-12)


def math_sqrt(x):return x**.5


if __name__=='__main__':unittest.main()
