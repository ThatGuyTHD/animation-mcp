"""Regressions from the independent review of pose-by-intent, polish and craft notes."""

import asyncio
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.body_pose import anatomy, solve_body, toe_offset, _sole
from animation_mcp.compiler import compile_plan
from animation_mcp.craft import craft_review
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Beat, Plan

LIB = Library()


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def flexion(q, axis=(1.0, 0.0, 0.0)):
    import math
    return math.degrees(2 * math.atan2(K.vdot(q[:3], axis), q[3]))


GUARD = {"left_hand": {"at": [-0.3, 0.3, -1.05], "from": "chest"},
         "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest"}, "feet": "planted"}


class Interpolation(unittest.TestCase):
    def test_spline_never_bends_an_elbow_backward(self):
        plan = Plan(name="h", rig="r15_native", beats=[
            Beat(id="g", t=0, dur=0, ease="spline", body=GUARD),
            Beat(id="l", t=0.1, dur=0, ease="spline", body=dict(GUARD, pelvis={"turn": 10})),
            Beat(id="j", t=0.2, dur=0, ease="cubic_in", body={"left_hand": {"at": [-0.1, 4.2, -2.6]}}),
            Beat(id="r", t=0.55, dur=0, ease="spline", body=GUARD)])
        _, b = bake(plan)
        self.assertGreater(min(flexion(q) for q in b.local_quats["LeftLowerArm"]), -0.5)

    def test_unmentioned_controls_hold_instead_of_bleeding(self):
        plan = Plan(name="hold", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body=GUARD), Beat(id="b", t=0.6, dur=0, body=GUARD),
            Beat(id="c", t=1.2, dur=0, body={"head": {"turn": 60}})])
        prog, b = bake(plan)
        fa, fb = prog.beat_frames["a"], prog.beat_frames["b"]
        for j in b.joints:
            for f in range(fa, fb + 1):
                self.assertLess(K.q_angle_deg(b.local_quats[j][f], b.local_quats[j][fa]), 0.05, (j, f))

    def test_r6_spine_does_not_compound(self):
        plan = Plan(name="lean", rig="r6_classic", beats=[
            Beat(id=f"b{i}", t=0.3 * i, dur=0, body={"spine": {"lean": 15}}) for i in range(3)])
        prog, b = bake(plan)
        for i in range(3):
            q = b.local_quats["Torso"][prog.beat_frames[f"b{i}"]]
            self.assertAlmostEqual(K.q_angle_deg(q, K.IDENTITY), 15.0, places=3)


class Plants(unittest.TestCase):
    def test_a_keyed_kick_ends_the_automatic_plant(self):
        kick = Beat(id="kick", t=0.4, dur=0, joints={"RightUpperLeg": [80, 0, 0], "RightLowerLeg": [-20, 0, 0]})
        plan = Plan(name="kick", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"feet": "planted"}), kick,
            Beat(id="c", t=0.8, dur=0, body={"feet": "planted"})])
        prog, b = bake(plan)
        self.assertFalse(any(l.chain == "leg_r" and l.start <= prog.beat_frames["kick"] <= l.end for l in prog.locks))
        self.assertGreater(b.world_pos["RightFoot"][prog.beat_frames["kick"]][1], 1.0)

    def test_a_root_jump_ends_the_plant_and_does_not_fail(self):
        plan = Plan(name="jump", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"feet": "planted"}),
            Beat(id="up", t=0.4, dur=0, root_offset=[0, 1.5, 0]),
            Beat(id="c", t=0.8, dur=0, body={"pelvis": {"offset": [0, 0, 0]}, "feet": "planted"})])
        from animation_mcp.critique import critique
        prog, b = bake(plan)
        self.assertEqual(critique(b, prog, plan, LIB.rig("r15_native"))["fails"], 0)

    def test_heel_up_with_at_keeps_the_footprint_meaning(self):
        rig = LIB.rig("r15_native")
        limb = anatomy(rig).limbs["right_foot"]
        flat = solve_body(rig, {"pelvis": {"offset": [0, -0.2, 0]}, "right_foot": {"at": [0.5, 0, 0]}}, {}, (0, 0, 0))
        rolled = solve_body(rig, {"pelvis": {"offset": [0, -0.2, 0]}, "right_foot": {"at": [0.5, 0, 0], "heel_up": 25}},
                            {}, (0, 0, 0))
        self.assertLess(K.vdist(flat.planted["right_foot"]["toe"], rolled.planted["right_foot"]["toe"]), 1e-3)
        pos, rot = world_transforms(rig, rolled.quats, rolled.root_offset)
        toe = K.vadd(pos["RightFoot"], K.qrot(rot["RightFoot"], toe_offset(rig, limb)))
        self.assertAlmostEqual(toe[1], 0.0, places=3)

    def test_a_too_deep_crouch_does_not_bury_later_plants(self):
        plan = Plan(name="deep", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"pelvis": {"offset": [0, -1.6, 0]}, "feet": "planted"}),
            Beat(id="b", t=0.5, dur=0, body={"pelvis": {"offset": [0, -0.3, 0]}})])
        prog, b = bake(plan)
        rig = LIB.rig("r15_native")
        limb = anatomy(rig).limbs["right_foot"]
        f = prog.beat_frames["b"]
        pose = {j: b.local_quats[j][f] for j in b.joints}
        pos, rot = world_transforms(rig, pose, b.root_pos[f])
        sole = K.vadd(pos["RightFoot"], K.qrot(rot["RightFoot"], _sole(rig, limb)))
        self.assertAlmostEqual(sole[1], 0.0, places=2)


