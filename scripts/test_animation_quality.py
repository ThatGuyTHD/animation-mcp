"""Regression tests for real R6 topology, sparse curves and long sequences."""
import copy
import math
import unittest
from unittest.mock import patch
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.curves import Curve
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.schemas import Plan, Beat, RootMotionSeg, FootLock, IKDirective
from animation_mcp.roblox_export import build_anim_json, reduce_quat_keys, reduce_vec_keys
from animation_mcp.sequence_authoring import assemble
from animation_mcp.motion_studies import build_study, KINDS


def solve(plan):
    lib = Library()
    prog = compile_plan(plan, lib)
    rig = lib.rig(plan.rig)
    engine = FallbackEngine()
    engine.new_scene(rig.raw, plan.fps)
    engine.solve(prog)
    return rig, prog, engine.bake()


class AnimationQualityTests(unittest.TestCase):
    def test_pose_layer_preserves_base_timing_unmasked_joints_and_events(self):
        from animation_mcp.pose_layers import apply_pose_layer
        from animation_mcp.schemas import MarkerSpec
        base=Plan(beats=[Beat('a',t=0,dur=0,joints={'RightUpperArm':[30,0,0]}),Beat('b',t=2,dur=0)],
                  markers=[MarkerSpec('b','VFX','cleanup')])
        rig,prog,bake=solve(base)
        result=apply_pose_layer(base,prog,bake,[dict(time=0,joints={'Head':[0,0,0]}),
            dict(time=1,joints={'Head':[0,35,0]},root_offset=[0,.2,0]),
            dict(time=2,joints={'Head':[0,0,0]},root_offset=[0,0,0])],Library())
        _,_,layered=solve(result)
        self.assertEqual(bake.frames,layered.frames)
        self.assertLess(K.q_angle_deg(layered.local_quats['Head'][60],K.q_from_euler_deg([0,35,0])),.001)
        self.assertEqual(bake.local_quats['RightUpperArm'],layered.local_quats['RightUpperArm'])
        self.assertEqual(result.markers[0].at_beat,'f120')
        self.assertAlmostEqual(layered.root_pos[60][1],.2)

    def test_retarget_flat_sole_does_not_follow_sloping_toe_bone(self):
        from animation_mcp.library import RigProfile
        from animation_mcp.retarget import retarget
        lib=Library();target=lib.rig('r15_blocky')
        raw=copy.deepcopy(target.raw);raw['name']='source_sloping_toes'
        for j in ('LeftFoot','RightFoot'):raw['joints'][j]['leaf_tail']=[0,-.3,-.5]
        source=RigProfile.load(raw);lib._rigs[source.name]=source
        plan=Plan(rig=source.name,beats=[Beat('a',t=0,dur=0),Beat('b',t=.2,dur=0)])
        engine=FallbackEngine();engine.new_scene(raw,60);engine.solve(compile_plan(plan,lib))
        result=retarget(plan,engine.bake(),source,target,root_scale=1)
        for j in ('LeftFoot','RightFoot'):
            self.assertLess(K.q_angle_deg(result.beats[0].joint_quaternions[j],K.IDENTITY),.001)

    def test_retarget_different_rest_pose_recovers_standing(self):
        from animation_mcp.library import RigProfile
        from animation_mcp.retarget import retarget
        lib=Library();target=lib.rig('r15_blocky')
        raw=copy.deepcopy(target.raw);raw['name']='source_t_pose';raw['parts']={}
        for side,sign in (('Left',-1),('Right',1)):
            for suffix,distance in (('UpperArm',0),('LowerArm',.8),('Hand',1.5)):
                raw['joints'][side+suffix]['pivot']=[sign*(1.05+distance),3.85,0]
            raw['joints'][side+'Hand']['leaf_tail']=[sign*.45,0,0]
        source=RigProfile.load(raw);lib._rigs[source.name]=source
        pose={'LeftUpperArm':[0,0,90],'RightUpperArm':[0,0,-90]}
        plan=Plan(rig=source.name,beats=[Beat('a',t=0,dur=0,joints=pose),Beat('b',t=1,dur=0,joints=pose)])
        e=FallbackEngine();e.new_scene(raw,60);e.solve(compile_plan(plan,lib))
        result=retarget(plan,e.bake(),source,target,root_scale=1)
        for j,q in result.beats[0].joint_quaternions.items():
            self.assertLess(K.q_angle_deg(q,K.IDENTITY),.001,j)

    def test_r6_composer_adapts_real_topology(self):
        from animation_mcp.composer import compose_move
        lib=Library()
        plan,warnings=compose_move(lib,'r6_jab','m1_combo',['jab_r'],rig='r6_classic')
        prog=compile_plan(plan,lib)
        self.assertTrue(warnings)
        self.assertEqual({k.joint for k in prog.fk_keys},set(lib.rig('r6_classic').joints))
        self.assertTrue(any(m.name=='Hit' for m in prog.markers))

    def test_condition_loop_preserves_interior_and_cues(self):
        from animation_mcp.loop_conditioning import condition
        from animation_mcp.schemas import MarkerSpec
        plan=Plan(loop=True,beats=[Beat('a',t=0,dur=0,joints={'Head':[0,0,0]}),
            Beat('b',t=.15,dur=0,joints={'Head':[0,35,0]},ease='linear'),
            Beat('c',t=.7,dur=0,joints={'Head':[0,-20,0]},ease='linear'),
            Beat('d',t=1,dur=0,joints={'Head':[0,0,0]},ease='linear')],markers=[MarkerSpec('b','Cue','turn')])
        rig,prog,bake=solve(plan)
        result=condition(plan,prog,bake,.15)
        _,_,smoothed=solve(result)
        for j in bake.joints:
            for f in range(10,50):self.assertLess(K.q_angle_deg(bake.local_quats[j][f],smoothed.local_quats[j][f]),.001)
        from animation_mcp.curves import log_rotation
        def seam(qs):
            a=log_rotation(K.qmul(K.qconj(qs[0]),qs[1]));b=log_rotation(K.qmul(K.qconj(qs[-2]),qs[-1]))
            return K.vdist(a,b)
        self.assertLess(seam(smoothed.local_quats['Head']),seam(bake.local_quats['Head'])/3)
        self.assertEqual(result.markers[0].at_beat,'f9')

    def test_r6_has_only_six_real_joints_and_native_bases(self):
        rig, prog, bake = solve(Plan(rig="r6_classic", beats=[Beat("a", dur=0), Beat("b", t=1, dur=0, joints={"Right Arm": [90, 0, 0]})]))
        self.assertEqual(set(rig.joints), {"Torso", "Head", "Left Arm", "Right Arm", "Left Leg", "Right Leg"})
        self.assertTrue(all(len(c["joints"]) == 1 for c in rig.chains.values()))
        data = build_anim_json(bake, prog, Plan(rig="r6_classic"), rig)
        q = data["keys"]["Right Arm"][-1]["q"]
        basis = rig.joints["Right Arm"]["basis_quaternion"]
        restored = K.qmul(K.qmul(basis, q), K.qconj(basis))
        self.assertLess(K.q_angle_deg(restored, K.q_from_euler_deg([90, 0, 0])), .001)
        self.assertEqual(data["pose_container"], "HumanoidRootPart")
        self.assertEqual(data["hierarchy"]["Right Arm"], "Torso")
        self.assertIn("Right ArmTip", bake.world_pos)

    def test_r6_reachable_contact_and_fixed_limb_length(self):
        plan = Plan(rig="r6_classic", beats=[Beat("a", dur=0), Beat("b", t=.2, dur=0)])
        plan.constraints = [dict(id="grip", kind="position", chain="arm_r", from_beat="a", to_beat="b", offset=[1.5, 3.5, -1.5])]
        rig, _, bake = solve(plan)
        self.assertEqual(bake.diagnostics[0]["status"], "passed")
        for f in range(bake.frames):
            self.assertAlmostEqual(K.vdist(bake.world_pos["Right Arm"][f], bake.world_pos["Right ArmTip"][f]), math.sqrt(2.5))

    def test_r6_unreachable_target_reports_error_without_stretch(self):
        plan = Plan(rig="r6_classic", beats=[Beat("a", dur=0), Beat("b", t=.1, dur=0)])
        plan.constraints = [dict(id="too_far", kind="position", chain="arm_r", from_beat="a", to_beat="b", offset=[1, 3.5, -10])]
        _, _, bake = solve(plan)
        self.assertEqual(bake.diagnostics[0]["status"], "failed")
        self.assertGreater(bake.diagnostics[0]["unreachable_frames_count"], 0)
        self.assertLess(K.vdist(bake.world_pos["Right Arm"][0], bake.world_pos["Right ArmTip"][0]), 2)

    def test_r6_rest_foot_lock(self):
        plan = Plan(rig="r6_classic", beats=[Beat("a", dur=0), Beat("b", t=.2, dur=0)])
        plan.foot_locks = [FootLock("left", "a", "b"), FootLock("right", "a", "b")]
        _, _, bake = solve(plan)
        self.assertTrue(all(d["status"] == "passed" for d in bake.diagnostics))
        self.assertAlmostEqual(bake.world_pos["Left LegTip"][0][1], 0)

    def test_sparse_late_channel_starts_at_rest(self):
        _, _, b = solve(Plan(beats=[Beat("head", dur=0, joints={"Head": [0,20,0]}), Beat("arm", t=1, dur=0, joints={"RightUpperArm": [90,0,0]})]))
        self.assertLess(K.q_angle_deg(b.local_quats["RightUpperArm"][0], K.IDENTITY), 1e-6)
        self.assertGreater(K.q_angle_deg(b.local_quats["RightUpperArm"][30], K.IDENTITY), 20)

    def test_unrelated_joint_does_not_insert_root_hold(self):
        _, _, b = solve(Plan(beats=[Beat("a", dur=0, root_offset=[0,0,0]), Beat("head", t=.5, dur=0, joints={"Head": [0,30,0]}), Beat("b", t=1, dur=0, root_offset=[2,0,0], ease="linear")]))
        self.assertAlmostEqual(b.root_pos[30][0], 1)

    def test_no_added_tail_frames(self):
        _, p, b = solve(Plan(loop=True, beats=[Beat("a", dur=0), Beat("b", t=1, dur=0)]))
        self.assertEqual(p.frames, 61)
        self.assertEqual((b.frames - 1)/b.fps, 1)

    def test_spline_moves_through_interior_key(self):
        q = lambda d: K.q_from_euler_deg([d, 0, 0])
        c = Curve([(0,q(0),"spline",0),(30,q(30),"spline",0),(90,q(90),"spline",0)], rotation=True)
        left = K.q_angle_deg(c.sample(29.99), c.sample(30))/.01
        right = K.q_angle_deg(c.sample(30), c.sample(30.01))/.01
        self.assertGreater(left, .9)
        self.assertAlmostEqual(left, right, places=3)

    def test_spline_loop_velocity_and_hemisphere(self):
        q = lambda d: K.q_from_euler_deg([d, 0, 0])
        keys=[(0,q(0),"spline",0),(15,q(30),"spline",0),(30,q(0),"spline",0),(45,q(-30),"spline",0),(60,tuple(-v for v in q(0)),"spline",0)]
        c=Curve(keys,rotation=True,loop=True)
        d0=K.euler_deg_from_q(c.sample(.01))[0]/.01
        d1=-K.euler_deg_from_q(c.sample(59.99))[0]/.01
        self.assertGreater(d0,1.9)
        self.assertAlmostEqual(d0,d1,places=4)

    def test_spline_hold_stays_still(self):
        c=Curve([(0,(0,0,0),"spline",0),(20,(2,0,0),"spline",0),(40,(2,0,0),"linear",0),(60,(3,0,0),"spline",0)])
        self.assertEqual(c.sample(30),(2,0,0))
        self.assertLess(c.sample(40.01)[0]-2,1e-5)

    def test_long_static_reduction_is_one_scan(self):
        with patch("animation_mcp.roblox_export.K.q_angle_deg", wraps=K.q_angle_deg) as distance:
            self.assertEqual(reduce_quat_keys([K.IDENTITY]*10000),[0,9999])
            self.assertEqual(distance.call_count,9998)

    def test_reduction_reconstruction_bound(self):
        values=[(math.sin(i*.031),i*.003,0) for i in range(600)]
        kept=reduce_vec_keys(values,.003)
        for a,b in zip(kept,kept[1:]):
            for i in range(a,b+1):
                self.assertLessEqual(K.vdist(K.vlerp(values[a],values[b],(i-a)/(b-a)),values[i]),.003+1e-12)

    def test_gameplay_root_accumulates_and_matches_visual(self):
        plan=Plan(beats=[Beat("a",dur=0),Beat("b",t=.5,dur=0),Beat("c",t=1,dur=0),Beat("d",t=1.5,dur=0)])
        plan.root_motion=[RootMotionSeg("step","a","b",(1,0,0),"linear"),RootMotionSeg("step","b","c",(0,0,-2),"linear")]
        _,p,b=solve(plan)
        self.assertEqual(len(p.gameplay_root),b.frames)
        for (f,pos),visual in zip(p.gameplay_root,b.root_pos):
            self.assertLess(K.vdist(pos,visual),1e-9)
        self.assertEqual(p.gameplay_root[-1][1],(1,0,-2))

    def test_budget_rejected_before_dense_allocation(self):
        plan=Plan(beats=[Beat("a",dur=0),Beat("b",t=100000000,dur=0)])
        plan.root_motion=[RootMotionSeg("dash","a","b",(0,0,-20))]
        with self.assertRaisesRegex(ValueError,"resource budget"):
            compile_plan(plan,Library())

    def test_sequence_repeats_keep_events_and_cumulative_root(self):
        p=Plan(rig="r6_classic",beats=[Beat("a",dur=0),Beat("b",t=1,dur=0,joints={"Head":[0,0,0]})])
        from animation_mcp.schemas import MarkerSpec
        p.markers=[MarkerSpec("b","VFX","pulse")]
        p.root_motion=[RootMotionSeg("step","a","b",(0,0,-2),"linear")]
        out=assemble("long",[dict(plan=p.to_dict(),repeat=3,transition=0)],Library(),"r6_classic",60)
        _,prog,bake=solve(out)
        self.assertEqual(prog.frames,181)
        self.assertEqual([m.frame for m in prog.markers],[60,120,180])
        self.assertEqual(bake.root_pos[-1],(0,0,-6))
        self.assertEqual(prog.gameplay_root[-1][1],(0,0,-6))
        self.assertEqual(out.metadata["composition"][0]["repeat"],3)

    def test_sequence_transition_uses_shortest_rotation(self):
        p=Plan(rig="r6_classic",beats=[Beat("a",dur=0,joints={"Head":[0,170,0]}),Beat("b",t=1,dur=0,joints={"Head":[0,170,0]})])
        q=copy.deepcopy(p)
        for beat in q.beats: beat.joints["Head"]=[0,-170,0]
        out=assemble("crossfade",[dict(plan=p.to_dict()),dict(plan=q.to_dict(),transition=.2)],Library(),"r6_classic",60)
        _,_,b=solve(out)
        self.assertLess(K.q_angle_deg(b.local_quats["Head"][54],K.q_from_euler_deg([0,180,0])),.001)

    def test_studies_compile_for_both_rigs(self):
        lib=Library()
        for rig_name in ("r6_classic","r15_blocky"):
            for kind in KINDS:
                with self.subTest(rig=rig_name,kind=kind):
                    plan=build_study(kind,lib.rig(rig_name))
                    prog=compile_plan(plan,lib)
                    self.assertGreater(prog.frames,30)
                    self.assertFalse(plan.validate())

    def test_review_catches_missing_world_samples(self):
        from animation_mcp.mechanical_review import review
        plan=Plan(beats=[Beat("a",dur=0),Beat("b",t=.1,dur=0)])
        rig,prog,bake=solve(plan)
        del bake.world_pos[rig.root_joint]
        self.assertEqual(review(bake,prog,plan,rig)["mechanical_status"],"failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
