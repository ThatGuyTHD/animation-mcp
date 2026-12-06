"""Authored native floor corrections must preserve acting and measured geometry."""
import copy
import math
import unittest
from unittest.mock import patch
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import measure_part_ground,part_bottom,world_transforms
from animation_mcp.library import Library,RigProfile
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import Beat,MarkerSpec,Plan
from animation_mcp.surface_ground import fit_surface_ground


class NativeGroundFitTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        rig=self.lib.rig(plan.rig);prog=compile_plan(plan,self.lib)
        engine=FallbackEngine();engine.new_scene(rig.raw,prog.fps);engine.solve(prog)
        return rig,prog,engine.bake()

    def test_r6_combat_clears_fractional_floor_without_changing_acting_cues_or_travel(self):
        plan=build_study('melee',self.lib.rig('r6_classic'))
        plan.gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1.35,position=[0,0,-2])]
        before=copy.deepcopy(plan.to_dict());rig,prog,bake=self.solve(plan)
        measured=measure_part_ground(rig,bake,4)
        # Precondition: the unfitted study dips below the floor between frames.
        # (Shape-preserving rotation splines no longer overshoot, so the dip is
        # smaller than it once was; any intrusion still needs fitting.)
        self.assertLess(min(s['minimum_y'] for s in measured['samples']),0)
        with patch('animation_mcp.surface_ground.BlenderEngine',side_effect=AssertionError('Native fitting must not start Blender')):
            fixed=fit_surface_ground(plan,prog,bake,rig,self.lib,clearance=.002,smooth_seconds=.1,subsamples=4)
        _,compiled,after=self.solve(fixed)
        self.assertEqual(plan.to_dict(),before)
        self.assertEqual(fixed.metadata['surface_fit_source'],before)
        self.assertEqual(compiled.markers,prog.markers)
        self.assertEqual([f for f,_ in compiled.gameplay_root],[f for f,_ in prog.gameplay_root])
        self.assertLess(max(K.vdist(a,b) for (_,a),(_,b) in zip(compiled.gameplay_root,prog.gameplay_root)),1e-12)
        self.assertLess(max(K.q_angle_deg(a,b) for j in rig.order for a,b in zip(bake.local_quats[j],after.local_quats[j])),.00001)
        self.assertTrue(all(a[::2]==b[::2] for a,b in zip(bake.root_pos,after.root_pos)))
        full=measure_part_ground(rig,after,8)
        self.assertGreaterEqual(fixed.metadata['surface_ground_fit']['minimum_clearance'],.002-1e-8)
        # The declared quarter-frame margin is sampled, not continuous. A
        # separate denser check confirms this performance still clears ground.
        self.assertGreater(min(s['minimum_y'] for s in full['samples']),0)
        self.assertLess(fixed.metadata['surface_ground_fit']['max_lift'],.045)
        self.assertLess(max(K.vdist(a,b) for a,b in zip(after.root_pos,after.root_pos[1:])),.04)

    def test_native_r6_r15_loops_keep_seams_and_use_all_body_bounds(self):
        for name in ('r6_classic','r15_native'):
            plan=Plan(rig=name,loop=True,fps=30,beats=[Beat('a',t=0,dur=0,root_offset=[0,-.12,0]),
                Beat('z',t=1,dur=0,root_offset=[0,-.12,0])],markers=[MarkerSpec('z','VFX','end'),MarkerSpec('z','VFX','end')])
            rig,prog,bake=self.solve(plan)
            fixed=fit_surface_ground(plan,prog,bake,rig,self.lib,subsamples=4)
            _,after_prog,after=self.solve(fixed);measurement=measure_part_ground(rig,after,4)
            self.assertEqual(after.root_pos[0],after.root_pos[-1]);self.assertEqual(prog.markers,after_prog.markers)
            self.assertGreaterEqual(min(s['minimum_y']-measurement['ground_y'] for s in measurement['samples']),.01-1e-8)
            self.assertEqual(measurement['vertex_count'],len(rig.raw['parts'])*8)

    def test_subframe_rotation_intrusion_is_measured_even_when_endpoints_clear(self):
        rig=self.lib.rig('r6_classic')
        a=K.q_from_euler_deg([0,0,-50]);b=K.q_from_euler_deg([0,0,50])
        plan=Plan(rig=rig.name,fps=1,beats=[Beat('a',t=0,dur=0,joint_quaternions={'Right Arm':a}),
            Beat('z',t=1,dur=0,joint_quaternions={'Right Arm':b},ease='linear')])
        raw=copy.deepcopy(rig.raw)
        raw['parts']={'Right Arm':raw['parts']['Right Arm']}
        raw['parts']['Right Arm']['size']=[.2,6,.2]
        measured=RigProfile.load(raw);self.lib._rigs[rig.name]=measured
        _,prog,bake=self.solve(plan);result=measure_part_ground(measured,bake,8)
        low=min(s['minimum_y'] for s in result['samples'])
        self.assertLess(low,min(result['samples'][0]['minimum_y'],result['samples'][-1]['minimum_y'])-.1)
        fixed=fit_surface_ground(plan,prog,bake,measured,self.lib,subsamples=8)
        _,_,after=self.solve(fixed)
        self.assertGreaterEqual(min(s['minimum_y'] for s in measure_part_ground(measured,after,8)['samples']),.01-1e-8)

    def test_missing_floor_or_bounds_and_invalid_sampling_reject_without_mutation(self):
        plan=build_study('melee',self.lib.rig('r6_classic'));rig,prog,bake=self.solve(plan);source=plan.to_dict()
        for key in ('ground_y','parts'):
            raw=copy.deepcopy(rig.raw);raw.pop(key);raw.pop('schema',None)
            with self.assertRaises(ValueError):fit_surface_ground(plan,prog,bake,RigProfile.load(raw),self.lib)
        for value in (0,9,True,1.5,math.nan):
            with self.assertRaises(ValueError):fit_surface_ground(plan,prog,bake,rig,self.lib,subsamples=value)
        self.assertEqual(plan.to_dict(),source)

    def test_existing_scene_controls_are_not_silently_baked_away(self):
        plan=Plan(rig='r6_classic',beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],objects={'prop':dict(position=[0,2,0])})
        rig,prog,bake=self.solve(plan);before=plan.to_dict()
        with self.assertRaisesRegex(ValueError,'separately from scene'):fit_surface_ground(plan,prog,bake,rig,self.lib)
        self.assertEqual(plan.to_dict(),before)

    def test_missing_nonfinite_or_shifted_remeasurement_cannot_commit_a_native_fit(self):
        plan=Plan(rig='r6_classic',beats=[Beat('a',t=0,dur=0),Beat('z',t=.2,dur=0)])
        rig,prog,bake=self.solve(plan);before=plan.to_dict();valid=measure_part_ground(rig,bake,2)
        variants=[]
        for samples in ([],valid['samples'][:-1],list(reversed(valid['samples']))):
            bad=copy.deepcopy(valid);bad['samples']=samples;variants.append(bad)
        bad=copy.deepcopy(valid);bad['samples'][0]['minimum_y']=math.nan;variants.append(bad)
        bad=copy.deepcopy(valid);bad['ground_y']+=.1;variants.append(bad)
        for after in variants:
            with patch('animation_mcp.geometry.measure_part_ground',side_effect=[valid,after]),self.assertRaises(ValueError):
                fit_surface_ground(plan,prog,bake,rig,self.lib)
            self.assertEqual(plan.to_dict(),before)

    def test_explicit_support_clears_combat_without_preserving_the_source_hover(self):
        plan=build_study('melee',self.lib.rig('r6_classic'));rig,prog,bake=self.solve(plan)
        before=measure_part_ground(rig,bake,8)
        fixed=fit_surface_ground(plan,prog,bake,rig,self.lib,clearance=.002,subsamples=4,mode='support')
        _,compiled,after=self.solve(fixed);measured=measure_part_ground(rig,after,8)
        self.assertGreater(max(s['minimum_y'] for s in before['samples']),.07)
        self.assertGreater(min(s['minimum_y'] for s in measured['samples']),0)
        self.assertLess(max(s['minimum_y'] for s in measured['samples']),.012)
        self.assertEqual(compiled.markers,prog.markers)
        self.assertLess(max(K.q_angle_deg(a,b) for j in rig.order for a,b in zip(bake.local_quats[j],after.local_quats[j])),.00001)
        self.assertLess(max(K.vdist(a,b) for a,b in zip(after.root_pos,after.root_pos[1:])),.05)
        report=fixed.metadata['surface_ground_fit']
        self.assertEqual(report['mode'],'support');self.assertGreater(report['max_lowering'],.06)

    def test_support_is_explicit_and_rejects_skin_geometry_or_unknown_modes(self):
        plan=Plan(rig='r6_classic',fps=30,beats=[Beat('a',t=0,dur=0,root_offset=[0,.2,0]),
            Beat('z',t=.2,dur=0,root_offset=[0,.2,0])])
        rig,prog,bake=self.solve(plan)
        lifted=fit_surface_ground(plan,prog,bake,rig,self.lib)
        self.assertEqual(lifted.metadata['surface_ground_fit']['max_lowering'],0)
        supported=fit_surface_ground(plan,prog,bake,rig,self.lib,mode='support')
        self.assertAlmostEqual(supported.metadata['surface_ground_fit']['max_lowering'],.19)
        raw=copy.deepcopy(rig.raw);raw['mesh_source']={'path':'not_loaded'}
        with self.assertRaisesRegex(ValueError,'explicit fit_model_supports'):
            fit_surface_ground(plan,prog,bake,RigProfile.load(raw),self.lib,mode='support')
        for mode in ('snap','',None):
            with self.assertRaisesRegex(ValueError,'mode'):fit_surface_ground(plan,prog,bake,rig,self.lib,mode=mode)


if __name__=='__main__':unittest.main()