def custom_humanoid(with_parts=False):
    j = lambda parent, pivot, tail=None: dict(parent=parent, pivot=pivot, **({"leaf_tail": tail} if tail else {}))
    joints = {
        "Root": j(None, [0, 0, 0]), "Hips": j("Root", [0, 2, 0]), "Chest": j("Hips", [0, 2.6, 0]),
        "Head": j("Chest", [0, 3.9, 0], [0, 0.8, 0]),
        "UpperArm.R": j("Chest", [0.8, 3.6, 0]), "LowerArm.R": j("UpperArm.R", [0.8, 2.8, 0]),
        "Hand.R": j("LowerArm.R", [0.8, 2.0, 0], [0, -0.3, 0]),
        "UpperArm.L": j("Chest", [-0.8, 3.6, 0]), "LowerArm.L": j("UpperArm.L", [-0.8, 2.8, 0]),
        "Hand.L": j("LowerArm.L", [-0.8, 2.0, 0], [0, -0.3, 0]),
        "Thigh.R": j("Hips", [0.4, 2, 0]), "Shin.R": j("Thigh.R", [0.4, 1.1, 0]), "Foot.R": j("Shin.R", [0.4, 0.2, 0], [0, -0.2, -0.3]),
        "Thigh.L": j("Hips", [-0.4, 2, 0]), "Shin.L": j("Thigh.L", [-0.4, 1.1, 0]), "Foot.L": j("Shin.L", [-0.4, 0.2, 0], [0, -0.2, -0.3]),
    }
    chains = {"arm_r": dict(joints=["UpperArm.R", "LowerArm.R"], effector="Hand.R"),
              "arm_l": dict(joints=["UpperArm.L", "LowerArm.L"], effector="Hand.L"),
              "leg_r": dict(joints=["Thigh.R", "Shin.R"], effector="Foot.R"),
              "leg_l": dict(joints=["Thigh.L", "Shin.L"], effector="Foot.L")}
    raw = dict(name="custom_humanoid", root_joint="Root", joints=joints, chains=chains, ground_y=0,
               effector_chain={"right_hand": "arm_r", "left_hand": "arm_l", "right_foot": "leg_r", "left_foot": "leg_l"})
    return RigProfile.load(raw)


