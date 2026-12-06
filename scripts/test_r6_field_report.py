"""R6 authoring from the Akaza field report: R6 poses and strikes, limb paths, straight-leg
stances, combat checks on R6, held-pose reads, kept markers, barrages, R6 translations and
avatar renders."""

import asyncio
import inspect
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import kinematics as K
from animation_mcp import server as api
from animation_mcp.body_pose import _leg_block, _lowest_corner, solve_body
from animation_mcp.compiler import compile_plan
from animation_mcp.composer import compose_move
from animation_mcp.craft import _box_depth, craft_review
from animation_mcp.critique import critique
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.pose_reads import reads
from animation_mcp.schemas import Beat, FootLock, MarkerSpec, Plan

LIB = Library()
R6 = LIB.rig("r6_classic")


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def call(tool_name, **args):
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    if isinstance(result, list):
        return result
    return json.loads(result) if isinstance(result, str) else result


def pose_plan(*bodies, dt=0.4, rig="r6_classic", **plan_args):
    return Plan(name="t", rig=rig, beats=[Beat(id=f"b{i}", t=dt * i, dur=0, body=b) for i, b in enumerate(bodies)],
                **plan_args)


class Library_(unittest.TestCase):
    def test_r15_poses_on_r6_fail_with_the_r6_version(self):
        plan = Plan(name="t", rig="r6_classic", beats=[Beat(id="a", t=0, dur=0, pose="cross_extend_l")])
        with self.assertRaises(ValueError) as caught:
            compile_plan(plan, LIB)
        self.assertIn("r6_cross_extend_l", str(caught.exception))  # mirrored from r6_cross_extend_r
        plan = Plan(name="t", rig="r6_classic", beats=[Beat(id="a", t=0, dur=0, joints={"RightLowerArm": [9, 0, 0]})])
        with self.assertRaises(ValueError) as caught:
            compile_plan(plan, LIB)
        self.assertIn("RightLowerArm -> 'Right Arm'", str(caught.exception))

    def test_every_r6_pose_solves_cleanly_from_the_stance(self):
        names = sorted(n for n, p in LIB.poses.items() if p.get("rig") == "R6")
        self.assertGreaterEqual(len(names), 20)
        for name in names:
            plan = Plan(name="t", rig="r6_classic", beats=[Beat(id="a", t=0, dur=0, pose="r6_fight_stance"),
                                                           Beat(id="b", t=0.4, dur=0, pose=name)])
            prog, b = bake(plan)
            self.assertEqual(prog.warnings, [], name)
            for f in range(b.frames):  # straight legs never sink into the floor
                pos, rot = world_transforms(R6, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
                for leg in ("Left Leg", "Right Leg"):  # a sliding block may graze the floor 0.05
                    self.assertGreater(_lowest_corner(R6, leg, pos[leg], rot[leg]), -0.055, (name, leg, f))

    def test_the_pose_list_shows_what_the_rig_can_use(self):
        r6 = LIB.list_poses(rig=R6)
        self.assertTrue(r6 and all(not p.get("joints") for p in r6))  # body controls (or the rest pose) fit R6
        self.assertIn("replaces", next(p for p in r6 if p["name"] == "r6_cross_extend_r"))
        self.assertTrue(any(p.get("joints") for p in LIB.list_poses(rig=LIB.rig("r15_native"))))

    def test_compose_move_builds_r6_moves_from_the_r6_poses(self):
        plan, warnings = compose_move(LIB, "c", "m1_combo", ["jab_l", "cross_r", "hook_l", "uppercut_r"], rig="r6_classic")
        self.assertTrue(all(b.pose is None or b.pose.startswith("r6_") for b in plan.beats))
        self.assertFalse(plan.ik or plan.foot_locks)
        self.assertTrue(any("R6 pose library" in w for w in warnings))
        prog, b = bake(plan)
        self.assertEqual(prog.warnings, [])
        stances = {r["beat"]: c["stance"] for r in prog.body for c in r["controls"] if c.get("stance")}
        self.assertLess(stances["h4_strike"], stances["h4_windup"])  # the uppercut rises by drawing the feet in
        report = critique(b, prog, plan, R6)
        self.assertIn("combat_suggestions", report["applicable_checks"])
        swords, warnings = compose_move(LIB, "c", "m1_combo", ["slash_diag_r"], rig="r6_classic")
        self.assertTrue(any("no R6 poses for" in w for w in warnings))  # still adapted, and said why


class Paths(unittest.TestCase):
    def punch(self, **extra):
        plan = pose_plan({"left_foot": {"at": [-0.5, 0, -0.3]}, "right_foot": {"at": [0.5, 0, 0.3]},
                          "right_hand": {"direction": [0.15, -0.7, 0.7]}, "left_hand": {"direction": [0, -0.3, -1]}},
                         {"right_hand": {"direction": [0, 0.05, -1], **extra}, "pelvis": {"turn": -30}}, dt=0.1,
                         intent="combat")
        plan.beats[1].hold = 0.3
        plan.markers.append(MarkerSpec(at_beat="b1", name="Hit", value="1"))
        return (plan, *bake(plan))

    def test_a_straight_arm_punch_from_the_hip_goes_over_the_top(self):
        plan, prog, b = self.punch()
        self.assertEqual(prog.hits[0]["effector"], "right_hand")  # inferred: the hand reaching out
        self.assertEqual([(r["control"], r["path"]) for r in prog.routes], [("right_hand", "over")])
        hips = min(b.world_pos["Right Leg"][f][1] for f in range(b.frames))
        self.assertTrue(all(b.world_pos["Right ArmTip"][f][1] > hips + 0.25 for f in range(b.frames)))
        self.assertFalse([f for f in critique(b, prog, plan, R6)["findings"] if f["gate"] == "strike_path"])

    def test_a_hit_goes_to_the_hand_that_punches_not_the_one_pulling_back(self):
        # In a rush one fist drives out while the other pulls back as far: the pull is not the strike
        # (and must not be routed over the top as one).
        back = [0.15, -0.7, 0.55]
        plan = pose_plan({"right_hand": {"direction": [0.22, 0.06, -0.97]}, "left_hand": {"direction": [-0.15, -0.7, 0.55]}},
                         {"left_hand": {"direction": [-0.22, 0.04, -0.97]}, "right_hand": {"direction": back}},
                         dt=0.15, intent="combat")
        plan.markers.append(MarkerSpec(at_beat="b1", name="Hit", value="1"))
        prog, _ = bake(plan)
        self.assertEqual(prog.hits[0]["effector"], "left_hand")
        self.assertNotIn("right_hand", {r["control"] for r in prog.routes})

    def test_paths_can_be_chosen_and_the_review_flags_an_underhand_punch(self):
        plan, prog, b = self.punch(path="direct")
        self.assertEqual(prog.routes, [])
        dips = [f for f in critique(b, prog, plan, R6)["findings"] if f["gate"] == "strike_path"]
        self.assertTrue(dips and "past the hips" in dips[0]["message"])
        plan, prog, b = self.punch(path="outside")
        self.assertEqual(prog.routes[0]["path"], "outside")
        side = max(b.world_pos["Right ArmTip"][f][0] for f in range(b.frames))
        self.assertGreater(side, 2.0)  # swept round the outside
        plan, prog, b = self.punch(via=[1.5, 5.0, -0.5])
        tip = min(range(b.frames), key=lambda f: K.vdist(b.world_pos["Right ArmTip"][f], (1.5, 5.0, -0.5)))
        self.assertLess(K.vdist(b.world_pos["Right ArmTip"][tip], (1.5, 5.0, -0.5)), 1.0)  # past the shoulder, high


class Stances(unittest.TestCase):
    def test_lower_splits_front_to_back_and_rising_draws_the_feet_back(self):
        square = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        prog, b = bake(pose_plan(square, {"pelvis": {"offset": [0, -0.2, 0]}}, {"pelvis": {"offset": [0, 0, 0]}}))
        low = prog.beat_frames["b1"]
        self.assertAlmostEqual(b.root_pos[low][1], -0.2, delta=0.02)
        lt, rt = b.world_pos["Left LegTip"][low], b.world_pos["Right LegTip"][low]
        self.assertLess(lt[2], rt[2] - 1.5)  # left foot forward, right back: a lunge
        self.assertAlmostEqual(lt[0] + rt[0], 0.0, delta=0.05)  # not splayed sideways
        end = prog.beat_frames["b2"]
        self.assertLess(abs(b.world_pos["Left LegTip"][end][2]), 0.05)
        self.assertTrue(any(s.get("slide") for s in prog.steps))  # declared, not skating

    def test_torso_turns_keep_feet_and_big_turns_pivot_then_return(self):
        stance = {"left_foot": {"at": [-0.6, 0, -0.55]}, "right_foot": {"at": [0.7, 0, 0.45]}, "pelvis": {"turn": 20}}
        # The report's 16 + 8 degree turn slid a planted foot 1.3 studs: the hips now turn
        # against the torso and the feet stay (the body shifts a little to keep them).
        prog, b = bake(pose_plan(stance, {"pelvis": {"turn": 36}, "spine": {"turn": 8}}, {"pelvis": {"turn": 20}}))
        for foot in ("Left LegTip", "Right LegTip"):
            start = b.world_pos[foot][0]
            for f in range(b.frames):
                p = b.world_pos[foot][f]
                self.assertLess(math.hypot(p[0] - start[0], p[2] - start[2]), 0.06, (foot, f))
        for f in range(b.frames):
            self.assertLess(math.hypot(b.root_pos[f][0], b.root_pos[f][2]), 0.32, f)
        # A wide stance holds its feet even under a leaning 80 degree turn (the legs stay apart).
        wide = {"left_foot": {"at": [-1.1, 0, -0.3]}, "right_foot": {"at": [1.1, 0, 0.3]}, "pelvis": {"turn": 20}}
        prog, b = bake(pose_plan(wide, {"pelvis": {"turn": -60, "lean": 25}}, {"pelvis": {"turn": 20, "lean": 0}}))
        for foot in ("Left LegTip", "Right LegTip"):
            start = b.world_pos[foot][0]
            self.assertLess(max(math.hypot(b.world_pos[foot][f][0] - start[0], b.world_pos[foot][f][2] - start[2])
                                for f in range(b.frames)), 0.06, foot)
        # A square stance turned square to the side cannot stay put: it pivots, and back again.
        square = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        prog, b = bake(pose_plan(square, {"pelvis": {"turn": 90}}, {"pelvis": {"turn": 0}}))
        pivots = [c for r in prog.body for c in r["controls"] if c["control"] == "feet" and "pivot" in c]
        self.assertTrue(pivots and abs(pivots[0]["pivot"]) > 20, pivots)
        self.assertEqual(pivots[-1]["pivot"], 0.0)  # turned back: the stance pivots back home
        start, end = b.world_pos["Left LegTip"][0], b.world_pos["Left LegTip"][b.frames - 1]
        self.assertLess(math.hypot(end[0] - start[0], end[2] - start[2]), 0.06)
        self.assertTrue(any(s.get("slide") for s in prog.steps))

    def test_turns_never_scissor_the_straight_legs(self):
        # The hips are the torso: a big turn over a square stance pivots the stance rather than
        # crossing the legs, at the key and on the way there and back (the body rises a little
        # where a straight leg would dip, never swinging a leg into the other one).
        square = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        for turn, lean in ((-70, 20), (60, -15), (90, 0)):
            prog, b = bake(pose_plan(square, {"pelvis": {"turn": turn, "lean": lean}}, {"pelvis": {"turn": 0, "lean": 0}}))
            for f in range(b.frames):
                pos, rot = world_transforms(R6, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
                blocks = [_leg_block(R6, j, pos[j], rot[j]) for j in ("Left Leg", "Right Leg")]
                self.assertLess(_box_depth(*blocks), 0.08, (turn, lean, f))
                for j in ("Left Leg", "Right Leg"):  # a sliding block may graze the floor 0.05
                    self.assertGreater(_lowest_corner(R6, j, pos[j], rot[j]), -0.055, (turn, lean, j, f))
        # The library cross and hook turn the torso over the fight stance: the stance pivots a
        # little so the shins stay apart through the strike and its hold.
        for windup, extend in (("r6_cross_windup_r", "r6_cross_extend_r"), ("r6_hook_windup_r", "r6_hook_extend_r")):
            prog, b = bake(Plan(name="t", rig="r6_classic", beats=[
                Beat(id="a", t=0, dur=0, pose="r6_fight_stance"), Beat(id="w", t=0.3, dur=0, pose=windup),
                Beat(id="x", t=0.42, dur=0, hold=0.15, pose=extend)]))
            for f in range(b.frames):
                pos, rot = world_transforms(R6, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
                shins = _box_depth(*[_leg_block(R6, j, pos[j], rot[j]) for j in ("Left Leg", "Right Leg")])
                self.assertLess(shins, 0.06, (extend, f))
        # Turning while low or out of a lunge: each foot spreads from its own hip, never an X.
        for low in ({"pelvis": {"offset": [0, -0.15, 0], "turn": 70}}, {"pelvis": {"offset": [0, -0.15, 0], "turn": 90}}):
            prog, b = bake(pose_plan(square, low))
            self.assertFalse([w for w in prog.warnings if "press" in w], prog.warnings)
            kf = prog.beat_frames["b1"]
            pos, rot = world_transforms(R6, {j: b.local_quats[j][kf] for j in b.joints}, b.root_pos[kf])
            self.assertLess(_box_depth(*[_leg_block(R6, j, pos[j], rot[j]) for j in ("Left Leg", "Right Leg")]), 0.05)
        plan = Plan(name="t", rig="r6_classic", beats=[
            Beat(id="a", t=0, dur=0, pose="r6_fight_stance"), Beat(id="b", t=0.4, dur=0, pose="r6_lunge_l"),
            Beat(id="c", t=0.8, dur=0, body={"pelvis": {"turn": 70, "lean": 15, "offset": [0.08, -0.14, -0.25]}})])
        prog, b = bake(plan)
        notes = [n for n in craft_review(b, prog, plan, R6, limit=None)["notes"] if n["principle"] == "self_collision"]
        self.assertFalse([n for n in notes if set(n["parts"]) == {"Left Leg", "Right Leg"}], notes)
        # Feet held by lock_feet are never refit, so there the legs can cross: the review names it.
        plan = pose_plan(square, {"pelvis": {"turn": -80}}, {"pelvis": {"turn": 0}},
                         foot_locks=[FootLock(foot="left", from_beat="b0", to_beat="b2"),
                                     FootLock(foot="right", from_beat="b0", to_beat="b2")])
        plan.beats[1].hold = 0.2
        prog, b = bake(plan)
        notes = [n for n in craft_review(b, prog, plan, R6, limit=None)["notes"] if n["principle"] == "self_collision"]
        self.assertTrue(any(set(n["parts"]) == {"Left Leg", "Right Leg"} and "straight legs cross" in n["edit"]
                            for n in notes), notes)

    def test_small_pivots_ease_and_low_turns_get_as_low_as_asked(self):
        # A pivot the turn only just needs moves the feet over the whole span, never popping them
        # in its last frames.
        square = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        for turn in (25, 35, -30, -45):
            prog, b = bake(pose_plan(square, {"pelvis": {"turn": turn}}, {"pelvis": {"turn": 0}}))
            jump = max(math.hypot(b.world_pos[tip][f][0] - b.world_pos[tip][f - 1][0],
                                  b.world_pos[tip][f][2] - b.world_pos[tip][f - 1][2])
                       for tip in ("Left LegTip", "Right LegTip") for f in range(1, b.frames))
            self.assertLess(jump, 0.04, turn)
        # Going low under a turned torso, in one pose or after lowering first, the split turns
        # toward the hips as far as it needs: as low as asked, the legs apart all the way.
        for turn in (30, 70):
            for bodies in ((square, {"pelvis": {"offset": [0, -0.3, 0], "turn": turn}}),
                           (square, {"pelvis": {"offset": [0, -0.3, 0]}},
                            {"pelvis": {"offset": [0, -0.3, 0], "turn": turn}})):
                prog, b = bake(pose_plan(*bodies))
                kf = prog.beat_frames[f"b{len(bodies) - 1}"]
                self.assertAlmostEqual(b.root_pos[kf][1], -0.3, delta=0.05, msg=(turn, len(bodies)))
                for f in range(b.frames):
                    pos, rot = world_transforms(R6, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
                    shins = _box_depth(*[_leg_block(R6, j, pos[j], rot[j]) for j in ("Left Leg", "Right Leg")])
                    self.assertLess(shins, 0.06, (turn, len(bodies), f))

    def test_a_lift_steps_a_straight_leg_where_it_can(self):
        # R6 feet slide to new spots unless the author asks for a lift: then the straight leg
        # swings the foot up its arc while the planted foot holds the body's height.
        fight = {"left_foot": {"at": [-0.6, 0, -0.65]}, "right_foot": {"at": [0.65, 0, 0.5]}}
        prog, b = bake(pose_plan(fight, {"left_foot": {"at": [-0.6, 0, -1.3], "lift": 0.3}}, dt=0.5))
        step = next(s for s in prog.steps if s["control"] == "left_foot")
        self.assertEqual(step["lift"], 0.3)
        self.assertGreater(step.get("lifted", 0.3), 0.15)  # a straight leg gets what its arc gives, short of its spot
        self.assertTrue(step.get("lifted") is None or step.get("slide"))  # a partial lift declares its skim
        f0, f1 = step["frames"]
        corners = {leg: [] for leg in ("Left Leg", "Right Leg")}
        for f in range(f0, f1 + 1):
            pos, rot = world_transforms(R6, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
            for leg in corners:
                corners[leg].append(_lowest_corner(R6, leg, pos[leg], rot[leg]))
        self.assertGreater(max(corners["Left Leg"]), 0.15)  # lifted
        self.assertGreater(min(b.world_pos["Left LegTip"][f][2] for f in range(b.frames)), -1.35)  # never past its spot
        self.assertLess(max(corners["Right Leg"]), 0.03)  # the planted foot stays down
        self.assertGreater(min(corners["Right Leg"]), -0.03)
        speed = max(K.vdist(b.world_pos["Left LegTip"][f], b.world_pos["Left LegTip"][f - 1]) for f in range(1, b.frames))
        self.assertLess(speed, 0.15)  # a swing, not a snap
        end = b.world_pos["Left LegTip"][f1]
        self.assertLess(math.hypot(end[0] + 0.6, end[2] + 1.3), 0.15)  # sets down on its spot
        prog, _ = bake(pose_plan(fight, {"left_foot": {"at": [-0.6, 0, -1.3]}}, dt=0.5))
        self.assertTrue(next(s for s in prog.steps if s["control"] == "left_foot").get("slide"))  # no lift: slides
        # A step carried from under the hip lifts only once past it, and says how much it got.
        square = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        prog, _ = bake(pose_plan(square, {"pelvis": {"offset": [0.05, -0.2, -0.45]},
                                          "right_foot": {"at": [0.5, 0, -0.9], "lift": 0.3}}, dt=0.45))
        step = next(s for s in prog.steps if s["control"] == "right_foot")
        self.assertLess(step["lifted"], 0.3)
        self.assertIn("past the hip" if not step.get("slide") else "slides", step["note"])
        # A foot carried from behind the hip to in front cannot lift: it slides (declared, on time,
        # never past its spot) and says so, rather than dragging further than a plain slide.
        stance = {"left_foot": {"at": [-0.5, 0, -0.5]}, "right_foot": {"at": [0.5, 0, 0.5]}}
        plan = pose_plan(stance, {"right_foot": {"at": [0.5, 0, -0.5], "lift": 0.3}}, {}, dt=0.4)
        prog, b = bake(plan)
        step = next(s for s in prog.steps if s["control"] == "right_foot")
        self.assertTrue(step.get("slide") and step["asked_lift"] == 0.3, step)
        self.assertGreater(min(b.world_pos["Right LegTip"][f][2] for f in range(b.frames)), -0.55)
        self.assertTrue(any("cannot lift" in w for w in prog.warnings), prog.warnings)
        self.assertFalse([n for n in craft_review(b, prog, plan, R6, limit=None)["notes"] if n["principle"] == "contact"])

    def test_planted_feet_stay_down_through_big_turns_and_small_tilts(self):
        # Blended as one rotation a torso that turns while it leans rolls its hips on the way: the
        # turn, lean and tilt now move apart, and the body settles to where both feet reach.
        for turn in (75, 110):
            plan = Plan(name="t", rig="r6_classic", beats=[
                Beat(id="a", t=0, dur=0, pose="r6_fight_stance"),
                Beat(id="b", t=0.4, dur=0, body={"pelvis": {"turn": turn, "lean": 20}}),
                Beat(id="c", t=1.0, dur=0, pose="r6_fight_stance")])
            prog, b = bake(plan)
            for f in range(b.frames):
                pos, rot = world_transforms(R6, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
                for j in ("Left Leg", "Right Leg"):
                    self.assertLess(abs(_lowest_corner(R6, j, pos[j], rot[j])), 0.15, (turn, j, f))
            self.assertFalse([w for w in prog.warnings if "floats" in w], prog.warnings)
        # A small tilt keeps the feet where they stand (the high one hovers a hair); a big one
        # refits the stance and says the feet slid.
        prog, b = bake(Plan(name="t", rig="r6_classic", beats=[
            Beat(id="a", t=0, dur=0, pose="r6_fight_stance"),
            Beat(id="b", t=0.4, dur=0, body={"pelvis": {"tilt": 6, "turn": 20}}),
            Beat(id="c", t=0.9, dur=0, pose="r6_fight_stance")]))
        for foot in ("Left LegTip", "Right LegTip"):
            start = b.world_pos[foot][0]
            self.assertLess(max(math.hypot(b.world_pos[foot][f][0] - start[0], b.world_pos[foot][f][2] - start[2])
                                for f in range(b.frames)), 0.02, foot)
        square = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        prog, _ = bake(pose_plan(square, {"pelvis": {"tilt": 12}}))
        self.assertTrue(any("feet" in w and "slide" in w for w in prog.warnings), prog.warnings)

    def test_a_repeated_leg_direction_stays_planted(self):
        legs = {"right_foot": {"direction": [0.1, -1, 0]}, "left_foot": {"direction": [-0.1, -1, 0]}}
        prog, b = bake(pose_plan(dict(legs), {**legs, "pelvis": {"turn": 18}}))
        start, end = b.world_pos["Right LegTip"][0], b.world_pos["Right LegTip"][b.frames - 1]
        self.assertLess(math.hypot(end[0] - start[0], end[2] - start[2]), 0.06)

    def test_stilts_are_noted(self):
        guard = {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}
        bodies = [guard] + [{"right_hand": {"direction": [0.1 * (i % 3), 0.0, -1], "from": "ground"},
                             "left_hand": {"direction": [-0.2, -0.6 + 0.2 * (i % 2), -0.8]}} for i in range(8)]
        plan = pose_plan(*bodies, dt=0.25)
        prog, b = bake(plan)
        notes = craft_review(b, prog, plan, R6, limit=None)["notes"]
        self.assertTrue([n for n in notes if n.get("check") == "stilts"])


class Reviews(unittest.TestCase):
    def held(self, body):
        plan = Plan(name="t", rig="r6_classic", beats=[Beat(id="a", t=0, dur=0, body={"feet": "planted"}),
                                                       Beat(id="b", t=0.3, dur=0, hold=0.5, body=body)])
        prog, b = bake(plan)
        return {r["read"]: r for r in reads(R6, b, prog)}

    def test_held_poses_are_read_from_several_angles(self):
        t_pose = self.held({"right_hand": {"direction": [0.1, 0, -1], "from": "ground"},
                            "left_hand": {"direction": [-0.1, 0, 1], "from": "ground"}})
        self.assertIn("t_pose", t_pose)
        self.assertIn("low 50 deg right", t_pose["t_pose"]["views"])
        self.assertNotIn("front", t_pose["t_pose"]["views"])  # it reads fine from the front
        # (direction aims the R6 arm block, whose fist sits half a stud outside the shoulder's pivot
        # line: a hand by the head points the block a little inward)
        self.assertIn("salute", self.held({"right_hand": {"direction": [-0.15, 0.75, -0.66]},
                                           "left_hand": {"direction": [-0.3, -0.95, -0.05]}}))
        self.assertIn("mirror_arms", self.held({"right_hand": {"direction": [0.5, 0.2, -0.8]},
                                                "left_hand": {"direction": [-0.5, 0.2, -0.8]}}))
        self.assertEqual(self.held({"pelvis": {"turn": 20}, "right_hand": {"direction": [-0.22, -0.55, -0.8]},
                                    "left_hand": {"direction": [0.18, -0.35, -0.92]}}), {})

    def test_r6_says_what_it_cannot_show(self):
        result = solve_body(R6, {"right_hand": {"at": [1.2, 3.0, -0.4], "elbow": "down"}, "spine": {"turn": 10},
                                 "right_foot": {"at": [0.5, 0, 0], "heel_up": 20}}, {}, (0, 0, 0), None, "t")
        notes = {c["control"]: c for c in result.report}
        self.assertIn("elbow", notes["right_hand"]["r6"])
        self.assertIn("r6_hip_chamber_r", notes["right_hand"]["note"])  # a substitute is offered
        self.assertIn("one torso part", notes["spine"]["r6"])
        self.assertIn("heel_up", notes["right_foot"]["r6"])


class Tools(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": self.temp.name + "/state",
                                           "ANIMMCP_EXPORT_DIR": self.temp.name + "/exports"})
        self.env.start()

    def tearDown(self):
        for sid in list(api.registry.live):
            session = api.registry.live.pop(sid)
            if session.engine:
                session.engine.close()
        self.env.stop()
        self.temp.cleanup()

    def session(self):
        return call("create_rig_session", rig="r6_classic", engine="fallback")["session_id"]

    def test_reauthoring_keeps_markers_and_freezes_on_poses_that_remain(self):
        sid = self.session()
        poses = [{"id": "guard", "time": 0, "pose": "r6_fight_stance"}, {"time": 0.3, "pose": "r6_cross_windup_r"},
                 {"time": 0.45, "pose": "r6_cross_extend_r"}]
        call("author_poses", session_id=sid, name="akaza", poses=poses)
        call("add_markers", session_id=sid, markers=[{"at_beat": "pose_2", "name": "Hit", "value": "1"},
                                                     {"at_beat": "guard", "name": "SFX", "value": "swish"}])
        call("add_hit_pause", session_id=sid, at_beat="pose_2", frames=4)
        # A pose inserted before the punch renumbers pose_N: markers follow the punch by its time.
        again = [poses[0], {"time": 0.15, "pose": "r6_guard"}, *poses[1:]]
        out = call("author_poses", session_id=sid, name="akaza", poses=again)
        self.assertEqual(out["kept"], {"markers": 2, "hit_pauses": 1})
        plan = call("get_plan", session_id=sid)["plan"]
        self.assertIn({"at_beat": "pose_3", "name": "Hit", "value": "1", "offset": 0.0}, plan["markers"])
        self.assertEqual(plan["hit_pauses"][0]["at_beat"], "pose_3")
        out = call("author_poses", session_id=sid, name="akaza", poses=poses[:2])
        self.assertTrue(out["dropped"] and out["warnings"][0].startswith("DROPPED"))
        out = call("author_poses", session_id=sid, name="other", poses=poses)
        self.assertNotIn("kept", out)  # a new clip starts clean

    def test_reauthoring_follows_a_retimed_pose_and_flags_a_replaced_one(self):
        sid = self.session()
        poses = [{"id": "guard", "time": 0, "pose": "r6_fight_stance"}, {"time": 0.3, "pose": "r6_cross_windup_r"},
                 {"time": 0.45, "pose": "r6_cross_extend_r"}]
        call("author_poses", session_id=sid, name="akaza", poses=poses)
        call("add_markers", session_id=sid, markers=[{"at_beat": "pose_2", "name": "Hit", "value": "1"}])
        # The punch a few frames later still carries its Hit.
        out = call("author_poses", session_id=sid, name="akaza",
                   poses=[*poses[:2], {"time": 0.48, "pose": "r6_cross_extend_r"}])
        self.assertEqual(out["kept"], {"markers": 1})
        self.assertNotIn("kept_on_changed_poses", out)
        # Another pose in its place at the same moment keeps it, loudly.
        out = call("author_poses", session_id=sid, name="akaza",
                   poses=[*poses[:2], {"time": 0.48, "pose": "r6_hook_extend_r"}])
        self.assertIn("r6_cross_extend_r became r6_hook_extend_r", out["kept_on_changed_poses"][0])
        self.assertTrue(out["warnings"][0].startswith("KEPT on poses that changed"))
        # Another pose at another moment does not inherit it.
        out = call("author_poses", session_id=sid, name="akaza",
                   poses=[*poses[:2], {"time": 0.56, "pose": "r6_guard"}])
        self.assertTrue(out["dropped"] and out["warnings"][0].startswith("DROPPED"))

    def test_a_hit_marker_says_when_it_changes_a_limb_path(self):
        # A Hit makes its pose a strike, so a straight arm punching from the hip into it goes over
        # the top: the marker tools say so instead of changing the motion silently.
        sid = self.session()
        call("author_poses", session_id=sid, name="jab", poses=[
            {"id": "load", "time": 0, "body": {"left_foot": {"at": [-0.5, 0, -0.3]}, "right_foot": {"at": [0.5, 0, 0.3]},
                                               "right_hand": {"direction": [0.15, -0.7, 0.7]}}},
            {"id": "punch", "time": 0.1, "hold": 0.3, "body": {"right_hand": {"direction": [0, 0.05, -1]},
                                                              "pelvis": {"turn": -30}}}])
        out = call("add_markers", session_id=sid, markers=[{"at_beat": "punch", "name": "Hit", "value": "1"}])
        self.assertEqual([(c["beat"], c["control"], c["was"], c["path"]) for c in out["limb_paths_changed"]],
                         [("punch", "right_hand", "direct", "over")])
        out = call("add_markers", session_id=sid, markers=[{"at_beat": "punch", "name": "SFX", "value": "whoosh"}])
        self.assertNotIn("limb_paths_changed", out)
        out = call("remove_markers", session_id=sid, markers=[{"at_beat": "punch", "name": "Hit"}])
        self.assertEqual(out["limb_paths_changed"][0]["path"], "direct")

    def test_a_barrage_is_one_call(self):
        sid = self.session()
        call("author_poses", session_id=sid, name="rush", intent="combat", poses=[
            {"id": "stance", "time": 0, "pose": "r6_fight_stance"}, {"id": "guard", "time": 0.3, "pose": "r6_guard"},
            {"id": "recover", "time": 3.4, "pose": "r6_fight_stance"}])
        out = call("add_barrage", session_id=sid, start=0.5, count=20)
        rush = out["barrage"]
        self.assertEqual(rush["hands"][:4], ["R", "L", "R", "L"])
        self.assertAlmostEqual(rush["gaps"][0], 0.15, places=3)
        self.assertAlmostEqual(rush["gaps"][-1], 0.085, places=3)
        self.assertGreater(len(set(rush["heights"])), 4)
        self.assertEqual(out["warnings"], [])
        call("solve_animation", session_id=sid)
        report = call("critique_motion", session_id=sid, detail=True)
        gates = {f["gate"] for f in report["findings"]}
        self.assertFalse(gates & {"timing_rhythm", "strike_path", "marker_alignment"}, report["findings"])
        self.assertEqual(sum(1 for m in call("get_plan", session_id=sid)["plan"]["markers"] if m["name"] == "Hit"), 21)
        craft = [n for n in report["craft"]["notes"] if n["principle"] in ("contact", "readability")]
        self.assertEqual(craft, [])
        with self.assertRaises(Exception):
            call("add_barrage", session_id=sid, start=0.5, count=20, prefix="again")  # the window is taken

    def test_appearance_dresses_engine_renders(self):
        from PIL import Image

        from animation_mcp.appearance import TORSO, face_uv

        shirt = Image.new("RGBA", (585, 559), (0, 0, 0, 0))
        x, y, w, h = TORSO["-Z"]
        shirt.paste((255, 0, 0, 255), (x, y, x + w, y + h))
        path = os.path.join(self.temp.name, "shirt.png")
        shirt.save(path)
        sid = self.session()
        call("author_poses", session_id=sid, name="look", poses=[{"time": 0, "pose": "r6_idle"}])
        out = call("set_appearance", session_id=sid, body_colors={"Torso": "#0D69AC", "Head": [245, 205, 48]},
                   shirt=path)
        self.assertIn("Torso", out["dressed_parts"])
        atlas = api.registry.live[sid].lib.rig("r6_classic").raw["appearance"]["atlases"]["Torso"]
        img = Image.open(atlas).convert("RGB")
        front = face_uv("-Z", (0.0, 0.0, -0.5), (2, 2, 1))  # the front face's centre
        self.assertEqual(img.getpixel((int(front[0] * img.width), int((1 - front[1]) * img.height))), (255, 0, 0))
        back = face_uv("+Z", (0.0, 0.0, 0.5), (2, 2, 1))  # no shirt there: the body colour
        self.assertEqual(img.getpixel((int(back[0] * img.width), int((1 - back[1]) * img.height))), (13, 105, 172))
        # The front face's left edge (seen from the front) is the character's right (+X).
        self.assertLess(face_uv("-Z", (1.0, 0.0, -0.5), (2, 2, 1))[0], face_uv("-Z", (-1.0, 0.0, -0.5), (2, 2, 1))[0])
        with self.assertRaises(Exception):
            call("set_appearance", session_id=sid, body_colors={"RightHand": "#FFFFFF"})
        cleared = call("set_appearance", session_id=sid, clear=True)
        self.assertEqual(cleared["dressed_parts"], [])


if __name__ == "__main__":
    unittest.main()


class GameCameraReads(unittest.TestCase):
    def test_held_poses_are_also_read_through_the_games_shot_camera(self):
        from test_scene_context import ContextBase

        from animation_mcp.context_checks import game_cameras
        from animation_mcp.pose_reads import held_frames

        class Scene(ContextBase):
            def runTest(self):
                pass

        ctx = Scene()
        ctx.setUp()
        try:
            arms_out = {"right_hand": {"direction": [1, 0, 0]}, "left_hand": {"direction": [-1, 0, 0]}}
            scene, caster, _ = ctx.scene_with(caster_poses=[
                {"time": 0, "body": {"feet": "planted", **arms_out}},
                {"time": 0.5, "hold": 0.4, "body": dict(arms_out)},
                {"time": 1.0, "body": {"right_hand": {"direction": [0.3, -1, 0]}, "left_hand": {"direction": [-0.3, -1, 0]}}}])
            call("set_scene_context", session_id=caster, scene_id=scene["scene_id"])
            call("solve_animation", session_id=caster)
            session = api.registry.resolve(caster)
            prog, bake, plan = session.program, session.bake, session.plan
            rig = session.lib.rig(plan.rig)
            frames = held_frames(prog, bake)
            cameras = game_cameras(plan, prog, rig, bake, caster, session.revision,
                                   session.provenance()["source_hash"], frames)
            self.assertTrue(cameras and all(name.startswith("game camera") for v in cameras.values() for name, _ in v))
            found = reads(rig, bake, prog, cameras=cameras)
            t_pose = [r for r in found if r["read"] == "t_pose"]
            self.assertTrue(t_pose and any(v.startswith("game camera") for r in t_pose for v in r["views"]), found)
            report = call("critique_motion", session_id=caster, detail=True)
            notes = [n for n in report["craft"]["notes"] if n.get("check") == "t_pose"]
            self.assertTrue(notes and any(v.startswith("game camera") for v in notes[0]["views"]))
        finally:
            ctx.tearDown()
