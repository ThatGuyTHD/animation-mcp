"""Regressions from the animtests R6 study (animtests/REPORT.md "What to fix"; NOTES issues 1-19).

Each class reproduces one defect on r6_classic with the inputs that showed it in the study (the
T5 ball pickup, the T2 impact hold, the T1 cross) and checks it is gone:

1. an assisted reach on straight legs folded the body into the floor without a word;
2. an R6 arm's `direction` aimed the shoulder-to-fist line, angling "straight ahead" blocks into
   the chest, and critique never flagged an arm inside the torso or head;
3. a hold restating the pose before it, with carried feet, spread the stance under a still pose;
4. a Hit on a cross was measured on the lead hand pulling back, and the striking limb could not be
   named from author_poses or add_markers;
5. an automatic over-the-top route with cubic_in leapt three studs in one frame;
6. scale_sanity read a Studio-measured rig's floor as 3 studs under the ground, and the first
   critique of a clip hid everything as unchanged.
"""

import asyncio
import copy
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
from animation_mcp import craft
from animation_mcp import kinematics as K
from animation_mcp import server as api
from animation_mcp.body_pose import _block_axis, anatomy, block_rotation, solve_body
from animation_mcp.compiler import compile_plan
from animation_mcp.critique import critique
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.limb_paths import strike_limb
from animation_mcp.schemas import Beat, MarkerSpec, Plan

LIB = Library()
R6 = LIB.rig("r6_classic")
FPS = 60


def call(tool_name, **args):
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    if isinstance(result, list):
        texts = [json.loads(x) for x in result if isinstance(x, str)]
        return {k: v for t in texts for k, v in t.items()}
    return json.loads(result) if isinstance(result, str) else result


def bake(plan, lib=LIB):
    prog = compile_plan(plan, lib)
    engine = FallbackEngine()
    engine.new_scene(lib.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def poses(beats, rig="r6_classic", **plan_args):
    return Plan(name=plan_args.pop("name", "regression"), rig=rig, fps=FPS, beats=[
        Beat(id=b["id"], t=b["t"], dur=0, hold=b.get("hold", 0), ease=b.get("ease", "spline"),
             body=b.get("body") or {}, joints=b.get("joints") or {}, root_offset=b.get("root_offset"),
             tags=b.get("tags") or []) for b in beats], **plan_args)


def frame_world(rig, b, f):
    return world_transforms(rig, {j: tuple(b.local_quats[j][f]) for j in b.joints}, tuple(b.root_pos[f]))


def controls(prog, beat):
    return {c["control"]: c for r in prog.body if r["beat"] == beat for c in r["controls"]}


def tilt(rot) -> float:
    up = K.qrot(rot, (0.0, 1.0, 0.0))
    return math.degrees(math.acos(max(-1.0, min(1.0, up[1]))))


def lowest_corner(rig, joint, pos, rot) -> float:
    part = rig.raw["parts"][joint]
    centre = K.vadd(pos[joint], K.qrot(rot[joint], K.vsub(tuple(part["center"]), rig.pivot(joint))))
    sx, sy, sz = part["size"]
    return min(K.vadd(centre, K.qrot(rot[joint], (dx * sx / 2, dy * sy / 2, dz * sz / 2)))[1]
               for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1))


def sole_slide(rig, b, leg, f0, f1, contact=0.06) -> float:
    """How far a planted sole slides over frames f0..f1: per frame, the least drift of the sole
    corners on the floor (animtests/tools/metrics.py 'planted_slide_total')."""
    ground = float(rig.raw.get("ground_y", 0.0))

    def corners(f):
        pos, rot = frame_world(rig, b, f)
        part = rig.raw["parts"][leg]
        centre = K.vadd(pos[leg], K.qrot(rot[leg], K.vsub(tuple(part["center"]), rig.pivot(leg))))
        return [K.vadd(centre, K.qrot(rot[leg], (x, -1.0, z))) for x in (-0.5, 0.5) for z in (-0.5, 0.5)]

    total, previous = 0.0, corners(f0)
    for f in range(f0 + 1, f1 + 1):
        now = corners(f)
        common = [i for i in range(4) if now[i][1] < ground + contact and previous[i][1] < ground + contact]
        if common:
            total += min(math.hypot(now[i][0] - previous[i][0], now[i][2] - previous[i][2]) for i in common)
        previous = now
    return total


