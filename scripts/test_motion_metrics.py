"""Analytic point measurements and actual-transition evaluation, independent of ranking."""
import copy
import math
import unittest
from unittest.mock import patch

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_metrics import inspect_landmarks, evaluate_transitions
from animation_mcp.schemas import Plan, Beat
from animation_mcp.sequence_authoring import assemble


class MotionMetricsTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        program=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(self.lib.rig(plan.rig).raw,plan.fps);engine.solve(program)
        return program,engine.bake()

    def pair(self,name='r6_classic',fps=60):
        rig=self.lib.rig(name);joint=rig.chains['arm_l']['joints'][0]
        outgoing=Plan(rig=name,fps=fps,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)])
        incoming=Plan(rig=name,fps=fps,beats=[Beat('a',t=0,dur=0,joints={joint:[90,0,0]}),Beat('z',t=1,dur=0)])
        return outgoing,incoming,{'tip':dict(joint=joint,offset=[0,-2,0])}

    def test_constant_translation_has_known_speed_travel_and_zero_acceleration(self):
        for name in ('r6_classic','r15_native'):
            out,_,points=self.pair(name);out.beats[-1].root_offset=[0,0,-2];out.beats[-1].ease='linear'
            _,bake=self.solve(out)
            for n in (1,2,4):
                result=inspect_landmarks(self.lib.rig(name),bake,points,subsamples=n,include_samples=True)
                row=result['landmarks']['tip']
                self.assertAlmostEqual(row['peak_speed'],2,places=9)
                self.assertAlmostEqual(row['rms_speed'],2,places=9)
                self.assertAlmostEqual(row['path_length'],2,places=9)
                self.assertAlmostEqual(row['max_displacement_from_start'],2,places=9)
                self.assertLess(row['peak_acceleration'],1e-8)
                self.assertEqual(len(row['samples']),60*n+1)

    def test_r6_rotation_is_measured_at_the_tip_even_when_pivot_is_static(self):
        out,_,points=self.pair();joint=points['tip']['joint']
        out.beats[-1].joints={joint:[90,0,0]};out.beats[-1].ease='linear'
        _,bake=self.solve(out);points['pivot']=dict(joint=joint)
        result=inspect_landmarks(self.lib.rig(out.rig),bake,points,subsamples=2)
        expected=2*2*math.sin(math.radians(90/120)/2)*120
        self.assertAlmostEqual(result['landmarks']['tip']['peak_speed'],expected,places=9)
        self.assertEqual(result['landmarks']['pivot']['peak_speed'],0)

    def test_half_frames_detect_native_part_clearance_missed_at_endpoints(self):
        raw=copy.deepcopy(self.lib.rig('r6_classic').raw);raw['name']='r6_bounds_probe'
        raw['parts']={'Left Leg':raw['parts']['Left Leg']}
        self.lib._rigs[raw['name']]=RigProfile.load(raw)
        plan=Plan(rig=raw['name'],beats=[Beat('a',t=0,dur=0,joints={'Left Leg':[-60,0,0]}),
            Beat('b',t=1/60,dur=0,ease='linear',joints={'Left Leg':[60,0,0]})])
        _,bake=self.solve(plan);points={'tip':dict(joint='Left Leg',offset=[0,-2,0])}
        a=inspect_landmarks(self.lib.rig(plan.rig),bake,points,subsamples=1)
        b=inspect_landmarks(self.lib.rig(plan.rig),bake,points,subsamples=2)
        self.assertLess(b['part_bounds']['minimum_clearance'],a['part_bounds']['minimum_clearance']-.4)
        self.assertEqual(b['part_bounds']['frame'],.5)
        self.assertIsNone(a['landmarks']['tip']['peak_acceleration'])
        self.assertIsNotNone(b['landmarks']['tip']['peak_acceleration'])

    def test_piecewise_linear_curve_acceleration_reports_sampling_resolution(self):
        plan=Plan(rig='r6_classic',beats=[Beat(f'f{i}',t=i/60,dur=0,ease='linear',root_offset=[0,0,(i/60)**2]) for i in range(61)])
        _,bake=self.solve(plan);points={'root':dict(joint='Torso')};rig=self.lib.rig(plan.rig)
        a=inspect_landmarks(rig,bake,points,subsamples=1);b=inspect_landmarks(rig,bake,points,subsamples=2)
        self.assertAlmostEqual(a['aggregate']['peak_acceleration'],2,places=8)
        self.assertAlmostEqual(b['aggregate']['peak_acceleration'],4,places=8)
        self.assertEqual(b['subsamples'],2)

    def test_external_gameplay_track_is_not_added_to_visual_points(self):
        out,_,points=self.pair();out.gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-2])]
        program,bake=self.solve(out);self.assertEqual(program.gameplay_root[-1][1],(0,0,-2))
        result=inspect_landmarks(self.lib.rig(out.rig),bake,points)
        self.assertEqual(result['aggregate']['peak_speed'],0)

    def test_longer_actual_blend_reduces_generated_tip_acceleration(self):
        for name in ('r6_classic','r15_native'):
            out,inc,points=self.pair(name);program,bake=self.solve(out)
            original=(out.to_dict(),inc.to_dict(),copy.deepcopy(bake.to_dict()))
            result=evaluate_transitions(out,program,bake,inc,self.lib,[
                dict(label='short',incoming_settings=dict(transition=.1)),
                dict(label='long',incoming_settings=dict(transition=.3))],points)
            self.assertTrue(result['all_evaluated'])
            a,b=result['candidates']
            self.assertLess(b['metrics']['aggregate']['peak_acceleration'],a['metrics']['aggregate']['peak_acceleration']*.3)
            self.assertEqual(original,(out.to_dict(),inc.to_dict(),bake.to_dict()))

    def test_evaluator_matches_independent_full_assembly_at_different_rates(self):
        out,inc,points=self.pair(fps=24);inc.fps=30;program,bake=self.solve(out)
        candidate=dict(outgoing_settings=dict(end_time=11/24),incoming_settings=dict(start_time=2/30,transition=.12,heading_offset_deg=25,root_blend='velocity'))
        result=evaluate_transitions(out,program,bake,inc,self.lib,[candidate],points,context_seconds=.1,fps=60)
        row=result['candidates'][0];self.assertEqual(row['status'],'evaluated')
        plan=assemble('independent',[dict(plan=out.to_dict(),transition=0,**candidate['outgoing_settings']),
            dict(plan=inc.to_dict(),**candidate['incoming_settings'])],self.lib,out.rig,fps=60)
        _,expected=self.solve(plan)
        measured=inspect_landmarks(self.lib.rig(out.rig),expected,points,start_time=row['metrics']['start_time'],
            end_time=row['metrics']['end_time'],subsamples=2)
        self.assertEqual(measured,row['metrics'])

    def test_request_local_cache_reuses_sources_without_changing_other_candidates(self):
        out,inc,points=self.pair();program,bake=self.solve(out);calls=[]
        class CountingEngine(FallbackEngine):
            def solve(self,program):
                calls.append(program.name)
                return super().solve(program)
        candidates=[dict(incoming_settings=dict(transition=t,heading_offset_deg=yaw)) for t,yaw in ((.1,0),(.2,45),(.1,0))]
        with patch('animation_mcp.sequence_authoring.FallbackEngine',CountingEngine):
            result=evaluate_transitions(out,program,bake,inc,self.lib,candidates,points)
        self.assertEqual(len(calls),1)
        self.assertEqual(result['candidates'][0]['metrics'],result['candidates'][2]['metrics'])

    def test_invalid_or_over_budget_candidates_do_not_hide_valid_results(self):
        out,inc,points=self.pair();program,bake=self.solve(out)
        result=evaluate_transitions(out,program,bake,inc,self.lib,[
            dict(incoming_settings=dict(transition=.1)),dict(outgoing_settings=dict(end_time=-1)),
            dict(incoming_settings=dict(speed=1e-8)),dict(outgoing_settings=dict(repeat=2)),
            dict(incoming_settings=dict(transition=.2))],points)
        self.assertFalse(result['all_evaluated']);self.assertEqual(result['evaluated_count'],2)
        self.assertEqual([r['status'] for r in result['candidates']],['evaluated','not_evaluated','not_evaluated','not_evaluated','evaluated'])
        self.assertIn('resource budget',result['candidates'][2]['reason'])

    def test_invalid_measurements_and_sample_budgets_reject(self):
        out,inc,points=self.pair();program,bake=self.solve(out);rig=self.lib.rig(out.rig)
        for kw in (dict(start_time=.5,end_time=.5),dict(subsamples=True),dict(subsamples=0),
                   dict(end_time=math.inf),dict(include_samples='yes')):
            with self.assertRaises(ValueError):inspect_landmarks(rig,bake,points,**kw)
        with self.assertRaises(ValueError):evaluate_transitions(out,program,bake,inc,self.lib,[],points)
        with self.assertRaises(ValueError):evaluate_transitions(out,program,bake,inc,self.lib,[{}],points,context_seconds=-1)
        many={str(i):dict(joint='Torso') for i in range(64)}
        with self.assertRaisesRegex(ValueError,'20000'):
            inspect_landmarks(rig,bake,many,include_samples=True,subsamples=8)


if __name__=='__main__':unittest.main(verbosity=2)
