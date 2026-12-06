"""Pose by intent: body controls solve to exact, anatomical joint rotations."""

import unittest

from animation_mcp import kinematics as K
from animation_mcp.body_pose import anatomy, body_reference, solve_body, validate_body, toe_offset, _sole
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Beat, MarkerSpec, Plan

LIB = Library()


def tip(rig, key, pos, rot):
    limb = anatomy(rig).limbs[key]
    if limb.rigid:
        return K.vadd(pos[limb.joints[0]], K.qrot(rot[limb.joints[0]], tuple(rig.chains[limb.chain]["effector_offset"])))
    return K.vadd(pos[limb.effector], K.qrot(rot[limb.effector], rig.leaf_tail(limb.effector)))


def solved(rig, spec, base=None, root=(0, 0, 0), state=None):
    result = solve_body(rig, spec, base or {}, root, state, "test")
    pos, rot = world_transforms(rig, result.quats, result.root_offset or root)
    return result, pos, rot


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


class HandTargets(unittest.TestCase):
    def test_r15_hand_reaches_target_with_pure_hinge_elbow(self):
        rig = LIB.rig("r15_native")
        for target in ([0.6, 4.0, -1.7], [0.0, 4.3, -1.3], [0.3, 4.9, -0.8], [0.9, 2.9, 0.4]):
            for elbow in ("natural", "down", "out"):
                result, pos, rot = solved(rig, {"right_hand": {"at": target, "elbow": elbow}})
                self.assertEqual(result.report[0]["status"], "reached")
                self.assertLess(K.vdist(tip(rig, "right_hand", pos, rot), tuple(target)), 1e-6)
                euler = K.euler_deg_from_q(result.quats["RightLowerArm"])
                self.assertAlmostEqual(euler[1], 0, places=4)  # elbow only bends about its hinge
                self.assertAlmostEqual(euler[2], 0, places=4)
                self.assertGreaterEqual(euler[0], -1e-6)  # never hyperextends

    def test_rest_targets_give_the_rest_pose(self):
        for name, tolerance in (("r6_classic", 1e-6), ("r15_native", 3.0)):
            rig = LIB.rig(name)
            pos, rot = world_transforms(rig, {}, (0, 0, 0))
            ground = rig.raw.get("ground_y", 0)
            spec = {k: {"at": list(K.vsub(tip(rig, k, pos, rot), (0, ground, 0)))} for k in ("right_hand", "left_hand")}
            spec["feet"] = "planted"
            result = solve_body(rig, spec, {}, (0, 0, 0), None, "rest")
            worst = max(K.q_angle_deg(q, K.IDENTITY) for q in result.quats.values())
            self.assertLess(worst, tolerance, name)

    def test_unreachable_targets_are_reported_not_stretched(self):
        rig = LIB.rig("r15_native")
        result, pos, rot = solved(rig, {"right_hand": {"at": [0.5, 4.0, -6.0]}})
        report = result.report[0]
        self.assertEqual(report["status"], "out_of_reach")
        self.assertGreater(report["error"], 3)
        reach = K.vdist(tip(rig, "right_hand", pos, rot), pos["RightUpperArm"])
        self.assertLessEqual(reach, body_reference(rig)["arm_length"] + 1e-3)

    def test_rigid_r6_arm_aims_and_reports_fixed_length(self):
        rig = LIB.rig("r6_classic")
        result, pos, rot = solved(rig, {"left_hand": {"at": [-0.5, 3.8, -3.0]}})
        self.assertEqual(result.report[0]["status"], "aimed")
        shoulder = pos["Left Arm"]
        direction = K.vnorm(K.vsub(tip(rig, "left_hand", pos, rot), shoulder))
        wanted = K.vnorm(K.vsub((-0.5, 3.8, -3.0), shoulder))
        self.assertGreater(K.vdot(direction, wanted), 0.99999)

    def test_direction_reach_is_relative_to_the_chest(self):
        rig = LIB.rig("r15_native")
        result, pos, rot = solved(rig, {"spine": {"turn": 30}, "right_hand": {"direction": [0, 0, -1], "reach": 1.0}})
        hand = tip(rig, "right_hand", pos, rot)
        chest_forward = K.qrot(rot["UpperTorso"], (0, 0, -1))
        arm = K.vnorm(K.vsub(hand, pos["RightUpperArm"]))
        self.assertGreater(K.vdot(arm, chest_forward), 0.97)


