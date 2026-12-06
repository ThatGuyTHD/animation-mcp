"""Contact timing edits retain full-strength plants, capture poses and clocks."""
import copy
from dataclasses import asdict
import math
import unittest

from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_resampling import resample
from animation_mcp.schemas import Plan,Beat,FootLock,MarkerSpec,HitPause


class ContactWindowTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def fixture(self,rig='r6_classic',fps=60):
        arm=self.lib.rig(rig).chains['arm_r']['joints'][0]
        return Plan(rig=rig,fps=fps,beats=[Beat(f'f{i}',t=i/60,dur=0,ease='linear',
            root_offset=[0,.04*math.sin(math.pi*i/60),0],joints={arm:[20*math.sin(math.pi*i/60),0,0]}) for i in range(61)],
            markers=[MarkerSpec('f18','Contact','plant'),MarkerSpec('f42','Contact','release'),MarkerSpec('f30','VFX','x'),MarkerSpec('f30','VFX','x')],
            gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-.4])])

    def solve(self,plan):
        p=compile_plan(plan,self.lib);e=FallbackEngine();e.new_scene(self.lib.rig(plan.rig).raw,p.fps);e.solve(p)
        return p,e.bake()

    def lock(self,start='f18',end='f42',**kwargs):
        return FootLock('left',start,end,ground_y=0,root_adjustment='vertical',**kwargs)

    def resolved(self,bake):return next(d['resolved_contact'] for d in bake.diagnostics if d.get('source')=='foot_lock')

    def full(self,c,program):
        return [i/8 for i in range((program.frames-1)*8+1) if c['start']<=i/8<=c['end'] and contact_fade(c,i/8,program.fps)>=1-1e-8]

    def test_outside_and_equivalent_inside_spans_solve_identically(self):
        for rig in ('r6_classic','r15_native'):
            old=self.fixture(rig);old.foot_locks=[self.lock('f12','f48',fade_in=.1,fade_out=.1)]
            new=copy.deepcopy(old);new.foot_locks=[self.lock(fade_in=.1,fade_out=.1,fade_placement='outside')]
            a,b=self.solve(old);c,d=self.solve(new)
            self.assertEqual([asdict(x) for x in a.locks],[asdict(x) for x in c.locks])
            self.assertEqual(a.to_dict(),c.to_dict());self.assertEqual(b.to_dict(),d.to_dict())

    def test_longer_outside_fades_keep_the_same_full_window_and_anchor(self):
        for rig in ('r6_classic','r15_native'):
            reference=None
            for duration in (.1,.2,.3):
                plan=self.fixture(rig);plan.foot_locks=[self.lock(fade_in=duration,fade_out=duration,fade_placement='outside')]
                p,b=self.solve(plan);c=self.resolved(b);evidence=(c['offset'],c['effector_offset'],c['anchor_frame'],self.full(c,p))
                if reference is None:reference=evidence
                else:self.assertEqual(evidence,reference)
                self.assertEqual(c['anchor_frame'],18)
                self.assertEqual(self.full(c,p),[i/8 for i in range(18*8,42*8+1)])
                self.assertAlmostEqual(contact_fade(c,p.locks[0].start,p.fps),0)
                self.assertAlmostEqual(contact_fade(c,p.locks[0].end,p.fps),0)

    def test_fractional_requests_round_outward_without_moving_plant_boundaries(self):
        plan=self.fixture(fps=30);plan.foot_locks=[self.lock(fade_in=.075,fade_out=.105,fade_placement='outside')]
        p,b=self.solve(plan);lock=p.locks[0]
        self.assertEqual((lock.start,lock.end),(6,25))
        self.assertAlmostEqual(lock.fade_in,.1);self.assertAlmostEqual(lock.fade_out,4/30)
        self.assertEqual(self.resolved(b)['anchor_frame'],9)
        self.assertEqual(self.full(self.resolved(b),p),[i/8 for i in range(9*8,21*8+1)])
        tiny=copy.deepcopy(plan);tiny.foot_locks[0].fade_in=1e-300
        self.assertEqual(compile_plan(tiny,self.lib).locks[0].start,8)

    def test_invalid_placement_and_insufficient_headroom_reject_without_editing(self):
        for kwargs in (dict(fade_placement='unknown'),dict(fade_placement=None),
                       dict(fade_placement='outside',fade_in=.31),dict(fade_placement='outside',fade_out=.31),
                       dict(fade_placement='outside',fade_in=1e308)):
            plan=self.fixture();plan.foot_locks=[self.lock(**kwargs)];original=plan.to_dict()
            with self.assertRaises(ValueError):compile_plan(plan,self.lib)
            self.assertEqual(plan.to_dict(),original)
        plan=self.fixture();plan.loop=True;plan.foot_locks=[self.lock('f0','f42',fade_in=.1,fade_placement='outside')]
        with self.assertRaisesRegex(ValueError,'available animation'):compile_plan(plan,self.lib)

    def test_zero_outside_fades_and_legacy_missing_field_preserve_behavior(self):
        plan=self.fixture();plan.foot_locks=[self.lock()];serialized=plan.to_dict()
        serialized['foot_locks'][0].pop('fade_placement')
        legacy=Plan.from_dict(serialized);p,b=self.solve(legacy)
        plan.foot_locks[0].fade_placement='outside';q,c=self.solve(plan)
        self.assertEqual(p.to_dict(),q.to_dict());self.assertEqual(b.to_dict(),c.to_dict())

    def test_hit_pauses_cues_and_resampling_preserve_resolved_windows(self):
        plan=self.fixture(fps=30);plan.hit_pauses=[HitPause('f30',6)]
        plan.foot_locks=[self.lock(fade_in=.1,fade_out=.1,fade_placement='outside')]
        p,b=self.solve(plan);plain=copy.deepcopy(plan);plain.foot_locks=[];unlocked,_=self.solve(plain)
        self.assertEqual(p.frames,unlocked.frames);self.assertEqual(p.pauses,unlocked.pauses)
        self.assertEqual(p.markers,unlocked.markers);self.assertEqual(p.gameplay_root,unlocked.gameplay_root)
        self.assertEqual((p.locks[0].start,p.locks[0].end),(6,30))
        dense=resample(plan,p,b,120,self.lib);q,c=self.solve(dense)
        self.assertEqual((q.locks[0].start,q.locks[0].end),(24,120))
        self.assertEqual(self.resolved(b)['offset'],self.resolved(c)['offset'])
        self.assertEqual([f/p.fps for f in self.full(self.resolved(b),p)],[f/q.fps for f in self.full(self.resolved(c),q)[::4]])
        self.assertEqual(q.pauses,[(a*4,z*4) for a,z in p.pauses])
        self.assertEqual(dense.metadata['resampling_source'],plan.to_dict())

    def test_finite_very_long_inside_fade_captures_end_without_overflow(self):
        plan=self.fixture();plan.foot_locks=[self.lock('f0','f60',fade_in=1e308)]
        p,b=self.solve(plan);contact=next(d for d in b.diagnostics if d.get('source')=='foot_lock')
        self.assertEqual(contact['resolved_contact']['anchor_frame'],p.frames-1)
        self.assertEqual(contact['full_strength_frames'],0)


if __name__=='__main__':unittest.main()
