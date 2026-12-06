"""The fast, quiet edit loop (M3): field-level batch edits, warnings that report only what changed,
and stable-path Studio import. Small synthetic fixtures; Studio is never touched (mocked or Lune)."""

import asyncio
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import server as api
from animation_mcp import warning_ledger as W

ROOT = Path(__file__).resolve().parents[1]
LUNE = shutil.which("lune") or (str(Path.home() / ".aftman" / "bin" / "lune.exe")
                                if (Path.home() / ".aftman" / "bin" / "lune.exe").is_file() else None)


def call(tool_name, **args):
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    if isinstance(result, list):
        return result
    return json.loads(result) if isinstance(result, str) else result


def payload_of(code):
    """The DATA payload of a Studio operation (the IO source embedded before it holds JSONDecode too)."""
    tail = code.split("local DATA=game:GetService('HttpService'):JSONDecode(", 1)[1]
    eq = re.match(r"\[(=+)\[", tail)
    return json.loads(tail[eq.end():].split("]" + eq.group(1) + "]", 1)[0])


def is_play_probe(code):
    return code.startswith("return game:GetService('HttpService'):JSONEncode({running=")


def raw(tool_name, **args):
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    return asyncio.run(result) if inspect.isawaitable(result) else result


CATCH = [
    {"id": "ready", "time": 0.0, "body": {"pelvis": {"offset": [0, 0.1, -0.05], "turn": -20, "lean": 4, "tilt": 1},
                                          "right_hand": {"at": [0.55, 4.8, -1.35], "from": "ground"}}},
    {"id": "catch", "time": 0.3, "body": {"pelvis": {"offset": [0, 0.08, -0.04], "turn": -18, "lean": 3, "tilt": 0.5},
                                          "right_hand": {"at": [0.6, 4.7, -1.3], "from": "ground"}}},
    {"id": "carry", "time": 0.6, "body": {"head": {"turn": 10}}},
    {"id": "settle", "time": 1.0, "body": {"pelvis": {"turn": -10, "lean": 2}, "right_hand": {"at": [0.9, 4.5, -1.2]}}},
]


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

    def session(self, poses=CATCH, name="Catch"):
        s = call("create_rig_session", rig="r6_classic", engine="fallback")
        call("author_poses", session_id=s["session_id"], name=name, poses=poses)
        return s["session_id"]

    def body(self, sid, beat):
        plan = call("get_plan", session_id=sid)["plan"]
        return next(b for b in plan["beats"] if b["id"] == beat)["body"]