class BodyAndHead(unittest.TestCase):
    def test_natural_language_signs(self):
        rig = LIB.rig("r15_native")
        _, pos, rot = solved(rig, {"pelvis": {"turn": 30}})
        self.assertGreater(K.qrot(rot["LowerTorso"], (0, 0, -1))[0], 0.45)  # turn +right
        _, pos, rot = solved(rig, {"spine": {"lean": 25}})
        self.assertLess(pos["Head"][2], -0.3)  # lean +forward
        _, pos, rot = solved(rig, {"spine": {"tilt": 20}})
        self.assertGreater(pos["Head"][0], 0.3)  # tilt +right
        _, pos, rot = solved(rig, {"head": {"nod": 30}})
        self.assertLess(K.qrot(rot["Head"], (0, 0, -1))[1], -0.4)  # nod +down

    def test_head_look_at_and_neck_range(self):
        rig = LIB.rig("r15_native")
        result, pos, rot = solved(rig, {"spine": {"turn": 20}, "head": {"look_at": [3, 6, -8]}})
        eye = K.vadd(pos["Head"], K.qrot(rot["UpperTorso"], K.vsub(tuple(rig.raw["parts"]["Head"]["center"]), rig.pivot("Head"))))
        want = K.vnorm(K.vsub((3, 6, -8), eye))
        self.assertGreater(K.vdot(K.qrot(rot["Head"], (0, 0, -1)), want), 0.9999)
        result, _, _ = solved(rig, {"head": {"look_at": [0, 4.5, 8]}})  # behind the character
        self.assertEqual(result.report[0]["status"], "limited")


class Feet(unittest.TestCase):
    def test_r15_crouch_keeps_feet_on_their_spots_and_shins_above_the_floor(self):
        from animation_mcp.body_pose import SHIN_CLEARANCE, _lowest_corner
        rig = LIB.rig("r15_native")
        for depth, lift in ((-0.3, False), (-0.7, True)):
            result, pos, rot = solved(rig, {"pelvis": {"offset": [0, depth, 0.15], "lean": 12}, "feet": "planted"})
            reports = {r["control"]: r for r in result.report}
            for key in ("right_foot", "left_foot"):
                limb = anatomy(rig).limbs[key]
                toe = K.vadd(pos[limb.effector], K.qrot(rot[limb.effector], toe_offset(rig, limb)))
                self.assertLess(K.vdist(toe, K.vadd(rig.pivot(limb.effector), toe_offset(rig, limb))), 1e-3)
                shin = _lowest_corner(rig, limb.joints[1], pos[limb.joints[1]], rot[limb.joints[1]])
                self.assertGreater(shin, -SHIN_CLEARANCE - 1e-3, (depth, key))
                flat = K.qrot(rot[limb.effector], (0, 1, 0))[1] > 0.9999
                self.assertEqual(flat, not lift, (depth, key))  # the heel lifts only in the deep crouch
                self.assertEqual("heel_lifted" in reports[key], lift)
                self.assertLess(K.euler_deg_from_q(result.quats[limb.joints[1]])[0], -20)  # knees bend

    def test_rigid_r6_lowers_by_splitting_the_stance(self):
        from animation_mcp.body_pose import _lowest_corner
        rig = LIB.rig("r6_classic")
        result, pos, rot = solved(rig, {"pelvis": {"offset": [0, -0.2, 0]}, "feet": "planted"})
        self.assertAlmostEqual(result.root_offset[1], -0.2, delta=0.015)  # as low as asked
        spots = {key: result.planted[key]["point"] for key in ("right_foot", "left_foot")}
        self.assertLess(spots["left_foot"][2], spots["right_foot"][2] - 1.5)  # front to back, left leads
        self.assertAlmostEqual(spots["left_foot"][0], -spots["right_foot"][0], places=3)  # no sideways splay
        for key in ("right_foot", "left_foot"):
            joint = anatomy(rig).limbs[key].joints[0]
            # Each straight leg rests on its block's lowest corner, on the floor.
            self.assertAlmostEqual(_lowest_corner(rig, joint, pos[joint], rot[joint]), 0.0, delta=2e-3)
        self.assertTrue(any(r["control"] == "feet" and r.get("stance") and r.get("r6") for r in result.report))
        # Deeper than a 50 degree lunge allows: as low as it goes, and said so.
        deep, _, _ = solved(rig, {"pelvis": {"offset": [0, -0.6, 0]}, "feet": "planted"})
        feet = next(r for r in deep.report if r["control"] == "feet")
        self.assertIn("lunge is as low as straight legs go", feet["note"])
        self.assertLess(deep.root_offset[1], -0.25)
        width = feet["stance"]
        self.assertLess(width, 3.6)  # a lunge, not the splits
        # Rising again draws the feet back under the body.
        up, _, _ = solved(rig, {"pelvis": {"offset": [0, 0, 0]}}, state=result.state)
        for key in ("right_foot", "left_foot"):
            self.assertLess(abs(up.planted[key]["point"][2]), 0.05)

    def test_heel_up_pivots_on_the_toe(self):
        rig = LIB.rig("r15_native")
        crouch = {"offset": [0, -0.25, 0]}
        flat, _, _ = solved(rig, {"pelvis": crouch, "right_foot": {"at": [0.6, 0, 0.5]}})
        self.assertIn("right_foot", flat.planted)
        rolled, pos, rot = solved(rig, {"pelvis": crouch, "right_foot": {"planted": True, "heel_up": 35}},
                                  state=flat.state)
        limb = anatomy(rig).limbs["right_foot"]
        toe = K.vadd(pos["RightFoot"], K.qrot(rot["RightFoot"], toe_offset(rig, limb)))
        self.assertLess(K.vdist(toe, flat.planted["right_foot"]["toe"]), 1e-4)
        self.assertGreater(pos["RightFoot"][1], 0.4)  # the heel and ankle rise


