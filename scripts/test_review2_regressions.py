"""Regressions from the second and third independent reviews: timing, plants, reports,
polish, reach and craft notes."""

import asyncio
import inspect
import json
import math
import os
import re
import tempfile
import unittest
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.body_pose import _limb_vectors, _max_reach, anatomy, body_reference, flexion, hinges
from animation_mcp.compiler import compile_plan
from animation_mcp.craft import craft_review
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.schemas import Beat, Plan

LIB = Library()
DOC = Path(__file__).resolve().parents[1] / "assets" / "docs" / "quickstart.md"
GUARD = {"right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"},
         "left_hand": {"at": [-0.3, 0.3, -1.05], "from": "chest", "elbow": "down"}}


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def recipe(rig):
    text = DOC.read_text(encoding="utf-8")
    for heading, block in re.findall(r"## Recipe: (.+?)\n.*?```json\n(.*?)```", text, re.S):
        if f"`{rig}`" in heading:
            return json.loads(block)
    raise KeyError(rig)


class ToolCase(unittest.TestCase):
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

    def session(self, rig="r15_native"):
        return self.call("create_rig_session", rig=rig, engine="fallback")["session_id"]

    def solved(self, sid):
        self.call("solve_animation", session_id=sid)
        s = self.api.registry.resolve(sid)
        return s.program, s.bake, s.lib.rig(s.plan.rig)


class Timing(ToolCase):
    def test_a_hold_past_the_next_pose_is_rejected_everywhere(self):
        sid = self.session()
        with self.assertRaisesRegex(ValueError, r"holds until 1\.000s, past the next pose 'b'"):
            self.call("author_poses", session_id=sid, name="x", poses=[
                {"id": "a", "time": 0, "hold": 1.0, "body": {"spine": {"lean": 5}}},
                {"id": "b", "time": 0.5, "body": {"spine": {"lean": 0}}}])
        self.call("author_poses", session_id=sid, **recipe("r15_native"))
        before = self.call("get_plan", session_id=sid)["plan"]
        with self.assertRaisesRegex(ValueError, "shorten its hold to at most 0.130s"):
            self.call("edit_pose", session_id=sid, beat_id="jab", hold=0.5)
        with self.assertRaisesRegex(ValueError, "past the next pose"):
            self.call("update_beat", session_id=sid, beat_id="jab", hold=0.5)
        self.assertEqual(self.call("get_plan", session_id=sid)["plan"], before)

    def test_a_hold_needs_a_frame_to_move_into_the_next_pose(self):
        sid = self.session()
        with self.assertRaisesRegex(ValueError, "up to the next pose 'b' at 0.500s, leaving no frame to move"):
            self.call("author_poses", session_id=sid, name="x", poses=[
                {"id": "a", "time": 0, "hold": 0.5, "body": {"spine": {"lean": 20}}},
                {"id": "b", "time": 0.5, "body": {"spine": {"lean": 0}}}])
        with self.assertRaisesRegex(ValueError, "leaving no frame to move"):  # within half a frame
            self.call("author_poses", session_id=sid, name="x", poses=[
                {"id": "a", "time": 0, "hold": 0.495, "body": {"spine": {"lean": 20}}},
                {"id": "b", "time": 0.5, "body": {"spine": {"lean": 0}}}])
        self.call("author_poses", session_id=sid, name="x", poses=[
            {"id": "a", "time": 0, "hold": 0.5 - 1 / 60, "body": {"spine": {"lean": 20}}},
            {"id": "b", "time": 0.5, "body": {"spine": {"lean": 0}}}])
        prog, b, _ = self.solved(sid)
        held = b.local_quats["UpperTorso"]
        self.assertLess(K.q_angle_deg(held[0], held[29]), 0.01)  # the hold holds until the last frame

    def test_timing_errors_name_the_cause(self):
        out_of_order = Plan(name="o", rig="r15_native", beats=[
            Beat(id="a", t=0.6, dur=0), Beat(id="b", t=0.2, dur=0)])
        with self.assertRaisesRegex(ValueError, "keep beats in time order"):
            compile_plan(out_of_order, LIB)
        untimed = Plan(name="u", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, hold=1.0), Beat(id="m", dur=0.1), Beat(id="z", t=0.5, dur=0)])
        with self.assertRaisesRegex(ValueError, "'m' has no time of its own"):
            compile_plan(untimed, LIB)


