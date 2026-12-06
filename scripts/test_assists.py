"""R6 assists (M4): reach query and rotate-before-translate, gaze shared with the torso and held per
frame, and self-collision fixes. All opt-in; the defaults are unchanged. Small synthetic fixtures."""

import asyncio
import inspect
import json
import math
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import kinematics as K
from animation_mcp import server as api
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.schemas import Program


def call(tool_name, **args):
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    if isinstance(result, list):  # [images..., the tool's JSON, the session metadata]
        texts = [json.loads(x) for x in result if isinstance(x, str)]
        return {k: v for t in texts for k, v in t.items()}
    return json.loads(result) if isinstance(result, str) else result


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": self.temp.name + "/state",
                                           "ANIMMCP_EXPORT_DIR": self.temp.name + "/exports"})
        self.env.start()
        api.registry.shutdown()
        api.registry.live.clear()

    def tearDown(self):
        api.registry.shutdown()
        api.registry.live.clear()
        self.env.stop()
        self.temp.cleanup()

    def session(self, poses, rig="r6_classic", name="Assist"):
        s = call("create_rig_session", rig=rig, engine="fallback")
        call("author_poses", session_id=s["session_id"], name=name, poses=poses)
        return s["session_id"]

    def control(self, sid, beat, control):
        call("solve_animation", session_id=sid)
        session = api.registry.resolve(sid)
        report = next(r["controls"] for r in session.program.body if r["beat"] == beat)
        return next(c for c in report if c["control"] == control)


class Reach(Base):
    def test_the_query_agrees_with_the_solver_on_twenty_random_targets(self):
        rng = random.Random(4)
        sid = self.session([{"id": "a", "time": 0, "body": {"pelvis": {"turn": 10}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}])
        for i in range(20):
            target = [round(rng.uniform(-1.5, 3.5), 3), round(rng.uniform(1.5, 6.0), 3), round(rng.uniform(-3.5, 1.5), 3)]
            with self.subTest(target=target):
                status = call("get_session_status", session_id=sid)
                call("edit_pose", session_id=sid, expected_revision=status["revision"], beat_id="a",
                     body={"pelvis": {"turn": 10}, "right_hand": {"at": target}})
                plain = self.control(sid, "a", "right_hand")
                query = call("query_reach", session_id=sid, hand="right_hand", target=target, beat="a")
                self.assertAlmostEqual(abs(query["shortfall"]), plain["error"], delta=1e-3)
                self.assertEqual(query["reachable"], plain["status"] == "reached")
                status = call("get_session_status", session_id=sid)
                call("edit_pose", session_id=sid, expected_revision=status["revision"], beat_id="a",
                     body={"pelvis": {"turn": 10}, "right_hand": {"at": target, "assist": True}})
                assisted = self.control(sid, "a", "right_hand")
                self.assertEqual(assisted["status"], "reached", assisted)
                self.assertLess(assisted["error"], 1e-3)
                if not query["reachable"]:
                    self.assertEqual(assisted["assist"]["stages"], query["assist"]["stages"])
                    self.assertEqual(assisted["assist"].get("root"), query["assist"].get("root"))

    def test_rotate_before_translate_on_r6(self):
        # in reach by turning the Torso: no root move
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"at": [1.6, 3.3, -1.6], "assist": True}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}])
        hand = self.control(sid, "a", "right_hand")
        self.assertEqual(hand["status"], "reached")
        self.assertEqual(hand["assist"]["stages"][0]["joints"], ["Torso"])
        self.assertNotIn("root", hand["assist"])
        # beyond what the Torso can turn: then the body moves, for the rest only
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"at": [2.4, 4.6, -1.8], "assist": True}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}])
        hand = self.control(sid, "a", "right_hand")
        self.assertEqual(hand["status"], "reached")
        moved = math.sqrt(sum(v * v for v in hand["assist"]["root"]))
        self.assertLess(moved, hand["assist"]["before"])  # the rotation took part of the shortfall
        stage = hand["assist"]["stages"][0]
        self.assertLessEqual(abs(stage["turn"]), 45.0 + 1e-6)
        # 'rotate' never moves the body
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"at": [2.4, 4.6, -1.8], "assist": "rotate"}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}])
        hand = self.control(sid, "a", "right_hand")
        self.assertEqual(hand["status"], "aimed")
        self.assertNotIn("root", hand["assist"])
        self.assertAlmostEqual(hand["assist"]["after"], hand["error"], delta=1e-3)

    def test_rotate_before_translate_on_r15_turns_the_spine_then_the_pelvis(self):
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"at": [2.4, 4.6, -1.8], "assist": True}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}], rig="r15_blocky")
        hand = self.control(sid, "a", "right_hand")
        self.assertEqual(hand["status"], "reached")
        stages = hand["assist"]["stages"]
        self.assertEqual(stages[0]["joints"], ["UpperTorso"])
        self.assertEqual(stages[1]["joints"], ["LowerTorso"])
        self.assertAlmostEqual(abs(stages[0]["lean"]), 30.0, delta=1e-3)  # the spine went to its limit first
        self.assertNotIn("root", hand["assist"])  # the pelvis finished it: no translation needed

    def test_defaults_are_unchanged(self):
        poses = [{"id": "a", "time": 0, "body": {"right_hand": {"at": [2.4, 4.6, -1.8]}}},
                 {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}]
        plain = self.session(poses)
        explicit = self.session([{**poses[0], "body": {"right_hand": {"at": [2.4, 4.6, -1.8], "assist": False}}}, poses[1]])
        for sid in (plain, explicit):
            call("solve_animation", session_id=sid)
        a, b = api.registry.resolve(plain).bake, api.registry.resolve(explicit).bake
        self.assertEqual(a.local_quats, b.local_quats)
        self.assertEqual(a.root_pos, b.root_pos)
        self.assertEqual(self.control(plain, "a", "right_hand")["status"], "aimed")

    def test_explicit_torso_keys_are_kept(self):
        sid = self.session([{"id": "a", "time": 0, "joints": {"Torso": [0, 20, 0]},
                             "body": {"right_hand": {"at": [2.4, 4.6, -1.8], "assist": True}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}])
        hand = self.control(sid, "a", "right_hand")
        self.assertIn("skipped", hand["assist"]["stages"][0])
        self.assertEqual(hand["status"], "reached")  # the body moved instead

    def test_envelope_overlay_renders(self):
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"at": [1.6, 3.3, -1.6]}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}])
        out = call("render_preview", session_id=sid, reach_envelope=["right_hand", "left_hand"])
        self.assertTrue(Path(out["files"]["review_sheet"]).is_file())
        with self.assertRaises(ValueError):
            call("render_preview", session_id=sid, reach_envelope=["tail"])


