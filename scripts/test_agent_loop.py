"""What an agent pays for and sees when it uses the server: one-call authoring and review, the
per-frame table, compact replies, short ids, forked sessions, the manual by topic.

The numbers these tests guard come from 4,295 recorded tool calls (2026-11-22): sample_motion's JSON
was the largest cost, 735 calls were solve_animation, and the quickstart was opened in 14 of 83
sessions."""
import asyncio
import inspect
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import animation_mcp.server as api
from animation_mcp.sessions import Plain, dense

DOC = Path(__file__).resolve().parents[1] / "assets" / "docs" / "quickstart.md"


def raw(tool_name, **args):
    """A tool's reply as the client receives it: text, or a list of images and text."""
    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    return asyncio.run(result) if inspect.isawaitable(result) else result


def call(tool_name, **args):
    result = raw(tool_name, **args)
    return json.loads(result) if isinstance(result, str) else result


def recipe(name):
    text = DOC.read_text(encoding="utf-8")
    return json.loads(re.search(r'\{"name": "%s".*?\n\]\}' % name, text, re.S).group(0))


def custom_rig():
    return dict(name="test_arm", root_joint="Base", pose_container=False,
                joints={"Base": dict(parent=None, pivot=[0, 0, 0]), "Shoulder": dict(parent="Base", pivot=[0, 2, 0]),
                        "Elbow": dict(parent="Shoulder", pivot=[0, 1, 0]), "Tool": dict(parent="Elbow", pivot=[0, 0, 0])},
                chains={"manipulator": dict(joints=["Shoulder", "Elbow"], effector="Tool", pole=[0, 0, -1])})