class Plants(ToolCase):
    def soles(self, prog, b, rig, frame):
        """Per foot: the toe edge (what plants pin, also when the heel lifts) with
        the height of the lowest contact, the sole or the toe, as its y."""
        from animation_mcp.body_pose import _sole, toe_offset
        from animation_mcp.geometry import world_transforms
        pose = {j: b.local_quats[j][frame] for j in b.joints}
        pos, rot = world_transforms(rig, pose, b.root_pos[frame])
        out = {}
        for key in ("right_foot", "left_foot"):
            limb = anatomy(rig).limbs[key]
            sole = K.vadd(pos[limb.effector], K.qrot(rot[limb.effector], _sole(rig, limb)))
            toe = K.vadd(pos[limb.effector], K.qrot(rot[limb.effector], toe_offset(rig, limb)))
            out[key] = (toe[0], min(sole[1], toe[1]), toe[2])
        return out

    def test_a_foot_out_of_reach_for_one_beat_stays_planted_afterwards(self):
        sid = self.session()
        result = self.call("author_poses", session_id=sid, name="plants", poses=[
            {"id": "a", "time": 0, "body": {"feet": "planted", "pelvis": {"offset": [0, -0.1, 0]}}},
            {"id": "b", "time": 0.4, "body": {"pelvis": {"offset": [0, 0.03, 0]}}},
            {"id": "c", "time": 0.8, "body": {"pelvis": {"offset": [0, -0.2, 0], "turn": 35}}},
            {"id": "d", "time": 1.2, "body": {"pelvis": {"offset": [0, -0.2, 0], "turn": -35}}}])
        self.assertEqual({(p["control"], p["beat"], p["through"]) for p in result["auto_plants"]},
                         {("right_foot", "a", "d"), ("left_foot", "a", "d")})
        prog, b, rig = self.solved(sid)
        start = self.soles(prog, b, rig, 0)
        for f in range(b.frames):
            for key, sole in self.soles(prog, b, rig, f).items():
                self.assertLess(abs(sole[1]), 0.02, (key, f))  # the foot lock's contact tolerance
                self.assertLess(math.hypot(sole[0] - start[key][0], sole[2] - start[key][2]), 0.02, (key, f))

    def test_an_unreachable_placement_is_kept_for_later_beats(self):
        sid = self.session()
        result = self.call("author_poses", session_id=sid, name="reach", poses=[
            {"id": "a", "time": 0, "body": {"feet": "planted"}},
            {"id": "b", "time": 0.4, "body": {"right_foot": {"at": [3.0, 0, 0]}}},
            {"id": "c", "time": 0.8, "body": {"pelvis": {"offset": [1.0, -0.3, 0]}}}])
        rows = {r["id"]: r for r in result["beats"]}
        self.assertIn("right_foot:out_of_reach",
                      [f"{c['control']}:{c['status']}" for c in rows["b"].get("needs_attention", [])])
        prog, b, rig = self.solved(sid)
        from animation_mcp.body_pose import _sole, toe_offset
        limb = anatomy(rig).limbs["right_foot"]
        edge = K.vsub(toe_offset(rig, limb), _sole(rig, limb))  # the flat footprint's toe edge
        toe = self.soles(prog, b, rig, prog.beat_frames["c"])["right_foot"]
        self.assertLess(K.vdist(toe, (3.0 + edge[0], 0.0, edge[2])), 0.01)

    def test_planted_feet_lower_a_body_that_is_too_high(self):
        sid = self.session()
        result = self.call("author_poses", session_id=sid, name="high", poses=[
            {"id": "a", "time": 0, "body": {"feet": "planted"}},
            {"id": "b", "time": 0.5, "body": {"pelvis": {"offset": [0, 0.4, 0]}}}])
        attention = {c["control"]: c for c in result["beats"][1].get("needs_attention", [])}
        self.assertEqual(attention["pelvis"]["status"], "adjusted")
        self.assertNotIn("right_foot", attention)
        prog, b, rig = self.solved(sid)
        for sole in self.soles(prog, b, rig, prog.beat_frames["b"]).values():
            self.assertLess(abs(sole[1]), 0.01)

    def test_a_library_pose_keeps_its_crouch_with_planted_feet(self):
        sid = self.session()
        self.call("author_poses", session_id=sid, name="lib", poses=[
            {"id": "a", "time": 0, "body": {"feet": "planted"}},
            {"id": "b", "time": 0.4, "body": {"spine": {"lean": 5}}},
            {"id": "c", "time": 0.8, "body": {"spine": {"lean": 0}}}])
        self.call("update_beat", session_id=sid, beat_id="b", pose="uppercut_windup_r")
        prog, b, rig = self.solved(sid)
        s = self.api.registry.resolve(sid)
        _, pose_root = s.lib.compose_pose(rig, "uppercut_windup_r", [], exaggeration=0.0)
        f = prog.beat_frames["b"]
        self.assertLess(K.vdist(b.root_pos[f], pose_root), 0.01)
        for sole in self.soles(prog, b, rig, f).values():
            self.assertLess(abs(sole[1]), 0.01)

    def test_an_arms_only_overlay_does_not_end_plants_or_hold_the_body_down(self):
        def run(overlay):
            sid = self.session()
            self.call("author_poses", session_id=sid, name="ov", poses=[
                {"id": "a", "time": 0, "body": {"left_foot": {"at": [-1.2, 0, 0]}, "right_foot": {"at": [1.2, 0, 0]}}},
                {"id": "j", "time": 0.4, "joints": {"Head": [10, 0, 0]}},
                {"id": "b", "time": 0.8, "body": {"spine": {"lean": 5}}},
                {"id": "c", "time": 1.2, "body": {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}}])
            if overlay:
                self.call("add_overlay", session_id=sid, fragment="guard_arms_tight", from_beat="j", to_beat="j")
            prog, b, _ = self.solved(sid)
            return b.root_pos[prog.beat_frames["c"]][1], {(p["control"], p["beat"], p["through"]) for p in prog.plants}
        plain, with_overlay = run(False), run(True)
        self.assertEqual(with_overlay[1], plain[1])
        self.assertTrue(plain[1])
        self.assertAlmostEqual(with_overlay[0], plain[0], places=4)
        self.assertGreater(with_overlay[0], -0.01)  # the body comes back up once the feet move in

    def test_the_r6_recipe_on_r15_plants_without_sliding(self):
        sid = self.session()
        result = self.call("author_poses", session_id=sid, **recipe("r6_classic"))
        self.assertEqual({p["control"] for p in result["auto_plants"]}, {"right_foot", "left_foot"})
        prog, b, rig = self.solved(sid)
        start = self.soles(prog, b, rig, 0)
        for f in range(b.frames):
            for key, sole in self.soles(prog, b, rig, f).items():
                self.assertLess(math.hypot(sole[0] - start[key][0], sole[2] - start[key][2]), 0.03, (key, f))
        notes = self.call("critique_motion", session_id=sid)["craft"]["notes"]
        self.assertNotIn("contact", [n["principle"] for n in notes])


