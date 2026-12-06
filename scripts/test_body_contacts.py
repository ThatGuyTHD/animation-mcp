"""Whole-body scene contacts remain bounded, editable and compatible with limb IK."""
import copy
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import interpolated_contact_errors
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.schemas import Beat, FootLock, MarkerSpec, Plan


class BodyContactTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library()

    def solve(self,plan):
        rig=self.lib.rig(plan.rig);prog=compile_plan(plan,self.lib)
        engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
        return rig,prog,engine.bake()

    def plan(self,rig='r15_native'):
        root=self.lib.rig(rig).root_joint
        return Plan(rig=rig,fps=60,beats=[Beat('a',t=0,dur=0),Beat('b',t=.25,dur=0),
            Beat('c',t=.75,dur=0),Beat('z',t=1,dur=0)],constraints=[dict(id='support',kind='root_position',
            joint=root,from_beat='a',to_beat='z',fade_in=.25,fade_out=.25,
            offset=K.vadd(self.lib.rig(rig).pivot(root),(.1,-.2,.1)),max_root_adjustment=.4)],
            markers=[MarkerSpec('b','VFX','pulse'),MarkerSpec('b','VFX','pulse')])

    def test_r6_and_r15_body_translation_preserves_pose_lengths_and_cues(self):
        for rn in ('r6_classic','r15_native'):
            with self.subTest(rig=rn):
                plan=self.plan(rn);rig,prog,bake=self.solve(plan)
                self.assertLess(bake.diagnostics[0]['max_error'],1e-8)
                self.assertEqual(len(prog.markers),2)
                self.assertLess(K.vlen(bake.root_pos[0]),1e-12)
                self.assertLess(K.vlen(bake.root_pos[-1]),1e-12)
                self.assertLess(max(K.q_angle_deg(q,K.IDENTITY) for row in bake.local_quats.values() for q in row),1e-8)
                for j in rig.order:
                    parent=rig.parent(j)
                    if parent:
                        rest=K.vdist(rig.pivot(j),rig.pivot(parent))
                        self.assertLess(max(abs(K.vdist(a,b)-rest) for a,b in zip(bake.world_pos[j],bake.world_pos[parent])),1e-8)
                self.assertLess(interpolated_contact_errors(rig,prog,bake)[0]['max_error'],1e-8)

    def test_cap_applies_to_total_xyz_and_conflicts_remain_visible(self):
        plan=self.plan();plan.constraints[0].update(offset=[20,20,20],fade_in=0,fade_out=0,max_root_adjustment=.3)
        rig,prog,bake=self.solve(plan)
        self.assertLessEqual(max(map(K.vlen,bake.root_pos)),.3+1e-9)
        self.assertEqual(bake.diagnostics[0]['status'],'failed')
        other=copy.deepcopy(plan.constraints[0]);other.update(id='higher',priority=1,offset=[-20,-20,-20],max_root_adjustment=2)
        plan.constraints.append(other);_,_,bake=self.solve(plan)
        self.assertLessEqual(max(map(K.vlen,bake.root_pos)),.3+1e-9)
        self.assertTrue(all(d['status']=='failed' for d in bake.diagnostics))

    def test_world_object_motion_and_rotated_offsets_are_followed(self):
        plan=self.plan();root=self.lib.rig(plan.rig).root_joint
        pivot=self.lib.rig(plan.rig).pivot(root)
        plan.objects={'platform':{'keys':[dict(time=0,position=pivot,quaternion=K.q_from_euler_deg([0,90,0])),
                                         dict(time=1,position=K.vadd(pivot,(0,.1,.1)),quaternion=K.q_from_euler_deg([0,90,0]))]}}
        plan.constraints[0].update(target_object='platform',offset=[.1,0,0],effector_offset=[0,.05,0],fade_in=0,fade_out=0)
        rig,prog,bake=self.solve(plan)
        self.assertLess(bake.diagnostics[0]['max_error'],1e-8)
        self.assertLess(K.vdist(bake.root_pos[-1],(0,.05,0)),1e-8)
        self.assertLess(interpolated_contact_errors(rig,prog,bake)[0]['max_error'],1e-8)

    def test_root_contact_and_planted_r15_feet_are_solved_together(self):
        plan=self.plan();plan.constraints[0].update(offset=[0,1.95,0],fade_out=0)
        plan.foot_locks=[FootLock(side,'a','z',root_adjustment='none') for side in ('left','right')]
        rig,prog,bake=self.solve(plan)
        self.assertTrue(all(d['status']=='passed' for d in bake.diagnostics),bake.diagnostics)
        self.assertLess(max(d['max_error'] for d in bake.diagnostics),1e-6)
        self.assertGreater(max(K.q_angle_deg(q,K.IDENTITY) for q in bake.local_quats['LeftLowerLeg']),5)

    def test_transition_residuals_do_not_masquerade_as_full_contact(self):
        plan=self.plan();plan.constraints[0].update(fade_in=2,fade_out=2)
        _,_,bake=self.solve(plan)
        self.assertEqual(bake.diagnostics[0]['status'],'transition_only')
        self.assertEqual(bake.diagnostics[0]['full_strength_frames'],0)
        self.assertGreater(bake.diagnostics[0]['max_transition_target_distance'],0)

    def test_disabled_contacts_do_not_limit_or_undo_active_contacts(self):
        plan=self.plan();rig,prog,baseline=self.solve(plan)
        disabled=copy.deepcopy(plan.constraints[0])
        disabled.update(id='disabled',weight=0,max_root_adjustment=0,priority=10,offset=[50,50,50])
        plan.constraints.append(disabled)
        _,prog,bake=self.solve(plan)
        self.assertEqual(bake.root_pos,baseline.root_pos)
        self.assertEqual(next(d for d in bake.diagnostics if d['id']=='disabled')['status'],'disabled')
        self.assertEqual(len(interpolated_contact_errors(rig,prog,bake)),1)

    def test_separate_root_fitting_contributions_are_reported(self):
        plan=self.plan();plan.constraints[0].update(offset=[0,1.95,0],fade_out=0,priority=-10)
        plan.foot_locks=[FootLock(side,'a','z',root_adjustment='vertical',max_root_adjustment=.01) for side in ('left','right')]
        _,_,bake=self.solve(plan)
        for report in bake.diagnostics:
            if report.get('source')=='foot_lock':
                self.assertLessEqual(report['max_support_root_adjustment'],.01)
                self.assertGreater(report['max_body_root_adjustment'],.2)
                self.assertAlmostEqual(report['max_root_adjustment'],
                    report['max_body_root_adjustment']+report['max_support_root_adjustment'])

    def test_invalid_references_and_self_attached_targets_reject_at_compile(self):
        changes=[dict(joint='missing'),dict(target_joint='Head'),dict(target_object='absent'),
                 dict(quaternion=[0,0,0,1]),dict(max_root_adjustment=-1),dict(max_root_adjustment=float('nan'))]
        for change in changes:
            plan=self.plan();plan.constraints[0].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):compile_plan(plan,self.lib)
        plan=self.plan();plan.objects={'self':dict(parent_joint='Head')};plan.constraints[0]['target_object']='self'
        with self.assertRaisesRegex(ValueError,'external world target'):compile_plan(plan,self.lib)
        plan=self.plan();plan.constraints=[dict(kind='position',id='bad',chain='unknown',from_beat='a',to_beat='z')]
        with self.assertRaisesRegex(ValueError,'unknown chain'):compile_plan(plan,self.lib)

    def test_two_bone_boundaries_do_not_shorten_reachable_limbs(self):
        for l1,l2,distance in ((1,1,2),(.9,1.1,.2),(1,1,0),(1,1,1e-8)):
            with self.subTest(lengths=(l1,l2),distance=distance):
                a,b,mid=K.two_bone_ik((0,0,0),(0,-distance,0),l1,l2,(0,0,-1),
                    orientation_hint_world=(1,0,0))
                endpoint=K.vadd(K.qrot(a,(0,-l1,0)),K.qrot(b,(0,-l2,0)))
                self.assertLess(K.vdist(endpoint,(0,-distance,0)),1e-7)
                self.assertLess(abs(K.vlen(mid)-l1),1e-9)
                self.assertGreater(K.vdot(K.qrot(a,(1,0,0)),(1,0,0)),.99)


if __name__=='__main__':unittest.main(verbosity=2)