class Validation(unittest.TestCase):
    def test_structural_errors(self):
        self.assertTrue(validate_body({"left_eye": {}}))
        self.assertTrue(validate_body({"right_hand": {"at": [0, 1, 0], "planted": True}}))
        self.assertTrue(validate_body({"right_hand": {"direction": [0, 0, -1], "reach": 1.5}}))
        self.assertTrue(validate_body({"right_hand": {"at": [0, 1, 0], "from": "elbow"}}))
        self.assertTrue(validate_body({"right_foot": {"heel_up": 120}}))
        self.assertEqual(validate_body({"right_hand": {"at": [0, 4, -1], "elbow": "out"}, "feet": "planted"}), [])

    def test_explicit_joint_and_body_control_conflict(self):
        plan = Plan(name="clash", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, joints={"RightLowerArm": [10, 0, 0]}, body={"right_hand": {"at": [0.5, 4, -1]}})])
        with self.assertRaisesRegex(ValueError, "both explicitly and by body controls"):
            compile_plan(plan, LIB)

    def test_missing_limb_is_explained(self):
        rig = dict(name="arm_only", root_joint="Base", joints={"Base": {"parent": None, "pivot": [0, 0, 0]}})
        LIB._rigs["arm_only"] = RigProfile.load(rig)
        plan = Plan(name="missing", rig="arm_only", beats=[Beat(id="a", t=0, dur=0, body={"right_hand": {"at": [0, 1, 0]}})])
        with self.assertRaisesRegex(ValueError, "no right_hand chain"):
            compile_plan(plan, LIB)


class PlannedMotion(unittest.TestCase):
    def stance_plan(self, rig):
        guard = {"pelvis": {"offset": [0, -0.25, 0], "turn": -15},
                 "right_hand": {"at": [0.35, -0.05, -0.7], "from": "chest"},
                 "left_hand": {"at": [-0.3, 0.05, -0.85], "from": "chest"},
                 "left_foot": {"at": [-0.5, 0, -0.5]}, "right_foot": {"at": [0.55, 0, 0.5], "turn": 25}}
        strike = {"pelvis": {"offset": [0, -0.3, -0.1], "turn": 15}, "spine": {"turn": 15},
                  "left_hand": {"at": [-0.1, 4.0, -1.6]}}
        return Plan(name="stance", rig=rig, fps=60, beats=[
            Beat(id="guard", t=0, dur=0, ease="spline", body=guard),
            Beat(id="strike", t=0.2, dur=0, ease="cubic_in", body=strike),
            Beat(id="back", t=0.5, dur=0, ease="spline", body=dict(guard, left_foot={"planted": True},
                                                                   right_foot={"planted": True}))],
            markers=[MarkerSpec("strike", "Hit", "1")])

    def test_planted_feet_are_auto_locked_and_do_not_slide(self):
        prog, b = bake(self.stance_plan("r15_native"))
        self.assertEqual(sorted(l.chain for l in prog.locks), ["leg_l", "leg_r"])
        self.assertTrue(all(l.start == 0 and l.end == prog.frames - 1 for l in prog.locks))
        rig = LIB.rig("r15_native")
        for joint, offset in (("LeftFoot", _sole(rig, anatomy(rig).limbs["left_foot"])),):
            points = []
            for f in range(b.frames):
                pose = {j: b.local_quats[j][f] for j in b.joints}
                pos, rot = world_transforms(rig, pose, b.root_pos[f])
                points.append(K.vadd(pos[joint], K.qrot(rot[joint], offset)))
            self.assertLess(max(K.vdist(p, points[0]) for p in points), 0.02)
        strike = prog.beat_frames["strike"]
        self.assertLess(K.vdist(b.world_pos["LeftHandTip"][strike], (-0.1, 4.0, -1.6)), 0.01)

    def test_the_same_body_plan_solves_on_r6_and_r15(self):
        for rig in ("r6_classic", "r15_native", "r15_blocky"):
            prog, b = bake(self.stance_plan(rig))
            self.assertEqual(b.frames, 31, rig)
            self.assertTrue(prog.body, rig)

    def test_body_reference_lists_landmarks(self):
        ref = body_reference(LIB.rig("r15_native"))
        for key in ("pelvis", "chest", "head", "right_shoulder", "left_foot_rest", "arm_length", "leg_length"):
            self.assertIn(key, ref)
        self.assertAlmostEqual(ref["right_foot_rest"][1], 0.0, places=3)


if __name__ == "__main__":
    unittest.main()
