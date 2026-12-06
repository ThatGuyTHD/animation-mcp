"""Gameplay events must survive character operations without changing motion."""
import copy
import unittest

from animation_mcp.compiler import compile_plan
from animation_mcp import kinematics as K
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.loop_conditioning import condition
from animation_mcp.pose_layers import apply_pose_layer
from animation_mcp.retarget import retarget
from animation_mcp.roblox_export import build_combat_config
from animation_mcp.schemas import Beat, HitPause, MarkerSpec, Plan, RootMotionSeg
from animation_mcp.sequence_authoring import assemble


class TimelinePreservationTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        self.plan = Plan(name="simultaneous_hits", intent="combat", beats=[
            Beat("start", t=0, dur=0),
            Beat("right", t=.5, dur=0, joints={"RightUpperArm": [50, 0, 0]},
                 tags=["effector:right_hand", "strike:cross_r"]),
            Beat("left", t=.5, dur=0, joints={"LeftUpperArm": [50, 0, 0]},
                 tags=["effector:left_hand", "strike:hook_l"]),
            Beat("end", t=1.4, dur=0, joints={"RightUpperArm": [0, 0, 0], "LeftUpperArm": [0, 0, 0]}),
        ], hit_pauses=[HitPause("right", 6)], markers=[
            MarkerSpec("right", "Hit", "1"), MarkerSpec("left", "Hit", "1"),
            MarkerSpec("right", "VFX", "burst"), MarkerSpec("right", "VFX", "burst"),
            MarkerSpec("end", "VFX", "cleanup"),
        ], metadata={"provenance": {"author": "test"}, "cue_settings": {"burst_count": 2}})

    def solve(self, plan):
        program = compile_plan(plan, self.lib)
        engine = FallbackEngine()
        rig = self.lib.rig(plan.rig)
        engine.new_scene(rig.raw, plan.fps)
        engine.solve(program)
        return rig, program, engine.bake()

    def assert_timeline(self, original, current, plan):
        self.assertEqual(original.frames, current.frames)
        self.assertEqual([(m.frame, m.name, m.value) for m in original.markers],
                         [(m.frame, m.name, m.value) for m in current.markers])
        self.assertEqual(original.pauses, current.pauses)
        before = build_combat_config(original, self.plan, self.lib)
        after = build_combat_config(current, plan, self.lib)
        self.assertEqual(before["hits"], after["hits"])
        self.assertEqual(len(after["hits"]), 2)
        self.assertEqual({hit["effector"] for hit in after["hits"]}, {"left_hand", "right_hand"})
        self.assertEqual({hit["hitPauseFrames"] for hit in after["hits"]}, {6})
        self.assertEqual(sum(c["name"] == "VFX" and c["value"] == "burst"
                             for c in after["cueTimeline"]["cues"]), 2)

    def test_retarget_preserves_hit_config_duplicate_cues_metadata_and_scaled_travel(self):
        self.plan.root_motion = [RootMotionSeg("step", "start", "end", (0, 0, -2), "linear")]
        rig, program, bake = self.solve(self.plan)
        target = self.lib.rig("r6_classic")
        # Public helper can compile its own timeline when no Program is supplied.
        result = retarget(self.plan, bake, rig, target, root_scale=.6)
        _, current, adapted = self.solve(result)
        self.assert_timeline(program, current, result)
        self.assertEqual(result.metadata["cue_settings"], {"burst_count": 2})
        self.assertAlmostEqual(current.gameplay_root[-1][1][2], -1.2)
        self.assertAlmostEqual(adapted.root_pos[-1][2], -1.2)

    def test_pose_layer_and_loop_keep_hit_semantics_without_inserting_a_second_pause(self):
        rig, program, bake = self.solve(self.plan)
        layer = apply_pose_layer(self.plan, program, bake, [dict(time=0, joints={"Head": [0, 10, 0]})], self.lib)
        _, layered_program, layered = self.solve(layer)
        self.assert_timeline(program, layered_program, layer)
        self.assertLess(max(K.q_angle_deg(a, b) for a, b in zip(layered.local_quats["RightUpperArm"],
                                                               bake.local_quats["RightUpperArm"])), 1e-5)
        loop = condition(layer, layered_program, layered, .12)
        _, loop_program, _ = self.solve(loop)
        self.assert_timeline(program, loop_program, loop)

    def test_sequence_retimes_every_event_and_pause_across_overlaps(self):
        _, source_program, _ = self.solve(self.plan)
        result = assemble("retimed", [dict(plan=self.plan.to_dict(), speed=2, repeat=2, transition=.1)],
                          self.lib, self.plan.rig, fps=120)
        _, program, _ = self.solve(result)
        boundaries = result.metadata["boundaries"]
        self.assertEqual(len(program.hits), 4)
        self.assertEqual(sum(m.name == "VFX" and m.value == "burst" for m in program.markers), 4)
        self.assertEqual([h["frame"] for h in program.hits], [30, 30, boundaries[1]["start_frame"]+30,
                                                              boundaries[1]["start_frame"]+30])
        self.assertEqual(program.pauses, [(a+b["start_frame"], z+b["start_frame"])
                                          for b in boundaries for a, z in source_program.pauses])
        # speed=2 at twice the FPS keeps the same number of pause frames.
        cfg = build_combat_config(program, result, self.lib)
        self.assertTrue(all(h["hitPauseFrames"] == 6 for h in cfg["hits"]))

    def test_baked_pause_validation_and_source_bake_mismatch(self):
        invalid = copy.deepcopy(self.plan)
        invalid.baked_hit_pauses = [dict(start=0, end=float("nan"))]
        with self.assertRaisesRegex(ValueError, "baked_hit_pauses"):
            compile_plan(invalid, self.lib)
        rig, program, bake = self.solve(self.plan)
        bake.fps = 30
        with self.assertRaisesRegex(ValueError, "timing must match"):
            retarget(self.plan, bake, rig, self.lib.rig("r6_classic"), program=program)


if __name__ == "__main__":
    unittest.main(verbosity=2)
