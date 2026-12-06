"""Temporal fairness must preserve physical units, boundaries and contact truth."""
import math
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import FootLock
from animation_mcp.trajectory_fairing import fair_projected_vectors


class TrajectoryFairingTests(unittest.TestCase):
    def test_periodic_filter_matches_analytic_response_in_physical_seconds(self):
        amplitudes=[]
        for fps in (30,60,120):
            reference=[(math.sin(math.tau*f/fps),math.cos(math.tau*f/fps),.4) for f in range(fps)]
            fitted=fair_projected_vectors(reference,{f:.08 for f in range(fps)},range(fps),lambda f,p:p,fps,loop=True)
            eigenvalue=4*math.sin(math.pi/fps)**2
            amplitude=1/(1+(.08*fps)**2*eigenvalue+(.08*fps)**4*eigenvalue**2)
            for f,p in enumerate(fitted):
                expected=(amplitude*reference[f][0],amplitude*reference[f][1],.4)
                self.assertLess(K.vdist(p,expected),2e-6)
            amplitudes.append(amplitude)
        self.assertLess(max(amplitudes)-min(amplitudes),.001)

    def test_fixed_endpoints_preserve_linear_motion_and_world_translation(self):
        count=121
        reference=[(3+f/120,4-2*f/120,5+.2*f/120) for f in range(count)]
        fitted=fair_projected_vectors(reference,{f:.08 for f in range(count)},range(1,count-1),lambda f,p:p,120)
        self.assertEqual(fitted[0],reference[0]);self.assertEqual(fitted[-1],reference[-1])
        self.assertLess(max(K.vdist(a,b) for a,b in zip(reference,fitted)),1e-8)

    def test_missing_and_disabled_spans_do_not_share_motion(self):
        reference=[(math.sin(f),0,0) for f in range(40)]
        seconds={f:.08 for f in [*range(15),*range(25,40)]}
        movable=[*range(1,14),*range(26,39)]
        fitted=fair_projected_vectors(reference,seconds,movable,lambda f,p:p,60)
        other=list(reference)
        for f in range(25,40):other[f]=(50,20,-3)
        changed=fair_projected_vectors(other,seconds,movable,lambda f,p:p,60)
        self.assertLess(max(K.vdist(a,b) for a,b in zip(fitted[:15],changed[:15])),1e-7)
        self.assertEqual(fitted[15:25],reference[15:25])
        self.assertEqual(fair_projected_vectors(reference,{f:0 for f in range(40)},[],lambda f,p:p,60),reference)

    def test_returned_motion_obeys_projection_and_incompatible_frames_remain_explicit(self):
        reference=[(.2*math.sin(f*.4),0,0) for f in range(61)]
        reference[30]=(0,.7,0)
        def project(f,point):
            return None if f==30 else (max(-.1,min(.1,point[0])),0,point[2])
        result=fair_projected_vectors(reference,{f:.08 for f in range(61)},range(1,60),project,60)
        self.assertEqual(result[30],reference[30])
        self.assertEqual(result[0],reference[0]);self.assertEqual(result[-1],reference[-1])
        for f in range(1,60):
            if f!=30:self.assertLessEqual(abs(result[f][0]),.1);self.assertEqual(result[f][1],0)

    def test_nonconvex_oscillation_keeps_the_best_feasible_iteration(self):
        reference=[(0,0,0), (1,0,0), (1,0,0), (1,0,0), (0,0,0)]
        calls=[]
        def oscillating_projection(f,point):
            # Both alternatives are feasible, but the later one is much worse.
            iteration=len(calls)//3;calls.append(f)
            return (0 if iteration%2==0 else 5,0,0)
        fitted=fair_projected_vectors(reference,{f:.08 for f in range(5)},range(1,4),oscillating_projection,60)
        self.assertGreater(len(calls),6)
        self.assertEqual(fitted,[(0,0,0)]*5)

    def test_high_rate_support_improves_but_still_reports_remaining_sharp_motion(self):
        lib=Library();rig=lib.rig('r6_classic');plan=build_study('melee',rig,fps=120)
        plan.foot_locks=[FootLock('left','guard','settle',ground_y=0,contact_point='support',
            root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,tolerance=.002)]
        prog=compile_plan(plan,lib);engine=FallbackEngine();engine.new_scene(rig.raw,120);engine.solve(prog);bake=engine.bake()
        contact=next(d for d in bake.diagnostics if d.get('source')=='foot_lock')
        self.assertLess(contact['max_error'],1e-8)
        self.assertLess(contact['root_correction_motion']['peak_acceleration'],400)
        self.assertTrue(any(f['gate']=='contact_root_motion' for f in review(bake,prog,plan,rig)['findings']))

    def test_contact_fades_preserve_frames_outside_the_support_interval(self):
        lib=Library();rig=lib.rig('r6_classic');plan=build_study('melee',rig,fps=60)
        engine=FallbackEngine();engine.new_scene(rig.raw,60);engine.solve(compile_plan(plan,lib));original=engine.bake()
        plan.foot_locks=[FootLock('left','anticipation','recover',ground_y=0,contact_point='support',
            root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,tolerance=.002,fade_in=.1,fade_out=.1)]
        prog=compile_plan(plan,lib);engine.solve(prog);bake=engine.bake();lock=prog.locks[0]
        for f in range(bake.frames):
            if f<=lock.start or f>=lock.end:self.assertEqual(bake.root_pos[f],original.root_pos[f])
        for joint in ('Torso','Head','Left Arm','Right Arm'):self.assertEqual(bake.local_quats[joint],original.local_quats[joint])


if __name__=='__main__':unittest.main()
