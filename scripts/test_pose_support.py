"""Pose-aware support must retain rigid geometry, scope and truthful residuals."""
import copy
import math
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms,part_bottom
from animation_mcp.library import Library
from animation_mcp.rigid_support import part_vertices,rotation_above_plane,pose_rigid_translation
from animation_mcp.rigid_swing import clearance_options,choose_path
from animation_mcp.schemas import Beat,FootLock,MarkerSpec,Plan


def solve(plan):
    lib=Library();prog=compile_plan(plan,lib);engine=FallbackEngine()
    engine.new_scene(lib.rig(plan.rig).raw,plan.fps);engine.solve(prog)
    return prog,engine.bake()


class PoseSupportTests(unittest.TestCase):
    def test_clearance_projection_preserves_rotation_when_clear_and_reports_impossible_plane(self):
        rig=Library().rig('r6_classic');vertices=part_vertices(rig,'Right Leg')
        q=K.q_from_euler_deg([12,-14,2])
        same,feasible=rotation_above_plane(q,vertices,-3)
        self.assertTrue(feasible);self.assertEqual(same,q)
        fitted,feasible=rotation_above_plane(q,vertices,-1.8)
        self.assertTrue(feasible)
        self.assertGreaterEqual(min(K.qrot(fitted,v)[1] for v in vertices),-1.8-1e-8)
        self.assertAlmostEqual(sum(v*v for v in fitted),1)
        self.assertLess(K.q_angle_deg(q,fitted),35)
        original,feasible=rotation_above_plane(q,[(0,0,0)],.1)
        self.assertFalse(feasible);self.assertEqual(original,q)

    def test_pose_preference_and_clearance_boundary_keep_reach_and_root_cap(self):
        spheres=[((.2,-2,0),math.sqrt(4.25))]
        preferred=(.4,-.3,.2)
        shift=pose_rigid_translation(spheres,.8,preferred,minimum_y=0)
        self.assertGreaterEqual(shift[1],-1e-8)
        self.assertAlmostEqual(K.vdist(shift,spheres[0][0]),spheres[0][1],places=8)
        self.assertLessEqual(K.vlen(shift),.8)
        clipped=pose_rigid_translation(spheres,.02,preferred,minimum_y=10)
        self.assertLessEqual(K.vlen(clipped),.02+1e-9)

    def test_path_planning_avoids_the_greedy_clearance_branch_flip(self):
        rig=Library().rig('r6_classic');vertices=part_vertices(rig,'Right Leg')
        reference=[K.q_from_euler_deg([-20+40*f/30,0,0]) for f in range(31)]
        options=[clearance_options(q,vertices,-1.8) for q in reference]
        options[0]=[options[0][0]];options[-1]=[options[-1][0]]
        selected=choose_path(options,reference,30)
        greedy=[c[0] for c in options]
        peak=lambda qs:max(K.q_angle_deg(a,b) for a,b in zip(qs,qs[1:]))
        self.assertLess(peak(selected),.7*peak(greedy))
        for q in selected:self.assertGreaterEqual(min(K.qrot(q,v)[1] for v in vertices),-1.8-1e-8)
        self.assertEqual(selected[0],options[0][0]);self.assertEqual(selected[-1],options[-1][0])

    def test_public_plan_preserves_scope_cues_other_joints_and_fixed_geometry(self):
        plan=Plan(rig='r6_classic',fps=30,beats=[
            Beat('a',t=0,dur=0,joints={'Right Leg':[5,-12,2]}),
            Beat('b',t=.2,dur=0,joints={'Right Leg':[5,-12,2]}),
            Beat('c',t=.8,dur=0,joints={'Right Leg':[-20,-15,-2]},root_offset=[0,.1,-.3]),
            Beat('d',t=1,dur=0,joints={'Right Leg':[-20,-15,-2]},root_offset=[0,.1,-.3])],
            foot_locks=[FootLock('right','b','c',ground_y=0,contact_point='support',root_adjustment='pose',
                                 max_root_adjustment=.8,swing_clearance=.01)],
            markers=[MarkerSpec('c','VFX','step'),MarkerSpec('c','VFX','step')],
            gameplay_root_keys=[{'time':0,'position':[0,0,0]},{'time':1,'position':[0,0,-2]}])
        base=copy.deepcopy(plan);base.foot_locks=[]
        before_prog,before=solve(base);prog,bake=solve(plan)
        self.assertEqual(bake.joints,before.joints);self.assertEqual(len(bake.joints),6)
        self.assertEqual(prog.gameplay_root,before_prog.gameplay_root)
        self.assertEqual([(m.frame,m.name,m.value) for m in prog.markers],[(m.frame,m.name,m.value) for m in before_prog.markers])
        for j in ('Left Arm','Right Arm','Head','Torso'):self.assertEqual(bake.local_quats[j],before.local_quats[j])
        for f in (*range(6),*range(25,31)):
            self.assertEqual(bake.root_pos[f],before.root_pos[f])
            for j in bake.joints:self.assertEqual(bake.local_quats[j][f],before.local_quats[j][f])
        self.assertLess(max(K.vdist(a,b) for a,b in zip(bake.root_pos,before.root_pos)),.8+1e-9)
        rig=Library().rig(plan.rig)
        for f in range(bake.frames):
            wp,wq=world_transforms(rig,{j:bake.local_quats[j][f] for j in rig.order},bake.root_pos[f])
            self.assertAlmostEqual(K.vdist(wp['Right Leg'],bake.world_pos['Right LegTip'][f]),math.sqrt(4.25),places=8)
        self.assertTrue(any(d.get('source')=='rigid_swing' for d in bake.diagnostics))
        self.assertTrue(all(d['status']=='passed' for d in bake.diagnostics),bake.diagnostics)

    def test_invalid_pose_clearance_and_articulated_rig_are_rejected(self):
        plan=Plan(rig='r6_classic',beats=[Beat('a',t=0,dur=0),Beat('b',t=1,dur=0)],
                  foot_locks=[FootLock('left','a','b',root_adjustment='pose',swing_clearance=-1)])
        self.assertTrue(plan.validate())
        plan.foot_locks[0].swing_clearance=.01;plan.rig='r15_native'
        with self.assertRaisesRegex(ValueError,'rigid chains'):solve(plan)


if __name__=='__main__':unittest.main()
