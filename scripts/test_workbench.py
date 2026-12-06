"""Regression tests for original motion, revision isolation and truthful evidence."""

import concurrent.futures
import copy
import asyncio
import inspect
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from animation_mcp import server as api
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Plan, Beat
from animation_mcp.critique import critique
from animation_mcp.rigging import to_joint_basis
from animation_mcp import http_serve


def call(tool_name, **args):
    fn = api.mcp._tool_manager.get_tool(tool_name).fn
    result = fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    return json.loads(result) if isinstance(result, str) else result


def custom_rig():
    return dict(
        name="test_mechanism",
        root_joint="Base",
        pose_container=False,
        joints={
            "Base": dict(parent=None, pivot=[0, 0, 0]),
            "Shoulder": dict(parent="Base", pivot=[0, 2, 0]),
            "Elbow": dict(parent="Shoulder", pivot=[0, 1, 0]),
            "Tool": dict(parent="Elbow", pivot=[0, 0, 0]),
        },
        chains={
            "manipulator": dict(joints=["Shoulder", "Elbow"], effector="Tool", pole=[0, 0, -1])
        },
    )


class WorkbenchTests(unittest.TestCase):
    def test_dictionary_response_metadata_and_measured_landmark_sampling(self):
        s=call('create_rig_session',rig='r6_classic',engine='fallback')
        result=call('create_motion_study',kind='walk',session_id=s['session_id'],expected_revision=s['revision'])
        self.assertEqual(result['session_id'],s['session_id'])
        self.assertGreater(result['revision'],s['revision'])
        sample=call('sample_motion',format='json',frames=[0],joints=['Right ArmTip'],session_id=s['session_id'])
        point=sample['samples'][0]['joints']['Right ArmTip']
        self.assertEqual(point['kind'],'landmark')
        self.assertIsNone(point['quaternion'])
        self.assertEqual(len(point['world_position']),3)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            {
                "ANIMMCP_STATE_DIR": self.temp.name + "/state",
                "ANIMMCP_EXPORT_DIR": self.temp.name + "/exports",
            },
        )
        self.env.start()
        api.registry.shutdown()
        api.registry.live.clear()

    def tearDown(self):
        http_serve.stop()
        api.registry.shutdown()
        api.registry.live.clear()
        self.env.stop()
        self.temp.cleanup()

    def session(self, rig=None):
        return call("create_rig_session", engine="fallback", rig_profile=rig)

    def poses(self, session, **kwargs):
        return call(
            "author_poses",
            session_id=session["session_id"],
            name="original",
            poses=[
                {"time": 0, "joints": {"Head": [0, 0, 0]}},
                {"time": 1, "joints": {"Head": [0, 35, 0]}},
            ],
            **kwargs,
        )

    def test_original_pose_no_preset_or_style(self):
        s = self.session()
        compact = self.poses(s)
        self.assertNotIn("plan", compact)  # results stay small unless the plan is requested
        self.assertEqual([b["id"] for b in compact["beats"]], ["pose_0", "pose_1"])
        p = self.poses(s, include_plan=True)
        self.assertIsNone(p["plan"]["style"]["base"])
        samples = call("sample_motion", format="json", session_id=s["session_id"], frames=[0, 60], joints=["Head"])
        self.assertAlmostEqual(
            samples["samples"][1]["joints"]["Head"]["euler_deg"][1], 35, places=4
        )

    def test_custom_rig_and_preview(self):
        s = self.session(custom_rig())
        call(
            "author_poses",
            session_id=s["session_id"],
            name="mechanism",
            poses=[
                {"time": 0, "joints": {"Elbow": [0, 0, 0]}},
                {"time": 1, "joints": {"Elbow": [35, 0, 0]}},
            ],
        )
        call("render_preview", session_id=s["session_id"])
        r = call("critique_motion", session_id=s["session_id"])
        self.assertEqual(r["fails"], 0)
        self.assertTrue(list(Path(self.temp.name).rglob("*.png")))

    def test_isolated_sessions_conflicts_and_rollback(self):
        a, b = self.session(), self.session()
        self.poses(a)
        self.poses(b)
        with self.assertRaises(ValueError):
            call("get_plan")
        with self.assertRaises(ValueError):
            call(
                "edit_pose",
                session_id=a["session_id"],
                expected_revision=0,
                beat_id="pose_1",
                joints={"Head": [0, 50, 0]},
            )
        before = call("get_plan", session_id=a["session_id"])
        with self.assertRaises(ValueError):
            call(
                "edit_pose",
                session_id=a["session_id"],
                beat_id="pose_1",
                joints={"Missing": [0, 0, 0]},
            )
        self.assertEqual(call("get_plan", session_id=a["session_id"]), before)
        call(
            "edit_pose",
            session_id=a["session_id"],
            expected_revision=1,
            beat_id="pose_1",
            joints={"Head": [0, 60, 0]},
        )
        self.assertEqual(
            call("get_plan", session_id=b["session_id"])["plan"]["beats"][1]["joints"]["Head"][1],
            35,
        )

    def test_concurrent_edits_one_expected_revision_wins(self):
        s = self.session()
        self.poses(s)

        def edit(value):
            try:
                call(
                    "edit_pose",
                    session_id=s["session_id"],
                    expected_revision=1,
                    beat_id="pose_1",
                    joints={"Head": [0, value, 0]},
                )
                return True
            except ValueError:
                return False

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(edit, [40, 50])), 1)

    def test_durable_bake_and_revision_resume(self):
        s = self.session()
        self.poses(s)
        before = call("sample_motion", format="json", session_id=s["session_id"], frames=[60], joints=["Head"])
        api.registry.shutdown()
        api.registry.live.clear()
        after = call("sample_motion", format="json", session_id=s["session_id"], frames=[60], joints=["Head"])
        self.assertEqual(before, after)

    def test_previous_revision_comparison_and_marker_changes(self):
        s = self.session()
        self.poses(s)
        call("sample_motion", format="json", session_id=s["session_id"], frames=[60], joints=["Head"])
        call("edit_pose", session_id=s["session_id"], beat_id="pose_1", joints={"Head": [0, 65, 0]})
        comparison = call(
            "compare_motion",
            session_id=s["session_id"],
            other_session_id=s["session_id"],
            other_revision=1,
        )
        head = next(j for j in comparison["changed_joints"] if j["joint"] == "Head")
        self.assertAlmostEqual(head["max_angle_deg"], 30, places=4)
        self.assertEqual(comparison["duration_delta"], 0)
        self.assertFalse(comparison["rig_changed"])
        self.assertEqual(comparison["added_markers"], [])
        self.assertEqual(comparison["removed_markers"], [])

    def test_another_process_edit_refreshes_cached_session(self):
        import subprocess
        import sys

        s = self.session()
        self.poses(s)
        code = 'import asyncio,json,sys; from animation_mcp.server import mcp; print(asyncio.run(mcp._tool_manager.get_tool("edit_pose").fn(**json.loads(sys.stdin.read()))))'
        result = subprocess.run(
            [sys.executable, "-c", code],
            input=json.dumps(
                dict(
                    session_id=s["session_id"],
                    expected_revision=1,
                    beat_id="pose_1",
                    joints={"Head": [0, 75, 0]},
                )
            ),
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["revision"], 2)
        plan = call("get_plan", session_id=s["session_id"])
        self.assertEqual(plan["revision"], 2)
        self.assertEqual(plan["plan"]["beats"][1]["joints"]["Head"], [0, 75, 0])
        with self.assertRaisesRegex(ValueError, "Revision conflict"):
            call(
                "edit_pose",
                session_id=s["session_id"],
                expected_revision=1,
                beat_id="pose_1",
                joints={"Head": [0, 10, 0]},
            )

    def test_solver_upgrade_invalidates_saved_bake_and_review(self):
        s = self.session()
        self.poses(s)
        call("sample_motion", format="json", session_id=s["session_id"], frames=[0], joints=["Head"])
        live = api.registry.resolve(s["session_id"])
        record = live.record()
        record["implementation_hash"] = "obsolete"
        record["visual_review"] = {"status": "accepted"}
        live.restore(record)
        self.assertIsNone(live.bake)
        self.assertEqual(live.visual_review["status"], "not_reviewed")
        self.assertEqual(live.revision, 2)

    def test_reload_preserves_measured_rig(self):
        s = self.session(custom_rig())
        call("reload_library", session_id=s["session_id"])
        call(
            "author_poses",
            session_id=s["session_id"],
            name="after_reload",
            poses=[{"time": 0, "joints": {"Tool": [20, 0, 0]}}],
        )
        self.assertIn(
            "Tool",
            call("sample_motion", format="json", session_id=s["session_id"], frames=[0])["samples"][0]["joints"],
        )

    def test_long_general_hold_has_no_combat_or_ten_second_failure(self):
        s = self.session()
        self.poses(s, duration=12)
        r = call("critique_motion", session_id=s["session_id"])
        self.assertEqual(r["fails"], 0)
        self.assertFalse(r["shippable"])
        self.assertIsNone(r["quality_score"])
        self.assertNotIn("combat_suggestions", r["applicable_checks"])
        self.assertEqual(r["visual_review"]["status"], "not_reviewed")

    def test_marketplace_scope_and_unsafe_names(self):
        s = self.session()
        self.poses(s, duration=12)
        p = call("get_plan", session_id=s["session_id"])["plan"]
        p["export_target"] = "marketplace_emote"
        call("set_plan", session_id=s["session_id"], plan_json=json.dumps(p))
        self.assertGreater(call("critique_motion", session_id=s["session_id"])["fails"], 0)
        p["name"] = "../escape"
        self.assertFalse(
            call("set_plan", session_id=s["session_id"], plan_json=json.dumps(p))["accepted"]
        )

    def test_failed_mutation_does_not_destroy_valid_state(self):
        s = self.session()
        self.poses(s)
        before = call("get_plan", session_id=s["session_id"])
        with self.assertRaises(ValueError):
            call("update_beat", session_id=s["session_id"], beat_id="pose_1", dur=-1)
        self.assertEqual(before, call("get_plan", session_id=s["session_id"]))

    def test_rig_cycles_and_degenerate_chains_rejected(self):
        raw = custom_rig()
        raw["joints"]["Base"]["parent"] = "Tool"
        with self.assertRaises(ValueError):
            RigProfile.load(raw)
        raw = custom_rig()
        raw["joints"]["Elbow"]["pivot"] = [0, 2, 0]
        with self.assertRaises(ValueError):
            RigProfile.load(raw)

    def test_full_attachment_basis_export(self):
        basis = K.q_from_euler_deg([0, 0, 90])
        local = K.q_from_euler_deg([45, 0, 0])
        q, p = to_joint_basis(local, [1, 0, 0], {"basis_quaternion": basis})
        restored = K.qmul(K.qmul(basis, q), K.qconj(basis))
        self.assertLess(K.q_angle_deg(restored, local), 1e-5)
        self.assertLess(K.vdist(K.qrot(basis, p), [1, 0, 0]), 1e-7)

    def test_nonunit_quaternion_and_missing_samples_rejected_by_review(self):
        lib = Library()
        plan = Plan(beats=[Beat(id="a", dur=1, joints={"Head": [0, 20, 0]})])
        prog = compile_plan(plan, lib)
        engine = FallbackEngine()
        rig = lib.rig(plan.rig)
        engine.new_scene(rig.raw, 60)
        engine.solve(prog)
        bake = engine.bake()
        bake.local_quats["Head"][0] = (0, 0, 0, 2)
        self.assertGreater(critique(bake, prog, plan, rig)["fails"], 0)

    def test_grip_orientation_offset_and_unreachable_report(self):
        s = self.session(custom_rig())
        call(
            "author_poses",
            session_id=s["session_id"],
            name="grip",
            poses=[{"time": 0}, {"time": 0.25}],
        )
        c = dict(
            id="tool_grip",
            kind="grip",
            chain="manipulator",
            from_beat="pose_0",
            to_beat="pose_1",
            target_object="prop",
            offset=[0, 0, 0],
            effector_offset=[0.15, 0, 0],
            tolerance=0.005,
        )
        call(
            "set_object_constraints",
            session_id=s["session_id"],
            objects={
                "prop": {
                    "keys": [
                        {"time": 0, "position": [0.8, 0.6, -0.25]},
                        {"time": 0.25, "position": [1, 1, -0.4]},
                    ]
                }
            },
            constraints=[c],
        )
        report = call("critique_motion", session_id=s["session_id"])
        self.assertEqual(report["constraint_metrics"][0]["status"], "passed", report)
        c["offset"] = [20, 0, 0]
        call(
            "set_object_constraints",
            session_id=s["session_id"],
            objects={"prop": {}},
            constraints=[c],
        )
        report = call("critique_motion", session_id=s["session_id"])
        self.assertGreater(report["fails"], 0)
        self.assertGreater(report["constraint_metrics"][0]["unreachable_frames_count"], 0)

    def test_exports_are_session_revision_specific(self):
        a, b = self.session(), self.session()
        self.poses(a)
        self.poses(b)
        first = call("export_for_roblox", session_id=a["session_id"], serve=True)
        second = call("export_for_roblox", session_id=b["session_id"], serve=True)
        self.assertNotEqual(first["files"]["anim_json"], second["files"]["anim_json"])
        import urllib.request

        payload = json.loads(
            urllib.request.urlopen(first["studio_plugin_urls"]["this_move"]).read()
        )
        self.assertEqual(payload["provenance"]["session_id"], a["session_id"])

    def test_unknown_export_format_is_rejected_before_solving_or_writing(self):
        s = self.session()
        self.poses(s)
        with patch.object(api.Session, "ensure_solved") as solve, patch.object(api, "export_all") as export:
            with self.assertRaisesRegex(ValueError, "Unsupported export formats.*rbxmx"):
                call("export_for_roblox", session_id=s["session_id"],
                     formats=["json", "rbxmx", "blend"], force=True, serve=False)
            solve.assert_not_called()
            export.assert_not_called()

    def test_unavailable_blender_exports_do_not_report_success_or_write_json(self):
        s = self.session()
        self.poses(s)
        for fmt in ("fbx", "blend"):
            with self.subTest(format=fmt), patch.object(api, "export_all") as export:
                with self.assertRaisesRegex(ValueError, "require the Blender engine"):
                    call("export_for_roblox", session_id=s["session_id"],
                         formats=["json", fmt], force=True, serve=False)
                export.assert_not_called()
        self.assertFalse((Path(self.temp.name)/"exports").exists())

    def test_json_only_export_uses_cached_bake_and_lists_actual_formats(self):
        s = self.session()
        self.poses(s)
        call("solve_animation", session_id=s["session_id"])
        call("release_session_engine", session_id=s["session_id"])
        with patch.object(api.Session, "ensure_engine", side_effect=AssertionError("JSON needs no engine restart")):
            result = call("export_for_roblox", session_id=s["session_id"],
                          formats=["json", "json"], serve=False)
        self.assertTrue(result["exported"])
        self.assertEqual(result["formats"], ["json"])
        self.assertTrue(Path(result["files"]["anim_json"]).is_file())

    def test_two_handed_prop_contacts(self):
        raw = custom_rig()
        for name in ["Shoulder", "Elbow", "Tool"]:
            raw["joints"][name]["pivot"][0] = -1
            right = copy.deepcopy(raw["joints"][name])
            right["pivot"][0] = 1
            if right["parent"] != "Base":
                right["parent"] += "R"
            raw["joints"][name + "R"] = right
        raw["chains"]["right"] = dict(
            joints=["ShoulderR", "ElbowR"], effector="ToolR", pole=[0, 0, -1]
        )
        s = self.session(raw)
        call(
            "author_poses",
            session_id=s["session_id"],
            name="two_grips",
            poses=[{"time": 0}, {"time": 0.25}],
        )
        constraints = [
            dict(
                id=chain,
                kind="grip",
                chain=chain,
                from_beat="pose_0",
                to_beat="pose_1",
                target_object="prop",
                offset=[x, 0, 0],
                tolerance=0.005,
            )
            for chain, x in [("manipulator", -0.55), ("right", 0.55)]
        ]
        call(
            "set_object_constraints",
            session_id=s["session_id"],
            objects={"prop": {"position": [0, 0.75, -0.3]}},
            constraints=constraints,
        )
        report = call("critique_motion", session_id=s["session_id"])
        self.assertEqual(len(report["constraint_metrics"]), 2)
        self.assertTrue(all(c["status"] == "passed" for c in report["constraint_metrics"]), report)

    def test_contact_weight_blends_once_and_reports_residual(self):
        s = self.session(custom_rig())
        call(
            "author_poses",
            session_id=s["session_id"],
            name="weighted",
            poses=[{"time": 0}, {"time": 0.25}],
        )
        call(
            "set_object_constraints",
            session_id=s["session_id"],
            objects={},
            constraints=[
                dict(
                    id="half",
                    kind="position",
                    chain="manipulator",
                    from_beat="pose_0",
                    to_beat="pose_1",
                    offset=[1, 1, 0],
                    weight=0.5,
                    tolerance=0.01,
                )
            ],
        )
        sample = call("sample_motion", format="json", session_id=s["session_id"], frames=[0], joints=["Tool"])
        self.assertLess(
            K.vdist(sample["samples"][0]["joints"]["Tool"]["world_position"], [0.5, 0.5, 0]), 0.0001
        )
        self.assertEqual(sample["constraint_metrics"][0]["status"], "failed")

    def test_shortest_quaternion_hemisphere(self):
        q = K.q_from_euler_deg([10, 0, 0])
        neg = tuple(-v for v in q)
        self.assertLess(K.q_angle_deg(K.q_scale(q, 0.5), K.q_scale(neg, 0.5)), 1e-5)

    def test_daemon_timeout_discards_late_reply_and_owned_process(self):
        import socket
        from unittest.mock import Mock
        from animation_mcp.engine_blender import BlenderEngine
        from animation_mcp.engine_base import EngineUnavailable

        engine = BlenderEngine(blender_path="fixture")
        connection = Mock()
        connection.recv.side_effect = socket.timeout("fixture timeout")
        process = Mock()
        engine.sock, engine.proc = connection, process
        with self.assertRaises(EngineUnavailable):
            engine.call("bake")
        connection.close.assert_called_once()
        process.kill.assert_called_once()
        self.assertIsNone(engine.sock)
        self.assertIsNone(engine.proc)
        self.assertEqual(engine._buf, b"")

    def test_stale_reviews_and_compose_warnings_invalidated(self):
        s = self.session()
        self.poses(s)
        live = api.registry.resolve(s["session_id"])
        live.compose_warnings = ["old warning"]
        evidence = Path(self.temp.name) / "review.txt"
        evidence.write_text("test fixture evidence")
        call(
            "record_motion_review",
            session_id=s["session_id"],
            kind="visual",
            status="needs_changes",
            source_hash=live.provenance()["source_hash"],
            evidence_paths=[str(evidence)],
            observations="fixture validation",
        )
        call("edit_pose", session_id=s["session_id"], beat_id="pose_1", joints={"Head": [0, 20, 0]})
        self.assertEqual(live.visual_review["status"], "not_reviewed")
        self.assertEqual(live.compose_warnings, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
