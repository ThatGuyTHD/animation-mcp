"""Per-channel control (channels.py, docs/animator_upgrade/design_m1.md): keys per body control, channel
offsets and eases, stepped spans, the dope sheet, and the old behaviour kept for existing plans.

The diagnosis this answers: a body pose keyed every joint, so a breakdown that named one hand pinned the
torso, head and legs at their previous values until that frame (23 deg on the torso in the verify-first
probe). With keying "channels" a pose keys only what it names.
"""

import asyncio
import copy
import inspect
import json
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import server as api
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.schemas import Beat, HitPause, MarkerSpec, Plan

LIB = Library()


def call(tool_name, **args):
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    return json.loads(result) if isinstance(result, str) and result.lstrip().startswith("{") else result


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def qangle(p, q):
    return math.degrees(2 * math.acos(min(1.0, abs(sum(a * b for a, b in zip(p, q))))))


A = dict(pelvis={"turn": 0}, spine={"lean": 0}, head={"turn": 0},
         right_hand={"direction": [0.15, -1, 0]}, left_hand={"direction": [-0.15, -1, 0]},
         left_foot={"at": [-0.5, 0, -0.3]}, right_foot={"at": [0.5, 0, 0.3]})
B = dict(pelvis={"turn": 40}, spine={"lean": 12}, head={"turn": -20},
         right_hand={"direction": [0.1, 0.2, -1], "from": "ground"}, left_hand={"direction": [-0.15, -1, 0]})
BREAKDOWN = {"right_hand": {"direction": [0.8, -0.2, -0.6], "from": "ground"}}

GUARD = dict(pelvis={"turn": 20}, head={"look_at": [0, 4.4, -3]},
             right_hand={"direction": [-0.32, 0.45, -1]}, left_hand={"direction": [0.25, 0.55, -1]},
             left_foot={"at": [-0.6, 0, -0.55]}, right_foot={"at": [0.7, 0, 0.45]})
LOAD = dict(pelvis={"turn": 28}, head={"look_at": [0, 4.4, -3]},
            right_hand={"direction": [-0.32, 0.45, -1]}, left_hand={"direction": [0.25, 0.55, -1]})
CROSS = dict(pelvis={"turn": -18}, spine={"lean": 8}, head={"look_at": [0, 4.4, -3]},
             right_hand={"direction": [-0.05, 0.12, -1], "from": "ground"}, left_hand={"direction": [0.32, 0.45, -1]})
RECOVER = {k: v for k, v in GUARD.items() if k not in ("left_foot", "right_foot")}


def ab(rig, keying, breakdown):
    beats = [Beat(id="A", t=0, dur=0, ease="spline", body=A)]
    if breakdown:
        beats.append(Beat(id="bd", t=0.25, dur=0, ease="spline", body=BREAKDOWN))
    beats.append(Beat(id="B", t=0.5, dur=0, ease="spline", body=B))
    return Plan(name="t", rig=rig, fps=60, keying=keying, beats=beats)


def combo(cross, pauses=(), keying="pose"):
    beats = [Beat(id="guard", t=0, dur=0, ease="spline", body=GUARD),
             Beat(id="load", t=0.2, dur=0, ease="spline", body=LOAD),
             Beat(id="cross", t=0.4, dur=0, ease="cubic_in", body=cross, tags=["effector:right_hand"]),
             Beat(id="recover", t=0.8, dur=0, ease="spline", body=RECOVER)]
    return Plan(name="t", rig="r6_classic", fps=60, beats=beats, keying=keying,
                markers=[MarkerSpec(at_beat="cross", name="Hit", value="2")],
                hit_pauses=[HitPause(at_beat="cross", frames=f) for f in pauses])


