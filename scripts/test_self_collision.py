"""The self-collision craft note: a limb driven through the torso, head or other leg."""

import json
import re
import time
import unittest
from pathlib import Path

from animation_mcp import craft
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_studies import KINDS, build_study
from animation_mcp.schemas import Beat, Plan

LIB = Library()
DOC = Path(__file__).resolve().parents[1] / "assets" / "docs" / "quickstart.md"
GUARD = {"pelvis": {"offset": [0, -0.2, 0]}, "spine": {"turn": 0},
         "right_hand": {"at": [0.45, 0.2, -0.9], "from": "chest", "elbow": "down"},
         "left_hand": {"at": [-0.45, 0.3, -1.0], "from": "chest", "elbow": "down"},
         "left_foot": {"at": [-0.5, 0, -0.3]}, "right_foot": {"at": [0.55, 0, 0.3]}}


def bake(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    return prog, engine.bake()


def collisions(plan):
    prog, b = bake(plan)
    notes = craft.craft_review(b, prog, plan, LIB.rig(plan.rig), limit=50)["notes"]
    return [n for n in notes if n["principle"] == "self_collision"]


def poses(rig, beats):
    return Plan(name="c", rig=rig, beats=[Beat(id=p["id"], t=p["t"], dur=0, hold=p.get("hold", 0),
                                               ease=p.get("ease", "spline"), body=p["body"]) for p in beats])


class TruePositives(unittest.TestCase):
    def test_a_hand_inside_the_chest(self):
        for rig in ("r15_native", "r6_classic"):
            found = collisions(poses(rig, [
                {"id": "guard", "t": 0, "body": GUARD},
                {"id": "in", "t": 0.3, "hold": 0.2, "body": {"right_hand": {"at": [0.15, 0.0, -0.05], "from": "chest"}}},
                {"id": "back", "t": 0.8, "body": {"right_hand": GUARD["right_hand"]}}]))
            self.assertTrue(found, rig)
            self.assertIn("Torso", " ".join(found[0]["parts"]), (rig, found))
            self.assertIn("body.right_hand", found[0]["edit"])

    def test_a_cross_through_the_head(self):
        found = collisions(poses("r15_native", [
            {"id": "guard", "t": 0, "body": GUARD},
            {"id": "cross", "t": 0.25, "ease": "cubic_in", "hold": 0.05,
             "body": {"pelvis": {"turn": -20}, "right_hand": {"at": [-0.9, 4.75, 0.1]}}},
            {"id": "back", "t": 0.7, "body": {"pelvis": {"turn": 0}, "right_hand": GUARD["right_hand"]}}]))
        self.assertIn("Head", [p for n in found for p in n["parts"]], found)

    def test_a_foot_through_the_other_shin(self):
        found = collisions(poses("r15_native", [
            {"id": "stand", "t": 0, "body": {"left_foot": {"at": [-0.5, 0, 0]}, "right_foot": {"at": [0.5, 0, 0]}}},
            {"id": "through", "t": 0.3, "hold": 0.15,
             "body": {"right_foot": {"at": [-0.45, 0.5, 0.0]}, "left_foot": {"planted": True}}},
            {"id": "back", "t": 0.7, "body": {"right_foot": {"at": [0.5, 0, 0]}}}]))
        self.assertTrue(any("Leg" in a and "Leg" in b for n in found for a, b in [n["parts"]]), found)


class NoFalsePositives(unittest.TestCase):
    def test_quickstart_recipes_are_clean(self):
        text = DOC.read_text(encoding="utf-8")
        for heading, block in re.findall(r"## Recipe: (.+?)\n.*?```json\n(.*?)```", text, re.S):
            rig = re.search(r"`(r6_classic|r15_native)`", heading).group(1)
            recipe = json.loads(block)
            plan = Plan(name="r", rig=rig, polish={"overlap": 0.45, "breathing": 0.3}, beats=[
                Beat(id=p["id"], t=p["time"], dur=0, hold=p.get("hold", 0), ease=p.get("ease", "spline"),
                     body=p["body"]) for p in recipe["poses"]])
            self.assertEqual(collisions(plan), [], heading)

    def test_motion_studies_are_clean(self):
        for kind in KINDS:
            plan = build_study(kind, LIB.rig("r15_native"))
            self.assertEqual(collisions(plan), [], kind)

    def test_a_long_clip_stays_fast(self):
        beats = [Beat(id=f"b{i}", t=0.5 * i, dur=0, body=dict(GUARD, spine={"turn": 25 if i % 2 else -25}))
                 for i in range(40)]
        plan = Plan(name="long", rig="r15_native", beats=beats)
        prog, b = bake(plan)
        m = craft._Motion(b, prog, plan, LIB.rig("r15_native"))
        start = time.perf_counter()
        craft._self_collision(m, [], [])
        self.assertLess(time.perf_counter() - start, 2.0)


if __name__ == "__main__":
    unittest.main()
