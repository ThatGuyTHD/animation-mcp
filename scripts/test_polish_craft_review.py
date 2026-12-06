"""Secondary motion, animator's notes and readable review renders."""

import asyncio
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.craft import craft_review
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.polish import validate_polish
from animation_mcp.review_render import render_review, select_frames
from animation_mcp.schemas import Beat, HitPause, MarkerSpec, Plan

LIB = Library()


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def turn_plan(rig="r15_native", polish=None, loop=False):
    """A quick torso whip, a long still hold, then a turn back."""
    beats = [Beat(id="a", t=0, dur=0, ease="spline", body={"spine": {"turn": -35}, "feet": "planted"}),
             Beat(id="b", t=0.15, dur=0, ease="cubic_in", body={"spine": {"turn": 35}}),
             Beat(id="c", t=1.2, dur=0, ease="linear", body={"spine": {"turn": 35}}),
             Beat(id="d", t=1.6, dur=0, ease="spline", body={"spine": {"turn": -35}})]
    return Plan(name="turn", rig=rig, fps=60, loop=loop, polish=polish or {}, beats=beats)


def strike_plan(ease, polish=None):
    guard = {"right_hand": {"at": [0.35, -0.05, -0.7], "from": "chest"},
             "left_hand": {"at": [-0.3, 0.05, -0.85], "from": "chest"}, "feet": "planted"}
    return Plan(name="strike", rig="r15_native", fps=60, intent="combat", polish=polish or {}, beats=[
        Beat(id="guard", t=0, dur=0, ease="spline", body=dict(guard, pelvis={"turn": -15})),
        Beat(id="load", t=0.25, dur=0, ease="spline", body=dict(guard, pelvis={"turn": -25, "offset": [0, -0.1, 0.1]},
                                                                  spine={"turn": -10})),
        Beat(id="hit", t=0.37, dur=0, ease=ease, body={"pelvis": {"turn": 15, "offset": [0, -0.1, -0.1]},
                                                       "spine": {"turn": 15}, "left_hand": {"at": [-0.1, 4.0, -1.7]}}),
        Beat(id="recover", t=0.8, dur=0, ease="spline", body=dict(guard, pelvis={"turn": -15}))],
        markers=[MarkerSpec("hit", "Hit", "1")])


class Polish(unittest.TestCase):
    def test_zero_overlap_and_still_poses_are_untouched(self):
        _, plain = bake(turn_plan())
        _, zero = bake(turn_plan(polish={"overlap": 0.0}))
        self.assertEqual(plain.local_quats, zero.local_quats)
        still = Plan(name="still", rig="r15_native", polish={"overlap": 1.0}, beats=[
            Beat(id="a", t=0, dur=0, body={"spine": {"turn": 20}}), Beat(id="b", t=0.5, dur=0, body={"spine": {"turn": 20}})])
        _, b = bake(still)
        _, raw = bake(Plan.from_dict({**still.to_dict(), "polish": {}}))
        for j in b.joints:
            self.assertLess(max(K.q_angle_deg(x, y) for x, y in zip(b.local_quats[j], raw.local_quats[j])), 1e-6, j)

    def test_head_drags_then_settles_onto_the_authored_pose(self):
        prog, raw = bake(turn_plan())
        _, loose = bake(turn_plan(polish={"overlap": 0.8, "regions": {"head": 1.0}}))
        whip_end = prog.beat_frames["b"]
        lag = K.q_angle_deg(raw.local_quats["Head"][whip_end], loose.local_quats["Head"][whip_end])
        self.assertGreater(lag, 2.0)  # inertia shows during the whip
        hold_end = prog.beat_frames["c"]
        self.assertLess(K.q_angle_deg(raw.local_quats["Head"][hold_end], loose.local_quats["Head"][hold_end]), 0.2)

    def test_deterministic_and_loop_safe(self):
        _, one = bake(turn_plan(polish={"overlap": 0.7, "breathing": 0.5}, loop=True))
        _, two = bake(turn_plan(polish={"overlap": 0.7, "breathing": 0.5}, loop=True))
        self.assertEqual(one.local_quats, two.local_quats)
        for j in one.joints:  # contact-solved legs carry float noise only
            self.assertLess(K.q_angle_deg(one.local_quats[j][0], one.local_quats[j][-1]), 1e-4, j)

    def test_hits_land_where_posed_and_feet_stay_planted(self):
        prog, raw = bake(strike_plan("cubic_in"))
        _, polished = bake(strike_plan("cubic_in", {"overlap": 0.8}))
        hit = prog.beat_frames["hit"]
        self.assertLess(K.vdist(raw.world_pos["LeftHandTip"][hit], polished.world_pos["LeftHandTip"][hit]), 0.03)
        for foot in ("LeftFoot", "RightFoot"):
            path = polished.world_pos[foot]
            self.assertLess(max(K.vdist(p, path[0]) for p in path), 0.02, foot)

    def test_validation(self):
        self.assertTrue(validate_polish({"overlap": 3}))
        self.assertTrue(validate_polish({"regions": {"tail": 1}}))
        self.assertTrue(validate_polish({"wobble": 1}))
        self.assertEqual(validate_polish({"overlap": 0.5, "regions": {"head": 0.2}, "breathing": 0.4}), [])


