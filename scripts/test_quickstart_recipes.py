"""The quickstart's recipes must stay valid: run them through the real tools."""

import asyncio
import inspect
import json
import math
import os
import re
import tempfile
import unittest
from pathlib import Path

from animation_mcp import server as api

DOC = Path(__file__).resolve().parents[1] / "assets" / "docs" / "quickstart.md"


def call(tool_name, **args):
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    return json.loads(result) if isinstance(result, str) else result


def recipes():
    text = DOC.read_text(encoding="utf-8")
    found = []
    for heading, block in re.findall(r"## Recipe: (.+?)\n.*?```json\n(.*?)```", text, re.S):
        rig = re.search(r"`(r6_classic|r15_native)`", heading).group(1)
        found.append((heading, rig, json.loads(block)))
    return found


class QuickstartRecipes(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old = {k: os.environ.get(k) for k in ("ANIMMCP_EXPORT_DIR", "ANIMMCP_STATE_DIR")}
        os.environ["ANIMMCP_EXPORT_DIR"] = self.temp.name
        os.environ["ANIMMCP_STATE_DIR"] = str(Path(self.temp.name) / "state")

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.temp.cleanup()

    def matching(self, sid, first, second, label):
        """Every joint of two sampled frames within a degree (a pose returned to)."""
        samples = call("sample_motion", format="json", session_id=sid, frames=[first, second])
        a_pose, b_pose = (s["joints"] for s in samples["samples"])
        for joint in a_pose:
            if a_pose[joint]["quaternion"] is None:
                continue
            a, b = a_pose[joint]["quaternion"], b_pose[joint]["quaternion"]
            angle = math.degrees(2 * math.acos(min(1.0, abs(sum(x * y for x, y in zip(a, b))))))
            self.assertLess(angle, 1.0, (label, joint))

    def test_recipes_solve_cleanly(self):
        found = recipes()
        self.assertGreaterEqual(len(found), 6)
        for heading, rig, recipe in found:
            with self.subTest(recipe=heading):
                session = call("create_rig_session", rig=rig, engine="fallback")
                sid = session["session_id"]
                result = call("author_poses", session_id=sid, **recipe)
                unresolved = {beat["id"]: beat["needs_attention"] for beat in result["beats"]
                              if beat.get("needs_attention")}
                self.assertEqual(unresolved, {}, "every recipe control must do what it asks")
                self.assertEqual(result["warnings"], [])
                if rig == "r15_native":  # rigid R6 legs are placed at every key instead of locked
                    self.assertTrue(result["auto_plants"])
                if recipe.get("intent") == "combat":  # strikes ease in to their contact pose
                    strikes = [b["id"] for b in result["beats"] if b.get("ease") == "cubic_in"]
                    call("add_markers", session_id=sid,
                         markers=[{"at_beat": b, "name": "Hit", "value": str(i + 1)} for i, b in enumerate(strikes)])
                call("set_polish", session_id=sid, overlap=0.45, breathing=0.3)
                review = call("critique_motion", session_id=sid)
                self.assertEqual(review["fails"], 0, review["findings"])
                # The documented recipes are the examples AI authors copy: no craft notes.
                self.assertEqual(review["craft"]["notes"], [], heading)
                # Returns and loops must close (unmentioned controls hold, so the recipe
                # has to key them; this keeps the doc honest about that).
                call("set_polish", session_id=sid, clear=True)
                frames = {b["id"]: b["frame"] for b in result["beats"]}
                if {"guard", "recover"} <= set(frames):
                    self.matching(sid, frames["guard"], frames["recover"], heading)
                if recipe.get("loop"):
                    self.matching(sid, 0, result["frames"] - 1, heading)

if __name__ == "__main__":
    unittest.main()