class SessionBase(unittest.TestCase):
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


# ------------------------------------------------------------------ 1. assisted reach on straight legs
LOOK = {"look_at": [0.3, 0, -1.3]}
PICKUP = [  # animtests T5 (Muybridge plate 302) as authored: F3/F5 reach for the ball with assist
    {"id": "F1", "t": 0.0, "body": {"pelvis": {"lean": 5}, "head": LOOK, "right_hand": {"direction": [0.1, -1, 0.25]},
                                    "left_hand": {"direction": [-0.1, -1, -0.2]},
                                    "left_foot": {"at": [-0.45, 0, -0.35]}, "right_foot": {"at": [0.5, 0, 0.35]}}},
    {"id": "F3", "t": 0.2, "body": {"pelvis": {"lean": 40, "offset": [0, -0.2, 0]}, "head": LOOK,
                                    "right_hand": {"at": [0.3, 0.4, -1.3], "assist": True},
                                    "left_hand": {"direction": [-0.1, -1, -0.15]},
                                    "left_foot": {"at": [-0.5, 0, -0.5]}, "right_foot": {"at": [0.55, 0, 0.45]}}},
    {"id": "F5", "t": 0.4, "body": {"pelvis": {"lean": 70, "offset": [0, -0.45, 0]}, "head": LOOK,
                                    "right_hand": {"at": [0.3, 0.15, -1.3], "assist": True},
                                    "left_hand": {"direction": [0, -1, 0.2]}}},
    {"id": "F6", "t": 0.5, "body": {"pelvis": {"lean": 45, "offset": [0, -0.3, 0]}, "head": {"look_at": [0, 1.5, -4]},
                                    "right_hand": {"direction": [0.1, -1, -0.3]},
                                    "left_hand": {"direction": [-0.05, -1, 0.1]}}},
    {"id": "F7", "t": 0.6, "body": {"pelvis": {"lean": 20, "offset": [0, -0.15, 0]}, "head": {"look_at": [0, 4, -5]},
                                    "right_hand": {"direction": [0, -0.4, -1], "from": "ground"},
                                    "left_hand": {"direction": [-0.5, -0.8, 0.3]}}},
]


