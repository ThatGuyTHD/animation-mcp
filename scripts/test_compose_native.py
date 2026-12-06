"""compose_move templates on every bundled rig, with anchors measured from each rig."""

import asyncio
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.body_pose import derived_anchors
from animation_mcp.library import Library
from test_review_regressions import custom_humanoid

TEMPLATES = {
    "m1_combo": ["jab_l", "cross_r", "hook_l", "uppercut_r"],
    "single_heavy": ["overhead_smash"],
    "dash_attack": ["thrust_r"],
    "aerial_attack": ["aerial_spike"],
    "walk_cycle": [], "run_cycle": [], "idle_cycle": [],
}


class Anchors(unittest.TestCase):
    def test_the_measured_table_reproduces_the_authored_blocky_anchors(self):
        rig = Library().rig("r15_blocky")
        derived = derived_anchors(rig)
        for name, point in rig.raw["anchors"].items():
            if name in derived:
                self.assertLess(K.vdist(point, derived[name]), 0.06, name)

    def test_native_r15_gets_every_semantic_anchor_and_authored_ones_win(self):
        lib = Library()
        native, blocky = lib.rig("r15_native"), lib.rig("r15_blocky")
        self.assertEqual(set(native.anchors), set(blocky.anchors))
        self.assertTrue(native.measured_anchors)
        self.assertEqual({k: blocky.anchors[k] for k in blocky.raw["anchors"]}, blocky.raw["anchors"])
        self.assertGreater(native.anchors["enemy_head"][1], native.anchors["enemy_chest"][1])

    def test_custom_humanoids_are_measured_and_partial_rigs_are_not_guessed(self):
        anchors = derived_anchors(custom_humanoid())
        self.assertGreater(anchors["enemy_head"][1], anchors["enemy_chest"][1])
        self.assertLess(anchors["enemy_chest"][2], 0)  # in front of the character
        rig = custom_humanoid()
        rig.chains.pop("arm_l")
        self.assertEqual(derived_anchors(rig), {})


class Templates(unittest.TestCase):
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

    def test_every_template_composes_cleanly_on_native_r15(self):
        for template, strikes in TEMPLATES.items():
            with self.subTest(template=template):
                sid = self.call("create_rig_session", rig="r15_native", engine="fallback")["session_id"]
                self.call("compose_move", session_id=sid, name=template, template=template, strikes=strikes)
                review = self.call("critique_motion", session_id=sid)
                self.assertEqual(review["fails"], 0, [f["message"] for f in review["findings"]
                                                      if f["severity"] == "fail"])

    def test_strikes_still_reach_their_targets_after_the_plants_lower_the_body(self):
        sid = self.call("create_rig_session", rig="r15_blocky", engine="fallback")["session_id"]
        self.call("compose_move", session_id=sid, name="combo", template="m1_combo",
                  strikes=TEMPLATES["m1_combo"])
        self.call("solve_animation", session_id=sid)
        s = self.api.registry.resolve(sid)
        rig, prog, b = s.lib.rig(s.plan.rig), s.program, s.bake
        for task in prog.ik_tasks:
            chain = rig.chains[task.chain]
            f = min(task.end, b.frames - 1)
            wrist = b.world_pos[chain["effector"]][f]
            reach = chain["lengths"][0] + chain["lengths"][1]
            beyond = max(0.06, K.vdist(b.world_pos[chain["joints"][0]][f], task.target) - reach * 0.999)
            self.assertLess(K.vdist(wrist, task.target), beyond + 0.08, task.chain)

    def test_the_blocky_combo_keeps_its_feet_planted(self):
        sid = self.call("create_rig_session", rig="r15_blocky", engine="fallback")["session_id"]
        self.call("compose_move", session_id=sid, name="combo", template="m1_combo",
                  strikes=TEMPLATES["m1_combo"])
        review = self.call("critique_motion", session_id=sid)
        self.assertNotIn("declared_foot_contacts", [f["gate"] for f in review["findings"]
                                                    if f["severity"] == "fail"])


if __name__ == "__main__":
    unittest.main()