class SparseKeys(unittest.TestCase):
    def test_a_hand_only_breakdown_leaves_the_rest_of_the_body_alone(self):
        for rig in ("r6_classic", "r15_native"):
            _, without = bake(ab(rig, "channels", False))
            _, with_bd = bake(ab(rig, "channels", True))
            arms = {j for j in without.joints if "Arm" in j or "Hand" in j}
            rest = [j for j in without.joints if j not in arms]
            worst = max(qangle(without.local_quats[j][f], with_bd.local_quats[j][f])
                        for j in rest for f in range(without.frames))
            root = max(math.dist(without.root_pos[f], with_bd.root_pos[f]) for f in range(without.frames))
            self.assertLess(worst, 0.5, rig)
            self.assertLess(root, 0.01, rig)
            arm = "Right Arm" if rig == "r6_classic" else "RightUpperArm"
            moved = max(qangle(without.local_quats[arm][f], with_bd.local_quats[arm][f]) for f in range(without.frames))
            self.assertGreater(moved, 20, f"{rig}: the breakdown still moves its hand")

    def test_pose_keying_is_the_default_and_still_holds_unnamed_controls(self):
        _, without = bake(ab("r6_classic", "pose", False))
        _, with_bd = bake(ab("r6_classic", "pose", True))
        held = max(qangle(without.local_quats["Head"][f], with_bd.local_quats["Head"][f]) for f in range(without.frames))
        self.assertGreater(held, 5)  # a pose-keyed breakdown holds the head (today's behaviour, unchanged)

    def test_existing_plans_serialise_without_the_new_fields(self):
        plan = ab("r6_classic", "pose", True)
        data = plan.to_dict()
        for key in ("keying", "steps", "automation"):
            self.assertNotIn(key, data)
        self.assertTrue(all("keying" not in b for b in data["beats"]))
        channels = ab("r6_classic", "channels", True).to_dict()
        self.assertEqual(channels["keying"], "channels")
        self.assertEqual(Plan.from_dict(channels).keying, "channels")

    def test_auto_steps_still_fire_when_only_a_foot_is_keyed(self):
        for rig in ("r6_classic", "r15_native"):
            beats = [Beat(id="a", t=0, dur=0, ease="spline", body={"left_foot": {"at": [-0.5, 0, 0]},
                                                                  "right_foot": {"at": [0.5, 0, 0]}}),
                     Beat(id="b", t=0.3, dur=0, ease="spline", body={"right_hand": {"direction": [0.2, 0.3, -1]}}),
                     Beat(id="c", t=0.6, dur=0, ease="spline", body={"right_foot": {"at": [0.5, 0, -0.8], "lift": 0.3}})]
            prog, b = bake(Plan(name="t", rig=rig, fps=60, keying="channels", beats=beats))
            self.assertIn("right_foot", [s["control"] for s in prog.steps], rig)
            tip = "Right LegTip" if rig == "r6_classic" else "RightFoot"
            self.assertAlmostEqual(b.world_pos[tip][-1][2], -0.8, delta=0.05)