class Gaze(Base):
    def gaze_error(self, sid, frame, target):
        session = api.registry.resolve(sid)
        bake, rig = session.bake, session.lib.rig(session.plan.rig)
        pose = {j: bake.local_quats[j][frame] for j in bake.joints}
        pos, rot = world_transforms(rig, pose, bake.root_pos[frame])
        part = rig.raw["parts"]["Head"]  # the gaze is aimed from the head's centre, as the solve does
        eye = K.vadd(pos["Head"], K.qrot(rot["Head"], K.vsub(tuple(part["center"]), rig.pivot("Head"))))
        forward = K.qrot(rot["Head"], (0.0, 0.0, -1.0))
        to = K.vnorm(K.vsub(tuple(target), eye))
        return math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(forward, to)))))

    def test_the_torso_takes_what_the_neck_cannot(self):
        target = [-2.5, 4.5, 3.0]  # behind and to the left: about 140 degrees of turn
        sid = self.session([{"id": "a", "time": 0, "body": {"head": {"look_at": target, "distribute": True}}},
                            {"id": "b", "time": 0.5, "body": {"head": {"look_at": target, "distribute": True}}}])
        head = self.control(sid, "a", "head")
        self.assertEqual(head["status"], "reached", head)
        self.assertAlmostEqual(abs(head["turn"]), 80.0, delta=0.2)  # the neck at its limit
        self.assertGreater(abs(head["torso_added"]["turn"]), 40.0)
        self.assertLess(self.gaze_error(sid, 0, target), 2.0)
        plain = self.session([{"id": "a", "time": 0, "body": {"head": {"look_at": target}}},
                              {"id": "b", "time": 0.5, "body": {"head": {"turn": 0}}}])
        self.assertEqual(self.control(plain, "a", "head")["status"], "limited")
        self.assertGreater(self.gaze_error(plain, 0, target), 30.0)

    def test_hold_gaze_tracks_every_frame_while_the_body_moves(self):
        target = [1.5, 4.5, -5.0]
        # (the head turns 75 deg on the torso at a: within its 80 deg range)
        poses = [{"id": "a", "time": 0, "body": {"pelvis": {"turn": -40, "offset": [-2, 0, 0]}, "head": {"look_at": target}}},
                 {"id": "b", "time": 1.0, "body": {"pelvis": {"turn": 10, "offset": [1, 0, -3.5]}, "head": {"look_at": target}}}]
        drift = self.session(poses)  # the body walks up to the point: the angle to it turns fastest late
        call("solve_animation", session_id=drift)
        loose = max(self.gaze_error(drift, f, target) for f in range(0, 61, 5))
        held = self.session(poses)
        out = call("hold_gaze", session_id=held, from_beat="a", to_beat="b", target=target)
        self.assertEqual(out["gaze"]["joint"], "Head")
        call("solve_animation", session_id=held)
        worst = max(self.gaze_error(held, f, target) for f in range(0, 61, 5))
        self.assertLess(worst, 1.0)
        self.assertGreater(loose, 2 * worst + 1.0)  # look_at interpolated between keys drifts mid-way
        again = call("hold_gaze", session_id=held, from_beat="a", to_beat="b", target=[1.0, 4.5, -6.0])
        plan = call("get_plan", session_id=held)["plan"]
        self.assertEqual(len([c for c in plan["constraints"] if c["id"] == "gaze"]), 1)  # replaced, not stacked
        with self.assertRaises(ValueError):
            call("hold_gaze", session_id=held, from_beat="a", to_beat="b")


    def test_hold_gaze_keeps_the_head_within_its_range(self):
        # the head already turned 30 deg; the point sits behind the right shoulder (about 108 deg round)
        poses = [{"id": "a", "time": 0, "body": {"head": {"turn": 30}}}, {"id": "b", "time": 1.0, "body": {"head": {"turn": 30}}}]
        sid = self.session(poses)
        call("hold_gaze", session_id=sid, from_beat="a", to_beat="b", target=[6.0, 4.5, 2.0])
        call("solve_animation", session_id=sid)
        s = api.registry.resolve(sid)
        turns = []
        for f in range(0, s.bake.frames, 5):
            forward = K.qrot(s.bake.local_quats["Head"][f], (0.0, 0.0, -1.0))
            turns.append(math.degrees(math.atan2(forward[0], -forward[2])))
        self.assertLessEqual(max(abs(t) for t in turns), 80.5, turns)
        self.assertGreater(max(turns), 75.0, turns)  # it still turns as far as the head goes


