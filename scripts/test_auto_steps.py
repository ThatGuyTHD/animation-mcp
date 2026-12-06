"""A planted foot moved to a new spot between body poses steps on an arc."""

import unittest

from animation_mcp import kinematics as K
from animation_mcp.body_pose import _sole, anatomy, toe_offset, validate_body
from animation_mcp.compiler import compile_plan
from animation_mcp.craft import craft_review
from animation_mcp.critique import critique
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.schemas import Beat, Plan

LIB = Library()


def walk(rig="r15_native", lift=None, times=(0, 0.45, 0.9, 1.35, 1.8)):
    def foot(x, z):
        spec = {"at": [x, 0, z]}
        if lift is not None:
            spec["lift"] = lift
        return spec
    bodies = [
        {"pelvis": {"offset": [0, -0.15, 0]}, "left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}},
        {"pelvis": {"offset": [0.05, -0.2, -0.45]}, "right_foot": foot(0.5, -0.9)},
        {"pelvis": {"offset": [-0.05, -0.2, -0.95]}, "left_foot": foot(-0.5, -1.8)},
        {"pelvis": {"offset": [0, -0.15, -1.3]}, "right_foot": foot(0.5, -1.8)},
        {"pelvis": {"offset": [0, -0.15, -1.35]}},
    ]
    names = ("stand", "r_step", "l_step", "settle", "hold")
    return Plan(name="walk", rig=rig, beats=[Beat(id=n, t=t, dur=0, body=b) for n, t, b in zip(names, times, bodies)])


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def sole_heights(rig, b, key, contact=False):
    """Per frame, the sole centre's height, or with contact=True the lower of the
    sole centre and the toe edge (a foot rolled onto its toe touches there)."""
    limb = anatomy(rig).limbs[key]
    out = []
    for f in range(b.frames):
        pos, rot = world_transforms(rig, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
        points = [_sole(rig, limb)] + ([toe_offset(rig, limb)] if contact else [])
        out.append(min(K.vadd(pos[limb.effector], K.qrot(rot[limb.effector], p))[1] for p in points))
    return out


class Steps(unittest.TestCase):
    def test_moving_feet_lift_on_arcs_and_stay_planted_between(self):
        for rig_name in ("r15_native", "r15_blocky"):
            plan = walk(rig_name)
            prog, b = bake(plan)
            rig = LIB.rig(rig_name)
            steps = {(s["control"], s["to_beat"]): s for s in prog.steps}
            self.assertEqual(set(steps), {("right_foot", "r_step"), ("left_foot", "l_step"),
                                          ("right_foot", "settle")})
            self.assertAlmostEqual(steps[("right_foot", "r_step")]["lift"], 0.27)  # 0.3 x 0.9 stride
            self.assertAlmostEqual(steps[("left_foot", "l_step")]["lift"], 0.45)  # capped
            for step in prog.steps:
                f0, f1 = step["frames"]
                heights = sole_heights(rig, b, step["control"])[f0:f1 + 1]
                self.assertGreater(max(heights), 0.9 * step["lift"], step)
                self.assertGreater(min(heights), -0.01, step)
                contact = sole_heights(rig, b, step["control"], contact=True)
                self.assertLess(abs(contact[f0]) + abs(contact[f1]), 0.02, step)  # takes off and lands on the floor
            self.assertEqual(len(prog.plants), 4)
            notes = craft_review(b, prog, plan, rig, limit=50)["notes"]
            self.assertNotIn("contact", [n["principle"] for n in notes], rig_name)
            review = critique(b, prog, plan, rig)
            self.assertEqual(review["fails"], 0)
            self.assertNotIn("ground_clearance", [f["gate"] for f in review["findings"]], rig_name)

    def test_lift_zero_slides_and_an_explicit_lift_is_used(self):
        prog, b = bake(walk(lift=0))
        self.assertTrue(all(s.get("note") == "slides (lift 0)" for s in prog.steps))
        rig = LIB.rig("r15_native")
        f0, f1 = prog.steps[0]["frames"]
        self.assertLess(max(sole_heights(rig, b, prog.steps[0]["control"])[f0:f1 + 1]), 0.02)
        prog, b = bake(walk(lift=0.3))
        for step in prog.steps:
            f0, f1 = step["frames"]
            self.assertAlmostEqual(max(sole_heights(rig, b, step["control"])[f0:f1 + 1]), 0.3, delta=0.03)

    def test_fast_steps_and_small_adjustments_are_not_lifted(self):
        prog, _ = bake(walk(times=(0, 0.03, 0.9, 1.35, 1.8)))
        first = next(s for s in prog.steps if s["to_beat"] == "r_step")
        self.assertIn("too fast", first["note"])
        plan = Plan(name="nudge", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}),
            Beat(id="b", t=0.5, dur=0, body={"right_foot": {"at": [0.55, 0, -0.08]}})])
        prog, _ = bake(plan)
        self.assertEqual(prog.steps[0]["lift"], 0.0)

    def test_rigid_legs_and_still_feet_get_no_steps(self):
        # Straight R6 legs cannot lift a foot: they slide to new spots, declared as slides,
        # never lifted steps. Where a straight leg would dip into the floor between poses the
        # body rises just enough instead, and says so.
        prog, b = bake(walk("r6_classic"))
        feet = [s for s in prog.steps if s["control"] != "pelvis"]
        self.assertTrue(feet and all(s["lift"] == 0 and s.get("slide") for s in feet), prog.steps)
        rises = [s for s in prog.steps if s["control"] == "pelvis"]
        self.assertTrue(rises and all(s["rise"] > 0 and "rises" in s["note"] for s in rises), prog.steps)
        for s in rises:
            if s["rise"] > 0.25:
                self.assertTrue(any(f"'{s['to_beat']}'" in w and "rises" in w for w in prog.warnings), prog.warnings)
        rig = LIB.rig("r6_classic")
        from animation_mcp.body_pose import _lowest_corner
        for f in range(b.frames):
            pos, rot = world_transforms(rig, {j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f])
            for leg in ("Left Leg", "Right Leg"):
                self.assertGreater(_lowest_corner(rig, leg, pos[leg], rot[leg]), -0.055, (leg, f))  # a slide's graze
        still = Plan(name="still", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, body={"feet": "planted"}),
            Beat(id="b", t=0.5, dur=0, body={"pelvis": {"turn": 30}})])
        self.assertEqual(bake(still)[0].steps, [])

    def test_lift_is_validated(self):
        self.assertTrue(validate_body({"right_hand": {"at": [0, 3, -1], "lift": 0.2}}))
        self.assertTrue(validate_body({"right_foot": {"at": [0.5, 0, -1], "lift": -0.1}}))
        self.assertTrue(validate_body({"right_foot": {"at": [0.5, 0, -1], "lift": "high"}}))
        self.assertEqual(validate_body({"right_foot": {"at": [0.5, 0, -1], "lift": 0.25}}), [])