class Offsets(unittest.TestCase):
    def test_the_hips_lead_and_the_hit_limb_keeps_its_frame_and_aim(self):
        base_prog, base = bake(combo(CROSS))
        lead = {**CROSS, "pelvis": {"turn": -18, "offset_frames": -2}, "spine": {"lean": 8, "offset_frames": -2}}
        prog, b = bake(combo(lead))
        self.assertEqual([h["frame"] for h in prog.hits], [h["frame"] for h in base_prog.hits])
        arrival = min(f for f in range(12, 30) if qangle(b.local_quats["Torso"][f], base.local_quats["Torso"][24]) < 0.5)
        self.assertEqual(arrival, 22)

        def aim(bk, f):
            v = [t - s for s, t in zip(bk.world_pos["Right Arm"][f], bk.world_pos["Right ArmTip"][f])]
            n = math.sqrt(sum(x * x for x in v))
            return [x / n for x in v]
        cos = sum(x * y for x, y in zip(aim(base, 24), aim(b, 24)))
        self.assertLess(math.degrees(math.acos(min(1.0, cos))), 0.5)
        outside = max(qangle(base.local_quats[j][f], b.local_quats[j][f]) for j in base.joints
                      for f in list(range(0, 13)) + list(range(48, base.frames)))
        self.assertLess(outside, 0.5)

    def test_an_offset_on_the_hit_limb_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "striking limb"):
            compile_plan(combo({**CROSS, "right_hand": {**CROSS["right_hand"], "offset_frames": 2}}), LIB)

    def test_an_offset_past_the_neighbouring_key_is_rejected_with_its_name(self):
        with self.assertRaisesRegex(ValueError, r"neighbouring key at frame 12 \(beat 'load'\)"):
            compile_plan(combo({**CROSS, "left_hand": {**CROSS["left_hand"], "offset_frames": -13}}), LIB)

    def test_a_hit_pause_freezes_every_channel_also_one_arriving_late(self):
        late = {**CROSS, "left_hand": {**CROSS["left_hand"], "offset_frames": 3}}
        prog, b = bake(combo(late, pauses=[4]))
        pa, pb = prog.pauses[0]
        for j in ("Left Arm", "Right Arm", "Left Leg", "Right Leg"):  # Torso/Head carry the hit-stop shake
            moved = max(qangle(b.local_quats[j][pa], b.local_quats[j][f]) for f in range(pa, pb + 1))
            self.assertLess(moved, 0.01, j)
        _, still = bake(combo(CROSS, pauses=[4]))
        arrival = min(f for f in range(pb, pb + 10)
                      if qangle(b.local_quats["Left Arm"][f], still.local_quats["Left Arm"][pb]) < 0.5)
        self.assertEqual(arrival, pb + 3)

    def test_a_late_channel_wraps_across_a_loop_seam(self):
        for keying in ("pose", "channels"):
            beats = [Beat(id="a", t=0, dur=0, ease="sine_in_out", body=GUARD),
                     Beat(id="b", t=0.5, dur=0, ease="sine_in_out", body={**LOAD, "head": {"turn": 30}}),
                     Beat(id="c", t=1.0, dur=0, ease="sine_in_out",
                          body={**RECOVER, "head": {"look_at": [0, 4.4, -3], "offset_frames": 6}})]
            prog, b = bake(Plan(name="t", rig="r6_classic", fps=60, loop=True, beats=beats, keying=keying))
            seam = max(qangle(b.local_quats[j][0], b.local_quats[j][b.frames - 1]) for j in b.joints)
            self.assertLess(seam, 0.01, keying)
            self.assertLess(math.dist(b.root_pos[0], b.root_pos[-1]), 0.001, keying)

    def test_a_channel_ease_shapes_only_that_channel(self):
        plain = combo(CROSS)
        eased = combo({**CROSS, "left_hand": {**CROSS["left_hand"], "ease": "linear"}})
        _, b0 = bake(plain)
        _, b1 = bake(eased)
        self.assertGreater(max(qangle(b0.local_quats["Left Arm"][f], b1.local_quats["Left Arm"][f])
                               for f in range(18, 24)), 1.0)
        self.assertLess(max(qangle(b0.local_quats["Torso"][f], b1.local_quats["Torso"][f])
                            for f in range(b0.frames)), 1e-4)