class Reports(ToolCase):
    def test_the_first_beat_of_a_plant_run_keeps_its_report(self):
        sid = self.session()
        result = self.call("author_poses", session_id=sid, name="att", poses=[
            {"id": "a", "time": 0, "body": {"feet": "planted", "right_hand": {"at": [3, 3, -6]}, "head": {"turn": 150}}},
            {"id": "b", "time": 0.5, "body": {"right_hand": {"at": [3, 3, -6]}, "head": {"turn": 150}}}])
        for row in result["beats"]:
            statuses = {c["control"]: c["status"] for c in row.get("needs_attention", [])}
            self.assertEqual(statuses, {"right_hand": "out_of_reach", "head": "limited"}, row["id"])
        self.assertTrue(result["auto_plants"])
        edited = self.call("edit_pose", session_id=sid, beat_id="a", body={"head": {"turn": 10}})
        self.assertEqual({c["control"] for c in edited["beats"][0]["needs_attention"]}, {"right_hand"})

    def test_rigid_body_placement_is_not_a_problem(self):
        sid = self.session("r6_classic")
        result = self.call("author_poses", session_id=sid, **recipe("r6_classic"))
        self.assertEqual([r["id"] for r in result["beats"] if r.get("needs_attention")], [])
        self.assertFalse([w for w in result["warnings"] if "placed" in w])

    def test_plan_warnings_survive_many_beat_warnings(self):
        sid = self.session()
        wide = {"left_foot": {"at": [-2.0, 0, 0]}, "right_foot": {"at": [2.0, 0, 0]}}
        poses = [{"time": 0.3 * i, "body": dict(wide, spine={"lean": 2 + (i % 3)})} for i in range(14)]
        result = self.call("author_poses", session_id=sid, name="wide", loop=True, poses=poses)
        self.assertIn("end the loop on a copy of the first pose", result["warnings"][0])
        self.assertGreater(result["warnings_omitted"], 0)

    def test_a_loop_that_does_not_close_is_flagged(self):
        sid = self.session()
        open_loop = self.call("author_poses", session_id=sid, name="idle", loop=True, poses=[
            {"time": 0, "body": {"spine": {"lean": 3}, "head": {"turn": 5}}},
            {"time": 1, "body": {"spine": {"lean": 1}, "head": {"turn": -5}}}])
        self.assertTrue([w for w in open_loop["warnings"] if "end the loop on a copy of the first pose" in w])
        closed = self.call("author_poses", session_id=sid, name="idle", loop=True, poses=[
            {"time": 0, "body": {"spine": {"lean": 3}, "head": {"turn": 5}}},
            {"time": 1, "body": {"spine": {"lean": 1}, "head": {"turn": -5}}},
            {"time": 2, "body": {"spine": {"lean": 3}, "head": {"turn": 5}}}])
        self.assertFalse([w for w in closed["warnings"] if "loop=true" in w])

    def test_a_non_finite_review_window_is_rejected_clearly(self):
        sid = self.session()
        self.call("author_poses", session_id=sid, name="w", poses=[
            {"time": 0, "body": {"spine": {"lean": 3}}}, {"time": 1, "body": {"spine": {"lean": 0}}}])
        with self.assertRaisesRegex(ValueError, "finite"):
            self.call("render_preview", session_id=sid, window=[float("nan"), 1.0])


