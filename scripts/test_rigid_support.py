"""Rigid support must satisfy both reach and actual measured corner clearance."""
import math
import unittest
from animation_mcp import kinematics as K
from animation_mcp.rigid_support import closest_rigid_translation,part_vertices,support_point,support_twist
from animation_mcp.library import Library
from animation_mcp.schemas import Plan,Beat,FootLock
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine


def solve(plan):
    lib=Library();prog=compile_plan(plan,lib)
    engine=FallbackEngine();engine.new_scene(lib.rig(plan.rig).raw,plan.fps);engine.solve(prog)
    return engine.bake()


class RigidSupportTests(unittest.TestCase):
    def test_two_plants_share_a_minimal_finite_translation(self):
        drift=(.4,.3,-.2)
        spheres=[(K.vsub((side,-2,0),drift),math.sqrt(4.25)) for side in (-.5,.5)]
        shift=closest_rigid_translation(spheres,1)
        self.assertAlmostEqual(shift[0],-.4,places=9)
        for center,radius in spheres:self.assertAlmostEqual(K.vdist(center,shift),radius,places=9)
        self.assertLess(K.vlen(shift),K.vlen(drift))
        self.assertLess(K.vdist(shift,closest_rigid_translation(list(reversed(spheres)),1)),1e-9)

    def test_degenerate_disjoint_and_capped_spheres_remain_finite(self):
        for spheres in [([((0,-2,0),2)]*2), [((0,-2,0),1),((0,-2,0),3)],
                        [((-5,0,0),1),((5,0,0),1)]]:
            shift=closest_rigid_translation(spheres,.2)
            self.assertTrue(all(math.isfinite(x) for x in shift))
            self.assertLessEqual(K.vlen(shift),.2+1e-10)
        self.assertEqual(closest_rigid_translation([((0,-2,0),2)],1),(0.,0.,0.))

    def test_support_point_tracks_rotated_bounds(self):
        rig=Library().rig('r6_classic')
        for angles in ([0,0,0],[20,30,0],[20,30,12]):
            q=K.q_from_euler_deg(angles)
            point,vertices=support_point(rig,'Left Leg',q)
            low=min(K.qrot(q,v)[1] for v in vertices)
            self.assertAlmostEqual(K.qrot(q,point)[1],low,places=8)

    def test_twist_keeps_contact_fixed_and_restores_support_clearance(self):
        rig=Library().rig('r6_classic')
        for angles in ([20,30,12],[-25,-15,-8],[0,20,0]):
            q=K.q_from_euler_deg(angles)
            point,vertices=support_point(rig,'Left Leg',q)
            direction=K.qrot(q,point)
            perturbed=K.qmul(K.q_axis_angle(K.vnorm(direction),.7),q)
            fitted,feasible=support_twist(perturbed,point,vertices,direction)
            self.assertTrue(feasible)
            self.assertLess(K.vdist(K.qrot(fitted,point),direction),1e-9)
            self.assertGreaterEqual(min(K.qrot(fitted,K.vsub(v,point))[1] for v in vertices),-1.1e-8)

    def test_r6_two_foot_translation_preserves_six_joints_and_reports_cap(self):
        p=Plan(rig='r6_classic',fps=30,beats=[Beat('a',t=0,dur=0),
            Beat('b',t=1,dur=0,root_offset=[.4,.3,-.2],ease='linear')],
            foot_locks=[FootLock(side,'a','b',root_adjustment='translate',max_root_adjustment=.6) for side in ('left','right')])
        b=solve(p)
        self.assertEqual(len(b.joints),6)
        self.assertTrue(all(d['max_error']<1e-8 for d in b.diagnostics))
        self.assertTrue(all(d['max_root_adjustment']<=.6 for d in b.diagnostics))
        self.assertGreater(b.diagnostics[0]['max_horizontal_root_adjustment'],.3)
        p.foot_locks[0].max_root_adjustment=.1
        self.assertTrue(any(d['status']=='failed' for d in solve(p).diagnostics))

    def test_rigid_translation_rejects_articulated_contact_instead_of_changing_topology(self):
        p=Plan(rig='r15_native',beats=[Beat('a',t=0,dur=0),Beat('b',t=1,dur=0)],
            foot_locks=[FootLock('left','a','b',root_adjustment='translate')])
        with self.assertRaisesRegex(ValueError,'rigid chains'):solve(p)

    def test_authored_weight_shift_preserves_plants_clearance_and_loop_continuity(self):
        from animation_mcp.motion_studies import build_study
        from animation_mcp.mechanical_review import review
        lib=Library()
        for name in ('r6_classic','r15_native'):
            for tempo in (1.,2.):
                with self.subTest(rig=name,tempo=tempo):
                    rig=lib.rig(name);plan=build_study('weight_shift',rig,fps=30,tempo=tempo)
                    prog=compile_plan(plan,lib);bake=solve(plan)
                    checked=review(bake,prog,plan,rig)
                    self.assertEqual(checked['mechanical_status'],'passed',checked['findings'])
                    self.assertLess(max(d['max_error'] for d in bake.diagnostics),1e-8)
                    self.assertGreaterEqual(checked['stats']['minimum_part_clearance'],-1.1e-8)
                    self.assertLess(checked['stats']['loop_max_joint_error_deg'],.001)


if __name__=='__main__':unittest.main()