class EditPoses(Base):
    def test_set_one_field_leaves_the_rest_of_the_control_untouched(self):
        # The classic failure: edit_pose replaces the whole pelvis (lean, tilt reset; offset dropped).
        sid = self.session()
        call("edit_poses", session_id=sid, beats=["ready"], set={"pelvis.turn": -6})
        self.assertEqual(self.body(sid, "ready")["pelvis"], {"offset": [0, 0.1, -0.05], "turn": -6, "lean": 4, "tilt": 1})
        other = self.session()
        call("edit_pose", session_id=other, beat_id="ready", body={"pelvis": {"turn": -6}})
        self.assertEqual(self.body(other, "ready")["pelvis"], {"turn": -6})  # edit_pose is kept as it was

    def test_add_applies_a_delta_to_each_beats_effective_value_in_one_revision(self):
        sid = self.session()
        before = call("get_session_status", session_id=sid)["revision"]
        out = call("edit_poses", session_id=sid, from_beat="ready", to_beat="settle",
                   add={"pelvis.turn": 14, "right_hand.at": [0.65, 0.05, 0]})
        self.assertEqual(out["revision"], before + 1)
        self.assertEqual(out["edited"], 4)
        self.assertEqual(self.body(sid, "ready")["pelvis"]["turn"], -6)
        self.assertEqual(self.body(sid, "catch")["pelvis"]["turn"], -4)
        self.assertEqual(self.body(sid, "settle")["pelvis"], {"turn": 4, "lean": 2})
        # 'carry' had no pelvis or hand: it gains the held rotation and the carried hand, with only the
        # named field moved (its body position still carries from 'catch', as it did)
        carry = self.body(sid, "carry")
        self.assertEqual(carry["pelvis"], {"turn": -4, "lean": 3, "tilt": 0.5})
        self.assertEqual(carry["right_hand"], {"at": [1.25, 4.75, -1.3], "from": "ground"})
        self.assertEqual(carry["head"], {"turn": 10})
        self.assertEqual(self.body(sid, "settle")["right_hand"], {"at": [1.55, 4.55, -1.2]})

    def test_remove_and_errors(self):
        sid = self.session()
        call("edit_poses", session_id=sid, beats=["ready", "catch"], remove=["pelvis.tilt"])
        self.assertNotIn("tilt", self.body(sid, "ready")["pelvis"])
        self.assertEqual(self.body(sid, "ready")["pelvis"]["lean"], 4)
        rev = call("get_session_status", session_id=sid)["revision"]
        for bad in (dict(beats=["nope"], set={"pelvis.turn": 1}),
                    dict(beats=["ready"], set={"pelvis.spin": 1}),
                    dict(beats=["ready"], set={"wings.flap": 1}),
                    dict(beats=["ready"], set={"pelvis.turn": 1}, add={"pelvis.turn": 2}),
                    dict(beats=["ready"], add={"right_hand.at": [1, 2]}),
                    dict(from_beat="settle", to_beat="ready", add={"pelvis.turn": 1}),
                    dict(beats=["ready"])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                call("edit_poses", session_id=sid, **bad)
        self.assertEqual(call("get_session_status", session_id=sid)["revision"], rev)  # nothing was written

    def test_joint_and_beat_fields(self):
        sid = self.session([{"time": 0, "joints": {"Head": [0, 10, 0]}}, {"time": 0.5, "joints": {"Head": [0, 20, 0]}},
                            {"time": 1.0, "joints": {"Left Arm": [10, 0, 0]}}])
        call("edit_poses", session_id=sid, beats=["pose_1", "pose_2"], add={"joints.Head": [5, 0, 0]},
             set={"ease": "cubic_out"})
        plan = call("get_plan", session_id=sid)["plan"]
        self.assertEqual(plan["beats"][1]["joints"]["Head"], [5, 20, 0])
        self.assertEqual(plan["beats"][2]["joints"]["Head"], [5, 20, 0])  # carried from pose_1, then added
        self.assertEqual({b["ease"] for b in plan["beats"][1:]}, {"cubic_out"})
        with self.assertRaises(ValueError):
            call("edit_poses", session_id=sid, beats=["pose_1"], set={"time": 1.2})  # past the next pose


class ReportOnlyWhatChanged(Base):
    def far_hand(self):
        return {"right_hand": {"at": [1.2, 4.0, -2.4]}}  # a rigid R6 arm falls 0.88 studs short

    def test_edit_results_list_new_worsened_resolved_and_count_unchanged(self):
        sid = self.session([{"id": "a", "time": 0, "body": self.far_hand()},
                            {"id": "b", "time": 0.5, "body": self.far_hand()},
                            {"id": "c", "time": 1.0, "body": {"head": {"turn": 5}}}])
        out = call("edit_poses", session_id=sid, beats=["a"], add={"right_hand.at": [0, 0, -0.8]})  # 0.88 -> 1.66
        self.assertEqual(out["warnings"], [])
        self.assertEqual([w["key"] for w in out["warnings_worsened"]], ["compile:aimed:right_hand@a"])
        self.assertEqual(out["warnings_unchanged"], 1)  # beat b's warning is counted, not repeated
        self.assertNotIn("@b", json.dumps(out["warnings_worsened"]))
        out = call("edit_poses", session_id=sid, beats=["a"], add={"right_hand.at": [0, 0, 0.1]})  # 1.66 -> 1.57
        self.assertEqual(out["warnings_worsened"], [])
        self.assertEqual(out["warnings_unchanged"], 2)
        out = call("edit_poses", session_id=sid, beats=["c"], set={"right_hand.at": [1.2, 4.0, -3.0]})
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("beat 'c' right_hand", out["warnings"][0])
        out = call("edit_poses", session_id=sid, beats=["a", "b", "c"], remove=["right_hand.at"])  # the hands drop out
        self.assertEqual(sorted(out["warnings_resolved"]),
                         ["compile:aimed:right_hand@a", "compile:aimed:right_hand@b", "compile:aimed:right_hand@c"])
        everything = call("edit_poses", session_id=sid, beats=["c"], add={"head.turn": 1}, verbose=True)
        self.assertIn("needs_attention", everything)

    def test_the_baseline_comes_from_the_saved_parent_when_nothing_was_stored(self):
        sid = self.session([{"id": "a", "time": 0, "body": self.far_hand()},
                            {"id": "b", "time": 0.5, "body": self.far_hand()}])
        session = api.registry.resolve(sid)
        session.ledger.clear()  # as if the parent's keys were never stored (an older session)
        out = call("edit_poses", session_id=sid, beats=["b"], add={"right_hand.at": [0.1, 0, 0]})
        self.assertEqual(out["warnings"], [])  # both warnings existed in the parent snapshot
        self.assertEqual(out["warnings_unchanged"] + len(out["warnings_worsened"]), 2)

    def test_solve_reports_changes_and_verbose_everything(self):
        sid = self.session([{"id": "a", "time": 0, "body": self.far_hand()},
                            {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}])
        first = call("solve_animation", session_id=sid)
        self.assertEqual(len(first["warnings"]), 1)  # new since the empty parent
        call("edit_poses", session_id=sid, beats=["b"], set={"head.turn": 8})
        quiet = call("solve_animation", session_id=sid)
        self.assertEqual(quiet["warnings"], [])
        self.assertEqual(quiet["warnings_unchanged"], 1)
        loud = call("solve_animation", session_id=sid, verbose=True)
        self.assertEqual(len(loud["warnings"]), 1)

    def test_critique_keeps_fails_and_status_lists_unchanged_by_key(self):
        sid = self.session([{"id": "a", "time": 0, "joints": {"Right Arm": [0, 0, 0]}},
                            {"id": "b", "time": 0.5, "joints": {"Right Arm": [0, 0, 0]}},
                            {"id": "c", "time": 0.5167, "joints": {"Right Arm": [-150, 0, 0]}, "ease": "linear"},
                            {"id": "d", "time": 1.0, "joints": {"Right Arm": [-150, 0, 0], "Head": [0, 5, 0]}}])
        first = call("critique_motion", session_id=sid)
        self.assertTrue([f for f in first["findings"] if f["gate"] == "joint_motion"])  # new: shown in full
        call("edit_poses", session_id=sid, beats=["d"], set={"joints.Head": [0, 9, 0]})
        second = call("critique_motion", session_id=sid)
        self.assertFalse([f for f in second["findings"] if f["gate"] == "joint_motion"])
        self.assertTrue([k for k in second["findings_unchanged"] if k.startswith("joint_motion:Right_Arm")])
        self.assertEqual(second["mechanical_status"], first["mechanical_status"])
        self.assertEqual(second["changes"]["baseline_revision"], call("get_session_status", session_id=sid)["revision"] - 1)
        full = call("critique_motion", session_id=sid, verbose=True)
        self.assertTrue([f for f in full["findings"] if f["gate"] == "joint_motion"])

    def test_support_moves_are_surfaced(self):
        # Planted rigid R6 legs place the body: a 20 degree hip turn shifts it about 0.08 studs ('placed').
        feet = {"right_foot": {"at": [0.5, 0, 0]}, "left_foot": {"at": [-0.5, 0, 0]}}
        sid = self.session([{"id": "a", "time": 0, "body": dict(feet)}, {"id": "b", "time": 0.5, "body": dict(feet)}])
        out = call("edit_poses", session_id=sid, beats=["b"], set={"pelvis.turn": 20})
        self.assertEqual([m["beat"] for m in out["support_moves"]], ["b"])
        self.assertTrue(0.05 <= out["support_moves"][0]["moved"] < 0.25, out["support_moves"])
        self.assertEqual(out["warnings"], [])  # a placed move is not a warning
        again = call("edit_poses", session_id=sid, beats=["b"], set={"pelvis.turn": 21})
        self.assertNotIn("support_moves", again)  # unchanged: not repeated

    def test_keys_carry_no_numbers_and_map_frames_to_beats(self):
        class P:
            warnings = ["beat 'a' right_hand: aimed by 0.1273 studs - rigid arm points at the target",
                        "beat 'b': windup 30ms is under the 4-frame floor"]
            body = []
            beat_meta = {"a": {"frame": 10, "start": 0, "end": 12}, "b": {"frame": 30, "start": 13, "end": 40}}
        keys = [i["key"] for i in W.compile_items(P)]
        self.assertEqual(keys, ["compile:aimed:right_hand@a", "compile:windup@b"])
        report = {"findings": [{"gate": "joint_motion", "severity": "warn", "frames": [31], "metric": 4.0,
                                "message": "Right Arm has abrupt rotation; inspect"}], "craft": {"notes": []}}
        self.assertEqual(W.finding_items(report, P)[0]["key"], "joint_motion:Right_Arm@b")
        d = W.diff([dict(key="k", severity="warn", measure=1.3, text="")], [dict(key="k", severity="warn", measure=1.0, text="")])
        self.assertEqual(d["worsened"][0]["key"], "k")
        d = W.diff([dict(key="k", severity="warn", measure=1.2, text="")], [dict(key="k", severity="warn", measure=1.0, text="")])
        self.assertEqual(d["unchanged"], ["k"])


class CarriesLikeTheSolve(Base):
    """M3 review: edit_poses reads effective values the way the solve carries controls. Each case edits
    a session and compares the solved rotation at the beat with a plan that writes the intended
    control out in full."""

    FULL = {"offset": [0, 0.1, -0.05], "turn": 10, "lean": 8, "tilt": 4}

    def solved(self, sid, joint_kind, beat):
        from animation_mcp.body_pose import anatomy
        from animation_mcp.compiler import compile_plan

        session = api.registry.resolve(sid)
        prog = compile_plan(session.plan, session.lib)
        a = anatomy(session.lib.rig(session.plan.rig))
        joint = {"pelvis": a.pelvis, "head": a.head}[joint_kind]
        frame = prog.beat_frames[beat]
        return max((k for k in prog.fk_keys if k.joint == joint and k.frame <= frame), key=lambda k: k.frame).quat

    def check(self, poses, edit, oracle, beat, kind="pelvis"):
        from animation_mcp import kinematics as K

        sid = self.session(poses)
        out = call("edit_poses", session_id=sid, **edit)
        expected = self.session(oracle)
        self.assertLess(K.q_angle_deg(self.solved(sid, kind, beat), self.solved(expected, kind, beat)), 0.01,
                        (self.body(sid, beat), self.body(expected, beat)))
        return sid, out

    def test_a_held_rotation_is_copied_in_before_one_field_changes(self):
        a = {"id": "a", "time": 0, "body": {"pelvis": dict(self.FULL)}}
        b = {"id": "b", "time": 0.5, "body": {"pelvis": {"offset": [0, 0.05, 0]}}}
        # set turn on a beat whose pelvis only moves the body: lean 8 and tilt 4 stay (they dropped to 0)
        self.check([a, b], dict(beats=["b"], set={"pelvis.turn": 20}),
                   [a, {**b, "body": {"pelvis": {"offset": [0, 0.05, 0], "turn": 20, "lean": 8, "tilt": 4}}}], "b")
        self.check([a, b], dict(beats=["b"], add={"pelvis.turn": 14}),
                   [a, {**b, "body": {"pelvis": {"offset": [0, 0.05, 0], "turn": 24, "lean": 8, "tilt": 4}}}], "b")
        c = {"id": "c", "time": 1.0, "body": {"head": {"turn": 5}}}
        self.check([a, b, c], dict(beats=["c"], add={"pelvis.turn": 14}),
                   [a, b, {**c, "body": {"head": {"turn": 5}, "pelvis": {"turn": 24, "lean": 8, "tilt": 4}}}], "c")

    def test_a_field_a_named_rotation_leaves_out_is_zero(self):
        a = {"id": "a", "time": 0, "body": {"pelvis": {"turn": 10, "lean": 6, "tilt": 3}}}
        b = {"id": "b", "time": 0.5, "body": {"pelvis": {"lean": 5}}}  # solves with turn 0 and tilt 0
        self.check([a, b], dict(beats=["b"], add={"pelvis.turn": 14}),
                   [a, {**b, "body": {"pelvis": {"turn": 14, "lean": 5}}}], "b")
        settle = {"id": "s", "time": 1.0, "body": {"pelvis": {"turn": -10, "lean": 2}}}
        self.check([a, settle], dict(beats=["s"], add={"pelvis.tilt": 2}),
                   [a, {**settle, "body": {"pelvis": {"turn": -10, "lean": 2, "tilt": 2}}}], "s")
        c = {"id": "c", "time": 1.0, "body": {"head": {"turn": 5}}}
        self.check([a, b, c], dict(beats=["c"], add={"pelvis.turn": 14}),
                   [a, b, {**c, "body": {"head": {"turn": 5}, "pelvis": {"turn": 14, "lean": 5}}}], "c")
        h1 = {"id": "a", "time": 0, "body": {"head": {"turn": 20, "nod": 10}}}
        h2 = {"id": "b", "time": 0.5, "body": {"head": {"turn": 5}}}  # nod 0
        self.check([h1, h2], dict(beats=["b"], add={"head.nod": 4}),
                   [h1, {**h2, "body": {"head": {"turn": 5, "nod": 4}}}], "b", kind="head")

    def test_turning_a_look_at_head_keys_it_by_turn_and_nod_from_the_aimed_angles(self):
        look = {"head": {"look_at": [3, 4.5, -6]}}
        sid = self.session([{"id": "a", "time": 0, "body": look}, {"id": "b", "time": 0.5, "body": look}])
        aimed = next(c for r in api.registry.resolve(sid).program.body if r["beat"] == "b"
                     for c in r["controls"] if c["control"] == "head") if api.registry.resolve(sid).program else None
        if aimed is None:
            call("solve_animation", session_id=sid)
            aimed = next(c for r in api.registry.resolve(sid).program.body if r["beat"] == "b"
                         for c in r["controls"] if c["control"] == "head")
        out = call("edit_poses", session_id=sid, beats=["b"], set={"head.turn": -30})
        self.assertEqual(self.body(sid, "b")["head"], {"turn": -30, "nod": aimed["nod"], "tilt": 0.0})
        self.assertIn("instead of look_at", out["notes"][0])
        expected = self.session([{"id": "a", "time": 0, "body": look},
                                 {"id": "b", "time": 0.5, "body": {"head": {"turn": -30, "nod": aimed["nod"]}}}])
        from animation_mcp import kinematics as K

        self.assertLess(K.q_angle_deg(self.solved(sid, "head", "b"), self.solved(expected, "head", "b")), 0.01)
        # tilt works with look_at: it stays aimed
        out = call("edit_poses", session_id=sid, beats=["a"], set={"head.tilt": 5})
        self.assertEqual(self.body(sid, "a")["head"], {"look_at": [3, 4.5, -6], "tilt": 5})

    def test_removing_the_last_rotation_field_says_what_the_beat_now_holds(self):
        a = {"id": "a", "time": 0, "body": {"pelvis": dict(self.FULL)}}
        b = {"id": "b", "time": 0.5, "body": {"pelvis": {"offset": [0, 0.05, 0], "turn": -20}}}
        sid = self.session([a, b])
        out = call("edit_poses", session_id=sid, beats=["b"], remove=["pelvis.turn"])
        self.assertEqual(self.body(sid, "b")["pelvis"], {"offset": [0, 0.05, 0]})
        self.assertEqual(out["notes"], ["b: pelvis rotation is now held from beat 'a' (turn 10, lean 8, tilt 4); "
                                        "set the pelvis fields to 0 to zero it instead"])

    def test_add_to_a_joint_keyed_as_a_quaternion(self):
        import math

        yaw30 = [0.0, math.sin(math.radians(15)), 0.0, math.cos(math.radians(15))]
        sid = self.session([{"id": "a", "time": 0, "joint_quaternions": {"Head": yaw30}},
                            {"id": "b", "time": 0.5, "joints": {"Left Arm": [10, 0, 0]}}])
        call("edit_poses", session_id=sid, beats=["a", "b"], add={"joints.Head": [0, 2, 0]})
        plan = call("get_plan", session_id=sid)["plan"]
        for beat in plan["beats"]:
            self.assertEqual([round(v, 6) for v in beat["joints"]["Head"]], [0, 32, 0])
            self.assertNotIn("Head", beat.get("joint_quaternions", {}))

    def test_setting_a_limb_mode_switches_it(self):
        sid = self.session([{"id": "a", "time": 0, "body": {"right_hand": {"direction": [0, 0, -1], "reach": 0.9,
                                                                           "from": "chest"}}}])
        call("edit_poses", session_id=sid, beats=["a"], set={"right_hand.at": [1.2, 4.0, -1.0]})
        self.assertEqual(self.body(sid, "a")["right_hand"], {"at": [1.2, 4.0, -1.0]})


class LedgerFixes(Base):
    """M3 review: worse means worse for each check, measures that are not numbers, keys without
    ordinals, every craft note keyed, and a baseline that is the plan the edit started from."""

    class Prog:
        fps = 60
        beat_meta = {"a": {"frame": 10, "start": 0, "end": 12}, "b": {"frame": 30, "start": 13, "end": 40}}

    def item(self, gate, metric, check=None):
        fd = dict(gate=gate, severity="warn", frames=[20], metric=metric, message="Speed contrast is low",
                  **({"check": check} if check else {}))
        return W.finding_item(fd, self.Prog)

    def test_worse_follows_each_checks_direction(self):
        self.assertEqual(W.diff([self.item("floaty", 1.67)], [self.item("floaty", 1.25)])["worsened"], [])
        self.assertEqual(len(W.diff([self.item("floaty", 1.0)], [self.item("floaty", 2.0)])["worsened"]), 1)
        self.assertEqual(len(W.diff([self.item("foot_sliding", 1.3)], [self.item("foot_sliding", 1.0)])["worsened"]), 1)
        cadence = W.diff([self.item("timing_rhythm", 0.9, "cadence")], [self.item("timing_rhythm", 0.3, "cadence")])
        self.assertEqual(cadence["worsened"], [])  # outside a range on either side: the measure says nothing

    def test_measures_that_are_not_numbers_do_not_break_the_diff(self):
        note = dict(principle="power", check="chain_order", subject="right_hand", frames=[10, 20], time=0.5,
                    metric={"pelvis": 18, "chest": 12}, observation="x")
        items = W.finding_items({"findings": [], "craft": {"notes": [note]}}, self.Prog)
        d = W.diff(items, items)
        self.assertEqual(d["unchanged"], ["craft:power:chain_order:right_hand@b"])

    def test_keys_carry_no_ordinals_and_one_key_is_one_item(self):
        notes = [dict(principle="spacing", subject="right_hand", frames=[f - 1, f], time=f / 60, metric=m,
                      observation="x") for f, m in ((20, 0.4), (25, 0.9))]
        items = W.finding_items({"findings": [], "craft": {"notes": notes}}, self.Prog)
        self.assertEqual([(i["key"], i["measure"], i["count"]) for i in items], [("craft:spacing:right_hand@b", 0.9, 2)])
        self.assertFalse(any(re.search(r"#\d", i["key"]) for i in items))

    def test_a_note_merging_moments_keys_each_so_a_new_worse_moment_resolves_nothing(self):
        before = dict(principle="self_collision", parts=["Right Arm", "Head"], frames=[30, 31], spans=[[30, 31]],
                      time=30 / 60, metric=0.2, observation="x")
        after = dict(before, frames=[2, 31], spans=[[2, 3], [30, 31]], time=2 / 60, metric=0.37)  # worse, in a
        old = W.finding_items({"findings": [], "craft": {"notes": [before]}}, self.Prog)
        new = W.finding_items({"findings": [], "craft": {"notes": [after]}}, self.Prog)
        d = W.diff(new, old)
        self.assertEqual(d["resolved"], [])  # the moment in b is still there
        self.assertEqual([i["key"] for i in d["new"]], ["craft:self_collision:Right Arm+Head@a"])
        self.assertEqual(d["unchanged"], ["craft:self_collision:Right Arm+Head@b"])

    def test_a_note_whose_moment_moves_to_another_beat_is_moved_not_resolved_and_new(self):
        before = dict(principle="self_collision", parts=["Right Arm", "Head"], frames=[30, 31], spans=[[30, 31]],
                      time=30 / 60, metric=0.2, observation="x")
        after = dict(before, frames=[8, 9], spans=[[8, 9]], time=8 / 60, metric=0.3)  # the edit shifted it into a
        d = W.diff(W.finding_items({"findings": [], "craft": {"notes": [after]}}, self.Prog),
                   W.finding_items({"findings": [], "craft": {"notes": [before]}}, self.Prog))
        self.assertEqual((d["new"], d["resolved"]), ([], []))
        self.assertEqual(d["moved"], [dict(key="craft:self_collision:Right Arm+Head@a",
                                           **{"from": "craft:self_collision:Right Arm+Head@b"},
                                           before=0.2, now=0.3, worse=True)])

    def test_a_note_keys_by_its_moment_not_its_search_window(self):
        note = dict(principle="power", check="arm_only", subject="right_hand", frames=[2, 31], time=31 / 60,
                    metric=3.0, observation="x")  # the window starts in beat a; the hit is in beat b
        self.assertEqual(W.note_item(note, self.Prog)["key"], "craft:power:arm_only:right_hand@b")

    def test_critique_after_an_edit_on_a_combat_combo_with_a_power_chain_note(self):
        sid = call("create_rig_session", rig="r15_blocky", engine="fallback")["session_id"]
        call("compose_move", session_id=sid, name="combo", template="m1_combo",
             strikes=["jab_l", "cross_r", "hook_l", "uppercut_r"])
        first = call("critique_motion", session_id=sid, verbose=True)
        self.assertTrue([n for n in first["craft"]["notes"] if isinstance(n.get("metric"), dict)])
        self.assertEqual(first["craft"]["more"], 0)  # verbose: every note
        beat = call("get_plan", session_id=sid)["plan"]["beats"][0]["id"]
        call("update_beat", session_id=sid, beat_id=beat, hold=0.6)
        quiet = call("critique_motion", session_id=sid)  # crashed: abs() of a dict measure
        session = api.registry.resolve(sid)
        now = {i["key"] for i in W.finding_items(session.last_critique, session.program)}
        self.assertFalse(set(quiet["changes"]["resolved"]) & now)  # nothing still present is called resolved
        self.assertLessEqual(len(quiet["craft"]["notes"]), api.CRAFT_NOTES_SHOWN)

    def write_older_record(self, sid, decoy_hand=None):
        """Make the saved session look saved by other code, optionally with the user's later history
        (a different plan) sitting at the next revision number."""
        state = Path(os.environ["ANIMMCP_STATE_DIR"])
        record = json.loads((state / f"{sid}.json").read_text(encoding="utf-8"))
        record["implementation_hash"] = "older code"
        (state / f"{sid}.json").write_text(json.dumps(record), encoding="utf-8")
        if decoy_hand is not None:
            decoy = json.loads(json.dumps(record))
            decoy["revision"] = record["revision"] + 1
            decoy["plan"]["beats"][0]["body"]["right_hand"]["at"] = decoy_hand
            (state / sid / f"r{decoy['revision']}.json").write_text(json.dumps(decoy), encoding="utf-8")
        api.registry.shutdown()
        api.registry.live.clear()
        return state, record

    def far(self):
        return [{"id": "a", "time": 0, "body": {"right_hand": {"at": [1.2, 4.0, -2.4]}}},
                {"id": "b", "time": 0.5, "body": {"right_hand": {"at": [1.2, 4.0, -2.4]}}}]

    def test_an_edit_on_a_session_opened_by_new_code_diffs_against_the_plan_it_opened(self):
        sid = self.session(self.far())
        state, record = self.write_older_record(sid, decoy_hand=[0.5, 3.5, -1.0])  # the decoy reaches: no warning
        rev = record["revision"]
        # the revision the scene showed still names that plan, though opening it bumps the revision
        out = call("edit_poses", session_id=sid, expected_revision=rev, beats=["b"], add={"right_hand.at": [0.05, 0, 0]})
        self.assertEqual(out["revision"], rev + 2)
        self.assertEqual(out["warnings"], [])  # a's warning is not new: the parent is the opened plan
        self.assertEqual(out["warnings_unchanged"] + len(out["warnings_worsened"]), 2)
        self.assertNotIn("warnings_baseline", out)
        parent = json.loads((state / sid / f"r{rev + 1}.json").read_text(encoding="utf-8"))
        self.assertEqual(parent["plan"], record["plan"])
        with self.assertRaises(ValueError):  # once edited, the old revision no longer names the plan
            call("edit_poses", session_id=sid, expected_revision=rev, beats=["b"], add={"right_hand.at": [0.05, 0, 0]})

    def test_without_any_saved_history_the_opened_plan_is_still_the_baseline(self):
        sid = self.session(self.far())
        state, record = self.write_older_record(sid)
        shutil.rmtree(state / sid)  # only the current record was copied
        out = call("edit_poses", session_id=sid, beats=["b"], add={"right_hand.at": [0.05, 0, 0]})
        self.assertEqual(out["warnings"], [])
        self.assertNotIn("warnings_baseline", out)

    def test_an_unreadable_parent_is_reported_not_treated_as_empty(self):
        sid = self.session(self.far())
        session = api.registry.resolve(sid)
        session.ledger.clear()
        state = Path(os.environ["ANIMMCP_STATE_DIR"])
        (state / sid / f"r{session.revision}.json").write_text("{not json", encoding="utf-8")
        out = call("edit_poses", session_id=sid, beats=["b"], add={"right_hand.at": [0.05, 0, 0]})
        self.assertIn("unavailable", out["warnings_baseline"])
        self.assertEqual(len(out["warnings"]), 2)  # nothing to compare with: every warning is listed


IMPORT_HARNESS = r'''
local roblox = require("@lune/roblox")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local process = require("@lune/process")
local args = serde.decode("json", fs.readFile(process.args[1]))
local game = roblox.Instance.new("DataModel")
game.Name = "AnimMCP Scratch"
local storage = game:GetService("ReplicatedStorage")
local moonshot = roblox.Instance.new("Folder"); moonshot.Name = "Moonshot"; moonshot.Parent = storage
local clips = roblox.Instance.new("Folder"); clips.Name = "Clips"; clips.Parent = moonshot
local env = setmetatable({ game = game, Enum = roblox.Enum, Instance = roblox.Instance, CFrame = roblox.CFrame,
	Vector3 = roblox.Vector3 }, { __index = _G })
local IO = luau.load(fs.readFile(args.io), { debugName = "AnimationIO", environment = env })()
local out = {}
local function try(label, f)
	local ok, result = pcall(f)
	out[label] = ok and result or { error = tostring(result) }
end
local options = { path = { "ReplicatedStorage", "Moonshot", "Clips" }, name = "C_Finale", replace = false,
	imported_at = "2026-10-12T00:00:00+00:00", register_temporary = false }
try("first", function() return IO.importSequenceAt(args.first, options) end)
local first = clips:FindFirstChild("C_Finale")
-- something in the game holds a reference to the sequence
local ref = roblox.Instance.new("ObjectValue"); ref.Name = "Ref"; ref.Value = first; ref.Parent = moonshot
try("again_without_replace", function() return IO.importSequenceAt(args.second, options) end)
options.replace = true
options.imported_at = "2026-10-12T00:05:00+00:00"
try("replace", function() return IO.importSequenceAt(args.second, options) end)
local now = clips:FindFirstChild("C_Finale")
out.same_instance = (now == first) and (ref.Value == now)
out.attributes = { session = now:GetAttribute("AnimMCPSession"), revision = now:GetAttribute("AnimMCPRevision"),
	source_hash = now:GetAttribute("AnimMCPSourceHash"), imported_at = now:GetAttribute("AnimMCPImportedAt") }
local count, firstTime, lastTime = 0, math.huge, -math.huge
for _, child in now:GetChildren() do
	if child:IsA("Keyframe") then
		count += 1
		firstTime = math.min(firstTime, child.Time); lastTime = math.max(lastTime, child.Time)
	end
end
out.keyframes = count; out.last_time = lastTime
options.expected_place = "Moonshot"
try("wrong_place", function() return IO.importSequenceAt(args.first, options) end)
out.revision_after_wrong_place = now:GetAttribute("AnimMCPRevision")
options.expected_place = nil
local blocker = roblox.Instance.new("Folder"); blocker.Name = "NotASequence"; blocker.Parent = clips
options.name = "NotASequence"
try("not_a_sequence", function() return IO.importSequenceAt(args.first, options) end)
options.name = "Fresh"; options.path = { "ReplicatedStorage", "Missing" }
try("missing_parent", function() return IO.importSequenceAt(args.first, options) end)
print(serde.encode("json", out))
'''


class StablePathImport(Base):
    def animation(self, sid):
        from animation_mcp.roblox_export import build_anim_json

        call("solve_animation", session_id=sid)
        session = api.registry.resolve(sid)
        data = build_anim_json(session.bake, session.program, session.plan, session.lib.rig(session.plan.rig))
        data["provenance"] = session.provenance()
        return data

    @unittest.skipUnless(LUNE, "Lune is not installed")
    def test_luau_import_rebuilds_in_place_and_refuses_other_places_and_instances(self):
        sid = self.session()
        first = self.animation(sid)
        call("edit_poses", session_id=sid, beats=["settle"], add={"pelvis.turn": 10})
        second = self.animation(sid)
        args = Path(self.temp.name) / "import_args.json"
        args.write_text(json.dumps(dict(io=str(ROOT / "roblox" / "AnimationIO.luau"), first=first, second=second)))
        harness = Path(self.temp.name) / "import_check.luau"
        harness.write_text(IMPORT_HARNESS, encoding="utf-8")
        result = subprocess.run([LUNE, "run", str(harness), str(args)], capture_output=True, text=True,
                                encoding="utf-8", timeout=120, cwd=self.temp.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["first"]["status"], "created", out["first"])
        self.assertEqual(out["first"]["sequence_path"], "ReplicatedStorage.Moonshot.Clips.C_Finale")
        self.assertEqual(out["first"]["place"], "AnimMCP Scratch")
        self.assertIn("pass replace=true", out["again_without_replace"]["error"])
        self.assertEqual(out["replace"]["status"], "replaced")
        self.assertTrue(out["same_instance"])  # references to the sequence survive the re-import
        self.assertEqual(out["attributes"], dict(session=sid, revision=second["provenance"]["revision"],
                                                 source_hash=second["provenance"]["source_hash"],
                                                 imported_at="2026-10-12T00:05:00+00:00"))
        self.assertEqual(out["keyframes"], out["replace"]["keyframes"])
        self.assertIn('not "Moonshot"', out["wrong_place"]["error"])
        self.assertEqual(out["revision_after_wrong_place"], second["provenance"]["revision"])  # untouched
        self.assertIn("not a KeyframeSequence", out["not_a_sequence"]["error"])
        self.assertIn("Missing path segment", out["missing_parent"]["error"])

    def test_dry_run_never_touches_studio_and_returns_the_payload(self):
        sid = self.session()
        rev = call("get_session_status", session_id=sid)["revision"]
        boom = AsyncMock(side_effect=AssertionError("Studio must not be called"))
        with patch("animation_mcp.studio_adapter.studio_call", boom):
            out = call("import_animation_to_studio", studio_id="", session_id=sid, expected_revision=rev,
                       target_path="ReplicatedStorage.Moonshot.Clips", name="C_Finale", replace=True, dry_run=True,
                       expected_place="AnimMCP Scratch")
        boom.assert_not_called()
        self.assertEqual(out["status"], "dry_run")
        self.assertFalse(out["studio_touched"])
        self.assertEqual(out["target"], "ReplicatedStorage.Moonshot.Clips.C_Finale")
        payload = json.loads(Path(out["payload_file"]).read_text())
        self.assertEqual(payload["options"]["expected_place"], "AnimMCP Scratch")
        self.assertEqual(payload["animation"]["provenance"]["source_hash"], out["attributes"]["AnimMCPSourceHash"])
        # each target keeps its own receipt; the default target is named as the import would name it
        with patch("animation_mcp.studio_adapter.studio_call", boom):
            default = call("import_animation_to_studio", studio_id="", session_id=sid, expected_revision=rev,
                           dry_run=True)
        self.assertNotEqual(default["payload_file"], out["payload_file"])
        self.assertTrue(Path(out["payload_file"]).is_file())
        source_hash = default["attributes"]["AnimMCPSourceHash"]
        self.assertEqual(default["target"], f"ServerStorage.AnimMCP.{sid}.Catch_r{rev}_{source_hash[:12]}")

    def test_stable_path_import_sends_the_checked_operation_and_keeps_a_receipt(self):
        sid = self.session()
        rev = call("get_session_status", session_id=sid)["revision"]
        sent = []

        async def studio(tool, args, studio_id=None):
            sent.append(args)
            data = payload_of(args["code"])
            return dict(status="replaced", sequence_path="X", source_hash=data["animation"]["provenance"]["source_hash"])

        with patch("animation_mcp.studio_adapter.studio_call", studio):
            out = call("import_animation_to_studio", studio_id="s1", session_id=sid, expected_revision=rev,
                       target_path=["ReplicatedStorage", "Moonshot", "Clips"], name="C_Finale", replace=True,
                       expected_place="AnimMCP Scratch")
        self.assertEqual(out["status"], "replaced")
        self.assertTrue(Path(out["receipt"]).is_file())
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["datamodel_type"], "Edit")
        self.assertIn("IO.importSequenceAt", sent[0]["code"])
        self.assertEqual(payload_of(sent[0]["code"])["options"]["expected_place"], "AnimMCP Scratch")
        self.assertIn("return IO.importSequenceAt(DATA.animation,DATA.options)", sent[0]["code"])
        with self.assertRaises(ValueError):
            call("import_animation_to_studio", studio_id="s1", session_id=sid, expected_revision=rev, replace=True)

    def fake_studio(self, playing, calls, shown="AnimMCP Scratch"):
        """Studio as it answers in Play: the listing shows the place's name, and the running game's
        datamodel is named "Game", so a place guard checked there refuses (as AnimationIO does)."""
        async def studio(tool, args, studio_id=None):
            if tool == "list_roblox_studios":
                calls.append("listing")
                return {"studios": [{"id": "s1", "name": shown}, {"id": "s2", "name": "VFX_TEST (placeId: 1)"}]}
            calls.append(args["datamodel_type"])
            if is_play_probe(args["code"]):
                if not playing["on"]:
                    raise RuntimeError("Studio MCP: no Server datamodel outside Play")
                return {"running": True}
            options = payload_of(args["code"])["options"]
            name = "Game" if args["datamodel_type"] == "Server" else "AnimMCP Scratch"
            if options.get("expected_place") not in (None, name):
                raise RuntimeError(f'Studio MCP: Refused: this place is "{name}", not "{options["expected_place"]}"')
            return dict(status="replaced", sequence_path="X",
                        source_hash=payload_of(args["code"])["animation"]["provenance"]["source_hash"])
        return studio

    def test_live_swap_during_play_queues_the_edit_write(self):
        sid = self.session()
        rev = call("get_session_status", session_id=sid)["revision"]
        calls = []
        playing = {"on": True}
        with patch("animation_mcp.studio_adapter.studio_call", self.fake_studio(playing, calls)):
            out = call("import_animation_to_studio", studio_id="s1", session_id=sid, expected_revision=rev,
                       target_path="ReplicatedStorage.Moonshot.Clips", name="C_Finale", replace=True, live=True,
                       expected_place="AnimMCP Scratch")
            self.assertEqual(out["status"], "live_swapped_edit_pending")
            # probe, the Studio's shown name (the running game's datamodel is "Game"), then its copy
            self.assertEqual(calls, ["Server", "listing", "Server"])
            with self.assertRaises(RuntimeError):
                call("apply_pending_studio_imports", studio_id="s1")  # still playing
            playing["on"] = False
            done = call("apply_pending_studio_imports", studio_id="s1")
        self.assertEqual(done["applied"][0]["target"], "ReplicatedStorage.Moonshot.Clips.C_Finale")
        self.assertEqual(done["pending"], 0)
        self.assertEqual(calls[-1], "Edit")  # the queued Edit write, its place guard checked against game.Name

    def test_a_live_swap_into_another_studio_is_refused_before_any_change(self):
        sid = self.session()
        rev = call("get_session_status", session_id=sid)["revision"]
        calls = []
        with patch("animation_mcp.studio_adapter.studio_call", self.fake_studio({"on": True}, calls, shown="Moonshot")):
            with self.assertRaisesRegex(ValueError, 'Refused: this Studio shows "Moonshot", not "AnimMCP Scratch"'):
                call("import_animation_to_studio", studio_id="s1", session_id=sid, expected_revision=rev,
                     target_path="ReplicatedStorage.Moonshot.Clips", name="C_Finale", replace=True, live=True,
                     expected_place="AnimMCP Scratch")
        self.assertEqual(calls, ["Server", "listing"])  # nothing written, nothing queued
        self.assertEqual(call("apply_pending_studio_imports", studio_id="s1")["applied"], [])

    def test_a_live_import_outside_play_is_an_ordinary_edit_import(self):
        sid = self.session()
        rev = call("get_session_status", session_id=sid)["revision"]
        calls = []
        with patch("animation_mcp.studio_adapter.studio_call", self.fake_studio({"on": False}, calls)):
            out = call("import_animation_to_studio", studio_id="s1", session_id=sid, expected_revision=rev,
                       target_path="ReplicatedStorage.Moonshot.Clips", name="C_Finale", replace=True, live=True,
                       expected_place="AnimMCP Scratch")
        self.assertEqual(out["status"], "replaced")
        self.assertEqual(calls, ["Server", "Edit"])  # the probe finds no running game

    def test_a_studio_refusal_arrives_as_itself_not_as_a_task_group_error(self):
        from contextlib import asynccontextmanager
        from types import SimpleNamespace

        from animation_mcp import studio_adapter as SA

        def result(text, error=False):
            return SimpleNamespace(content=[SimpleNamespace(text=text)], isError=error, structuredContent=None)

        @asynccontextmanager
        async def stdio(params):
            try:
                yield None, None
            except Exception as error:  # the client's task group wraps an error raised in its body
                raise ExceptionGroup("unhandled errors in a TaskGroup", [error]) from None

        class Session:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def initialize(self):
                pass

            async def list_tools(self):
                return SimpleNamespace(tools=[SimpleNamespace(name="execute_luau"),
                                              SimpleNamespace(name="list_roblox_studios")])

            async def call_tool(self, name, args):
                if name == "list_roblox_studios":
                    return result(json.dumps({"studios": [{"id": "s1", "name": "Place1"}]}))
                return result('Refused: this place is "Game", not "Place1"; nothing was changed', error=True)

        with patch.object(SA, "discover_studio", return_value="StudioMCP.exe"), \
                patch.object(SA, "stdio_client", stdio), patch.object(SA, "ClientSession", Session):
            code = dict(studio_id="s1", datamodel_type="Server", code="return 1")
            with self.assertRaisesRegex(RuntimeError, 'Refused: this place is "Game", not "Place1"'):
                asyncio.run(SA.studio_call("execute_luau", code, "s1"))
            with self.assertRaisesRegex(ValueError, "stale"):
                asyncio.run(SA.studio_call("execute_luau", dict(code, studio_id="gone"), "gone"))
            self.assertEqual(asyncio.run(SA.studio_name("s1")), "Place1")


if __name__ == "__main__":
    unittest.main()
