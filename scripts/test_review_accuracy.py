"""Joint pops and loop hitches: eased fast motion stays quiet, real breaks still warn."""

import math
import unittest

from animation_mcp.compiler import compile_plan
from animation_mcp.critique import critique
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.mechanical_review import rotation_pops, seam_velocity_jump
from animation_mcp.schemas import Beat, Plan

LIB = Library()


def gates(plan):
    prog = compile_plan(plan, LIB)
    engine = FallbackEngine()
    engine.new_scene(LIB.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    result = critique(engine.bake(), prog, plan, LIB.rig(plan.rig))
    return {f["gate"] for f in result["findings"]}


class Pops(unittest.TestCase):
    def test_an_eased_fast_strike_is_not_a_pop(self):
        speeds = [0, 600, 1500, 2600, 3200, 0]  # builds up over several frames, stops on the key
        self.assertEqual(rotation_pops([(s, 0, 0) for s in speeds]), [])

    def test_velocity_arriving_in_one_frame_is_a_pop(self):
        self.assertEqual(rotation_pops([(0, 0, 0), (0, 0, 0), (3000, 0, 0), (0, 0, 0)]), [3])

    def test_a_one_frame_out_and_back_blip_is_a_pop(self):
        self.assertEqual(rotation_pops([(50, 0, 0), (1200, 0, 0), (-1200, 0, 0), (50, 0, 0)]), [2])

    def test_a_one_frame_key_jump_still_warns_in_review(self):
        plan = Plan(name="pop", rig="r15_native", beats=[
            Beat(id="a", t=0, dur=0, joints={"RightUpperArm": [0, 0, 0]}),
            Beat(id="b", t=0.5, dur=0, joints={"RightUpperArm": [0, 0, 0]}),
            Beat(id="c", t=0.5 + 1 / 60, dur=0, ease="linear", joints={"RightUpperArm": [80, 0, 0]})])
        self.assertIn("joint_motion", gates(plan))


class LoopSeams(unittest.TestCase):
    def test_a_smooth_periodic_velocity_is_not_a_hitch(self):
        # A pendulum-like swing: velocity changes every frame, smoothly through the seam.
        steps = [(80.0 * math.sin(2 * math.pi * i / 30), 0, 0) for i in range(30)]
        self.assertLess(seam_velocity_jump(steps), 2.0)
        sawtooth = [(40.0 + 2 * i, 0, 0) for i in range(30)]  # speeds up all cycle, then drops back
        self.assertGreater(seam_velocity_jump(sawtooth), 50.0)

    def test_a_reversal_at_the_seam_is_a_hitch(self):
        steps = [(80.0, 0, 0)] * 15 + [(-80.0, 0, 0)] * 15  # up, then down, then up again at the seam
        self.assertGreater(seam_velocity_jump(steps), 100.0)

    def test_the_r15_walk_study_has_no_seam_warning(self):
        from animation_mcp.motion_studies import build_study
        self.assertNotIn("loop_velocity", gates(build_study("walk", LIB.rig("r15_native"))))

    def test_a_cusp_at_the_loop_seam_still_warns(self):
        beats = [Beat(id="a", t=0, dur=0, ease="linear", joints={"Head": [0, 0, 0]}),
                 Beat(id="b", t=0.5, dur=0, ease="linear", joints={"Head": [0, 40, 0]}),
                 Beat(id="c", t=1.0, dur=0, ease="linear", joints={"Head": [0, 0, 0]})]
        self.assertIn("loop_velocity", gates(Plan(name="cusp", rig="r15_native", loop=True, beats=beats)))


if __name__ == "__main__":
    unittest.main()