class AgentLoop(unittest.TestCase):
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

    def jab_cross(self, **extra):
        sid = call("create_rig_session", rig="r6_classic", engine="fallback")["session_id"]
        plan = recipe("r6_jab_cross")
        for pose in plan["poses"]:
            if pose["id"] in ("jab", "cross"):
                pose["markers"] = [{"name": "Hit", "value": 1 if pose["id"] == "jab" else 2}]
        return sid, raw("author_poses", session_id=sid, **plan, **extra)

    # ------------------------------------------------------------------ one call per step
    def test_a_clip_with_markers_polish_review_and_picture_is_one_call(self):
        sid, reply = self.jab_cross(polish={"overlap": 0.4, "breathing": 0.3}, review=True, look="keys")
        self.assertIsInstance(reply, list)
        self.assertEqual([type(part).__name__ for part in reply], ["Image", "str"])  # the picture, then the text
        out = json.loads(reply[-1])
        self.assertEqual(out["markers"], ["Hit=1@jab", "Hit=2@cross"])
        self.assertEqual(out["revision"], 1)
        review = out["review"]
        self.assertTrue(review[0].startswith("r6_jab_cross r1: 49 frames"))
        self.assertTrue(any(line.startswith("hits: f12 ") for line in review))
        self.assertTrue(any(line.startswith("WARN weak_impact f12") and "[fix: add_contact_hold" in line for line in review))
        self.assertTrue(any(line.startswith("legs left") for line in review))
        plan = call("get_plan", session_id=sid)["plan"]
        self.assertEqual(plan["polish"], {"overlap": 0.4, "breathing": 0.3})
        self.assertEqual([(m["name"], m["at_beat"], m["value"]) for m in plan["markers"]],
                         [("Hit", "jab", "1"), ("Hit", "cross", "2")])
        self.assertTrue(call("get_session_status", session_id=sid)["solved"])  # the review solved it

    def test_an_edit_with_review_reports_only_what_changed(self):
        sid, _ = self.jab_cross(review=True)
        out = call("edit_poses", session_id=sid, beats=["cross"], add={"pelvis.turn": -8}, review=True)
        self.assertEqual(out["changed"], {"cross": {"pelvis.turn": -26.0}})
        head = out["review"][0]
        self.assertIn("since r1: 0 new, 0 worse, 0 resolved, 1 unchanged", head)
        self.assertFalse(any(line.startswith("WARN") for line in out["review"]))  # unchanged: counted, not repeated
        self.assertTrue(any(line.startswith("unchanged: 1 findings") for line in out["review"]))
        # the stance pivots a little under the bigger turn: feet that stay put still count as standing
        self.assertTrue(any(line.startswith("legs left  stands 100%") for line in out["review"]), out["review"])
        fixed = call("add_hit_pause", session_id=sid, at_beat="jab", frames=3, review=True)
        self.assertTrue(any(line.startswith("resolved: ") for line in fixed["review"]), fixed["review"])

    def test_a_pose_states_its_own_markers_and_hit_stop_over_what_was_carried(self):
        sid, _ = self.jab_cross()
        call("add_hit_pause", session_id=sid, at_beat="cross", frames=4)
        plan = recipe("r6_jab_cross")
        plan["poses"][2]["markers"] = ["Hit", {"name": "SFX", "value": "whoosh", "offset": -0.05}]  # the jab
        plan["poses"][4]["hit_pause"] = 2  # the cross: 4 frames becomes 2, its carried Hit stays
        out = call("author_poses", session_id=sid, **plan)
        self.assertEqual(sorted(out["markers"]), ["Hit=2@cross", "Hit@jab", "SFX=whoosh@jab"])
        self.assertEqual(out["hit_pauses"], ["2f@cross"])
        with self.assertRaisesRegex(ValueError, "hit_pause is a whole number of frames"):
            plan["poses"][4]["hit_pause"] = 1.5
            call("author_poses", session_id=sid, **plan)

    def test_review_motion_is_lines_and_look_adds_pictures(self):
        sid, _ = self.jab_cross()
        text = raw("review_motion", session_id=sid)
        self.assertIsInstance(text, str)
        lines = text.split("\n")
        self.assertTrue(lines[0].startswith("r6_jab_cross r1:"))
        self.assertTrue(any(line.startswith("working: ") for line in lines))  # a first review says what works
        self.assertEqual(lines[-1], f"session_id={sid} revision=1")
        both = raw("review_motion", session_id=sid, look="strip+motion", views=["side"])
        self.assertEqual([type(part).__name__ for part in both], ["Image", "Image", "Plain"])
        with self.assertRaisesRegex(ValueError, "look is any of"):
            raw("review_motion", session_id=sid, look="everything")
        with self.assertRaises(TypeError):  # a reading tool has no review of its own
            raw("get_dope_sheet", session_id=sid, review=True)

    # ------------------------------------------------------------------ changing a clip in place
    def test_merge_inserts_and_replaces_single_poses(self):
        sid, _ = self.jab_cross()
        call("add_hit_pause", session_id=sid, at_beat="cross", frames=2)
        out = call("author_poses", session_id=sid, merge=True, poses=[
            {"id": "dip", "time": 0.28, "body": {"pelvis": {"turn": 16, "lean": 4}}},            # a new in-between
            {"id": "recover", "time": 0.86, "body": {"pelvis": {"turn": 24}, "spine": {"lean": 0}}}])  # a later, changed end
        self.assertEqual((out["inserted"], out["replaced"]), (["dip"], ["recover"]))
        self.assertEqual([b["id"] for b in out["beats"]], ["guard", "jab_load", "jab", "dip", "cross_load", "cross", "recover"])
        self.assertEqual(out["markers"], ["Hit=1@jab", "Hit=2@cross"])  # everything else stays
        self.assertEqual(out["hit_pauses"], ["2f@cross"])
        plan = call("get_plan", session_id=sid)["plan"]
        self.assertEqual((plan["name"], plan["intent"]), ("r6_jab_cross", "combat"))
        self.assertEqual(plan["beats"][-1]["t"], 0.86)
        with self.assertRaisesRegex(ValueError, "every pose needs an id"):
            call("author_poses", session_id=sid, merge=True, poses=[{"time": 0.5, "body": {"pelvis": {"turn": 1}}}])
        with self.assertRaisesRegex(ValueError, "would share the time"):
            call("author_poses", session_id=sid, merge=True, poses=[{"id": "clash", "time": 0.2, "body": {}}])
        with self.assertRaisesRegex(ValueError, "changes the current clip 'r6_jab_cross'"):
            call("author_poses", session_id=sid, merge=True, name="other", poses=[{"id": "x", "time": 0.5, "body": {}}])
        with self.assertRaisesRegex(ValueError, "name the clip"):
            call("author_poses", session_id=sid, poses=[{"time": 0, "body": {}}])

    def test_restore_revision_undoes_and_can_be_undone(self):
        sid, _ = self.jab_cross()                                                    # r1
        call("edit_poses", session_id=sid, beats=["cross"], add={"pelvis.turn": -8})   # r2
        call("add_hit_pause", session_id=sid, at_beat="jab", frames=3)                 # r3

        def state():
            plan = call("get_plan", session_id=sid)["plan"]
            cross = next(b for b in plan["beats"] if b["id"] == "cross")
            return cross["body"]["pelvis"]["turn"], len(plan["hit_pauses"])

        self.assertEqual(state(), (-26, 1))
        undone = call("restore_revision", session_id=sid)
        self.assertEqual((undone["restored"], undone["undone"], undone["revision"]), ("r2", "r3", 4))
        self.assertEqual(state(), (-26, 0))
        first = call("restore_revision", session_id=sid, revision=1, review=True)
        self.assertEqual((first["restored"], first["undone"], first["revision"]), ("r1", "r2..r4", 5))
        self.assertTrue(first["review"][0].startswith("r6_jab_cross r5:"))
        self.assertEqual(state(), (-18, 0))
        redo = call("restore_revision", session_id=sid, revision=3)  # nothing in between was lost
        self.assertEqual(redo["revision"], 6)
        self.assertEqual(state(), (-26, 1))
        with self.assertRaisesRegex(ValueError, "an earlier one: 0 to 5"):
            call("restore_revision", session_id=sid, revision=6)
        call("set_polish", session_id=sid)                         # r7: saved again, the same clip as r6
        skipped = call("restore_revision", session_id=sid)         # the state before the last change is r5, not r6
        self.assertEqual((skipped["restored"], skipped["revision"]), ("r5", 8))
        self.assertEqual(state(), (-18, 0))
        fresh = call("create_rig_session", rig="r6_classic", engine="fallback")["session_id"]
        call("author_poses", session_id=fresh, name="one", poses=[{"time": 0, "body": {"pelvis": {"turn": 5}}}])
        with self.assertRaisesRegex(ValueError, "no earlier revision of this session holds a different clip"):
            call("restore_revision", session_id=fresh)
        with self.assertRaisesRegex(ValueError, "r0 had no clip yet"):
            call("restore_revision", session_id=sid, revision=0)

    def test_a_kick_is_not_reported_as_a_sliding_splayed_stance(self):
        sid = call("create_rig_session", rig="r6_classic", engine="fallback")["session_id"]
        plan = json.loads((Path(__file__).resolve().parents[1] / "examples" / "plan_kick_front_r6.json")
                          .read_text(encoding="utf-8"))["plan"]
        call("set_plan", session_id=sid, plan_json=json.dumps(plan))
        review = raw("review_motion", session_id=sid).split("\n")
        legs = [line for line in review if line.startswith("legs ")]
        right = next(line for line in legs if line.startswith("legs right"))
        self.assertIn("slide 0 ", right)                 # the straight leg sweeping up into the kick is not a slide
        self.assertRegex(right, r"max 9\d\.\d@f18 \(standing max 1\d\.\d@f\d+\)")  # it kicks to 97 degrees, stands at 14
        self.assertFalse([line for line in legs if line.startswith("legs !")], legs)
        self.assertTrue(review[0].startswith("Kick_Front r1: 58 frames, 0.95 s; mechanical passed"))
        self.assertIn("hits: f18 right_foot", review)    # named with the pose's effector: no guess mark

    def test_a_standing_leg_far_from_vertical_is_still_reported(self):
        from animation_mcp import kinematics as K
        from animation_mcp import leg_report
        from animation_mcp.library import Library

        rig = Library().rig("r6_classic")

        class Bake:
            fps, frames = 60, 12
            root_pos = [(0.0, 0.0, 0.0)] * 12
            local_quats = {j: [(0.0, 0.0, 0.0, 1.0)] * 12 for j in rig.order}

        Bake.local_quats["Right Leg"] = [K.q_axis_angle((0.0, 0.0, 1.0), 0.75)] * 12   # 43 degrees out to the side
        Bake.local_quats["Left Leg"] = [K.q_axis_angle((0.0, 0.0, 1.0), -0.75)] * 12
        lift = leg_report.measure(rig, Bake)["feet"]["right"]["highest"]              # tilted legs hang above the floor
        Bake.root_pos = [(0.0, -lift, 0.0)] * 12                                       # stand the body on them
        report = leg_report.measure(rig, Bake)
        right = report["feet"]["right"]
        self.assertEqual(right["standing_frames"], 12)
        self.assertGreater(right["standing_angle_max"], 40)
        self.assertTrue(any("right leg stands" in f for f in report["findings"]), report["findings"])
        pivot = leg_report.measure(rig, Bake, moving={"right": [(0, 11)]})  # a declared move that goes nowhere
        self.assertEqual(pivot["feet"]["right"]["standing_frames"], 12)       # is still a stance
        Bake.root_pos = [(0.1 * f, -lift, 0.0) for f in range(12)]            # the whole body carried a stud sideways
        swept = leg_report.measure(rig, Bake, moving={"right": [(0, 11)]})
        self.assertEqual(swept["feet"]["right"]["standing_frames"], 0)        # the declared foot is being moved
        self.assertFalse(any("right" in f for f in swept["findings"]), swept["findings"])
        self.assertTrue(any("left foot slides" in f for f in swept["findings"]), swept["findings"])  # the other one skates

    # ------------------------------------------------------------------ the table
    def test_sample_motion_is_a_row_per_frame(self):
        sid, _ = self.jab_cross()
        table = raw("sample_motion", session_id=sid)
        self.assertIsInstance(table, Plain)
        self.assertLess(len(table), 6500)  # the whole clip; the JSON form took 32,000 for ten frames
        lines = table.split("\n")
        self.assertIn("49 frames at 60 fps", lines[0])
        header = [cell.strip() for cell in lines[2].split("|")]
        self.assertEqual(header, ["frame", "t", "pose", "body x y z", "turn lean tilt", "r_hand x y z", "l_hand x y z",
                                  "r_foot x low z", "l_foot x low z", "head turn nod", "speed"])
        rows = {line.split("|")[0].strip(): [cell.strip() for cell in line.split("|")] for line in lines[3:] if "|" in line}
        self.assertEqual(rows["0"][2], "guard")
        self.assertEqual(rows["0"][4].split(), ["20", "0", "0"])  # the pelvis turn as authored
        self.assertEqual(rows["12-14"][2], "jab *Hit 1")  # the contact hold folds into one row
        self.assertEqual(rows["12-14"][4].split()[:2], ["8", "6"])  # turn 8, lean 6 as authored
        self.assertTrue(rows["0"][7].endswith("_") and rows["0"][8].endswith("_"))  # both feet stand
        self.assertEqual(rows["0"][7].split()[0], "0.70")  # the right foot where it was placed
        self.assertEqual(rows["0"][10], "0")
        self.assertRegex(rows["12-14"][10], r"^\d+ [lr]_hand$")  # the snap into the jab
        self.assertNotIn("-0.00", table)
        self.assertEqual(lines[-1], f"session_id={sid} revision=1")

    def test_sample_motion_windows_frames_and_extra_joints(self):
        sid, _ = self.jab_cross()
        stretch = raw("sample_motion", session_id=sid, window=[10, 16], every=1, joints=["HeadTip"])
        frames = [line.split("|")[0].strip() for line in stretch.split("\n")[3:] if "|" in line]
        self.assertEqual(frames, ["10", "11", "12-14", "15", "16"])
        self.assertIn("HeadTip", stretch.split("\n")[2])
        exact = raw("sample_motion", session_id=sid, frames=[0, 48])
        self.assertEqual([line.split("|")[0].strip() for line in exact.split("\n")[3:] if "|" in line], ["0", "48"])
        with self.assertRaisesRegex(ValueError, "frames must be integers from 0 to 48"):
            raw("sample_motion", session_id=sid, frames=[49])
        with self.assertRaisesRegex(ValueError, "unknown joint or landmark"):
            raw("sample_motion", session_id=sid, joints=["Tail"])
        old = call("sample_motion", session_id=sid, frames=[0], joints=["Head"], format="json")
        self.assertEqual(len(old["samples"][0]["joints"]["Head"]["quaternion"]), 4)

    def test_sample_motion_reads_a_rig_without_limbs(self):
        sid = call("create_rig_session", rig_profile=custom_rig(), engine="fallback")["session_id"]
        call("author_poses", session_id=sid, name="reach", poses=[
            {"time": 0, "joints": {"Shoulder": [0, 0, 0]}}, {"time": 0.5, "joints": {"Shoulder": [0, 0, 45]}}])
        table = raw("sample_motion", session_id=sid, joints=["Tool"])
        header = [cell.strip() for cell in table.split("\n")[2].split("|")]
        self.assertEqual(header[:5], ["frame", "t", "pose", "body x y z", "turn lean tilt"])
        self.assertIn("Tool", header)
        self.assertNotIn("r_hand x y z", header)

    def test_a_per_frame_clip_is_thinned_to_a_page(self):
        sid = call("create_rig_session", rig="r6_classic", engine="fallback")["session_id"]
        call("create_motion_study", kind="walk", session_id=sid)
        frames = call("solve_animation", session_id=sid)["frames"]
        table = raw("sample_motion", session_id=sid)
        rows = [line for line in table.split("\n")[3:] if "|" in line]
        self.assertLessEqual(len(rows), 45)
        if frames > len(rows):
            self.assertIn("frames between rows are not shown", table)

    # ------------------------------------------------------------------ replies
    def test_replies_are_compact_and_still_json(self):
        sid, reply = self.jab_cross()
        self.assertNotIn('\n  "', reply)  # no indented keys
        out = json.loads(reply)
        self.assertEqual(set(out) & {"source_hash", "visual_review", "runtime_review", "next"}, set())
        self.assertEqual((out["session_id"], out["revision"]), (sid, 1))
        self.assertIn('\n  {"id": "jab_load"', reply)  # one pose per line
        status = call("get_session_status", session_id=sid)
        self.assertEqual(len(status["source_hash"]), 64)  # the status tool keeps the whole record
        with patch.dict(os.environ, {"ANIMMCP_REPLY_PROVENANCE": "full"}):  # and older scripts can ask for it everywhere
            every = call("get_plan", session_id=sid)
        self.assertEqual((every["source_hash"], every["visual_review"]), (status["source_hash"], {"status": "not_reviewed"}))
        solved = raw("solve_animation", session_id=sid)
        self.assertNotIn("next", json.loads(solved))
        sheet = raw("render_preview", session_id=sid)
        self.assertEqual(json.loads(sheet[-1])["revision"], 1)  # one JSON object after the images

    def test_dense_keeps_names_on_a_line_and_lines_apart(self):
        text = dense({"names": ["a" * 20] * 12, "lines": ["x" * 90, "y" * 90], "rows": [{"k": "v" * 100}, {"k": "w" * 100}]})
        self.assertEqual(json.loads(text)["names"], ["a" * 20] * 12)
        self.assertEqual(text.count("\n"), 2 + 2 + 2)  # three keys; each long list broken once per item

    def test_a_first_session_reply_says_how_to_work(self):
        r6 = call("create_rig_session", rig="r6_classic", engine="fallback")
        self.assertIn("animate(name, poses", r6["how"][0])
        self.assertIn("review=true", r6["how"][1])
        self.assertIn("rigid", r6["how"][3])
        self.assertNotIn("executable", r6)  # nothing to say about a Blender that is not in use
        self.assertEqual(r6["ik_effectors"], ["left_foot", "left_hand", "right_foot", "right_hand"])
        r15 = call("create_rig_session", rig="r15_native", engine="fallback")
        self.assertIn("solved by IK", r15["how"][3])
        for word in ("ideas(", "animate(", "edit(", "more_tools()"):
            self.assertIn(word, api.mcp.instructions)
        self.assertNotIn("-> solve_animation ->", api.mcp.instructions)

    # ------------------------------------------------------------------ sessions
    def test_a_session_answers_to_the_start_of_its_id(self):
        sid, _ = self.jab_cross()
        self.assertEqual(call("get_session_status", session_id=sid[:8])["session_id"], sid)
        call("solve_animation", session_id=sid[:8])  # a comparison needs a solved revision on disk
        same = call("compare_motion", session_id=sid[:8], other_session_id=sid[:8], other_revision=1)
        self.assertEqual((same["comparison"]["session_id"], same["changed_joints"]), (sid, []))
        with self.assertRaisesRegex(ValueError, "first 6 or more characters"):
            call("get_session_status", session_id=sid[:4])
        with self.assertRaisesRegex(ValueError, "matches 0 sessions"):
            call("get_session_status", session_id="0" * 8 if not sid.startswith("0" * 8) else "1" * 8)
        state = Path(os.environ["ANIMMCP_STATE_DIR"])
        twin = sid[:8] + ("0" if sid[8] != "0" else "1") + sid[9:]
        (state / (twin + ".json")).write_text((state / (sid + ".json")).read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "matches 2 sessions"):  # never a guess
            call("get_session_status", session_id=sid[:8])

    def test_fork_session_copies_and_leaves_the_original_alone(self):
        sid, _ = self.jab_cross()
        state = Path(os.environ["ANIMMCP_STATE_DIR"])
        before = (state / (sid + ".json")).read_bytes()
        fork = call("fork_session", session_id=sid[:10], name="jab_cross_wide")
        self.assertNotEqual(fork["session_id"], sid)
        self.assertEqual((fork["name"], fork["copied_from"], fork["revision"]), ("jab_cross_wide", sid, 1))
        call("edit_poses", session_id=fork["session_id"], beats=["guard"], add={"pelvis.turn": 10})
        self.assertEqual((state / (sid + ".json")).read_bytes(), before)
        self.assertEqual(call("get_plan", session_id=fork["session_id"])["plan"]["name"], "jab_cross_wide")
        self.assertEqual(call("get_plan", session_id=sid)["plan"]["beats"][0]["body"]["pelvis"]["turn"], 20)

    def test_list_sessions_is_a_line_each_and_searches(self):
        sid, _ = self.jab_cross()
        other = call("create_rig_session", rig="r15_native", engine="fallback")["session_id"]
        listing = raw("list_sessions")
        lines = listing.split("\n")
        self.assertEqual(len(lines), 2)
        self.assertTrue(any(line.startswith(sid) and "r6_jab_cross" in line and "r6_classic" in line for line in lines))
        self.assertTrue(any(line.startswith(other) and "(no clip yet)" in line for line in lines))
        self.assertEqual(len(raw("list_sessions", search="JAB").split("\n")), 1)
        self.assertEqual(raw("list_sessions", search="nothing like this"), "no saved session matches 'nothing like this'")
        self.assertIn("1 older ones not listed", raw("list_sessions", limit=1))

    # ------------------------------------------------------------------ the manual and the input errors
    def test_guide_returns_one_part_of_the_manual(self):
        topics = raw("guide")
        self.assertIn("  loop: ", topics)
        loop = raw("guide", topic="loop")
        self.assertTrue(loop.startswith("## The loop"))
        self.assertIn("## Why hand-posed clips come out alike", loop)
        self.assertNotIn("## Body controls", loop)
        self.assertLess(len(loop), 5000)
        self.assertIn("## Recipe: R6 jab and cross", raw("guide", topic="R6"))
        self.assertEqual(raw("guide", topic="recipes").count("## Recipe:"), 6)
        long_page = raw("guide", topic="motion-authoring")
        self.assertIn("section=...", long_page)
        self.assertLess(len(long_page), 2000)
        self.assertTrue(raw("guide", topic="motion-authoring", section="choose the route").startswith("## Choose the route"))
        with self.assertRaisesRegex(ValueError, "no topic 'knees'; topics: animate, examples, fixing, loop,"):
            raw("guide", topic="knees")
        for topic, (fname, headings, _) in api.GUIDE.items():  # every topic resolves to text
            self.assertGreater(len(raw("guide", topic=topic)), 200, topic)

    def test_the_manual_names_only_tools_that_exist(self):
        tools = set(api.mcp._tool_manager._tools)
        for topic in ("loop", "seeing"):
            for name in re.findall(r"`([a-z_]+)\(", raw("guide", topic=topic)):
                self.assertIn(name, tools, f"guide('{topic}') names {name}")

    def test_inputs_that_used_to_fail(self):
        sid, _ = self.jab_cross()
        call("add_markers", session_id=sid, markers=[{"at_beat": "cross", "name": "CameraShake", "value": "light"}])
        updated = call("update_marker", session_id=sid, at_beat="cross", name="CameraShake", new_value=0.8)
        self.assertEqual(updated["updated"], "CameraShake@cross+0.0s=0.8")
        call("update_marker", session_id=sid, at_beat="cross", name="CameraShake", value=0.8, new_value="heavy")
        exported = call("export_for_roblox", session_id=sid, serve=False, force=True)
        self.assertNotEqual(exported.get("exported"), False, exported)
        config = call("generate_combat_config", session_id=sid)
        text = json.dumps(config)
        self.assertIn('"preset": "heavy"', text)
        with self.assertRaisesRegex(ValueError, r"unknown role 'anticipation'; roles are \['idle', 'windup'"):
            call("add_beat", session_id=sid, beat_id="extra", after_beat="guard", role="anticipation", dur=0.1)
        with self.assertRaisesRegex(ValueError, "leave layer_id out, or pass stage='before_contacts'"):
            call("add_pose_layer", session_id=sid, layer_id="late_hand",
                 keys=[{"time": 0.2, "joints": {"Left Arm": [0, 0, 5]}}])


if __name__ == "__main__":
    unittest.main()
