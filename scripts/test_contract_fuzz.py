"""Malformed tool arguments fail with clear ValueErrors and leave the session untouched."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from animation_mcp.schemas import NotFound, Plan


class Contract(unittest.TestCase):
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

    def call(self, tool, **args):
        """Through the MCP argument validation, as a client calls it."""
        async def go():
            return await self.api.mcp._tool_manager.call_tool(tool, args, context=None, convert_result=False)
        try:
            result = asyncio.run(go())
        except Exception as exc:  # noqa: BLE001
            raise exc.__cause__ or exc
        return json.loads(result) if isinstance(result, str) else result

    def session(self):
        sid = self.call("create_rig_session", rig="r15_native", engine="fallback")["session_id"]
        self.call("author_poses", session_id=sid, name="base", poses=[
            {"id": "a", "time": 0, "body": {"feet": "planted"}},
            {"id": "b", "time": 0.5, "body": {"spine": {"lean": 10}}}])
        return sid

    def test_malformed_poses_are_value_errors_with_the_field(self):
        sid = self.session()
        before = self.call("get_plan", session_id=sid)["plan"]
        cases = {
            "times must be finite": [{"time": "soon"}],
            "hold must be a finite": [{"time": 0, "hold": "long"}],
            "joints and joint_quaternions map": [{"time": 0, "joints": [1, 2, 3]}],
            "knee must be one of": [{"time": 0, "body": {"right_foot": {"at": [0.5, 0, -1], "knee": [0, 0]}}}],
            "valid dictionary": ["x"],
        }
        for expected, poses in cases.items():
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(ValueError, expected):
                    self.call("author_poses", session_id=sid, name="bad", poses=poses)
        self.assertEqual(self.call("get_plan", session_id=sid)["plan"], before)

    def test_unknown_names_are_clear_value_errors(self):
        sid = self.session()
        with self.assertRaisesRegex(ValueError, r"^no beat with id 'nope'\. Have: \['a', 'b'\]$"):
            self.call("edit_pose", session_id=sid, beat_id="nope", hold=0.1)
        with self.assertRaisesRegex(ValueError, "unknown pose 'nope_pose'. Closest available"):
            self.call("update_beat", session_id=sid, beat_id="b", pose="nope_pose")
        self.assertIsNone(self.call("get_plan", session_id=sid)["plan"]["beats"][1]["pose"])
        with self.assertRaisesRegex(ValueError, "unknown rig 'nope'. Available"):
            self.call("create_rig_session", rig="nope", engine="fallback")

    def test_lookups_still_read_as_key_errors_for_existing_code(self):
        with self.assertRaises(KeyError):
            Plan(name="p").beat("missing")
        self.assertTrue(issubclass(NotFound, ValueError) and issubclass(NotFound, KeyError))


if __name__ == "__main__":
    unittest.main()