class PolishHinges(unittest.TestCase):
    def test_overlap_never_bends_an_elbow_backward_or_off_its_hinge(self):
        straight = {"right_hand": {"direction": [0.2, -1, 0]}, "left_hand": {"direction": [-0.2, -1, 0]}}
        beats = [Beat(id="a", t=0, dur=0, body=dict(straight, feet="planted"))]
        for i, turn in enumerate((45, -45, 45, 0)):
            beats.append(Beat(id=f"w{i}", t=0.25 * (i + 1), dur=0, body={"pelvis": {"turn": turn}, "spine": {"turn": turn}}))
        rig = LIB.rig("r15_native")
        for overlap in (0.45, 1.5):
            plan = Plan(name="whip", rig="r15_native", beats=beats, polish={"overlap": overlap})
            _, b = bake(plan)
            for joint, (axis, _) in hinges(rig).items():
                if joint not in ("RightLowerArm", "LeftLowerArm"):
                    continue
                for q in b.local_quats[joint]:
                    bend = flexion(q, axis)
                    self.assertGreater(math.degrees(bend), -0.01, (overlap, joint))
                    self.assertLess(K.q_angle_deg(q, K.q_axis_angle(axis, bend)), 0.01, (overlap, joint))


class Reach(unittest.TestCase):
    def test_arm_length_is_the_true_straight_reach(self):
        rig = LIB.rig("r15_native")
        limb = anatomy(rig).limbs["right_hand"]
        upper, lower, _ = _limb_vectors(rig, limb)
        reference = body_reference(rig)
        self.assertAlmostEqual(reference["arm_length"], round(_max_reach(rig, limb), 3))
        self.assertLess(reference["arm_length"], K.vlen(upper) + K.vlen(lower) - 0.05)

    def test_default_direction_reach_is_reachable(self):
        from animation_mcp.body_pose import solve_body
        rig = LIB.rig("r15_native")
        result = solve_body(rig, {"right_hand": {"direction": [0.1, -1, -0.15]},
                                  "left_hand": {"direction": [0, 0, -1]},
                                  "right_foot": {"direction": [0.2, -1, -0.3]}}, {}, (0, 0, 0))
        self.assertEqual({r["control"]: r["status"] for r in result.report},
                         {"right_hand": "reached", "left_hand": "reached", "right_foot": "reached"})