def slip(slip_offset=None, ease=None):
    """The quickstart's slip-and-step recipe as a plan, optionally deeper or with another ease."""
    import json
    import re
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[1] / "assets" / "docs" / "quickstart.md").read_text(encoding="utf-8")
    recipe = next(json.loads(b) for t, b in re.findall(r"## Recipe: (.+?)\n.*?```json\n(.*?)```", doc, re.S)
                  if "slip" in t)
    poses = recipe["poses"]
    if slip_offset:
        poses[1]["body"]["pelvis"]["offset"] = slip_offset
        poses[2]["body"]["pelvis"]["offset"] = [slip_offset[0] - 0.02, slip_offset[1], slip_offset[2]]
    if ease:
        poses[1]["ease"] = ease
    return Plan(name="slip", rig="r15_native", beats=[Beat(id=q["id"], t=q["time"], dur=0, hold=q.get("hold", 0),
                                                           ease=q.get("ease", "spline"), body=q["body"]) for q in poses])


def lowest(rig, b, joint, f):
    from animation_mcp.body_pose import _lowest_corner
    rot = {}
    for j in rig.order:
        par = rig.parent(j)
        rot[j] = K.qmul(rot[par], b.local_quats[j][f]) if par else b.local_quats[j][f]
    return _lowest_corner(rig, joint, b.world_pos[joint][f], rot[joint])


class ReviewRegressions(unittest.TestCase):
    def test_a_step_into_a_deep_fast_crouch_never_sinks(self):
        from animation_mcp.body_pose import SHIN_CLEARANCE
        rig = LIB.rig("r15_native")
        for ease in ("cubic_out", "expo_out"):
            prog, b = bake(slip([-0.6, -0.9, 0], ease))
            for f in range(b.frames):
                for joint in ("LeftFoot", "RightFoot"):
                    self.assertGreater(lowest(rig, b, joint, f), -0.005, (ease, joint, f))
                for joint in ("LeftLowerLeg", "RightLowerLeg"):
                    self.assertGreater(lowest(rig, b, joint, f), -SHIN_CLEARANCE - 0.005, (ease, joint, f))
            review = critique(b, prog, slip([-0.6, -0.9, 0], ease), rig)
            self.assertNotIn("ground_clearance", [x["gate"] for x in review["findings"]], ease)

    def test_both_feet_moving_step_one_after_the_other(self):
        guard = {"pelvis": {"offset": [0, -0.22, 0], "turn": 25}, "left_foot": {"at": [-0.45, 0, -0.6], "turn": 15},
                 "right_foot": {"at": [0.6, 0, 0.45], "turn": 45}}
        plan = Plan(name="advance", rig="r15_native", beats=[
            Beat(id="guard", t=0, dur=0, body=guard),
            Beat(id="advance", t=0.3, dur=0, body={"pelvis": {"offset": [0, -0.22, -0.5]},
                                                   "left_foot": {"at": [-0.45, 0, -1.1]},
                                                   "right_foot": {"at": [0.6, 0, -0.05]}}),
            Beat(id="hold", t=0.6, dur=0, body={"pelvis": {"offset": [0, -0.22, -0.5]}})])
        prog, b = bake(plan)
        rig = LIB.rig("r15_native")
        order = {s["control"]: s.get("order") for s in prog.steps}
        self.assertEqual(order, {"left_foot": "first", "right_foot": "second"})  # the front foot leads
        heights = {k: sole_heights(rig, b, k, contact=True) for k in ("left_foot", "right_foot")}
        for f in range(b.frames):
            self.assertLess(min(heights["left_foot"][f], heights["right_foot"][f]), 0.02, f)  # never a hop

    def test_shins_stay_clear_between_key_poses(self):
        from animation_mcp.body_pose import SHIN_CLEARANCE
        prog, b = bake(slip())
        rig = LIB.rig("r15_native")
        for f in range(b.frames):
            self.assertGreater(lowest(rig, b, "RightLowerLeg", f), -SHIN_CLEARANCE - 0.005, f)

    def test_a_landing_frame_is_not_a_slide(self):
        plan = slip()
        plan.beats[1].t = 0.16
        prog, b = bake(plan)
        review = critique(b, prog, plan, LIB.rig("r15_native"))
        self.assertNotIn("foot_sliding", [x["gate"] for x in review["findings"]])

    def test_lift_needs_a_new_spot(self):
        self.assertTrue(validate_body({"left_foot": {"planted": True, "lift": 0.2}}))


if __name__ == "__main__":
    unittest.main()
