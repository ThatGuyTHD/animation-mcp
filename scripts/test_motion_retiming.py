"""Tempo edits retain coupled motion, cue semantics and explicit resource limits."""
import copy
import os
import unittest
from unittest.mock import patch
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import sample_object
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_retiming import TimeWarp, retime
from animation_mcp.schemas import Beat, MarkerSpec, Plan


class MotionRetimingTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def fixture(self,rig='r6_classic'):
        root=self.lib.rig(rig).root_joint
        return Plan(rig=rig,fps=60,name='tempo_fixture',beats=[Beat('a',t=0,dur=0),
            Beat('mid',t=.5,dur=0,joints={root:[0,30,0]},root_offset=[0,0,-1],ease='linear',tags=['hit:1','effector:right_hand']),
            Beat('end',t=1,dur=0,joints={root:[0,60,0]},root_offset=[0,0,-2],ease='linear')],
            markers=[MarkerSpec('mid','VFX','pulse'),MarkerSpec('mid','VFX','pulse'),MarkerSpec('mid','Hit','1'),MarkerSpec('end','VFX','finish')],
            baked_hit_pauses=[dict(start=.2,end=.3)],
            gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-2])])

    def solve(self,plan):
        prog=compile_plan(plan,self.lib);engine=FallbackEngine();engine.new_scene(self.lib.rig(plan.rig).raw,plan.fps);engine.solve(prog)
        return prog,engine.bake()

    def test_identity_keeps_r6_r15_poses_roots_and_events(self):
        for rig in ('r6_classic','r15_native'):
            plan=self.fixture(rig);program,bake=self.solve(plan)
            result=retime(plan,program,bake,[dict(time=0,source_time=0),dict(time=1,source_time=1)],self.lib)
            actual,solved=self.solve(result)
            self.assertEqual(solved.frames,bake.frames)
            self.assertEqual([(m.frame,m.name,m.value) for m in actual.markers],[(m.frame,m.name,m.value) for m in program.markers])
            self.assertEqual([f for f,p in actual.gameplay_root],[f for f,p in program.gameplay_root])
            self.assertLess(max(K.vdist(a,b) for (_,a),(_,b) in zip(actual.gameplay_root,program.gameplay_root)),1e-10)
            self.assertEqual(actual.pauses,program.pauses)
            for j,qs in bake.local_quats.items():
                self.assertLess(max(K.q_angle_deg(q,solved.local_quats[j][f]) for f,q in enumerate(qs)),1e-5)
            self.assertLess(max(K.vdist(a,b) for a,b in zip(bake.root_pos,solved.root_pos)),1e-9)

    def test_linear_rate_change_keeps_hit_semantics_and_duplicate_cues(self):
        plan=self.fixture();program,bake=self.solve(plan)
        result=retime(plan,program,bake,[dict(time=0,source_time=0),dict(time=2,source_time=1)],self.lib)
        actual,solved=self.solve(result)
        self.assertEqual(solved.frames,121)
        self.assertEqual([m.frame for m in actual.markers],[m.frame*2 for m in program.markers])
        self.assertEqual(actual.hits[0]['effector'],program.hits[0]['effector'])
        self.assertEqual(actual.hits[0]['frame'],program.hits[0]['frame']*2)
        self.assertEqual(actual.pauses,[(a*2,b*2) for a,b in program.pauses])
        self.assertLess(K.vdist(solved.root_pos[60],bake.root_pos[30]),1e-8)

    def test_braking_retimes_pose_visual_and_gameplay_motion_together(self):
        plan=self.fixture();program,bake=self.solve(plan)
        keys=[dict(time=0,source_time=0,speed=1),dict(time=2,source_time=1,speed=0)]
        result=retime(plan,program,bake,keys,self.lib);actual,solved=self.solve(result)
        speeds=[K.vdist(a,b)*60 for a,b in zip(solved.root_pos,solved.root_pos[1:])]
        self.assertLess(speeds[-1],speeds[0]*.01)
        self.assertTrue(all(b<=a+1e-8 for a,b in zip(speeds,speeds[1:])))
        self.assertLess(K.vdist(solved.root_pos[-1],bake.root_pos[-1]),1e-9)
        for f,p in actual.gameplay_root:self.assertLess(K.vdist(p,solved.root_pos[f]),1e-9)

    def test_held_source_pose_fires_cues_once_at_hold_entry(self):
        plan=self.fixture();program,bake=self.solve(plan)
        keys=[dict(time=0,source_time=0),dict(time=1,source_time=.5),
            dict(time=2,source_time=.5),dict(time=3,source_time=1)]
        result=retime(plan,program,bake,keys,self.lib);actual,solved=self.solve(result)
        self.assertEqual([m.frame for m in actual.markers if m.value=='pulse'],[60,60])
        for f in range(60,121):self.assertEqual(solved.root_pos[f],solved.root_pos[60])
        self.assertEqual(actual.markers[-1].frame,180)
        held_end=TimeWarp([dict(time=0,source_time=0),dict(time=1,source_time=1+1e-8),
            dict(time=2,source_time=1+1e-8)],1,60)
        self.assertEqual(held_end.inverse(1),1)
        self.assertEqual(held_end.sample(1.5),1)
        self.assertTrue(all(speed>=0 for speed in held_end.speeds))

    def test_attached_object_tracks_share_the_retimed_character_clock(self):
        plan=self.fixture();root=self.lib.rig(plan.rig).root_joint
        plan.objects={'attached':dict(parent_joint=root,keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[1,2,3],quaternion=K.q_from_euler_deg([0,90,0]))]),
            'static':dict(position=[4,5,6])}
        program,bake=self.solve(plan);original=copy.deepcopy(plan.to_dict())
        keys=[dict(time=0,source_time=0,speed=1),dict(time=2,source_time=1,speed=0)]
        result=retime(plan,program,bake,keys,self.lib);warp=TimeWarp(keys,1,60)
        for f in range(121):
            p,q=sample_object(result.objects['attached'],f,60)
            source_p,source_q=sample_object(program.objects['attached'],warp.sample(f/60)*60,60)
            self.assertLess(K.vdist(p,source_p),1e-9);self.assertLess(K.q_angle_deg(q,source_q),1e-5)
        self.assertEqual(result.objects['static'],plan.objects['static']);self.assertEqual(result.objects['attached']['parent_joint'],root)
        self.assertEqual(plan.to_dict(),original);self.assertEqual(result.metadata['retime_source'],original)

    def test_speed_limiting_prevents_reverse_time_and_reports_changes(self):
        keys=[dict(time=0,source_time=0,speed=100),dict(time=.5,source_time=.1,speed=100),dict(time=2,source_time=1,speed=100)]
        warp=TimeWarp(keys,1,60);samples=[warp.sample(i/1000) for i in range(2001)]
        self.assertTrue(warp.limited)
        self.assertTrue(all(b>=a-1e-10 for a,b in zip(samples,samples[1:])))
        self.assertTrue(all(0<=v<=1 for v in samples))
        for t in (.03,.4,.8,1.5,1.97):self.assertAlmostEqual(warp.inverse(warp.sample(t)),t,places=8)

    def test_invalid_keys_and_frame_budget_fail_without_source_mutation(self):
        plan=self.fixture();program,bake=self.solve(plan);before=plan.to_dict()
        bad=[[],[dict(time=0,source_time=0)],
            [dict(time=0,source_time=0),dict(time=1,source_time=.9)],
            [dict(time=0,source_time=0),dict(time=.5,source_time=.8),dict(time=1,source_time=.7)],
            [dict(time=0,source_time=0),dict(time=.001,source_time=.5),dict(time=1,source_time=1)],
            [dict(time=0,source_time=0),dict(time=1,source_time=1,speed=-1)],
            [dict(time=0,source_time=0),dict(time=1,source_time=1,speed=True)],
            [dict(time=0,source_time=0),dict(time=1,source_time=1,unknown=2)],
            [dict(time=0,source_time=0),dict(time=1e308,source_time=1)]]
        for keys in bad:
            with self.subTest(keys=keys),self.assertRaises(ValueError):retime(plan,program,bake,keys,self.lib)
        with patch.dict(os.environ,{'ANIMMCP_MAX_FRAMES':'100'}),self.assertRaisesRegex(ValueError,'resource budget'):
            retime(plan,program,bake,[dict(time=0,source_time=0),dict(time=2,source_time=1)],self.lib)
        self.assertEqual(plan.to_dict(),before)

    def test_a_rounded_clip_end_counts_as_the_end(self):
        # A 90-frame clip at 30 fps lasts 2.9666... s; tools report 2.967.
        plan=self.fixture();plan.fps=30;plan.beats[1].t=1.5;plan.beats[2].t=89/30
        plan.baked_hit_pauses=[];plan.gameplay_root_keys=[]
        program,bake=self.solve(plan)
        result=retime(plan,program,bake,[dict(time=0,source_time=0),dict(time=1,source_time=2.967)],self.lib)
        self.assertEqual(result.metadata['retiming']['applied_keys'][-1]['source_time'],89/30)
        with self.assertRaisesRegex(ValueError,r'2\.9667 s \(this one ends at 2\.9000\)'):
            retime(plan,program,bake,[dict(time=0,source_time=0),dict(time=1,source_time=2.9)],self.lib)

    def test_output_quantization_and_loop_speed_mismatch_are_explicit(self):
        plan=self.fixture();plan.loop=True;program,bake=self.solve(plan)
        result=retime(plan,program,bake,[dict(time=0,source_time=0,speed=1),dict(time=2.001,source_time=1,speed=0)],self.lib)
        meta=result.metadata['retiming']
        self.assertEqual(meta['applied_keys'][-1]['time'],2)
        self.assertEqual(meta['requested_keys'][-1]['time'],2.001)
        self.assertTrue(meta['loop_speed_mismatch'])


if __name__=='__main__':unittest.main(verbosity=2)