class SelfCollision(Base):
    def test_a_self_collision_note_carries_a_fix_that_repair_applies(self):
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}},
                            {"id": "b", "time": 0.4, "body": {"right_hand": {"at": [0.3, 3.0, -0.4]}}},
                            {"id": "c", "time": 0.8, "body": {"right_hand": {"at": [0.3, 3.0, -0.4]}}},
                            {"id": "d", "time": 1.2, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}}])
        report = call("critique_motion", session_id=sid, verbose=True)
        notes = [n for n in report["craft"]["notes"] if n["principle"] == "self_collision"]
        self.assertTrue(notes)
        fix = notes[0]["fix"]
        self.assertEqual(fix["id"], "clear_self_collision")
        self.assertIn("clear_self_collision", report["available_fixes"])
        self.assertEqual(fix["args"]["joint"], "Right Arm")
        self.assertLess(fix["args"]["angle_deg"], 90.0)
        untouched = call("repair_animation", session_id=sid, auto=True)  # auto applies findings' fixes only
        self.assertEqual(untouched["applied"], [])
        self.assertEqual(call("get_plan", session_id=sid)["plan"]["pose_layers"], [])
        repaired = call("repair_animation", session_id=sid, fixes=[fix])
        self.assertIn("craft", repaired)  # the re-critique includes craft
        self.assertFalse([n for n in repaired["remaining_craft"] if n.startswith("self_collision")])
        # clear of the torso's real block (where an R6 arm block rests against it: no gap asked), the
        # turned limb at its full block, at every frame of the fix's span
        self.assertEqual([c["part"] for c in repaired["clearance"]], ["Right Arm"])
        self.assertEqual(repaired["clearance"][0]["required"], 0.0)
        self.assertGreaterEqual(repaired["clearance"][0]["clearance"], -1e-3)
        self.assertIn("moving its hand up to", notes[0]["edit"])  # the note says how far the hand moves
        self.assertGreater(fix["args"]["end_moves"], 0.1)
        plan = call("get_plan", session_id=sid)["plan"]
        self.assertEqual([layer["id"] for layer in plan["pose_layers"]], ["clear_Right_Arm_Torso"])
        # the layer eases in and out: the first and last keys are identity
        keys = plan["pose_layers"][0]["keys"]
        self.assertEqual(keys[0]["joint_quaternions"]["Right Arm"], [0.0, 0.0, 0.0, 1.0])
        self.assertEqual(keys[-1]["joint_quaternions"]["Right Arm"], [0.0, 0.0, 0.0, 1.0])

    def test_box_depth_reports_the_widest_gap_between_boxes_apart(self):
        from animation_mcp.craft import _box_depth

        unit = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
        a = ((0.0, 0.0, 0.0), unit, (1.0, 1.0, 1.0))
        b = ((2.1, 2.5, 0.0), unit, (1.0, 1.0, 1.0))  # 0.1 apart along x, 0.5 along y
        self.assertAlmostEqual(_box_depth(a, b), -0.5)  # the first axis tested said -0.1
        inside = ((1.5, 0.2, 0.0), unit, (1.0, 1.0, 1.0))
        self.assertAlmostEqual(_box_depth(a, inside), 0.5)  # overlapping: the smallest overlap

    def test_engines_agree_on_assisted_and_repaired_motion(self):
        # (a hand that sinks into the chest less deeply: a turn under 90 deg clears the torso's real block)
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"at": [1.5, 2.2, -0.6], "assist": True},
                                                            "head": {"look_at": [-2.5, 4.5, 3.0], "distribute": True}}},
                            {"id": "b", "time": 0.4, "body": {"right_hand": {"at": [0.6, 3.0, -0.5]}}},
                            {"id": "c", "time": 0.8, "body": {"right_hand": {"at": [0.6, 3.0, -0.5]}}},
                            {"id": "d", "time": 1.2, "body": {"right_hand": {"at": [1.5, 2.2, -0.6]}}}])
        report = call("critique_motion", session_id=sid, verbose=True)
        fixes = [n["fix"] for n in report["craft"]["notes"] if n["principle"] == "self_collision" and n.get("fix")]
        self.assertTrue(fixes)
        call("repair_animation", session_id=sid, fixes=fixes[:1])
        call("hold_gaze", session_id=sid, from_beat="b", to_beat="d", target=[-1.5, 4.6, -3.0])  # an aim constraint
        call("solve_animation", session_id=sid)
        session = api.registry.resolve(sid)
        prog, expected, rig = session.program, session.bake, session.lib.rig(session.plan.rig)
        self.assertTrue(prog.pose_layers and any(c.get("kind") == "aim" for c in prog.constraints))
        engine = object.__new__(BlenderEngine)
        engine._rig_profile, engine._fps = rig.raw, prog.fps
        sent = {}
        engine.call = lambda command, **kw: sent.update(command=command, **kw) or {}
        engine.solve(Program.from_dict(prog.to_dict()))
        replay = FallbackEngine()
        replay.new_scene(rig.raw, prog.fps)
        replay.solve(Program.from_dict(sent["program"]))
        actual = replay.bake()
        worst = max(K.q_angle_deg(a, b) for j in expected.joints
                    for a, b in zip(actual.local_quats[j], expected.local_quats[j]))
        self.assertLess(worst, 1e-4)


if __name__ == "__main__":
    unittest.main()