class Craft(unittest.TestCase):
    def strike(self, load):
        base = {"pelvis": {"offset": [0, -0.22, 0], "turn": 30}, "spine": {"turn": 0}, **GUARD,
                "left_foot": {"at": [-0.45, 0, -0.6], "turn": 15}, "right_foot": {"at": [0.6, 0, 0.45], "turn": 45}}
        plan = Plan(name="cross", rig="r15_native", beats=[
            Beat(id="guard", t=0, dur=0, body=base),
            Beat(id="load", t=0.25, dur=0, body=dict(GUARD, **load)),
            Beat(id="cross", t=0.37, dur=0, ease="cubic_in", hold=0.03, body={
                "pelvis": {"offset": [0, -0.3, -0.25], "turn": -15}, "spine": {"turn": -20, "lean": 10},
                "right_hand": {"at": [0.05, 4.3, -2.3], "elbow": "down"}}),
            Beat(id="recover", t=0.8, dur=0, body=dict(GUARD, pelvis={"offset": [0, -0.22, 0], "turn": 30},
                                                        spine={"turn": 0, "lean": 0}))])
        prog, b = bake(plan)
        return craft_review(b, prog, plan, LIB.rig("r15_native"), limit=20)["notes"]

    def test_a_hip_coil_counts_as_anticipation(self):
        coiled = self.strike({"pelvis": {"offset": [0, -0.24, 0], "turn": 45}, "spine": {"turn": 12}})
        flat = self.strike({"pelvis": {"offset": [0, -0.22, 0], "turn": 30}, "spine": {"turn": 0}})
        self.assertNotIn("anticipation", [n["principle"] for n in coiled])
        self.assertIn("anticipation", [n["principle"] for n in flat])

    def test_hips_that_finish_turning_before_the_hit_still_count(self):
        base = {"pelvis": {"offset": [0, -0.22, 0], "turn": 30}, "spine": {"turn": 0}, **GUARD,
                "left_foot": {"at": [-0.45, 0, -0.6], "turn": 15}, "right_foot": {"at": [0.6, 0, 0.45], "turn": 45}}
        hips = {"pelvis": {"offset": [0, -0.3, -0.2], "turn": -15}, "spine": {"turn": -20, "lean": 8}}
        for hips_time in (0.32, 0.34, 0.36):
            plan = Plan(name="hips", rig="r15_native", beats=[
                Beat(id="guard", t=0, dur=0, body=base),
                Beat(id="load", t=0.27, dur=0, body=dict(GUARD, pelvis={"offset": [0, -0.24, 0], "turn": 45},
                                                         spine={"turn": 12})),
                Beat(id="hips", t=hips_time, dur=0, ease="cubic_in", body=hips),
                Beat(id="cross", t=0.40, dur=0, ease="cubic_in", hold=0.03, body={
                    "right_hand": {"at": [0.05, 4.3, -2.3], "elbow": "down"}}),
                Beat(id="recover", t=0.8, dur=0, body=dict(GUARD, pelvis={"offset": [0, -0.22, 0], "turn": 30},
                                                            spine={"turn": 0, "lean": 0}))])
            prog, b = bake(plan)
            notes = craft_review(b, prog, plan, LIB.rig("r15_native"), limit=20)["notes"]
            self.assertNotIn("anticipation", [n["principle"] for n in notes], hips_time)

    def test_a_crouch_gets_one_overlap_note(self):
        # Two body-speed peaks settle on the same frame; that is one observation.
        plan = Plan(name="crouch", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"feet": "planted"}),
            Beat(id="b", t=0.5, dur=0, body={"pelvis": {"offset": [0, -0.8, 0]}, "spine": {"lean": 15}})])
        prog, b = bake(plan)
        notes = craft_review(b, prog, plan, LIB.rig("r15_native"), limit=50)["notes"]
        seen = [(n["principle"], n["observation"]) for n in notes]
        self.assertEqual(len(seen), len(set(seen)), seen)
        self.assertEqual([p for p, _ in seen].count("overlap"), 1, seen)


if __name__ == "__main__":
    unittest.main()