class Retimed(unittest.TestCase):
    """offset_keeps "pose": the channel's own curve is retimed between its neighbouring poses."""

    def test_the_same_pose_arrives_early_and_nothing_outside_the_span_moves(self):
        _, base = bake(combo(CROSS))
        early = {**CROSS, "head": {**CROSS["head"], "offset_frames": -3, "offset_keeps": "pose"}}
        prog, b = bake(combo(early))
        self.assertLess(qangle(b.local_quats["Head"][21], base.local_quats["Head"][24]), 0.01)
        for j in b.joints:
            for f in range(b.frames):
                if j == "Head" and 12 < f < 48:
                    continue
                self.assertLess(qangle(b.local_quats[j][f], base.local_quats[j][f]), 1e-4, (j, f))

    def test_live_polish_is_retimed_with_the_channel_and_left_alone_elsewhere(self):
        def polished(body):
            plan = combo(body)
            plan.polish = {"overlap": 0.7, "breathing": 0.3}
            return bake(plan)
        _, base = polished(CROSS)
        late = {**CROSS, "left_hand": {**CROSS["left_hand"], "offset_frames": 3, "offset_keeps": "pose"}}
        prog, b = polished(late)
        self.assertIn("Left Arm", prog.polish_warps)
        # the arm with its follow-through arrives exactly 3 frames late; nothing else changes at all
        self.assertLess(qangle(b.local_quats["Left Arm"][27], base.local_quats["Left Arm"][24]), 1e-3)
        for j in b.joints:
            for f in range(b.frames):
                if j == "Left Arm" and 12 < f < 48:
                    continue
                self.assertLess(qangle(b.local_quats[j][f], base.local_quats[j][f]), 1e-4, (j, f))
        twice = {**late, "head": {**CROSS["head"], "offset_frames": -2, "offset_keeps": "pose"}}
        _, b2 = polished(twice)
        self.assertLess(qangle(b2.local_quats["Head"][22], base.local_quats["Head"][24]), 1e-3)
        self.assertLess(qangle(b2.local_quats["Left Arm"][27], base.local_quats["Left Arm"][24]), 1e-3)

    def test_a_retimed_channel_still_respects_its_neighbours(self):
        with self.assertRaisesRegex(ValueError, "neighbouring key"):
            compile_plan(combo({**CROSS, "head": {**CROSS["head"], "offset_frames": -12, "offset_keeps": "pose"}}),
                         LIB)

    def test_offset_keeps_validates(self):
        plan = combo({**CROSS, "head": {**CROSS["head"], "offset_keeps": "elbow"}})
        self.assertTrue(any("offset_keeps" in p for p in plan.validate()))


class Automation(unittest.TestCase):
    def test_a_refused_stance_pivot_keeps_the_feet_and_is_reported(self):
        from animation_mcp.channels import adjustments

        fixture = Path(__file__).resolve().parents[1] / "docs/animator_upgrade/edit_suite/fixtures/T1.json"
        source = json.loads(fixture.read_text(encoding="utf-8"))["plan"]  # a baseline combo: the cross pivots
        plan = Plan.from_dict(source)
        prog, b = bake(plan)
        pivots = [a for a in adjustments(plan, prog) if a["kind"] == "stance_pivot"]
        self.assertTrue(pivots, "the cross pivots the R6 stance")
        refused = Plan.from_dict(source)
        refused.automation = {"refuse": [pivots[0]["id"]]}
        prog2, b2 = bake(refused)
        items = [a for a in adjustments(refused, prog2) if a["id"] == pivots[0]["id"]]
        self.assertTrue(items and items[0]["refused"])
        slid = max(math.dist(b2.world_pos[t][18], b2.world_pos[t][24]) for t in ("Right LegTip", "Left LegTip"))
        slid_before = max(math.dist(b.world_pos[t][18], b.world_pos[t][24]) for t in ("Right LegTip", "Left LegTip"))
        self.assertLess(slid, slid_before)

    def test_literal_refuses_every_refusable_kind_and_validates(self):
        plan = combo(CROSS)
        plan.automation = {"literal": True}
        self.assertEqual(plan.validate(), [])
        prog, _ = bake(plan)
        self.assertEqual(prog.polish, {})
        plan.automation = {"refuse": ["teleport"]}
        self.assertTrue(any("unknown kind" in p for p in plan.validate()))