class Craft(unittest.TestCase):
    def notes(self, plan):
        prog, b = bake(plan)
        return craft_review(b, prog, plan, LIB.rig(plan.rig))

    def test_soft_arrival_into_a_hit_is_called_out(self):
        soft = self.notes(strike_plan("cubic_out"))
        self.assertIn("impact", [n["principle"] for n in soft["notes"]])
        firm = self.notes(strike_plan("cubic_in"))
        self.assertNotIn("impact", [n["principle"] for n in firm["notes"]])
        self.assertTrue(any("impact" in w for w in firm["working"]))

    def test_frozen_hold_and_its_cure(self):
        frozen = self.notes(turn_plan())
        self.assertIn("holds", [n["principle"] for n in frozen["notes"]])
        alive = self.notes(turn_plan(polish={"breathing": 0.8}))
        self.assertNotIn("holds", [n["principle"] for n in alive["notes"]])

    def test_twinning_and_skating(self):
        both_up = {"right_hand": {"direction": [0.2, 1, -0.2]}, "left_hand": {"direction": [-0.2, 1, -0.2]}}
        twins = Plan(name="twins", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"feet": "planted"}), Beat(id="b", t=0.5, dur=0, body=both_up),
            Beat(id="c", t=1.0, dur=0, body={"right_hand": {"direction": [0.1, -1, 0]}, "left_hand": {"direction": [-0.1, -1, 0]}})])
        self.assertIn("twinning", [n["principle"] for n in self.notes(twins)["notes"]])
        skate = Plan(name="skate", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, joints={"RightUpperLeg": [0, 0, 0]}, root_offset=[0, 0, 0]),
            Beat(id="b", t=0.5, dur=0, joints={"RightUpperLeg": [0, 0, 0]}, root_offset=[0, 0, -2.0])])
        self.assertIn("contact", [n["principle"] for n in self.notes(skate)["notes"]])

    def test_non_humanoid_rigs_are_handled(self):
        rig = dict(name="pendulum", root_joint="Base", joints={
            "Base": {"parent": None, "pivot": [0, 2, 0]}, "Arm": {"parent": "Base", "pivot": [0, 2, 0], "leaf_tail": [0, -1, 0]}})
        LIB._rigs["pendulum"] = RigProfile.load(rig)
        plan = Plan(name="swing", rig="pendulum", polish={"overlap": 1.0}, beats=[
            Beat(id="a", t=0, dur=0, joints={"Base": [0, 0, 0]}), Beat(id="b", t=0.3, dur=0, joints={"Base": [0, 0, 60]})])
        report = self.notes(plan)
        self.assertTrue(report["applicable"])


class Review(unittest.TestCase):
    def test_review_images_and_frame_selection(self):
        plan = strike_plan("cubic_in")
        plan.hit_pauses = [HitPause("hit", 3)]
        prog, b = bake(plan)
        frames = select_frames(prog, b)
        for beat in ("guard", "load", "hit", "recover"):
            self.assertIn(prog.beat_frames[beat], frames)
        with tempfile.TemporaryDirectory() as out:
            files = render_review(LIB.rig("r15_native"), prog, b, out, "strike", views=["side", "front", "top"])
            from PIL import Image
            with Image.open(files["review_sheet"]) as sheet, Image.open(files["motion_overview"]) as motion:
                self.assertGreater(sheet.width, 1000)
                self.assertEqual(motion.size, (1260, 760))
            with self.assertRaises(ValueError):
                render_review(LIB.rig("r15_native"), prog, b, out, "bad", views=["sideways"])

    def test_long_clips_keep_a_readable_panel_count(self):
        plan = Plan(name="many_hits", rig="r6_classic", fps=60)
        for i in range(40):
            plan.beats.append(Beat(id=f"b{i}", t=i * 0.25, dur=0,
                                   body={"right_hand": {"direction": [0, 0.2 if i % 2 else -1, -1]}}))
            plan.markers.append(MarkerSpec(f"b{i}", "Hit", str(i)))
        prog, b = bake(plan)
        frames = select_frames(prog, b)
        self.assertLessEqual(len(frames), 12)
        self.assertIn(0, frames)
        self.assertIn(b.frames - 1, frames)

    def test_tool_returns_two_images(self):
        from animation_mcp import server as api

        def call(tool_name, **args):
            result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
            return asyncio.run(result) if inspect.isawaitable(result) else result

        with tempfile.TemporaryDirectory() as temp:
            old = {k: os.environ.get(k) for k in ("ANIMMCP_EXPORT_DIR", "ANIMMCP_STATE_DIR")}
            os.environ["ANIMMCP_EXPORT_DIR"], os.environ["ANIMMCP_STATE_DIR"] = temp, str(Path(temp) / "state")
            try:
                session = json.loads(call("create_rig_session", rig="r6_classic", engine="fallback"))
                self.assertIn("body_reference", session)
                call("author_poses", session_id=session["session_id"], name="wave", poses=[
                    {"time": 0, "body": {"feet": "planted"}},
                    {"time": 0.4, "body": {"right_hand": {"direction": [0.5, 1, 0]}, "head": {"turn": 20}}}])
                result = call("render_preview", session_id=session["session_id"])
                self.assertEqual([type(x).__name__ for x in result[:2]], ["Image", "Image"])
                critique = json.loads(call("critique_motion", session_id=session["session_id"]))
                self.assertIn("craft", critique)
            finally:
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
