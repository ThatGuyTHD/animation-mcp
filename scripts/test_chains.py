"""Clip chains and beat sheets (M5), on small synthetic fixtures."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import beat_sheet as BS
from animation_mcp import kinematics as K
from animation_mcp import scene as SC
from animation_mcp import server as api
from animation_mcp.game_context import CF, Clock
from animation_mcp.library import Library
from animation_mcp.schemas import Plan
from test_game_context import call

LUNE = shutil.which("lune") or (str(Path.home() / ".aftman" / "bin" / "lune.exe")
                                if (Path.home() / ".aftman" / "bin" / "lune.exe").is_file() else None)
WINDOWS = [{"name": "catch", "at": 0.6, "freeze": 0.2, "hold": 0.4, "scale": 0.25, "rampOut": 0.1}]
BEATS = {"lift": 0.25, "swap": 0.5, "catch": 0.6, "land": 0.8, "finish": 1.0}
CLIPS = {"V_A": {"start": 0.0, "length": 0.5}, "V_B": {"start": 0.5, "length": 0.5},
         "C_A": {"start": 0.0, "length": 0.3}, "C_B": {"start": 0.6, "length": 0.4}}
# The victim's arm swings at 300 deg/s into the handoff; the next clip starts from the same pose at 20 deg/s.
V_A = [{"id": "rest", "time": 0, "joints": {"Left Arm": [0, 0, 0]}},
       {"id": "lift", "time": 0.2, "joints": {"Left Arm": [0, 0, -30]}, "ease": "linear"},
       {"id": "swing", "time": 0.5, "joints": {"Left Arm": [0, 0, -120]}, "ease": "linear"}]
V_B = [{"id": "start", "time": 0, "joints": {"Left Arm": [0, 0, -120]}},
       {"id": "land", "time": 0.3, "joints": {"Left Arm": [0, 0, -126]}, "ease": "linear"},
       {"id": "drift", "time": 0.5, "joints": {"Left Arm": [0, 0, -130]}, "ease": "linear"}]
# V_A with a key pose that is not named for a beat but sits on one once the sheet has 'peak' at 0.35.
V_A_PEAK = [V_A[0], V_A[1], {"id": "mid", "time": 0.35, "joints": {"Left Arm": [0, 0, -70]}, "ease": "linear"}, V_A[2]]
# The caster's clips do not meet: C_A ends at 0.3 and holds until C_B starts at 0.6 in another pose.
C_A = [{"id": "a0", "time": 0, "joints": {"Right Arm": [0, 0, 0]}},
       {"id": "a1", "time": 0.3, "joints": {"Right Arm": [0, 0, 60]}, "ease": "linear"}]
C_B = [{"id": "b0", "time": 0, "joints": {"Right Arm": [-90, 0, 0]}},
       {"id": "b1", "time": 0.4, "joints": {"Right Arm": [-60, 0, 0]}, "ease": "linear"}]


def chain_context(sessions, beats=None, clips=None):
    clock = Clock.build(WINDOWS, 1.0, beats=dict(beats or BEATS), clips=dict(clips or CLIPS))
    n = int(round(clock.story_end * 60)) + 1
    story = {"fps": 60, "s": [round(i / 60, 4) for i in range(n)]}
    for actor, x in (("victim", 0.0), ("caster", 4.0)):
        story[actor] = {"root": [CF.from_quat((x, 3.0, 0.0), K.IDENTITY).components()] * n}
    m = int(round(clock.duration * 60)) + 1
    cam = CF.look_at((2, 5, 14), (2, 3, 0))
    camera = {"fps": 60, "r": [i / 60 for i in range(m)], "s": [clock.story(i / 60) for i in range(m)],
              "cframe": [cam.components()] * m, "fov": [50] * m, "shot": ["wide"] * m}
    return {"format": "animmcp-game-context/1", "cast": {}, "clock": clock.data, "story": story, "camera": camera,
            "notes": {"clip_sources": {k: {"session_id": v, "revision": None} for k, v in sessions.items()}}}


class ChainBase(unittest.TestCase):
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

    def session(self, name, poses):
        s = call("create_rig_session", rig="r6_classic", engine="fallback")
        call("author_poses", session_id=s["session_id"], name=name, poses=poses)
        call("solve_animation", session_id=s["session_id"])
        return s["session_id"]

    def build(self, seams=None, v_b=None, polish=None, v_a=None):
        self.sids = {"V_A": self.session("V_A", v_a or V_A), "V_B": self.session("V_B", v_b or V_B),
                     "C_A": self.session("C_A", C_A), "C_B": self.session("C_B", C_B)}
        if polish:
            for clip in ("V_A", "V_B"):
                call("set_polish", session_id=self.sids[clip], **polish)
                call("solve_animation", session_id=self.sids[clip])
        self.path = Path(self.temp.name) / "chain.json"
        self.path.write_text(json.dumps(chain_context(self.sids)))
        seams = {"victim": {"V_A>V_B": "continuous"}, "caster": {"C_A>C_B": "cut"}} if seams is None else seams
        scene = call("load_game_context", path=str(self.path), actors={"victim": ["V_A", "V_B"], "caster": ["C_A", "C_B"]},
                     name="chain", seams=seams)
        self.scene = scene["scene_id"]
        return scene

    def seam(self, report, actor, name):
        return next(s for s in report["chains"][actor]["seams"] if s["seam"] == name)


class Seams(ChainBase):
    def test_seams_are_marked_on_consecutive_clips_and_kept(self):
        scene = self.build()
        self.assertEqual(scene["seams"], {"victim": {"V_A>V_B": "continuous"}, "caster": {"C_A>C_B": "cut"}})
        for bad in ({"victim": {"V_A>C_B": "cut"}}, {"victim": {"V_A>V_B": "smooth"}}, {"ghost": {}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                call("update_scene", scene_id=self.scene, seams=bad)
        out = call("update_scene", scene_id=self.scene, seams={"caster": {}})
        self.assertEqual(out["seams"], {"victim": {"V_A>V_B": "continuous"}})
        again = call("load_game_context", path=str(self.path), actors={"victim": ["V_A", "V_B"], "caster": ["C_A", "C_B"]},
                     name="chain", scene_id=self.scene)  # a rebuild keeps the marks
        self.assertEqual(again["seams"], {"victim": {"V_A>V_B": "continuous"}})

    def test_a_continuous_seam_flags_the_velocity_change_and_a_cut_only_notes(self):
        self.build()
        report = call("check_chain", scene_id=self.scene)
        victim = self.seam(report, "victim", "V_A>V_B")
        self.assertLess(victim["pose_deg"][0], 0.01)
        self.assertAlmostEqual(victim["velocity_jump_deg_s"][0], 280.0, delta=1.0)  # 300 deg/s into 20
        self.assertEqual(victim["velocity_jump_deg_s"][1], "Left Arm")
        self.assertEqual(len(victim["flags"]), 1)
        self.assertIn("280 deg/s", victim["flags"][0])
        caster = self.seam(report, "caster", "C_A>C_B")
        self.assertEqual(caster["flags"], [])  # a cut: notes only
        self.assertAlmostEqual(caster["pose_deg"][0], 104.48, delta=0.05)  # Rz(60) against Rx(-90)
        self.assertTrue(caster["outgoing"]["held"])
        self.assertTrue(any("ended 0.300 s before the handoff" in n for n in caster["notes"]))
        self.assertTrue(any("does not cut here" in n for n in caster["notes"]))  # one static shot, actor in frame
        self.assertEqual(report["summary"]["flagged"], ["V_A>V_B:velocity"])
        full = json.loads(Path(report["report_file"]).read_text())
        self.assertEqual(set(full["chains"]["victim"]["seams"][0]["pose"]["joints"]),
                         {"Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"})

    def test_an_unmarked_seam_is_checked_as_continuous_and_asks_for_a_mark(self):
        self.build(seams={})
        caster = self.seam(call("check_chain", scene_id=self.scene, actor="caster"), "caster", "C_A>C_B")
        self.assertTrue(any("pose jumps" in f for f in caster["flags"]))
        self.assertTrue(any(n.startswith("mark this seam continuous or cut (it looks cut") for n in caster["notes"]))

    def test_a_pose_jump_is_measured_per_joint(self):
        jumped = [dict(V_B[0], joints={"Left Arm": [0, 0, -100]}), *V_B[1:]]
        self.build(v_b=jumped)
        victim = self.seam(call("check_chain", scene_id=self.scene, actor="victim"), "victim", "V_A>V_B")
        self.assertAlmostEqual(victim["pose_deg"][0], 20.0, delta=0.01)
        self.assertTrue(any(f.startswith("pose jumps 20.00 deg") for f in victim["flags"]))

    def test_render_chain_shows_each_seam(self):
        self.build()
        out = call("render_chain", scene_id=self.scene, actor="victim", frames=4)
        info = json.loads(out[1])
        self.assertTrue(Path(info["sheet"]).is_file())
        self.assertEqual([s["seam"] for s in info["seams"]], ["V_A>V_B"])
        self.assertEqual([f["clip"] for f in info["seams"][0]["frames"]], ["V_A", "V_A", "V_B", "V_B"])
        with self.assertRaises(ValueError):
            call("render_chain", scene_id=self.scene, actor="nobody")


class FixSeam(ChainBase):
    def test_blend_matches_pose_and_angular_velocity_on_the_incoming_clip(self):
        self.build(polish={"overlap": 0.7})  # secondary motion is quiet under the fix
        out = call("fix_seam", session_id=self.sids["V_B"], scene_id=self.scene, seam="V_A>V_B")
        self.assertEqual((out["side"], out["mode"], out["layer"]), ("incoming", "blend", "seam:V_A>V_B"))
        self.assertEqual(out["matched"], "pose and angular velocity")
        self.assertGreater(out["before"]["velocity_jump_deg_s"], 250)
        self.assertLess(out["after"]["velocity_jump_deg_s"], 15)
        self.assertLess(out["after"]["pose_deg"], 0.05)
        self.assertEqual(out["after"]["flags"], [])
        victim = self.seam(call("check_chain", scene_id=self.scene, actor="victim"), "victim", "V_A>V_B")
        self.assertEqual(victim["flags"], [])  # the scene reads the session's latest revision
        first = call("get_plan", session_id=self.sids["V_B"])["plan"]["pose_layers"]
        again = call("fix_seam", session_id=self.sids["V_B"], scene_id=self.scene, seam="V_A>V_B")
        plan = call("get_plan", session_id=self.sids["V_B"])["plan"]
        self.assertEqual([layer["id"] for layer in plan["pose_layers"]], ["seam:V_A>V_B"])  # replaced, not stacked
        self.assertEqual(plan["pose_layers"], first)  # measured without the first fix: the same fix, not twice it
        self.assertEqual(again["before"], out["before"])
        call("fix_seam", session_id=self.sids["V_B"], scene_id=self.scene, seam="V_A>V_B", duration=0.3)
        plan = call("get_plan", session_id=self.sids["V_B"])["plan"]
        self.assertEqual([layer["id"] for layer in plan["pose_layers"]], ["seam:V_A>V_B"])
        self.assertTrue(plan["pose_layers"][0]["quiet_polish"])  # the fix asks for quiet secondary motion

    def test_copy_matches_the_pose_and_settles_by_the_next_key(self):
        jumped = [dict(V_B[0], joints={"Left Arm": [0, 0, -100]}), *V_B[1:]]
        self.build(v_b=jumped)
        out = call("fix_seam", session_id=self.sids["V_B"], scene_id=self.scene, seam="V_A>V_B", mode="copy")
        self.assertEqual(out["matched"], "pose")
        self.assertEqual(out["span"], [0.0, 0.3])  # V_B's next key pose, 'land', is at 0.3
        self.assertGreater(out["before"]["pose_deg"], 19.9)
        self.assertLess(out["after"]["pose_deg"], 0.05)

    def test_the_outgoing_side_settles_into_the_next_clip(self):
        self.build()
        out = call("fix_seam", session_id=self.sids["V_A"], scene_id=self.scene, seam="V_A>V_B")
        self.assertEqual(out["side"], "outgoing")
        self.assertLess(out["after"]["velocity_jump_deg_s"], 15)
        self.assertLess(out["after"]["pose_deg"], 0.05)

    def test_refusals(self):
        self.build()
        for args, text in ((dict(seam="V_A-V_B"), "ClipA>ClipB"), (dict(seam="V_B>V_A"), "no seam"),
                           (dict(seam="C_A>C_B"), "plays neither"), (dict(seam="V_A>V_B", side="outgoing"), "plays the incoming"),
                           (dict(seam="V_A>V_B", mode="smear"), "mode")):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, text):
                call("fix_seam", session_id=self.sids["V_B"], scene_id=self.scene, **args)


class OverrideLayersAndPolish(ChainBase):
    def test_only_layers_asking_for_quiet_quiet_polish(self):
        # the torso turns, so overlap makes the arms lag; the layer holds the left arm
        sid = self.session("turn", [{"id": "a", "time": 0, "body": {"pelvis": {"turn": -40}}},
                                    {"id": "b", "time": 0.5, "body": {"pelvis": {"turn": 40}}}])
        call("set_polish", session_id=sid, overlap=0.7)
        plan = call("get_plan", session_id=sid)["plan"]
        layer = {"id": "held_arm", "mode": "override",
                 "keys": [{"time": 0.1, "joints": {"Left Arm": [0, 0, -60]}}, {"time": 0.4, "joints": {"Left Arm": [0, 0, -60]}}]}
        plan["pose_layers"] = [layer]

        def bake(layer_row, gates=None):
            plan["pose_layers"] = [layer_row]
            call("set_plan", session_id=sid, plan_json=json.dumps(plan))
            if gates is None:
                call("solve_animation", session_id=sid)
            else:
                with patch("animation_mcp.polish._override_gates", gates):
                    call("solve_animation", session_id=sid)
            b = api.registry.resolve(sid).bake
            return {j: list(b.local_quats[j]) for j in b.joints}
        plain = bake(layer)
        # an override layer that does not ask bakes as it always did: polish shows on top of it
        self.assertEqual(plain, bake(layer, gates=lambda prog, frames: {}))
        quiet = bake(dict(layer, quiet_polish=True))
        self.assertNotEqual(plain["Left Arm"], quiet["Left Arm"])
        with self.assertRaisesRegex(ValueError, "quiet_polish"):
            plan["pose_layers"] = [dict(layer, quiet_polish="yes")]
            call("set_plan", session_id=sid, plan_json=json.dumps(plan))


class BeatSheets(ChainBase):
    def sheet(self, **beats):
        data = json.loads(self.path.read_text())["clock"]
        data = {k: v for k, v in data.items() if k not in BS.DERIVED}  # authored form: windows resolve again
        data["beats"] = dict(data["beats"], **beats)
        return data

    def test_import_places_markers_at_clip_times_and_reports_key_poses_off_their_beat(self):
        self.build()
        call("add_markers", session_id=self.sids["V_B"], markers=[{"at_beat": "start", "name": "Catch", "offset": 0.05}])
        call("add_markers", session_id=self.sids["C_B"], markers=[{"at_beat": "b1", "name": "Touchdown"}])
        out = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(), aliases={"land": ["Touchdown"]})
        self.assertTrue(out["changes"]["same"])
        v_a, v_b, c_a, c_b = (out["clips"][c] for c in ("V_A", "V_B", "C_A", "C_B"))
        self.assertEqual(v_a["beats"], ["lift"])  # 'swap' at the handoff belongs to V_B
        self.assertEqual(v_a["key_poses_off"], [dict(key_pose="lift", beat="lift", at=0.2, sheet=0.25, frames_off=-3.0)])
        self.assertEqual(v_a["retime"]["moves"], [dict(key_pose="lift", beat="lift", at=0.2, to=0.25, frames=-3.0)])
        self.assertEqual(v_b["beats"], ["swap", "catch", "land", "finish"])
        self.assertEqual(v_b["markers"]["move"], ["Catch 0.0500->0.1000s"])  # matched ignoring case, moved
        self.assertEqual(v_b["key_poses_off"], [])  # 'land' sits on its beat
        self.assertEqual(c_a["beats_while_held"], ["swap"])  # C_A ended at 0.3
        self.assertEqual(c_b["markers"]["move"], ["Touchdown 0.4000->0.2000s"])  # through the alias
        plan = call("get_plan", session_id=self.sids["V_A"])["plan"]
        self.assertEqual([(m["name"], m["at_beat"], m["offset"]) for m in plan["markers"]], [("lift", "lift", 0.05)])
        again = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet())  # aliases are remembered
        self.assertIn("Touchdown", again["clips"]["C_B"]["markers"]["unchanged"])
        self.assertEqual(again["clips"]["C_B"]["markers"]["move"], [])
        self.assertNotIn("session_revision", again["clips"]["V_B"])  # nothing left to place: untouched

    def test_a_reimport_shows_what_moved_and_its_retime_keeps_key_poses(self):
        self.build()
        call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet())
        moved = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(lift=0.3), place_markers=False)
        self.assertEqual(moved["changes"]["beats"]["moved"], {"lift": [0.25, 0.3]})
        self.assertEqual(moved["clips"]["V_A"]["retime"]["anchors"], [[0.0, 0.0], [0.2, 0.3], [0.5, 0.5]])
        self.assertFalse(moved["clips"]["V_A"]["retime"]["applied"])
        self.assertIn("retime=true", moved["next"])
        before = call("get_plan", session_id=self.sids["V_A"])["plan"]
        done = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(lift=0.3), retime=["V_A"])
        self.assertTrue(done["clips"]["V_A"]["retime"]["applied"])
        self.assertEqual(done["clips"]["V_A"]["retime"]["key_poses_off_after"], [])
        after = call("get_plan", session_id=self.sids["V_A"])["plan"]
        self.assertEqual([b["joints"] for b in after["beats"]], [b["joints"] for b in before["beats"]])  # poses kept
        self.assertEqual([b["t"] for b in after["beats"]], [0.0, 0.3, 0.5])
        session = api.registry.resolve(self.sids["V_A"])
        call("solve_animation", session_id=self.sids["V_A"])
        self.assertEqual(session.program.beat_frames["lift"], 18)
        lift = next(m for m in after["markers"] if m["name"] == "lift")
        self.assertEqual((lift["at_beat"], lift["offset"]), ("lift", 0.0))  # the marker rides its key pose

    def frames(self, clip, *key_poses):
        call("solve_animation", session_id=self.sids[clip])
        program = api.registry.resolve(self.sids[clip]).program
        return tuple(program.beat_frames[k] for k in key_poses)

    def test_key_poses_on_beats_keep_riding_them_through_a_retime(self):
        self.build(v_a=V_A_PEAK)  # 'mid' sits on the sheet's 'peak'; 'lift' is 3 frames before its beat
        out = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.35), retime=["V_A"])
        offer = out["clips"]["V_A"]["retime"]
        self.assertTrue(offer["applied"])
        self.assertEqual(offer["anchors"], [[0.0, 0.0], [0.2, 0.25], [0.35, 0.35], [0.5, 0.5]])
        self.assertEqual(offer["key_poses_off_after"], [])
        self.assertEqual(self.frames("V_A", "lift", "mid"), (15, 21))  # a warp through 'lift' alone puts mid at 22
        # the sheet moves 'peak': the key pose that sat on it follows, 'lift' stays on its own beat
        moved = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.4), retime=True)
        offer = moved["clips"]["V_A"]["retime"]
        self.assertEqual(offer["moves"], [dict(key_pose="mid", beat="peak", at=0.35, to=0.4, frames=-3.0)])
        self.assertTrue(offer["applied"])
        self.assertEqual(self.frames("V_A", "lift", "mid"), (15, 24))

    def test_a_second_import_applies_the_retime_the_first_offered(self):
        self.build(v_a=V_A_PEAK)
        call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.35), retime=["V_A"])
        # the tool's own advice: import the moved sheet, read the offer, import it again with retime=true
        offered = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.4))["clips"]["V_A"]["retime"]
        self.assertEqual(offered["moves"], [dict(key_pose="mid", beat="peak", at=0.35, to=0.4, frames=-3.0)])
        self.assertFalse(offered["applied"])
        applied = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.4), retime=True)
        offer = applied["clips"]["V_A"]["retime"]
        self.assertTrue(offer["applied"])
        self.assertEqual((offer["anchors"], offer["moves"]), (offered["anchors"], offered["moves"]))  # the same offer
        self.assertEqual(offer["key_poses_off_after"], [])
        self.assertEqual(self.frames("V_A", "lift", "mid"), (15, 24))  # mid followed peak, lift kept its beat
        again = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.4))  # nothing left to offer
        self.assertNotIn("retime", again["clips"]["V_A"])

    def test_an_offer_from_one_sheet_does_not_bend_a_retime_onto_another(self):
        # the frames a single import of sheet Y gives ...
        self.build(v_a=V_A_PEAK)
        call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.35), retime=["V_A"])
        call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.45), retime=True)
        reference = self.frames("V_A", "lift", "mid")
        # ... are what sheet X offered but not applied, then Y with retime=true, gives too: the key poses still sat
        # on the sheet before X (the re-review saw coil land 9 frames off Y's beat, reported as on it)
        self.build(v_a=V_A_PEAK)
        call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.35), retime=["V_A"])
        offered = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.4))["clips"]["V_A"]["retime"]
        self.assertFalse(offered["applied"])
        out = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.45), retime=True)
        offer = out["clips"]["V_A"]["retime"]
        self.assertTrue(offer["applied"])
        self.assertEqual(offer["moves"], [dict(key_pose="mid", beat="peak", at=0.35, to=0.45, frames=-6.0)])
        self.assertEqual(self.frames("V_A", "lift", "mid"), reference)
        self.assertEqual(reference[1], 27)  # mid on peak at 0.45 s
        again = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.45))
        self.assertNotIn("retime", again["clips"]["V_A"])  # it sits on Y now

    def test_a_sheet_the_scene_refuses_edits_no_clip_and_a_failed_save_puts_them_back(self):
        self.build(v_a=V_A_PEAK)
        sheet = self.sheet(peak=0.35)
        call("import_beat_sheet", scene_id=self.scene, sheet=sheet)
        call("update_scene", scene_id=self.scene,
             expectations=[{"check": "overlap", "range": [0, 1], "span": {"window": "catch"}}])
        scene = call("get_scene", scene_id=self.scene)
        plans = {c: call("get_plan", session_id=sid)["plan"] for c, sid in self.sids.items()}
        windows = sheet["windows"]
        gone = dict(sheet, beats=dict(sheet["beats"], peak=0.4),  # the window the expectation names is gone
                    windows={k: v for k, v in windows.items() if k != "catch"} if isinstance(windows, dict)
                    else [w for w in windows if w.get("name") != "catch"])
        with self.assertRaisesRegex(ValueError, "no clock window 'catch'"):
            call("import_beat_sheet", scene_id=self.scene, sheet=gone, retime=True)
        for clip, sid in self.sids.items():  # checked before any session was edited
            self.assertEqual(call("get_plan", session_id=sid)["plan"], plans[clip], clip)
        self.assertEqual(call("get_scene", scene_id=self.scene)["scene_revision"], scene["scene_revision"])

        def refuse(record, expected_revision=None):
            raise OSError("the scene folder is read-only")

        with patch.object(SC, "save_scene", refuse):  # a save that fails after the edits puts the clips back
            with self.assertRaisesRegex(ValueError, "the scene could not be saved .*read-only.*Put back: .*The scene kept"):
                call("import_beat_sheet", scene_id=self.scene, sheet=dict(sheet, beats=dict(sheet["beats"], peak=0.4)),
                     retime=True)
        for clip, sid in self.sids.items():
            self.assertEqual(call("get_plan", session_id=sid)["plan"]["beats"], plans[clip]["beats"], clip)

    def test_place_markers_false_is_a_dry_run(self):
        self.build(v_a=V_A_PEAK)
        call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.35), retime=["V_A"])
        scene = call("get_scene", scene_id=self.scene)
        plans = {c: call("get_plan", session_id=sid)["plan"] for c, sid in self.sids.items()}
        out = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.4), place_markers=False,
                   retime=True)
        self.assertTrue(out["dry_run"])
        self.assertTrue(out["clips"]["V_A"]["retime"]["applicable"])  # the report still offers the retime ...
        self.assertFalse(out["clips"]["V_A"]["retime"]["applied"])  # ... and applies nothing
        after = call("get_scene", scene_id=self.scene)
        self.assertEqual((after["scene_revision"], after["clock"]), (scene["scene_revision"], scene["clock"]))
        self.assertEqual({c: call("get_plan", session_id=sid)["plan"] for c, sid in self.sids.items()}, plans)

    def test_an_edit_that_fails_part_way_puts_the_clips_already_edited_back(self):
        self.build()
        sheet = self.sheet(lift=0.3, land=0.6)
        scene = call("get_scene", scene_id=self.scene)
        plans = {c: call("get_plan", session_id=sid)["plan"] for c, sid in self.sids.items()}
        real, edited = BS.edit_plan, []

        def flaky(plan, lib, owned, aliases, anchors=None):
            from animation_mcp import sessions as SS

            active = SS.current.get()
            if active is not None:  # inside a session's edit, not the dry run before it
                edited.append(active.session_id)
                if len(edited) == 2:
                    raise OSError("the disk went away")
            return real(plan, lib, owned, aliases, anchors)

        with patch.object(BS, "edit_plan", flaky):
            with self.assertRaisesRegex(ValueError, "the edit failed .*the disk went away.*Put back: .*The scene kept its sheet"):
                call("import_beat_sheet", scene_id=self.scene, sheet=sheet, retime=True)
        self.assertEqual(len(edited), 2)
        for clip, sid in self.sids.items():  # every plan is what it was (the first edited got it back)
            self.assertEqual(call("get_plan", session_id=sid)["plan"], plans[clip], clip)
        after = call("get_scene", scene_id=self.scene)
        self.assertEqual((after["scene_revision"], after["clock"]), (scene["scene_revision"], scene["clock"]))

    def test_a_session_whose_record_cannot_be_written_leaves_no_revision_file_behind(self):
        from animation_mcp import sessions as SS

        self.build()
        sid = self.sids["V_A"]
        folder = SS.state_dir() / sid
        files = sorted(x.name for x in folder.iterdir())
        real = SS.atomic_json

        def refuse_record(path, data):
            if Path(path).name == f"{sid}.json":
                raise PermissionError("the record is read-only")
            return real(path, data)

        with patch.object(SS, "atomic_json", refuse_record), self.assertRaises(PermissionError):
            call("add_markers", session_id=sid, markers=[{"at_beat": "lift", "name": "Extra"}])
        self.assertEqual(sorted(x.name for x in folder.iterdir()), files)

    def test_a_move_that_would_cross_a_key_pose_on_a_beat_is_left_out(self):
        self.build(v_a=V_A_PEAK)
        out = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(peak=0.35, lift=0.4), place_markers=False)
        offer = out["clips"]["V_A"]["retime"]
        self.assertEqual(offer["left_out"], [dict(key_pose="lift", beat="lift", at=0.2, to=0.4,
                                                 why="moving it onto lift would carry it past mid, which rides peak")])
        self.assertEqual((offer["moves"], offer["applicable"]), ([], False))
        self.assertEqual(out["clips"]["V_A"]["key_poses_off"][0]["key_pose"], "lift")  # still reported off its beat

    def test_a_retime_that_cannot_be_applied_is_not_offered_and_a_refused_import_changes_nothing(self):
        self.build()
        sheet = self.sheet(land=0.505)  # V_B's 'land' would come down on its first frame
        scene = call("get_scene", scene_id=self.scene)
        plan = call("get_plan", session_id=self.sids["V_A"])["plan"]
        with self.assertRaisesRegex(ValueError, "V_B cannot be retimed: the retime squeezes key poses 'start' and "
                                                "'land' onto one frame.*Nothing was changed"):
            call("import_beat_sheet", scene_id=self.scene, sheet=sheet, retime=["V_A", "V_B"])
        self.assertEqual(call("get_plan", session_id=self.sids["V_A"])["plan"], plan)  # V_A was not retimed alone
        after = call("get_scene", scene_id=self.scene)
        self.assertEqual((after["scene_revision"], after["clock"]), (scene["scene_revision"], scene["clock"]))  # not saved
        out = call("import_beat_sheet", scene_id=self.scene, sheet=sheet, retime=True)  # the applicable ones apply
        self.assertTrue(out["clips"]["V_A"]["retime"]["applied"])
        self.assertEqual((out["clips"]["V_B"]["retime"]["applicable"], out["clips"]["V_B"]["retime"]["applied"]),
                         (False, False))
        self.assertIn("onto one frame", out["clips"]["V_B"]["retime"]["why"])
        self.assertIn("['V_B'] cannot be retimed", out["next"])

    def test_alias_keys_match_beats_ignoring_case(self):
        self.build()
        call("add_markers", session_id=self.sids["C_B"], markers=[{"at_beat": "b1", "name": "Touchdown"}])
        out = call("import_beat_sheet", scene_id=self.scene, sheet=self.sheet(), aliases={"LAND": "touchdown"})
        self.assertEqual(out["clips"]["C_B"]["markers"]["move"], ["Touchdown 0.4000->0.2000s"])

    def test_moving_a_clip_on_the_sheet_moves_it_in_the_scene(self):
        self.build()
        sheet = self.sheet()
        sheet["clips"] = dict(sheet["clips"], C_B={"start": 0.65, "length": 0.4})
        out = call("import_beat_sheet", scene_id=self.scene, sheet=sheet)
        self.assertEqual(out["placements"], {"C_B": [0.6, 0.65]})
        self.assertEqual(out["changes"]["clips"]["changed"], {"C_B": {"start": [0.6, 0.65]}})
        scene = call("get_scene", scene_id=self.scene)
        self.assertEqual([c["start"] for c in scene["actors"]["caster"]], [0.0, 0.65])

    def test_bad_sheets_are_refused(self):
        self.build()
        base = self.sheet()
        bad = [dict(base, beats={}), dict(base, windows=[{"name": "x"}]),
               dict(base, windows=[{"name": "a", "at": 0.5, "hold": 0.2, "scale": 0.5, "rampIn": 0.4},
                                   {"name": "b", "at": 0.3, "freeze": 0.1}]),  # overlapping windows
               dict(base, real_duration=99.0)]  # resolved values that disagree with the windows
        for sheet in bad:
            with self.subTest(sheet={k: sheet[k] for k in sheet if k in ("beats", "windows", "real_duration")}), \
                    self.assertRaises(ValueError):
                call("import_beat_sheet", scene_id=self.scene, sheet=sheet)

    def test_export_round_trips_and_writes_a_beats_module(self):
        self.build()
        sheet = dict(self.sheet(), impacts=[{"name": "hit", "s": 0.6}])  # keys beyond the clock are kept
        call("import_beat_sheet", scene_id=self.scene, sheet=sheet)
        out = call("export_beat_sheet", scene_id=self.scene)
        exported = json.loads(Path(out["json"]).read_text())
        self.assertEqual(exported, BS.normalize(sheet))
        self.assertEqual(json.loads(json.dumps(BS.load(path=out["json"]))), exported)  # and it imports back
        module = Path(out["luau"]).read_text()
        self.assertIn("{ name = \"catch\", at = Beats.catch, freeze = 0.2, hold = 0.4, scale = 0.25, rampOut = 0.1 }",
                      module)
        if not LUNE:
            self.skipTest("Lune is not installed")
        harness = Path(self.temp.name) / "beats_check.luau"
        harness.write_text(r'''
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local process = require("@lune/process")
local Beats = luau.load(fs.readFile(process.args[1]), { debugName = "Beats" })()
local beats = {}
for name, value in Beats do if type(value) == "number" and name ~= "storyEnd" and name ~= "real_duration" then beats[name] = value end end
print(serde.encode("json", { beats = beats, clips = Beats.clips, windows = Beats.windows, story_end = Beats.storyEnd,
	real_duration = Beats.real_duration, segments = Beats.segments, impacts = Beats.impacts }))
''', encoding="utf-8")
        result = subprocess.run([LUNE, "run", str(harness), out["luau"]], capture_output=True, text=True, timeout=120,
                                cwd=self.temp.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lua = json.loads(result.stdout)
        for key in ("beats", "clips", "windows", "story_end", "real_duration", "segments", "impacts"):
            with self.subTest(key=key):
                self.assertLess(BS._gap(lua[key], exported[key]), 0.001)


class WarpPlan(unittest.TestCase):
    def test_every_time_in_the_plan_moves_with_the_warp(self):
        plan = Plan.from_dict(dict(
            name="w", rig="r6_classic", fps=60,
            beats=[dict(id="a", t=0.0, dur=0.0, joints={"Left Arm": [0, 0, 0]}),
                   dict(id="b", t=0.2, dur=0.0, joints={"Left Arm": [0, 0, -30]}),
                   dict(id="c", t=0.5, dur=0.0, joints={"Left Arm": [0, 0, -120]})],
            markers=[dict(at_beat="b", name="Mid", offset=0.1)],
            pose_layers=[dict(id="l", mode="additive", keys=[dict(time=0.2, joint_quaternions={"Head": [0, 0, 0, 1]},
                                                                   hold=0.1)],
                              weight_keys=[dict(time=0.1, weight=0.0), dict(time=0.3, weight=1.0)])],
            objects={"ball": dict(keys=[dict(time=0.2, position=[0, 1, 0]), dict(time=0.5, position=[0, 2, 0])])},
            span_tags=[dict(tag="airborne", start=0.2, end=0.4)]))
        lib = Library()
        warped, prog = BS.warp_plan(plan, lib, [[0.0, 0.0], [0.2, 0.3], [0.5, 0.5]])
        phi = lambda x: x * 1.5 if x <= 0.2 else 0.3 + (x - 0.2) * (2 / 3)  # noqa: E731
        self.assertEqual([b.t for b in warped.beats], [0.0, 0.3, 0.5])
        self.assertEqual(prog.beat_frames["b"], 18)
        self.assertAlmostEqual(warped.markers[0].offset, phi(0.3) - phi(0.2), places=6)
        key = warped.pose_layers[0]["keys"][0]
        self.assertAlmostEqual(key["time"], 0.3, places=6)
        self.assertAlmostEqual(key["hold"], phi(0.3) - phi(0.2), places=6)
        self.assertEqual([round(k["time"], 6) for k in warped.pose_layers[0]["weight_keys"]], [0.15, round(phi(0.3), 6)])
        self.assertEqual([k["time"] for k in warped.objects["ball"]["keys"]], [0.3, 0.5])
        self.assertEqual((warped.span_tags[0]["start"], round(warped.span_tags[0]["end"], 6)), (0.3, round(phi(0.4), 6)))
        beats_only = Plan.from_dict(dict(name="w", rig="r6_classic", fps=60, beats=plan.to_dict()["beats"]))
        with self.assertRaisesRegex(ValueError, "onto one frame"):
            BS.warp_plan(beats_only, lib, [[0.0, 0.0], [0.2, 0.495], [0.5, 0.5]])
        with self.assertRaisesRegex(ValueError, "cannot be applied"):  # the layer's hold no longer fits
            BS.warp_plan(plan, lib, [[0.0, 0.0], [0.2, 0.495], [0.5, 0.5]])

    def test_a_marker_lands_on_the_frame_the_warp_sends_it_to(self):
        # beat b reaches frame 12 and the marker fires 3 frames later (frame 15, 0.25 s). The warp puts b at
        # frame 10.4 (it compiles to 10) and 0.25 s at frame 13.67: the marker belongs on frame 14, which
        # rounding the warped beat and the warped offset separately (10 + round(3.27)) misses by one.
        plan = Plan.from_dict(dict(
            name="w", rig="r6_classic", fps=60,
            beats=[dict(id="a", t=0.0, dur=0.0, joints={"Left Arm": [0, 0, 0]}),
                   dict(id="b", t=0.2, dur=0.0, joints={"Left Arm": [0, 0, -30]}),
                   dict(id="c", t=0.5, dur=0.0, joints={"Left Arm": [0, 0, -120]})],
            markers=[dict(at_beat="b", name="Late", offset=0.05), dict(at_beat="b", name="On", offset=0.0)]))
        lib = Library()
        anchors = [[0.0, 0.0], [0.2, 10.4 / 60], [0.5, 0.5]]
        phi = BS._warp(anchors)
        warped, prog = BS.warp_plan(plan, lib, anchors)
        frames = {m.name: m.frame for m in prog.markers}
        self.assertEqual(prog.beat_frames["b"], 10)
        self.assertEqual(frames["Late"], round(phi(15 / 60) * 60))
        self.assertEqual(frames["Late"], 14)
        self.assertEqual(frames["On"], prog.beat_frames["b"])  # a marker on its beat stays on it

    def test_a_sheet_marker_counts_as_placed_only_on_its_beats_frame(self):
        # the sheet beat is at frame 58.2 (it compiles to 58); a marker 8.6 frames after its frame-50 beat is
        # within half a frame of the beat's time but compiles to frame 59
        plan = Plan.from_dict(dict(name="w", rig="r6_classic", fps=60,
                                   beats=[dict(id="b", t=50 / 60, dur=0.0, joints={"Left Arm": [0, 0, 0]})],
                                   markers=[dict(at_beat="b", name="Impact2", offset=8.6 / 60)]))
        found = BS.plan_sheet_markers(plan, {"b": 50 / 60}, 60.0, [("impact2", 58.2 / 60, 58.2 / 60)], {})
        self.assertEqual([op["op"] for op in found["ops"]], ["move"])
        BS.apply_marker_ops(plan, found["ops"])
        self.assertEqual(50 + int(round(plan.markers[0].offset * 60)), 58)
        again = BS.plan_sheet_markers(plan, {"b": 50 / 60}, 60.0, [("impact2", 58.2 / 60, 58.2 / 60)], {})
        self.assertEqual((again["ops"], again["unchanged"]), ([], ["Impact2"]))


if __name__ == "__main__":
    unittest.main()
