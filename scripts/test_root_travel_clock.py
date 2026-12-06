"""Root travel respects declared hit stops and survives gameplay sidecar export."""
import math
import copy
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.roblox_export import build_combat_config
from animation_mcp.schemas import Plan,Beat,HitPause,RootMotionSeg,MarkerSpec


class RootTravelClockTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def source(self,name='r6_classic'):
        return Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('hit',t=.5,dur=0),Beat('z',t=1,dur=0)],
            markers=[MarkerSpec('hit','VFX','hit'),MarkerSpec('hit','VFX','hit')])

    def solve(self,p):
        prog=compile_plan(p,self.lib);e=FallbackEngine();e.new_scene(self.lib.rig(p.rig).raw,p.fps);e.solve(prog)
        return prog,e.bake()

    def test_inserted_hit_stop_freezes_visual_and_gameplay_travel(self):
        for name in ('r6_classic','r15_native'):
            p=self.source(name);p.hit_pauses=[HitPause('hit',6,0)]
            p.root_motion=[RootMotionSeg('step','a','z',(0,0,-6),'linear','both')]
            prog,b=self.solve(p);g=dict(prog.gameplay_root)
            self.assertEqual(prog.frames,67);self.assertEqual(prog.pauses,[(30,36)])
            self.assertEqual([m.frame for m in prog.markers],[30,30])
            for f in range(30,37):self.assertEqual(b.root_pos[f],(0,0,-3));self.assertEqual(g[f],(0,0,-3))
            for f in range(67):
                active=f if f<=30 else 30 if f<=36 else f-6
                self.assertAlmostEqual(b.root_pos[f][2],-active/10)
                self.assertEqual(g[f],b.root_pos[f])

    def test_baked_overlapping_holds_freeze_once_without_inserting_frames(self):
        p=self.source();p.baked_hit_pauses=[dict(start=.3,end=.5),dict(start=.4,end=.6),dict(start=.3,end=.5)]
        p.root_motion=[RootMotionSeg('drift','a','z',(6,0,0),'linear','both')]
        prog,b=self.solve(p);self.assertEqual(prog.frames,61)
        for f in range(61):
            active=f if f<=18 else 18 if f<=36 else f-18
            self.assertAlmostEqual(b.root_pos[f][0],6*active/42)
        self.assertEqual(b.root_pos[-1],(6,0,0))

    def test_segment_starting_inside_a_hold_waits_then_completes(self):
        p=self.source();p.baked_hit_pauses=[dict(start=.4,end=.7)]
        p.root_motion=[RootMotionSeg('drift','hit','z',(0,0,-3),'linear','both')]
        prog,b=self.solve(p)
        for f in range(43):self.assertEqual(b.root_pos[f],(0,0,0))
        self.assertAlmostEqual(b.root_pos[51][2],-1.5);self.assertEqual(b.root_pos[-1],(0,0,-3))
        p.root_motion[0].from_beat='z';p.root_motion[0].to_beat='hit'
        self.assertEqual(self.solve(p)[1].root_pos,b.root_pos)

    def test_round_trip_holds_peak_then_returns_and_one_way_travel_stays(self):
        for kind in ('hop','recoil'):
            p=self.source();p.hit_pauses=[HitPause('hit',6,0)]
            p.root_motion=[RootMotionSeg(kind,'a','z',(0,2,0),'linear','both')]
            _,b=self.solve(p)
            for f in range(30,37):self.assertEqual(b.root_pos[f],(0,2,0))
            self.assertEqual(b.root_pos[-1],(0,0,0))
        p=self.source();p.beats.append(Beat('later',t=1.5,dur=0));p.hit_pauses=[HitPause('hit',6,0)]
        p.root_motion=[RootMotionSeg('dash','a','z',(0,0,-3),'linear','both')]
        _,b=self.solve(p)
        for f in range(66,b.frames):self.assertEqual(b.root_pos[f],(0,0,-3))

    def test_no_holds_preserve_easing_and_both_modes_remain_separate(self):
        for mode in ('visual','gameplay','both'):
            p=self.source();p.root_motion=[RootMotionSeg('drift','a','z',(1,0,-4),'sine_in_out',mode)]
            prog,b=self.solve(p)
            for f in range(61):
                expected=K.vscale((1,0,-4),(1-math.cos(math.pi*f/60))/2)
                if mode!='gameplay':self.assertLess(K.vdist(b.root_pos[f],expected),1e-12)
                else:self.assertEqual(b.root_pos[f],(0,0,0))
                if mode!='visual':self.assertLess(K.vdist(dict(prog.gameplay_root)[f],expected),1e-12)
                else:self.assertFalse(prog.gameplay_root)

    def test_existing_pose_and_gameplay_curves_keep_their_authored_sampling(self):
        p=self.source();p.beats[0].root_offset=[1,0,0];p.beats[-1].root_offset=[2,0,0];p.beats[-1].ease='linear'
        p.gameplay_root_keys=[dict(time=0,position=[0,0,1]),dict(time=1,position=[0,0,2])]
        p.baked_hit_pauses=[dict(start=.4,end=.6)];base_prog,base=self.solve(p)
        p.root_motion=[RootMotionSeg('step','a','z',(0,0,-3),'linear','both')];prog,b=self.solve(p)
        for f in range(b.frames):
            delta=K.vsub(b.root_pos[f],base.root_pos[f]);g_delta=K.vsub(dict(prog.gameplay_root)[f],dict(base_prog.gameplay_root)[f])
            self.assertLess(K.vdist(delta,g_delta),1e-12);self.assertEqual(b.root_pos[f][0],base.root_pos[f][0])
        self.assertLess(base_prog.gameplay_root[24][1][2],base_prog.gameplay_root[36][1][2])
        self.assertAlmostEqual(b.root_pos[24][2],b.root_pos[36][2])

    def test_gameplay_export_preserves_short_off_stride_stops_and_curved_samples(self):
        for name in ('r6_classic','r15_native'):
            p=self.source(name);p.beats[1].t=31/60;p.hit_pauses=[HitPause('hit',2,0)]
            p.root_motion=[RootMotionSeg('step','a','z',(0,0,-6),'sine_in_out','both')]
            prog,b=self.solve(p);rows=build_combat_config(prog,p,self.lib)['rootMotion']['samples']
            self.assertEqual(len(rows),len(prog.gameplay_root))
            for row,(f,point) in zip(rows,prog.gameplay_root):
                self.assertAlmostEqual(row['time'],f/60,places=7);self.assertLess(K.vdist(row['offset'],point),1e-8)
            self.assertEqual(rows[31]['offset'],rows[32]['offset']);self.assertEqual(rows[32]['offset'],rows[33]['offset'])
            # Half-frame linear reconstruction is the authored compiled segment.
            for a,z in zip(range(len(rows)-1),range(1,len(rows))):
                self.assertLess(K.vdist(K.vlerp(rows[a]['offset'],rows[z]['offset'],.5),K.vlerp(b.root_pos[a],b.root_pos[z],.5)),1e-8)

    def test_travel_entirely_inside_a_baked_hold_rejects_before_public_commit(self):
        from animation_mcp import server as api
        from test_workbench import call
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'ANIMMCP_STATE_DIR':folder+'/state','ANIMMCP_EXPORT_DIR':folder+'/exports'}):
            api.registry.shutdown();api.registry.live.clear()
            try:
                p=self.source();p.beats.insert(2,Beat('held',t=.55,dur=0));p.baked_hit_pauses=[dict(start=.4,end=.6)]
                sid=call('create_rig_session',rig=p.rig,engine='fallback')['session_id']
                call('set_plan',session_id=sid,plan_json=json.dumps(p.to_dict()))
                before=call('get_plan',session_id=sid)
                with self.assertRaisesRegex(ValueError,'entirely paused'):
                    call('set_root_motion',session_id=sid,kind='drift',from_beat='hit',to_beat='held',vector=[0,0,-1])
                self.assertEqual(call('get_plan',session_id=sid),before)
                call('set_root_motion',session_id=sid,kind='drift',from_beat='hit',to_beat='held',vector=[0,0,0])
                self.assertEqual(len(call('get_plan',session_id=sid)['plan']['root_motion']),1)
            finally:api.registry.shutdown();api.registry.live.clear()

    def test_root_smoothing_preserves_added_travel_holds_and_independent_base(self):
        for name in ('r6_classic','r15_native'):
            for inserted in (False,True):
                p=self.source(name);p.smooth_root=True
                for i,beat in enumerate(p.beats):beat.root_offset=[1+i*2,0,0];beat.ease='linear'
                if inserted:p.hit_pauses=[HitPause('hit',6,0)]
                else:p.baked_hit_pauses=[dict(start=.4,end=.6)]
                p.root_motion=[RootMotionSeg('step','a','z',(0,0,-6),'linear','both')]
                control=copy.deepcopy(p);control.root_motion[0].vector=(0,0,0)
                _,base=self.solve(control);prog,b=self.solve(p);g=dict(prog.gameplay_root)
                start,end=prog.pauses[0]
                for f in range(start,end+1):
                    self.assertEqual(K.vsub(b.root_pos[f],base.root_pos[f]),g[start])
                    self.assertEqual(g[f],g[start])
                self.assertEqual([v[0] for v in b.root_pos],[v[0] for v in base.root_pos])
                if not inserted:self.assertGreater(b.root_pos[end][0]-b.root_pos[start][0],.1)


if __name__=='__main__':unittest.main(verbosity=2)