class AssistOnStraightLegs(unittest.TestCase):
    """REPORT P0 #1 / NOTES 19: reaching a ball on the floor dropped the root 1.21 studs, pitched
    the torso to -98 degrees and sank a leg 0.37 studs into the floor, reported as 'reached'."""

    @classmethod
    def setUpClass(cls):
        cls.prog, cls.bake = bake(poses(PICKUP))

    def test_placed_feet_hold_the_body_and_the_short_reach_is_reported(self):
        f3 = controls(self.prog, "F3")
        hand = f3["right_hand"]
        self.assertEqual(hand["status"], "unreachable", hand)
        self.assertIn("straight legs", hand["note"])
        self.assertGreater(hand["error"], 0.05)
        for foot in ("right_foot", "left_foot"):  # the placed feet stay where they were put
            self.assertEqual(f3[foot]["status"], "reached", f3[foot])
        self.assertTrue(any(w.startswith("beat 'F3' right_hand: unreachable") for w in self.prog.warnings))

    def test_carried_feet_spread_for_the_reach_and_the_torso_stops_short_of_folding(self):
        f5 = controls(self.prog, "F5")
        self.assertEqual(f5["right_hand"]["status"], "reached", f5["right_hand"])
        self.assertTrue(any(c["control"] == "feet" and "to bring the right hand" in c["note"]
                            for r in self.prog.body if r["beat"] == "F5" for c in r["controls"]))
        _, rot = frame_world(R6, self.bake, self.prog.beat_frames["F5"])
        self.assertLessEqual(tilt(rot["Torso"]), 85.0 + 0.1)

    def test_nothing_folds_past_horizontal_or_sinks_into_the_floor(self):
        last = self.prog.beat_frames["F7"]
        for f in range(last + 1):
            pos, rot = frame_world(R6, self.bake, f)
            self.assertLess(tilt(rot["Torso"]), 90.0, f)  # the collapse pitched it to 98 at the key
            for leg in ("Right Leg", "Left Leg", "Torso", "Head"):
                self.assertGreater(lowest_corner(R6, leg, pos, rot), -0.06, (f, leg))
        shins = craft._straight_shins(craft._Motion(self.bake, self.prog, poses(PICKUP), R6))
        self.assertLess(max((d for depths in shins.values() for d in depths.values()), default=0.0), 0.15)

    def test_the_assist_never_leans_the_chest_past_its_limit(self):
        a = anatomy(R6)
        result = solve_body(R6, {"pelvis": {"lean": 70}, "right_hand": {"at": [0.3, 0.2, -1.0], "assist": "rotate"}},
                            {}, (0.0, 0.0, 0.0), None, "lean")
        _, rot = world_transforms(R6, result.quats, (0.0, 0.0, 0.0))
        self.assertLessEqual(tilt(rot[a.chest]), 85.0 + 1e-3)
        hand = next(c for c in result.report if c["control"] == "right_hand")
        self.assertEqual(hand["assist"].get("pitch_limited"), 85.0, hand)


# ------------------------------------------------------------------ 2. R6 arm blocks
class ArmBlockAim(unittest.TestCase):
    """REPORT P0 #2 / NOTES 18: direction aimed the pivot-to-fist line, ~18 degrees off the arm
    block, so every 'straight ahead' arm angled into the chest (0.41-0.71 studs in every clip)."""

    def arm(self, direction, key="right_hand"):
        result = solve_body(R6, {key: {"direction": direction}}, {}, (0.0, 0.0, 0.0), None, "arm")
        pos, rot = world_transforms(R6, result.quats, (0.0, 0.0, 0.0))
        joint = anatomy(R6).limbs[key].joints[0]
        return pos, rot, joint

    def test_direction_lays_the_block_along_it_on_the_outer_side_of_the_shoulder(self):
        pos, rot, joint = self.arm([0, 0, -1])
        axis = K.qrot(rot[joint], _block_axis(R6, anatomy(R6).limbs["right_hand"]))
        self.assertGreater(K.vdot(axis, (0.0, 0.0, -1.0)), math.cos(math.radians(0.1)))
        fist = K.vadd(pos[joint], K.qrot(rot[joint], tuple(R6.chains["arm_r"]["effector_offset"])))
        self.assertAlmostEqual(fist[0] - pos[joint][0], 0.5, places=3)  # beside the chest, not into it
        for direction in ([0, 0, -1], [0, -1, 0], [0, 1, -0.05], [0, -0.3, 1]):  # the block hangs outside
            _, rot, joint = self.arm(direction)
            self.assertGreater(K.qrot(rot[joint], (1.0, 0.0, 0.0))[0], 0.7, direction)

    def test_block_rotation_is_exact_for_any_direction_and_at_target(self):
        rng = random.Random(7)
        for key in ("right_hand", "left_hand"):
            limb = anatomy(R6).limbs[key]
            axis, tip = _block_axis(R6, limb), K.vnorm(tuple(R6.chains[limb.chain]["effector_offset"]))
            for _ in range(300):
                d = K.vnorm((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1)))
                self.assertLess(K.vdist(K.qrot(block_rotation(R6, limb, d), axis), d), 1e-6)
                self.assertLess(K.vdist(K.qrot(block_rotation(R6, limb, d, along_block=False), tip), d), 1e-6)

    def test_straight_ahead_arms_stay_out_of_the_chest(self):
        prog, b = bake(poses([{"id": "a", "t": 0, "body": {"right_hand": {"direction": [0, 0, -1]},
                                                           "left_hand": {"direction": [0, 0, -1]}}},
                              {"id": "b", "t": 0.5, "body": {"right_hand": {"direction": [0, 0.3, -1]},
                                                             "left_hand": {"direction": [0, -0.3, -1]}}}]))
        arms = craft._straight_arms(craft._Motion(b, prog, poses([]), R6))
        self.assertLess(max((d for depths in arms.values() for d in depths.values()), default=0.0), 0.05)

    def test_critique_flags_an_arm_driven_into_the_torso(self):
        plan = poses([{"id": "a", "t": 0, "body": {"right_hand": {"direction": [0.3, -0.95, 0]}}},
                      {"id": "in", "t": 0.3, "hold": 0.2, "body": {"right_hand": {"direction": [-0.9, -0.25, -0.35]}}},
                      {"id": "b", "t": 0.8, "body": {"right_hand": {"direction": [0.3, -0.95, 0]}}}])
        prog, b = bake(plan)
        notes = [n for n in craft.craft_review(b, prog, plan, R6, limit=None)["notes"] if n["principle"] == "self_collision"]
        self.assertTrue(notes)
        self.assertEqual(set(notes[0]["parts"]), {"Right Arm", "Torso"})
        self.assertIn("direction", notes[0]["edit"])  # an R6 edit: aim the block, no elbow to bend


