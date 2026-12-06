"""Smooth target paths retain actual contact/clock semantics and bounded authoring."""
import copy
import math
import unittest
from unittest.mock import patch

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import interpolated_contact_errors, sample_object
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_retiming import retime
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import Beat, MarkerSpec, Plan


class ObjectTrackTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def plan(self,name='r6_classic',ease='cubic_in_out'):
        rig=self.lib.rig(name);pivot=rig.pivot(rig.root_joint)
        return Plan(rig=name,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            objects={'target':dict(keys=[dict(time=0,position=pivot),
                dict(time=1,position=K.vadd(pivot,(.3,-.1,.2)),ease=ease)])},
            constraints=[dict(id='follow',kind='root_position',joint=rig.root_joint,from_beat='a',to_beat='z',
                target_object='target',max_root_adjustment=1)],
            markers=[MarkerSpec('z','VFX','pulse'),MarkerSpec('z','VFX','pulse')])

    def solve(self,plan):
        program=compile_plan(plan,self.lib);engine=FallbackEngine();rig=self.lib.rig(plan.rig)
        engine.new_scene(rig.raw,plan.fps);engine.solve(program)
        return rig,program,engine.bake()

    def test_legacy_linear_static_clamps_and_transform_defaults_remain(self):
        q=K.q_from_euler_deg([0,90,0]);obj=dict(keys=[dict(time=1,position=[2,3,4],quaternion=q),dict(time=0)])
        for t in (-1,0,.25,.5,.75,1,2):
            u=max(0,min(1,t));p,r=sample_object(obj,t*60,60)
            self.assertLess(K.vdist(p,(2*u,3*u,4*u)),1e-12)
            self.assertLess(K.q_angle_deg(r,K.q_from_euler_deg([0,90*u,0])),1e-5)
        self.assertEqual(sample_object(dict(position=[1,2,3]),0,60),((1,2,3),K.IDENTITY))

    def test_destination_ease_controls_position_and_shortest_rotation(self):
        obj=dict(keys=[dict(time=0,quaternion=K.q_from_euler_deg([0,170,0])),
            dict(time=1,position=[1,0,0],quaternion=K.q_from_euler_deg([0,-170,0]),ease='cubic_out')])
        p,q=sample_object(obj,30,60)
        self.assertEqual(p,(.875,0,0))
        self.assertLess(K.q_angle_deg(q,K.q_from_euler_deg([0,187.5,0])),1e-5)

    def test_spline_has_continuous_velocity_and_bounded_nonuniform_position(self):
        obj=dict(keys=[dict(time=t,position=[x,0,0],quaternion=K.q_from_euler_deg([0,a,0]),ease='spline')
            for t,x,a in [(0,0,0),(.3,.2,15),(1,.7,70),(2,1,100)]])
        track=ObjectTrack(obj);h=1e-5
        for t in (.3,1):
            a,q0=track.sample(t-h,1);b,q1=track.sample(t,1);c,q2=track.sample(t+h,1)
            self.assertLess(K.vdist(K.vscale(K.vsub(b,a),1/h),K.vscale(K.vsub(c,b),1/h)),.001)
            self.assertLess(abs(K.q_angle_deg(q0,q1)/h-K.q_angle_deg(q1,q2)/h),.1)
        for i in range(401):self.assertTrue(-1e-12<=track.sample(i/200,1)[0][0]<=1+1e-12)

    def test_repeated_keys_hold_exactly_and_loop_has_periodic_rotation(self):
        track=ObjectTrack(dict(keys=[dict(time=t,position=[x,0,0],quaternion=K.q_from_euler_deg([0,x*45,0]),ease='spline')
            for t,x in [(0,0),(.5,1),(1,1),(1.5,2)]]))
        for t in (.5,.6,.8,1):
            p,q=track.sample(t,1);self.assertEqual(p,(1.,0.,0.));self.assertLess(K.q_angle_deg(q,K.q_from_euler_deg([0,45,0])),1e-5)
        loop=ObjectTrack(dict(keys=[dict(time=i,quaternion=K.q_from_euler_deg([0,120*i,0]),ease='spline') for i in range(4)]),loop=True)
        h=.0001;a=loop.sample(h,1)[1];b=loop.sample(3-h,1)[1]
        self.assertAlmostEqual(K.q_angle_deg(K.IDENTITY,a)/h,120,places=2)
        self.assertAlmostEqual(K.q_angle_deg(b,K.IDENTITY)/h,120,places=2)

    def test_native_r6_r15_body_targets_follow_eased_curve_without_stretching(self):
        for name in ('r6_classic','r15_native'):
            plan=self.plan(name);rig,program,bake=self.solve(plan)
            self.assertLess(bake.diagnostics[0]['max_error'],1e-9)
            self.assertLess(K.vdist(bake.root_pos[15],(.3*.0625,-.1*.0625,.2*.0625)),1e-9)
            for joint in rig.order:
                parent=rig.parent(joint)
                if parent:
                    length=K.vdist(rig.pivot(joint),rig.pivot(parent))
                    self.assertLess(max(abs(K.vdist(a,b)-length) for a,b in zip(bake.world_pos[joint],bake.world_pos[parent])),1e-9)
            self.assertEqual(len(program.markers),2)

    def test_between_frame_contact_report_uses_curved_target(self):
        plan=self.plan(ease='quad_in');rig,program,bake=self.solve(plan)
        report=interpolated_contact_errors(rig,program,bake)[0]
        # Midpoint deviation of t squared from its 60 Hz piecewise-linear chord.
        expected=K.vlen((.3,-.1,.2))/(4*60*60)
        self.assertAlmostEqual(report['max_error'],expected,places=10)
        self.assertGreater(report['max_error'],0)

    def test_retiming_samples_the_same_curved_object_and_preserves_duplicate_cues(self):
        plan=self.plan(ease='quad_in');rig,program,bake=self.solve(plan)
        edited=retime(plan,program,bake,[dict(time=0,source_time=0),dict(time=2,source_time=1)],self.lib)
        p,_=sample_object(edited.objects['target'],30,60)
        self.assertLess(K.vdist(K.vsub(p,rig.pivot(rig.root_joint)),(.3*.0625,-.1*.0625,.2*.0625)),1e-9)
        self.assertEqual(len(edited.markers),2)
        self.assertEqual(edited.metadata['retime_source']['objects']['target']['keys'][-1]['ease'],'quad_in')

    def test_each_object_is_prepared_once_per_solve(self):
        plan=self.plan();count=0;original=ObjectTrack.__init__
        def prepared(instance,*args,**kwargs):
            nonlocal count
            count+=1;original(instance,*args,**kwargs)
        with patch.object(ObjectTrack,'__init__',prepared):self.solve(plan)
        self.assertEqual(count,1)

    def test_prepared_track_is_an_immutable_snapshot(self):
        obj=dict(keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[1,0,0],ease='spline')])
        original=copy.deepcopy(obj);track=ObjectTrack(obj)
        self.assertEqual(obj,original)
        obj['keys'][1]['position'][0]=20;obj['keys'].append(dict(time=.5,position=[10,0,0]))
        self.assertEqual(track.sample(.5,1)[0],(.5,0.,0.))

    def test_invalid_easing_time_and_overshoot_reject_at_compile(self):
        for change in (dict(ease='unknown'),dict(ease=None),dict(ease=[]),dict(overshoot=-1),
            dict(overshoot=float('inf')),dict(overshoot=True),dict(overshoot=3),dict(time=True)):
            plan=self.plan();plan.objects['target']['keys'][1].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):compile_plan(plan,self.lib)


if __name__=='__main__':unittest.main()