class Steps(unittest.TestCase):
    def test_a_span_holds_drawings_and_keeps_its_end_poses(self):
        plan = combo(CROSS)
        plan.steps = [{"from_beat": "load", "to_beat": "recover", "drawings_per_second": 12}]
        prog, b = bake(plan)
        _, smooth = bake(combo(CROSS))
        span = prog.stepped[0]
        self.assertIn(24, span["drawings"])  # the Hit pose is a drawing on its own frame
        for f in range(span["start"], span["end"]):
            src = max(d for d in span["drawings"] if d <= f)
            for j in b.joints:
                self.assertLess(qangle(b.local_quats[j][f], b.local_quats[j][src]), 1e-4)
        for f in (span["start"], span["end"], 24):
            for j in b.joints:
                self.assertLess(qangle(b.local_quats[j][f], smooth.local_quats[j][f]), 1e-4)
        self.assertTrue(all(abs(y - x) <= 6 for x, y in zip(span["drawings"], span["drawings"][1:])))

    def test_steps_validate(self):
        plan = combo(CROSS)
        plan.steps = [{"from_beat": "nope", "to_beat": "recover", "drawings_per_second": 0}]
        problems = plan.validate()
        self.assertTrue(any("from_beat" in p for p in problems))
        self.assertTrue(any("drawings_per_second" in p for p in problems))