class CustomRigs(unittest.TestCase):
    def test_the_hips_are_the_pelvis_when_a_root_sits_on_the_floor(self):
        rig = custom_humanoid()
        a = anatomy(rig)
        self.assertEqual((a.pelvis, a.chest, a.spine), ("Hips", "Chest", ("Chest",)))
        result = solve_body(rig, {"pelvis": {"lean": 30}}, {}, (0, 0, 0))
        self.assertIn("Hips", result.quats)
        self.assertNotIn("Root", result.quats)

    def test_feet_without_measured_parts_plant_on_the_floor(self):
        rig = custom_humanoid()
        LIB._rigs[rig.name] = rig
        result = solve_body(rig, {"pelvis": {"offset": [0, -0.4, 0]}, "feet": "planted"}, {}, (0, 0, 0))
        pos, _ = world_transforms(rig, result.quats, result.root_offset)
        self.assertAlmostEqual(pos["Foot.R"][1], 0.2, places=3)  # ankle stays at its height above the floor


class Head(unittest.TestCase):
    def test_look_straight_up_keeps_facing_forward(self):
        rig = LIB.rig("r15_native")
        result = solve_body(rig, {"head": {"look_at": [0, 30, 0], "from": "ground"}}, {}, (0, 0, 0))
        report = next(r for r in result.report if r["control"] == "head")
        self.assertEqual(report["turn"], 0.0)


class Tools(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = {k: os.environ.get(k) for k in ("ANIMMCP_EXPORT_DIR", "ANIMMCP_STATE_DIR")}
        os.environ["ANIMMCP_EXPORT_DIR"] = self.temp.name
        os.environ["ANIMMCP_STATE_DIR"] = str(Path(self.temp.name) / "state")
        from animation_mcp import server as api
        self.api = api

    def tearDown(self):
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.temp.cleanup()

    def call(self, tool_name, **args):
        result = self.api.mcp._tool_manager.get_tool(tool_name).fn(**args)
        result = asyncio.run(result) if inspect.isawaitable(result) else result
        return json.loads(result) if isinstance(result, str) else result

    def test_edit_pose_rejects_a_duplicate_time_and_keeps_explicit_wrists(self):
        sid = self.call("create_rig_session", rig="r15_native", engine="fallback")["session_id"]
        self.call("author_poses", session_id=sid, name="p", poses=[
            {"id": "a", "time": 0, "body": GUARD},
            {"id": "b", "time": 0.3, "body": GUARD},
            {"id": "c", "time": 0.6, "body": GUARD, "joints": {"RightHand": [0, 0, 30]}}])
        with self.assertRaisesRegex(ValueError, "strictly between"):
            self.call("edit_pose", session_id=sid, beat_id="c", time=0.3)
        plan = self.call("get_plan", session_id=sid)["plan"]
        self.assertEqual(plan["beats"][2]["joints"]["RightHand"], [0, 0, 30])


class CraftFalsePositives(unittest.TestCase):
    def notes(self, plan):
        prog, b = bake(plan)
        return [n["principle"] for n in craft_review(b, prog, plan, LIB.rig(plan.rig))["notes"]]

    def test_root_travel_is_not_a_straight_limb_path(self):
        plan = Plan(name="slide", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, root_offset=[0, 0, 0]), Beat(id="b", t=0.6, dur=0, root_offset=[0, 0, -3])])
        self.assertNotIn("arcs", self.notes(plan))

    def test_a_symmetric_squat_is_not_twinning(self):
        plan = Plan(name="squat", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"feet": "planted"}),
            Beat(id="b", t=0.6, dur=0, body={"pelvis": {"offset": [0, -0.8, 0.1]}}),
            Beat(id="c", t=1.2, dur=0, body={"pelvis": {"offset": [0, 0, 0]}})])
        self.assertNotIn("twinning", self.notes(plan))

    def test_a_guard_hand_carried_by_the_torso_needs_no_wind_up(self):
        plan = Plan(name="turn", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body=dict(GUARD, pelvis={"turn": -40})),
            Beat(id="b", t=0.12, dur=0, ease="cubic_in", body=dict(GUARD, pelvis={"turn": 40}))])
        self.assertNotIn("anticipation", self.notes(plan))

    def test_a_backward_elbow_is_called_out(self):
        plan = Plan(name="broken", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, joints={"RightLowerArm": [0, 0, 0]}),
            Beat(id="b", t=0.4, dur=0, joints={"RightLowerArm": [-35, 0, 0]})])
        self.assertIn("anatomy", self.notes(plan))


if __name__ == "__main__":
    unittest.main()