# ------------------------------------------------------------------ 3. a hold with carried feet
SLAM = {"pelvis": {"offset": [0, -0.6, -0.3], "lean": 58}, "head": {"look_at": [0, 0, -3]},
        "right_hand": {"direction": [0.12, -1, -0.8]}, "left_hand": {"direction": [-0.14, -1, -0.75]}}


class CarriedHold(unittest.TestCase):
    """REPORT P0 #3 / NOTES 12: an impact hold restating the slam's body with carried feet spread
    the stance instead of holding the body up as the slam did: 0.86-1.0 studs of slide while still."""

    def slam(self, hold_offset):
        hold = copy.deepcopy(SLAM)
        hold["pelvis"]["offset"] = hold_offset
        return poses([
            {"id": "stand", "t": 0, "body": {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}},
            {"id": "slam", "t": 0.3, "ease": "cubic_in", "body": {**SLAM, "left_foot": {"at": [-0.7, 0, -0.52]},
                                                                  "right_foot": {"at": [0.3, 0, 0.98]}}},
            {"id": "hold", "t": 0.6, "ease": "cubic_out", "body": hold},
            {"id": "recover", "t": 1.0, "body": {"pelvis": {"offset": [0, 0, 0], "lean": 0},
                                                 "left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}}])

    def test_the_hold_keeps_the_slams_resolution_and_the_feet_stay_put(self):
        prog, b = bake(self.slam([0, -0.6, -0.3]))
        slam, hold = controls(prog, "slam"), controls(prog, "hold")
        self.assertNotIn("feet", hold)  # no new stance under a still pose
        self.assertEqual(slam["pelvis"]["offset"], hold["pelvis"]["offset"])
        f0, f1 = prog.beat_frames["slam"], prog.beat_frames["hold"]
        for leg in ("Right Leg", "Left Leg"):
            self.assertLess(sole_slide(R6, b, leg, f0, f1), 0.05, leg)

    def test_a_slight_further_compression_is_still_the_same_hold(self):
        prog, b = bake(self.slam([0, -0.66, -0.3]))  # the study's first version: 0.06 lower
        self.assertNotIn("feet", controls(prog, "hold"))
        f0, f1 = prog.beat_frames["slam"], prog.beat_frames["hold"]
        self.assertLess(sole_slide(R6, b, "Right Leg", f0, f1), 0.05)

    def test_asking_clearly_lower_over_carried_feet_still_spreads_the_stance(self):
        prog, _ = bake(self.slam([0, -1.0, -0.3]))
        feet = controls(prog, "hold").get("feet")
        self.assertIsNotNone(feet)
        self.assertIn("stance spreads", feet["note"])


# ------------------------------------------------------------------ 4. the striking limb
CROSS_LOAD = {"pelvis": {"turn": 32}, "right_hand": {"direction": [0.4, -0.55, 0.73]},
              "left_hand": {"direction": [0.12, -0.05, -1], "from": "ground"}}
CROSS = {"pelvis": {"turn": -15, "lean": 10}, "right_hand": {"direction": [-0.05, 0.12, -1], "from": "ground"},
         "left_hand": {"direction": [0.2, -0.6, -0.78]}}


class StrikingLimb(SessionBase):
    """REPORT P0 #4 / NOTES 3: a cross was measured on the lead hand dropping back to its guard, and
    author_poses refused the effector tag the docs mention."""

    def test_a_lead_hand_dropping_back_is_not_the_strike(self):
        a = anatomy(R6)
        before = solve_body(R6, CROSS_LOAD, {}, (0.0, 0.0, 0.0), None, "load")
        after = solve_body(R6, CROSS, before.quats, (0.0, 0.0, 0.0), before.state, "cross")
        snaps = [({**{j: K.IDENTITY for j in R6.order}, **before.quats}, (0.0, 0.0, 0.0)),
                 ({**{j: K.IDENTITY for j in R6.order}, **before.quats, **after.quats}, (0.0, 0.0, 0.0))]
        self.assertEqual(strike_limb(R6, a, *snaps), "right_hand")

    def test_author_poses_and_add_markers_name_the_striking_limb(self):
        s = call("create_rig_session", rig="r6_classic", engine="fallback")
        sid = s["session_id"]
        call("author_poses", session_id=sid, name="cross", poses=[
            {"id": "load", "time": 0, "body": CROSS_LOAD},
            {"id": "cross", "time": 0.12, "ease": "cubic_in", "hold": 0.05, "body": CROSS, "effector": "right_hand"},
            {"id": "back", "time": 0.5, "body": CROSS_LOAD}])
        out = call("add_markers", session_id=sid, markers=[{"at_beat": "cross", "name": "Hit", "value": "2"}])
        self.assertEqual(out["hits"], [{"beat": "cross", "value": "2", "effector": "right_hand"}])
        with self.assertRaises(Exception):
            call("author_poses", session_id=sid, name="bad", poses=[{"time": 0, "body": CROSS, "effector": "elbow"}])
        # without one the hit is inferred and says so; a marker can name it
        call("author_poses", session_id=sid, name="plain", poses=[
            {"id": "load", "time": 0, "body": CROSS_LOAD}, {"id": "cross", "time": 0.12, "body": CROSS},
            {"id": "back", "time": 0.5, "body": CROSS_LOAD}])
        out = call("add_markers", session_id=sid, markers=[{"at_beat": "cross", "name": "Hit", "value": "1"}])
        self.assertTrue(out["hits"][0].get("inferred"), out)
        out = call("add_markers", session_id=sid, markers=[{"at_beat": "cross", "name": "SFX", "value": "whoosh",
                                                             "effector": "left_hand"}])
        self.assertEqual(out["hits"], [{"beat": "cross", "value": "1", "effector": "left_hand"}])
        plan = call("get_plan", session_id=sid)["plan"]
        self.assertIn("effector:left_hand", next(b for b in plan["beats"] if b["id"] == "cross")["tags"])
        status = call("get_session_status", session_id=sid)
        call("edit_pose", session_id=sid, expected_revision=status["revision"], beat_id="cross", effector="none")
        plan = call("get_plan", session_id=sid)["plan"]
        self.assertFalse([t for t in next(b for b in plan["beats"] if b["id"] == "cross")["tags"] if t.startswith("effector:")])

    def test_a_guessed_limb_never_auto_moves_the_cue(self):
        plan = poses([{"id": "load", "t": 0, "body": CROSS_LOAD},
                      {"id": "cross", "t": 0.2, "ease": "cubic_in", "body": CROSS},
                      {"id": "back", "t": 0.7, "body": CROSS_LOAD}],
                     markers=[MarkerSpec(at_beat="load", name="Hit", value="1", offset=0.1)])
        prog, b = bake(plan)
        self.assertTrue(prog.hits and prog.hits[0].get("inferred"))
        report = critique(b, prog, plan, R6)
        aligned = [fd for fd in report["findings"] if fd["gate"] == "marker_alignment"]
        for fd in aligned:
            self.assertIsNone(fd["fix"])
            self.assertIn("inferred", fd["message"])


# ------------------------------------------------------------------ 5. over-the-top routes
GUARD = {"left_foot": {"at": [-0.6, 0, -0.55]}, "right_foot": {"at": [0.7, 0, 0.45]}, "pelvis": {"turn": 20},
         "right_hand": {"direction": [-0.3, 0.45, -1]}, "left_hand": {"direction": [0.25, 0.55, -1]}}


def chamber_cross(ease, path=None):
    strike = {"pelvis": {"turn": -30, "lean": 10}, "right_hand": {"direction": [-0.05, 0.1, -1], "from": "ground"}}
    if path:
        strike["right_hand"]["path"] = path
    return poses([{"id": "guard", "t": 0, "body": GUARD},
                  {"id": "load", "t": 0.3, "body": {"pelvis": {"turn": 35}, "right_hand": {"direction": [0.1, -0.6, 0.6]}}},
                  {"id": "cross", "t": 0.4, "ease": ease, "hold": 0.05, "body": strike},
                  {"id": "back", "t": 0.8, "body": GUARD}],
                 markers=[MarkerSpec(at_beat="cross", name="Hit", value="1")])


def fist_steps(prog, b, first, last):
    tips = []
    for f in range(first, last + 1):
        pos, rot = frame_world(R6, b, f)
        tips.append(K.vadd(pos["Right Arm"], K.qrot(rot["Right Arm"], tuple(R6.chains["arm_r"]["effector_offset"]))))
    return [K.vdist(x, y) for x, y in zip(tips, tips[1:])]


class RouteJump(unittest.TestCase):
    """REPORT P0 #5 / NOTES 4: a Hit routed a cross from the hip over the top; on cubic_in's bunched
    progress the fist covered 3.08 studs in its last frame (184 studs/s)."""

    def test_an_automatic_route_that_would_leap_is_reported_and_the_shortest_swing_kept(self):
        prog, b = bake(chamber_cross("cubic_in"))
        self.assertEqual(prog.routes, [])
        hand = controls(prog, "cross")["right_hand"]
        self.assertEqual((hand["status"], hand["path"]), ("adjusted", "direct"))
        self.assertIn("kept the shortest swing", hand["note"])
        self.assertIn("in one frame", hand["note"])
        steps = fist_steps(prog, b, prog.beat_frames["load"], prog.beat_frames["cross"])
        self.assertLess(max(steps), 2.5)  # the route's last frame covered ~3 studs

    def test_a_route_on_an_even_ease_is_still_taken(self):
        prog, _ = bake(chamber_cross("spline"))
        self.assertEqual([(r["beat"], r["path"]) for r in prog.routes], [("cross", "over")])

    def test_an_asked_route_is_kept_and_its_leap_is_reported(self):
        prog, _ = bake(chamber_cross("cubic_in", path="over"))
        self.assertEqual([r["path"] for r in prog.routes], ["over"])
        hand = controls(prog, "cross")["right_hand"]
        self.assertEqual(hand["status"], "adjusted")
        self.assertIn("in one frame", hand["note"])


# ------------------------------------------------------------------ 6. scale sanity, first critique, docs
def lowered(raw, dy=-3.0):
    """A copy of a rig standing dy studs lower in its own space, as Studio measures R6 (floor -3)."""
    out = copy.deepcopy(raw)
    out["name"] = raw["name"] + "_measured"
    out["ground_y"] = float(raw.get("ground_y", 0.0)) + dy
    for joint in out["joints"].values():
        joint["pivot"] = [joint["pivot"][0], joint["pivot"][1] + dy, joint["pivot"][2]]
    for part in out.get("parts", {}).values():
        part["center"] = [part["center"][0], part["center"][1] + dy, part["center"][2]]
        if part.get("rest_cframe"):
            part["rest_cframe"][1] += dy
    out["anchors"] = {k: [v[0], v[1] + dy, v[2]] for k, v in out.get("anchors", {}).items()}
    return out


class QuickWins(SessionBase):
    def test_scale_sanity_measures_feet_from_the_rigs_own_floor(self):  # (a combat check)
        lib = Library()
        rig = RigProfile.load(lowered(R6.raw))
        lib._rigs[rig.name] = rig
        stand = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        plan = poses([{"id": "a", "t": 0, "body": stand}, {"id": "b", "t": 0.5, "body": {"pelvis": {"turn": 10}}}],
                     rig=rig.name, intent="combat")
        prog, b = bake(plan, lib)
        below = [fd for fd in critique(b, prog, plan, rig)["findings"] if fd.get("check") == "below_ground"]
        self.assertEqual(below, [])  # was: 'LeftFootTip' goes -2.90 studs below ground
        sunk = poses([{"id": "a", "t": 0, "joints": {"Torso": [0, 0, 0]}, "root_offset": [0, -0.5, 0]},
                      {"id": "b", "t": 0.5, "joints": {"Torso": [0, 5, 0]}, "root_offset": [0, -0.5, 0]}],
                     rig=rig.name, intent="combat")
        prog, b = bake(sunk, lib)
        below = [fd for fd in critique(b, prog, sunk, rig)["findings"] if fd.get("check") == "below_ground"]
        self.assertTrue(below)
        self.assertIn("0.50 studs below the floor", below[0]["message"])

    def test_the_first_critique_of_a_clip_lists_everything(self):
        sid = call("create_rig_session", rig="r6_classic", engine="fallback")["session_id"]
        clip = [{"id": "a", "time": 0, "body": {"right_hand": {"direction": [0.3, -0.95, 0]}}},
                {"id": "in", "time": 0.3, "hold": 0.2, "body": {"right_hand": {"direction": [-0.9, -0.25, -0.35]}}},
                {"id": "b", "time": 0.8, "body": {"right_hand": {"direction": [0.3, -0.95, 0]}}}]
        call("author_poses", session_id=sid, name="first", poses=clip)
        call("set_polish", session_id=sid, overlap=0.4)  # a revision the author never saw critiqued
        report = call("critique_motion", session_id=sid)
        self.assertIn("first critique", report["changes"]["baseline"])
        self.assertNotIn("findings_unchanged", report)
        self.assertTrue(any(n["principle"] == "self_collision" for n in report["craft"]["notes"]), report["craft"])
        again = call("critique_motion", session_id=sid)  # nothing changed: now only by key
        self.assertNotIn("baseline", again["changes"])
        self.assertFalse(again["craft"]["notes"])
        call("author_poses", session_id=sid, name="second", poses=clip[:1] + [dict(clip[2], time=0.5)])
        other = call("critique_motion", session_id=sid)  # another clip: not 'resolved' against the first
        self.assertIn("first critique", other["changes"]["baseline"])
        self.assertEqual(other["changes"]["resolved"], [])

    def test_author_poses_documents_the_glide_eases_and_the_effector(self):
        doc = api.mcp._tool_manager.get_tool("author_poses").fn.__doc__
        for word in ("sine_in_out", "cubic_in_out", "effector"):
            self.assertIn(word, doc)


if __name__ == "__main__":
    unittest.main()