class Tools(unittest.TestCase):
    def setUp(self):
        self.sid = call("create_rig_session", rig="r6_classic", engine="fallback")["session_id"]
        call("author_poses", session_id=self.sid, name="combo", poses=[
            {"id": "guard", "time": 0, "body": GUARD}, {"id": "load", "time": 0.2, "body": LOAD},
            {"id": "cross", "time": 0.4, "ease": "cubic_in", "body": CROSS, "effector": "right_hand"},
            {"id": "recover", "time": 0.8, "body": RECOVER}])

    def test_edit_poses_sets_a_channel_offset_and_the_dope_sheet_shows_it(self):
        call("edit_poses", session_id=self.sid, beats=["cross"], set={"left_hand.offset_frames": 2})
        sheet = call("get_dope_sheet", session_id=self.sid, controls=["left_hand", "pelvis"])
        text = sheet["result"] if isinstance(sheet, dict) else sheet
        self.assertIn("offset +2", text)
        self.assertIn("f26", text)

    def test_a_timing_field_on_a_held_rotation_keeps_the_held_angles(self):
        call("edit_poses", session_id=self.sid, beats=["load"], remove=["pelvis.turn"])
        call("edit_poses", session_id=self.sid, beats=["load"], set={"spine.offset_frames": -1})
        plan = call("get_plan", session_id=self.sid)
        plan = plan.get("plan", plan)
        load = next(b for b in plan["beats"] if b["id"] == "load")
        self.assertEqual(load["body"]["spine"]["offset_frames"], -1)
        self.assertIn("turn", load["body"]["spine"])  # the held angles were written in

    def test_author_poses_keying_channels_and_rejected_offsets_leave_the_plan_alone(self):
        call("author_poses", session_id=self.sid, name="combo", keying="channels", poses=[
            {"id": "guard", "time": 0, "body": GUARD},
            {"id": "bd", "time": 0.2, "body": BREAKDOWN},
            {"id": "cross", "time": 0.4, "ease": "cubic_in", "body": CROSS, "effector": "right_hand"}])
        before = call("get_plan", session_id=self.sid)
        with self.assertRaises(Exception):
            call("edit_poses", session_id=self.sid, beats=["cross"], set={"right_hand.offset_frames": 3})
        self.assertEqual(call("get_plan", session_id=self.sid), before)

    def _bake_session(self):
        plan = call("get_plan", session_id=self.sid)
        return bake(Plan.from_dict(plan.get("plan", plan)))

    def test_pinned_polish_reproduces_the_springs_and_stops_them_reacting_to_edits(self):
        call("set_polish", session_id=self.sid, overlap=0.6, breathing=0.3)
        _, live = self._bake_session()
        call("set_polish", session_id=self.sid, pin=True)
        _, pinned = self._bake_session()
        for j in live.joints:
            for f in range(live.frames):
                self.assertLess(qangle(live.local_quats[j][f], pinned.local_quats[j][f]), 1e-3, (j, f))
        call("edit_poses", session_id=self.sid, beats=["load"], set={"ease": "cubic_in"})
        _, edited = self._bake_session()
        # the head and arms are not re-lagged after the load (they would be with live springs)
        for j in ("Head", "Left Arm", "Right Arm"):
            self.assertLess(max(qangle(pinned.local_quats[j][f], edited.local_quats[j][f])
                                for f in range(13, edited.frames)), 1e-3, j)
        call("set_polish", session_id=self.sid, pin=False)
        self.assertEqual(call("get_plan", session_id=self.sid).get("plan", {}).get("polish", None) or
                         call("get_plan", session_id=self.sid).get("polish"), {"overlap": 0.6, "breathing": 0.3})

    def test_still_holds_a_span_and_leaves_the_rest(self):
        call("set_polish", session_id=self.sid, overlap=0.8)
        call("set_polish", session_id=self.sid, pin=True)
        _, pinned = self._bake_session()
        call("set_polish", session_id=self.sid, still=[{"from_beat": "load", "to_beat": "cross", "controls": ["head"]}])
        _, still = self._bake_session()
        plan = call("get_plan", session_id=self.sid)
        plan = Plan.from_dict(plan.get("plan", plan))
        plan.pose_layers, plan.polish = [], {}
        _, base = bake(plan)

        def added(f):  # what the pinned polish adds to the head at frame f
            b, s = base.local_quats["Head"][f], still.local_quats["Head"][f]
            conj = (-b[0], -b[1], -b[2], b[3])
            x1, y1, z1, w1 = conj
            x2, y2, z2, w2 = s
            return (w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2, w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
                    w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2, w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2)
        drift = max(qangle(added(12), added(f)) for f in range(12, 25))
        self.assertLess(drift, 1e-3)  # the springs add one constant offset through the span
        for f in list(range(0, 12)) + list(range(28, still.frames)):
            self.assertLess(qangle(pinned.local_quats["Head"][f], still.local_quats["Head"][f]), 1e-4, f)

    def test_still_replaces_its_list_and_an_empty_list_clears_it(self):
        call("set_polish", session_id=self.sid, overlap=0.8)
        call("set_polish", session_id=self.sid, still=[{"beat": "load"}])
        call("set_polish", session_id=self.sid, still=[{"from_frame": 30, "to_frame": 40}])

        def windows():
            plan = call("get_plan", session_id=self.sid)
            plan = plan.get("plan", plan)
            layer = next(x for x in plan["pose_layers"] if x.get("id") == "pinned_polish")
            return [(w["start"], w["end"]) for w in layer.get("still", [])]
        self.assertEqual(windows(), [(30, 40)])
        call("set_polish", session_id=self.sid, still=[])
        self.assertEqual(windows(), [])

    def test_keep_neighbours_keeps_the_curve_past_the_neighbouring_keys(self):
        _, before = self._bake_session()
        call("edit_poses", session_id=self.sid, beats=["load"], set={"left_hand.direction": [0.6, 0.2, -1]},
             keep_neighbours=True)
        _, after = self._bake_session()
        for f in range(24, after.frames):  # past the next key (cross, frame 24)
            self.assertLess(qangle(before.local_quats["Left Arm"][f], after.local_quats["Left Arm"][f]), 1e-4, f)
        sheet = call("get_dope_sheet", session_id=self.sid, controls=["left_hand"])
        self.assertIn("pinned slopes", sheet["result"] if isinstance(sheet, dict) else sheet)

    def test_set_steps_and_set_keying(self):
        result = call("set_steps", session_id=self.sid, spans=[{"from_beat": "load", "to_beat": "recover"}])
        self.assertEqual(result["steps"][0]["drawings_per_second"], 12.0)
        result = call("set_keying", session_id=self.sid, keying="channels")
        self.assertEqual(result["keying"], "channels")
        with self.assertRaises(Exception):
            call("set_keying", session_id=self.sid, keying="bones")


if __name__ == "__main__":
    unittest.main()
