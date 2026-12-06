"""Loop repairs preserve timed acting holds and expose contact-boundary motion."""
import math
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.curves import log_rotation
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.foot_contacts import correction_motion
from animation_mcp.library import Library
from animation_mcp.loop_conditioning import condition
from animation_mcp.mechanical_review import review
from animation_mcp.schemas import Plan,Beat,FootLock,HitPause,MarkerSpec


def fixture(rig='r6_classic',fps=60,pauses=('hold',)):
    return Plan(rig=rig,fps=fps,loop=True,notes='Keep the held look for the VFX cue.',beats=[
        Beat('a',t=0,dur=0,joints={'Head':[0,0,0]},root_offset=[0,0,0]),
        Beat('hold',t=.05,dur=0,joints={'Head':[0,15,0]},root_offset=[0,.015,0],ease='linear'),
        Beat('mid',t=.5,dur=0,joints={'Head':[0,-20,0]},root_offset=[0,.1,0],ease='linear'),
        Beat('tail',t=.95,dur=0,joints={'Head':[0,-3,0]},root_offset=[0,.01,0],ease='linear'),
        Beat('end',t=1,dur=0,joints={'Head':[0,0,0]},root_offset=[0,0,0],ease='linear')],
        hit_pauses=[HitPause(at,max(1,round(.1*fps))) for at in pauses],
        markers=[MarkerSpec('hold','VFX','hold'),MarkerSpec('hold','VFX','hold'),MarkerSpec('mid','Cue','turn')],
        objects={'focus':dict(keys=[dict(time=0,position=[0,4,-3]),dict(time=1.5,position=[2,4,-3],ease='spline')])},
        gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1.5,position=[0,0,-1])])


def velocity_error(bake):
    angular=max(K.vdist(log_rotation(K.qmul(K.qconj(q[0]),q[1])),
                        log_rotation(K.qmul(K.qconj(q[-2]),q[-1]))) for q in bake.local_quats.values())
    root=K.vdist(K.vsub(bake.root_pos[1],bake.root_pos[0]),K.vsub(bake.root_pos[-1],bake.root_pos[-2]))
    return dict(angular_deg_s=angular*bake.fps*180/math.pi,root_studs_s=root*bake.fps)


class LoopPauseFidelityTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        p=compile_plan(plan,self.lib);e=FallbackEngine();e.new_scene(self.lib.rig(plan.rig).raw,p.fps);e.solve(p)
        return p,e.bake()

    def assert_preserved(self,plan,p,b,result,q,c,width):
        self.assertEqual((p.frames,p.fps),(q.frames,q.fps))
        for field in ('markers','hits','pauses','objects'):
            self.assertEqual(getattr(p,field),getattr(q,field),field)
        self.assertEqual([f for f,_ in p.gameplay_root],[f for f,_ in q.gameplay_root])
        self.assertLess(max(K.vdist(a,b) for (_,a),(_,b) in zip(p.gameplay_root,q.gameplay_root)),1e-12)
        protected={f for a,z in p.pauses for f in range(a,z+1)}
        protected.update(range(width+1,b.frames-width-1))
        for f in protected:
            self.assertEqual(b.root_pos[f],c.root_pos[f])
            for j in b.joints:self.assertLess(K.q_angle_deg(b.local_quats[j][f],c.local_quats[j][f]),1e-5)
        self.assertEqual(result.metadata['loop_source'],plan.to_dict())
        self.assertEqual(result.notes,plan.notes)
        self.assertLess(velocity_error(c)['angular_deg_s'],1e-6)
        self.assertLess(velocity_error(c)['root_studs_s'],1e-9)

    def test_holds_near_both_windows_and_at_either_endpoint_are_preserved(self):
        for rig in ('r6_classic','r15_native'):
            for pauses in (('hold',),('tail',),('a',),('end',),('hold','tail'),('a','end')):
                with self.subTest(rig=rig,pauses=pauses):
                    plan=fixture(rig,pauses=pauses)
                    if pauses==('a','end'):plan.style.overrides['vibration']=0
                    p,b=self.solve(plan)
                    result=condition(plan,p,b,.2);q,c=self.solve(result)
                    self.assert_preserved(plan,p,b,result,q,c,12)
                    self.assertEqual(result.metadata['conditioning']['preserved_pause_frames'],
                        len({f for a,z in p.pauses for f in range(a,z+1)}))

    def test_baked_pauses_and_hit_effectors_keep_their_clock(self):
        plan=fixture(pauses=('hold','end'));rig=self.lib.rig(plan.rig)
        plan.beat('hold').tags=['effector:'+rig.chains['arm_r']['effector']]
        plan.markers.append(MarkerSpec('hold','Hit','2'))
        p,b=self.solve(plan);baked=condition(plan,p,b,.2);q,c=self.solve(baked)
        self.assertFalse(baked.hit_pauses);self.assertTrue(baked.baked_hit_pauses)
        repeated=condition(baked,q,c,.2);r,d=self.solve(repeated)
        self.assert_preserved(baked,q,c,repeated,r,d,12)

    def test_incompatible_fixed_endpoints_reject_without_changing_source(self):
        plan=fixture(pauses=('a','end'));plan.beat('end').joints={'Head':[0,10,0]}
        p,b=self.solve(plan);source=plan.to_dict();program=p.to_dict();bake=b.to_dict()
        with self.assertRaisesRegex(ValueError,'different loop endpoint'):
            condition(plan,p,b,.2)
        self.assertEqual(plan.to_dict(),source);self.assertEqual(p.to_dict(),program);self.assertEqual(b.to_dict(),bake)
        # A selected channel may still be repaired while an unselected held
        # channel retains its deliberate discontinuity for separate review.
        result=condition(plan,p,b,.2,joints=[self.lib.rig(plan.rig).root_joint])
        _,c=self.solve(result);self.assertEqual(c.local_quats['Head'],b.local_quats['Head'])

    def test_adjacent_fixed_samples_choose_a_compatible_shared_pose(self):
        plan=fixture(pauses=());plan.baked_hit_pauses=[dict(start=1/60,end=3/60),dict(start=57/60,end=59/60)]
        p,b=self.solve(plan);result=condition(plan,p,b,.2);q,c=self.solve(result)
        self.assert_preserved(plan,p,b,result,q,c,12)

    def test_fixed_seam_velocity_conflict_rejects_and_extreme_windows_are_bounded(self):
        plan=fixture(pauses=());plan.baked_hit_pauses=[dict(start=0,end=2/60),dict(start=58/60,end=1)]
        p,b=self.solve(plan)
        with self.assertRaisesRegex(ValueError,'prevent matching loop velocity'):condition(plan,p,b,.2)
        for window in (1e308,float('inf'),float('nan'),0,-1):
            with self.assertRaises(ValueError):condition(plan,p,b,window)

    def test_contact_loop_acceleration_includes_the_duplicate_endpoint_boundary(self):
        # A parabolic correction has small uniform interior acceleration but a
        # large velocity reversal when repeated. No extra endpoint interval.
        fps=60;original=[(0,0,0)]*(fps+1)
        adjusted=[(0,4*(i/fps)*(1-i/fps),0) for i in range(fps+1)]
        open_motion=correction_motion(original,adjusted,fps,0,fps)
        cyclic=correction_motion(original,adjusted,fps,0,fps,True)
        self.assertAlmostEqual(open_motion['peak_acceleration'],8)
        self.assertAlmostEqual(cyclic['peak_acceleration'],472)
        self.assertEqual(cyclic['acceleration_frame'],0)
        self.assertEqual(cyclic['loop_seam']['position_error'],0)
        interior=correction_motion(original,adjusted,fps,10,50,True)
        self.assertNotIn('loop_seam',interior)
        shifted=[(i/fps,0,0) for i in range(fps+1)]
        jump=correction_motion(original,shifted,fps,0,1,True)
        self.assertAlmostEqual(jump['loop_seam']['position_error'],1)
        self.assertAlmostEqual(jump['loop_seam']['velocity_error'],0)

    def test_real_solved_contact_seam_reaches_mechanical_review(self):
        for rig in ('r6_classic','r15_native'):
            plan=Plan(rig=rig,fps=60,loop=True,beats=[Beat(f'f{i}',t=i/60,dur=0,ease='linear',
                root_offset=[0,4*(i/60)*(1-i/60),0]) for i in range(61)],
                foot_locks=[FootLock('left','f0','f60',ground_y=0,root_adjustment='vertical',max_root_adjustment=2)])
            p,b=self.solve(plan);c=next(d for d in b.diagnostics if d.get('source')=='foot_lock')
            self.assertIn('loop_seam',c['support_root_motion']);self.assertIn('loop_seam',c['root_correction_motion'])
            report=review(b,p,plan,self.lib.rig(rig))
            self.assertTrue(any(f['gate']=='contact_root_motion' for f in report['findings']))
            self.assertGreater(c['root_correction_motion']['peak_acceleration'],240)
            plan.beats[-1].root_offset=[0,.1,0];p,b=self.solve(plan)
            report=review(b,p,plan,self.lib.rig(rig))
            self.assertTrue(any(f['gate']=='contact_root_seam' for f in report['findings']))


if __name__=='__main__':unittest.main()
