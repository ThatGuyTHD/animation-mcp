"""Game context, scenes, the shot ray caster and readability checks, on small synthetic fixtures."""

import asyncio
import inspect
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from animation_mcp import server as api
from animation_mcp import kinematics as K
from animation_mcp import readability as R
from animation_mcp import scene as SC
from animation_mcp import shot_render as SR
from animation_mcp.game_context import CF, CameraTrack, Clock, GameContext, Track, rotation_angle_deg
from animation_mcp.library import Library
from animation_mcp.raycast import PinholeCamera, Shape, actor_shapes, first_blocker, trace
from animation_mcp.rigging import to_joint_basis


def call(tool_name, **args):
    fn = api.mcp._tool_manager.get_tool(tool_name).fn
    result = fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    if isinstance(result, list):
        return result
    return json.loads(result) if isinstance(result, str) else result


WINDOWS = [
    {"name": "grab", "at": 0.2, "freeze": 0.1},
    {"name": "catch", "at": 0.6, "freeze": 0.2, "hold": 0.4, "scale": 0.25, "rampOut": 0.1},
]


def roblox_parts(rig, local_quats, root_pos, hrp: CF, slip=None):
    """Game truth the Roblox way: part = parent part * C0 * Transform * C1^-1, from the rig's measured
    Motor6D attachments and the exported joint-basis transforms (independent of the MCP's FK).
    slip simulates a convention error: joint bases ignored, or the transform applied in the wrong order."""
    parts = {}
    for joint in rig.order:
        info = rig.joints[joint]
        root = root_pos if joint == rig.root_joint else (0, 0, 0)
        q, t = to_joint_basis(local_quats[joint], root, info)
        if slip == "joint_basis_ignored":
            q, t = local_quats[joint], root
        transform = CF.from_quat(t, q)
        c0 = CF.from_components(info["parent_attachment"])
        c1 = CF.from_components(info["child_attachment"])
        parent = parts[info["parent"]] if info.get("parent") else hrp
        if slip == "rotation_order":
            parts[joint] = parent * transform * c0 * c1.inverse()
        else:
            parts[joint] = parent * c0 * transform * c1.inverse()
    return parts


def hrp_track(s):
    """A root that walks, turns and rises: game code moving the HumanoidRootPart."""
    yaw = 0.8 * s
    return CF.from_quat((1.5 * s, 3 + 0.4 * s * s, -2.0 * s), K.q_axis_angle((0, 1, 0), yaw))


class GameContextMath(unittest.TestCase):
    def test_cframe_components_inverse_and_look(self):
        frame = CF.from_quat((1, 2, 3), K.qnorm((0.2, 0.3, -0.1, 0.9)))
        again = CF.from_components(frame.components())
        self.assertLess(K.vdist(again.p, frame.p), 1e-12)
        ident = frame * frame.inverse()
        self.assertLess(K.vlen(ident.p), 1e-9)
        self.assertLess(rotation_angle_deg(ident, CF.identity()), 1e-6)
        look = CF.look_at((0, 0, 0), (0, 0, -5))
        self.assertLess(K.vdist(look.look, (0, 0, -1)), 1e-12)
        self.assertLess(K.vdist(look.up, (0, 1, 0)), 1e-12)
        point = (0.3, -2, 5)
        self.assertLess(K.vdist(frame.point_to_object(frame.point(point)), point), 1e-9)

    def test_clock_matches_timemap_semantics(self):
        clock = Clock.build(WINDOWS, 1.5)
        grab, catch = clock.window("grab"), clock.window("catch")
        # freeze: 0.1 s of real time during which story stands at the beat
        self.assertAlmostEqual(grab["rHold"] - grab["rAt"], 0.1)
        self.assertAlmostEqual(clock.story(grab["rAt"] + 0.05), 0.2)
        # real(s) is the EARLIEST real time story reaches s
        self.assertAlmostEqual(clock.real(0.2), grab["rAt"])
        # the hold runs at a quarter speed, the ramp eases back to 1
        self.assertAlmostEqual(clock.scale(catch["rHold"] + 0.2), 0.25)
        self.assertAlmostEqual(clock.story(catch["rHoldEnd"]) - clock.story(catch["rHold"]), 0.1)
        self.assertAlmostEqual(clock.scale(catch["rEnd"] - 1e-9), 1.0, places=6)
        for s in (0.05, 0.3, 0.61, 0.75, 1.2):
            self.assertAlmostEqual(clock.story(clock.real(s)), s, places=9)
        # story time covered: total real = story + freezes + hold/ramp stretch
        self.assertAlmostEqual(clock.story(clock.duration), 1.5)
        # held spans: the two freezes, the hold and the ramp tail below 0.3
        spans = clock.held_spans(0.3)
        self.assertEqual(len(spans), 2)
        self.assertAlmostEqual(spans[0][0], grab["rAt"])
        self.assertAlmostEqual(spans[0][1], grab["rHold"])
        self.assertAlmostEqual(spans[1][0], catch["rAt"])
        self.assertGreater(spans[1][1], catch["rHoldEnd"])
        self.assertLess(spans[1][1], catch["rEnd"])
        self.assertAlmostEqual(clock.scale(spans[1][1]), 0.3, places=6)
        self.assertEqual(clock.window_at(catch["rHold"] + 0.1), "catch")
        with self.assertRaises(ValueError):
            Clock.build([{"name": "a", "at": 0.5, "rampIn": 2.0}], 1)

    def test_track_interpolation_is_exact_for_quadratic_paths_and_clamps(self):
        fps = 10
        frames = [CF((t / fps, (t / fps) ** 2, 0), CF.identity().r) for t in range(11)]
        track = Track(frames, fps)
        for s in (0.13, 0.47, 0.88):
            self.assertAlmostEqual(track.at(s).p[1], s * s, places=12)
        self.assertEqual(track.at(-1).p, frames[0].p)
        self.assertEqual(track.at(5).p, frames[-1].p)

    def test_context_validation(self):
        with self.assertRaises(ValueError):
            GameContext.from_dict({"format": "something/2"})
        good = synthetic_context_dict({})
        bad = json.loads(json.dumps(good))
        bad["story"]["caster"]["root"].pop()
        with self.assertRaises(ValueError):
            GameContext.from_dict(bad)


def synthetic_context_dict(bakes, fps=60, slip=None):
    """A small game context: clock, a moving root per actor, captured parts computed the Roblox way
    from the given {actor: (rig, bake)} and a static camera."""
    clock = Clock.build(WINDOWS, 1.0, beats={"catch": 0.6}, clips={"C_Move": {"start": 0, "length": 1.0},
                                                                    "V_Hang": {"start": 0, "length": 1.0}})
    n = int(round(clock.story_end * fps)) + 1
    story = {"fps": fps, "s": [round(i / fps, 3) for i in range(n)]}
    for actor, offset in (("caster", (0, 0, 0)), ("victim", (3, 0, -2))):
        roots = []
        parts = {}
        for i in range(n):
            s = i / fps
            hrp = hrp_track(s)
            hrp = CF(K.vadd(hrp.p, offset), hrp.r)
            roots.append(hrp.components())
            if actor in bakes:
                rig, bake = bakes[actor]
                pose, root, _ = SC.sample_bake(bake, s)
                for joint, cf in roblox_parts(rig, pose, root, hrp, slip if actor == "caster" else None).items():
                    parts.setdefault(joint, []).append(cf.components())
        story[actor] = {"root": roots, **({"parts": parts} if parts else {})}
    m = int(round(clock.duration * 60)) + 1
    cam = CF.look_at((8, 6, 6), (1, 4, -1))
    camera = {"fps": 60, "r": [i / 60 for i in range(m)], "s": [clock.story(i / 60) for i in range(m)],
              "cframe": [cam.components()] * m, "fov": [50] * m,
              "shot": ["wide" if i / 60 < 0.5 else "close" for i in range(m)]}
    return {"format": "animmcp-game-context/1", "notes": {}, "cast": {}, "clock": clock.data, "story": story,
            "camera": camera}


class SceneTests(unittest.TestCase):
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

    def build(self, slip=None):
        caster = self.session("C_Move", [
            {"time": 0, "body": {"right_hand": {"at": [1.2, 4.2, -1.4]}}},
            {"time": 0.5, "body": {"pelvis": {"turn": 25, "lean": 10}, "right_hand": {"at": [0.6, 5.2, -1.2]}}},
            {"time": 1.0, "body": {"pelvis": {"turn": -15}, "right_hand": {"at": [1.5, 3.6, -1.6]}}}])
        victim = self.session("V_Hang", [
            {"time": 0, "joints": {"Left Arm": [0, 0, -40]}},
            {"time": 1.0, "joints": {"Left Arm": [0, 0, -80], "Head": [20, 0, 0]}}])
        rigs = {}
        for actor, sid in (("caster", caster), ("victim", victim)):
            rec = json.loads((Path(self.temp.name) / "state" / f"{sid}.json").read_text())
            rigs[actor] = (Library().rig("r6_classic"), SC.BakeResult.from_dict(rec["bake"]))
        data = synthetic_context_dict(rigs, slip=slip if slip in ("joint_basis_ignored", "rotation_order") else None)
        if slip == "root_3_studs":
            for joint, rows in data["story"]["caster"]["parts"].items():
                for row in rows:
                    row[1] += 3
        if slip == "mirror_x":
            for joint, rows in data["story"]["caster"]["parts"].items():
                for row in rows:
                    row[0] = -row[0]
        data["notes"]["clip_sources"] = {"C_Move": {"session_id": caster, "revision": None},
                                         "V_Hang": {"session_id": victim, "revision": None}}
        path = Path(self.temp.name) / "context.json"
        path.write_text(json.dumps(data))
        return path, caster, victim

    def load(self, path, **kwargs):
        return call("load_game_context", path=str(path), actors={"caster": ["C_Move"], "victim": ["V_Hang"]}, **kwargs)

    def test_convention_test_passes_against_independent_roblox_fk(self):
        path, caster, victim = self.build()
        scene = self.load(path)
        report = call("verify_scene", scene_id=scene["scene_id"])
        self.assertTrue(report["passed"], report)
        for clip in report["clips"].values():
            self.assertLess(clip["position"]["max"], 1e-4)
            self.assertLess(clip["rotation_deg"]["max"], 1e-3)
        self.assertEqual({r["clip"] for r in report["revisions"]}, {"C_Move", "V_Hang"})

    def test_convention_slips_fail_loudly(self):
        # The brief's classic slips: root 3 studs off, X mirrored, rotation order swapped, joint bases ignored.
        for slip, minimum in (("root_3_studs", 2.9), ("mirror_x", 0.4), ("rotation_order", 0.1),
                              ("joint_basis_ignored", 0.1)):
            with self.subTest(slip=slip):
                path, _, _ = self.build(slip)
                scene = self.load(path)
                report = call("verify_scene", scene_id=scene["scene_id"])
                self.assertFalse(report["passed"])
                self.assertGreater(report["clips"]["C_Move"]["position"]["max"], minimum)

    def test_pin_places_the_point_on_the_target_only_inside_its_spans(self):
        path, _, _ = self.build()
        pin = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
               "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]},
               "spans": [[0.3, 0.6]]}
        scene = self.load(path, pins=[pin])
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        for s in (0.3, 0.45, 0.6 - 1 / 600):
            poses = poser.pose(s)
            held = poses["victim"].point("Head", (0, 0.5, 0))
            hand = poses["caster"].point("Right Arm", (0.5, -1.97, 0))
            self.assertLess(K.vdist(held, hand), 1e-9)
            self.assertEqual(poses["victim"].pinned_by, "grip")
        for s in (0.3 - 1 / 600, 0.6):  # both edges: the span is [start, end)
            poses = poser.pose(s)
            self.assertIsNone(poses["victim"].pinned_by)
            self.assertLess(K.vdist(poses["victim"].root.p, poser.actors["victim"].root.at(s).p), 1e-12)
        # rotation always comes from the captured track
        poses = poser.pose(0.45)
        self.assertLess(rotation_angle_deg(poses["victim"].root, poser.actors["victim"].root.at(0.45)), 1e-9)
        with self.assertRaises(ValueError):
            self.load(path, pins=[pin, {**pin, "id": "back", "actor": "caster",
                                        "target": {"actor": "victim", "landmark": "HeadTip"}}])

    def test_scene_revision_moves_only_with_the_record_and_latest_follows_edits(self):
        path, caster, _ = self.build()
        scene = self.load(path)
        first = call("render_shot", scene_id=scene["scene_id"], real_times=[0.1])
        info = json.loads(first[1])
        self.assertEqual(info["scene_revision"], 1)
        before = next(r for r in info["revisions"] if r["clip"] == "C_Move")
        status = call("get_session_status", session_id=caster)
        call("edit_pose", session_id=caster, expected_revision=status["revision"], beat_id="pose_1",
             body={"pelvis": {"turn": 60}})
        state = Path(self.temp.name) / "state"
        before_files = {f.name: (f.stat().st_size, f.read_bytes()) for f in (state / caster).glob("*.json")}
        before_files["current"] = (0, (state / f"{caster}.json").read_bytes())
        info = json.loads(call("render_shot", scene_id=scene["scene_id"], real_times=[0.1])[1])
        after_files = {f.name: (f.stat().st_size, f.read_bytes()) for f in (state / caster).glob("*.json")}
        after_files["current"] = (0, (state / f"{caster}.json").read_bytes())
        self.assertEqual(before_files, after_files)  # a review render never writes a session
        after = next(r for r in info["revisions"] if r["clip"] == "C_Move")
        self.assertEqual(info["scene_revision"], 1)
        self.assertGreater(after["revision"], before["revision"])
        self.assertTrue(after.get("solved_in_memory"))
        self.assertNotEqual(after["source_hash"], before["source_hash"])
        # pinning a revision is a record change; repeating it is not
        pinned = call("update_scene", scene_id=scene["scene_id"], clips={"C_Move": before["revision"]})
        self.assertEqual(pinned["scene_revision"], 2)
        again = call("update_scene", scene_id=scene["scene_id"], clips={"C_Move": before["revision"]})
        self.assertEqual(again["scene_revision"], 2)
        info = json.loads(call("render_shot", scene_id=scene["scene_id"], real_times=[0.1])[1])
        self.assertEqual(next(r for r in info["revisions"] if r["clip"] == "C_Move")["revision"], before["revision"])

    def test_overlap_flags_only_when_it_lasts_the_threshold_in_real_time(self):
        path, _, _ = self.build()
        scene = self.load(path)
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        poses = poser.pose(0.05)
        caster, victim = poses["caster"].root.p, poses["victim"].root.p
        # stand beyond the victim, looking through it at the caster: the bodies overlap heavily
        eye = K.vadd(victim, K.vscale(K.vnorm(K.vsub(victim, caster)), 9.0))
        camera = {"position": list(eye), "look_at": list(caster), "fov": 40}
        short = SR.sweep(record, poser, [(0.0, 0.1)], camera=camera, width=96, height=54)
        self.assertTrue(all(f["checks"]["overlap"]["value"] > R.THRESHOLDS["overlap_max"] for f in short["frames"]))
        self.assertNotIn("overlap", {s["key"] for s in short["flagged"]})  # 0.1 s < 0.15 s, no held frame
        long = SR.sweep(record, poser, [(0.0, 0.19)], camera=camera, width=96, height=54)
        self.assertIn("overlap", {s["key"] for s in long["flagged"]})
        # a frame drawn at r 0.1 cannot show a duration finding; the sheet says what lies between its frames
        from PIL import Image

        info = json.loads(call("render_shot", scene_id=scene["scene_id"], real_times=[0.1], camera=camera,
                               sweep=[0.0, 0.19], width=96, height=54)[1])
        self.assertNotIn("overlap", {k for k in info["frames"][0].get("flags", [])})
        self.assertIn("overlap", info["sweep"]["between_drawn_frames"])
        self.assertIn("overlap", info["summary"]["flagged"])
        with Image.open(info["sheet"]) as sheet, Image.open(info["frames"][0]["file"]) as frame:
            self.assertGreater(sheet.size[1], frame.size[1])  # the band under the sheet

    def test_expectations_and_revisions_are_validated(self):
        path, _, _ = self.build()
        for bad in ({"actor": "caster", "check": "hand_screen_gap", "range": [0, 1]},
                    {"actor": "caster", "check": "facing_lens", "range": [0, 1], "span": {"window": "nope"}},
                    {"check": "facing_lens", "range": [0, 90]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.load(path, expectations=[bad])
        scene = self.load(path)
        with self.assertRaises(ValueError):
            call("update_scene", scene_id=scene["scene_id"], clips={"C_Move": True})
        with self.assertRaises(ValueError):
            call("render_shot", scene_id=scene["scene_id"], real_times=[0.1], sweep=True)
        info = json.loads(call("render_shot", scene_id=scene["scene_id"], real_times=[0.1], sweep=[0.0, 0.05],
                               width=96, height=54)[1])
        self.assertGreaterEqual(info["sweep"]["samples"], 3)

    def test_expectation_findings_are_drawn_under_the_sheet(self):
        path, _, _ = self.build()
        scene = self.load(path, expectations=[{"check": "overlap", "range": [2.0, 3.0], "span": {}}])
        drawn = []
        original = SR.band_under

        def record(sheet, lines):
            drawn.extend(text for text, _ in lines)
            original(sheet, lines)

        with patch.object(SR, "band_under", record):
            info = json.loads(call("render_shot", scene_id=scene["scene_id"], real_times=[0.1, 0.2], sweep=False,
                                   width=96, height=54)[1])
        self.assertIn("expect:expect_0", info["summary"]["flagged"])
        self.assertTrue(any(t.startswith("FLAG expect:expect_0: overlap outside 2..3") and
                            t.endswith("(2 of 2 drawn frames)") for t in drawn), drawn)

    def test_rebuilding_with_identical_inputs_keeps_the_scene_revision(self):
        path, _, _ = self.build()
        scene = self.load(path)
        again = self.load(path, scene_id=scene["scene_id"])
        self.assertEqual(again["scene_revision"], scene["scene_revision"])

    def test_render_shot_frames_on_the_clock_with_checks_and_files(self):
        path, _, _ = self.build()
        pin = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
               "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]},
               "spans": [[0.0, 1.0]]}
        scene = self.load(path, pins=[pin], expectations=[
            {"actor": "caster", "check": "facing_lens", "range": [170, 180], "span": {"window": "catch"}}])
        result = call("render_shot", scene_id=scene["scene_id"], window="catch", width=160, height=90)
        info = json.loads(result[1])
        reasons = [f["reason"] for f in info["frames"]]
        self.assertEqual(reasons, ["freeze", "hold start", "hold middle", "hold end", "slow ramp"])
        self.assertTrue(all(f["held"] for f in info["frames"]))
        freeze = info["frames"][0]
        self.assertAlmostEqual(freeze["s"], 0.6, places=6)
        self.assertTrue(all(Path(f["file"]).is_file() for f in info["frames"]))
        self.assertTrue(Path(info["sheet"]).is_file())
        frame = info["frames"][2]
        self.assertIn("contacts", frame)
        self.assertIn("lens_deg", frame["facing"]["caster"])
        self.assertGreater(info["sweep"]["samples"], len(info["frames"]))
        self.assertIn("expect:expect_0", info["summary"]["flagged"])
        # story_times render at the earliest real time story reaches them
        clock = Clock(SC.load_scene(scene["scene_id"])["clock"])
        info = json.loads(call("render_shot", scene_id=scene["scene_id"], story_times=[0.6], checks=False,
                               width=96, height=54)[1])
        self.assertAlmostEqual(info["frames"][0]["r"], round(clock.real(0.6), 4))
        # a what-if revision never changes the record
        with self.assertRaises(ValueError):
            call("render_shot", scene_id=scene["scene_id"], real_times=[0.1], clip_revisions={"Nope": 1})


class CutsAndHolds(unittest.TestCase):
    def track(self, blend=False):
        """Ten samples at 60 Hz: shot A then shot B from sample 5. A hard cut jumps 10 studs; a blend
        keeps moving smoothly across the name change."""
        frames = []
        for i in range(10):
            x = i * 0.05 + (10.0 if i >= 5 and not blend else 0.0)
            frames.append(CF.look_at((x, 2, 10), (x, 2, 0)).components())
        return CameraTrack(dict(fps=60, r=[i / 60 for i in range(10)], s=[i / 60 for i in range(10)],
                                cframe=frames, fov=[50] * 10, shot=["A"] * 5 + ["B"] * 5))

    def test_a_hard_cut_is_never_blended_and_switches_at_the_clock_event(self):
        cam = self.track()
        self.assertTrue(cam.is_cut(4))
        cut = 4.4 / 60  # a window edge between samples 4 and 5
        before, _, shot = cam.at(4.3 / 60, events=[cut])
        self.assertEqual(shot, "A")
        self.assertLess(K.vdist(before.p, cam.frames[4].p), 1e-12)
        after, _, shot = cam.at(4.5 / 60, events=[cut])
        self.assertEqual(shot, "B")
        self.assertLess(K.vdist(after.p, cam.frames[5].p), 1e-12)
        # no event in between: the outgoing shot holds until the incoming shot's first sample
        held, _, shot = cam.at(4.9 / 60)
        self.assertEqual(shot, "A")
        self.assertLess(K.vdist(held.p, cam.frames[4].p), 1e-12)

    def test_a_shot_that_blends_in_still_interpolates(self):
        cam = self.track(blend=True)
        self.assertFalse(cam.is_cut(4))
        mid, _, _ = cam.at(4.5 / 60)
        self.assertAlmostEqual(mid.p[0], 4.5 * 0.05, places=9)

    def test_a_frozen_beat_asked_for_by_story_time_is_held(self):
        clock = Clock.build(WINDOWS, 1.5)
        picks, _ = SR.select_frames(clock, story_times=[0.6])
        r = picks[0]["r"]
        self.assertAlmostEqual(r, clock.window("catch")["rAt"])
        self.assertGreater(clock.scale(r), 0.3)  # the game's TimeMap reports the segment ending here...
        self.assertTrue(SR.held_at(clock, r))  # ...but the audience stares at this pose for the freeze

    def test_frame_selection_validates_and_keeps_freezes_when_trimming(self):
        clock = Clock.build(WINDOWS, 1.5)
        with self.assertRaises(ValueError):
            SR.select_frames(clock, held=True, max_frames=0)
        with self.assertRaises(ValueError):
            SR.select_frames(clock, real_times=[float("nan")])
        picks, dropped = SR.select_frames(clock, held=True, max_frames=2)
        self.assertEqual([p["reason"] for p in picks], ["freeze", "freeze"])
        self.assertGreater(dropped, 0)


def _pose(actor, rig, root: CF, rot_overrides=None):
    pose = {j: K.IDENTITY for j in rig.order}
    pose.update(rot_overrides or {})
    from animation_mcp.geometry import world_transforms

    pos, rot = world_transforms(rig, pose, (0, 0, 0))
    return SC.ActorPose(actor=actor, rig=rig, root=root, pos=pos, rot=rot, clip="x", clip_time=0, frame=0,
                        hrp_offset=SC.hrp_offset(rig))


class ReadabilityArithmetic(unittest.TestCase):
    def setUp(self):
        self.rig = Library().rig("r6_classic")

    def sunk_limb(self, sink=0.15):
        """A 1x2x1 limb pointing along -Z whose last `sink` studs sit inside a 2x2x2 block."""
        down_to_forward = CF.from_quat((0, 0, 0), K.q_axis_angle((1, 0, 0), math.radians(90))).r  # local -Y -> -Z
        limb = Shape("box", "caster", "Right Arm", CF((0, 0, 0), down_to_forward), (0.5, 1, 0.5), index=0)
        block = Shape("box", "victim", "Head", CF((0, 0, -2 + sink), CF.identity().r), (1, 1, 1), index=1)
        return [limb, block]

    def contact(self):
        return {"id": "grip", "limb": {"actor": "caster", "part": "Right Arm", "end_length": 0.5},
                "surface": {"actor": "victim", "part": "Head", "within": 0.3}, "spans": []}

    def side_camera(self, distance=12.0, width=160, height=90):
        return PinholeCamera(CF.look_at((distance, 0, -0.75), (0, 0, -0.75)), 40, width, height)

    def test_the_sunk_part_of_the_hand_is_hidden_so_it_tops_out_near_seventy_percent(self):
        shapes = self.sunk_limb()
        # side-on: only the limb's +X strip faces the lens; its last 0.15 of 0.5 studs is inside the block
        row = R.contact_visibility(self.contact(), {}, shapes, self.side_camera())
        self.assertGreater(row["hand"], 0.62)
        self.assertLess(row["hand"], 0.78)
        self.assertEqual({b["shape"] for b in row["blockers"] if b["side"] == "hand"}, {"victim Head"})
        self.assertEqual(row["hand_samples"], 24)
        # nothing sunk: all of it shows
        row = R.contact_visibility(self.contact(), {}, self.sunk_limb(sink=0.0), self.side_camera())
        self.assertEqual(row["hand"], 1.0)

    def test_a_contact_outside_the_frame_is_hidden_and_its_bodies_are_flagged(self):
        shapes = self.sunk_limb()
        away = PinholeCamera(CF.look_at((12, 0, -0.75), (12, 0, 20)), 40, 160, 90)  # looking away from both
        row = R.contact_visibility(self.contact(), {}, shapes, away)
        self.assertEqual((row["hand"], row["surface"]), (0.0, 0.0))
        self.assertEqual({b["shape"] for b in row["blockers"]}, {"out of frame"})
        checks = R.frame_checks({}, shapes, away, trace(shapes, away), [self.contact()], held=True)
        keys = {f["key"] for f in checks["flags"]}
        self.assertIn("contact:grip", keys)
        self.assertTrue({"in_frame:caster", "in_frame:victim"} <= keys)
        # a body in no active contact and wholly out of view is simply not in the shot
        checks = R.frame_checks({}, shapes, away, trace(shapes, away), [], held=True)
        self.assertFalse([f for f in checks["flags"] if f["check"] == "in_frame"])
        self.assertFalse(checks["in_frame"]["caster"]["subject"])

    def test_an_expectation_can_acknowledge_the_flags_of_its_check(self):
        shapes = self.sunk_limb()
        away = PinholeCamera(CF.look_at((12, 0, -0.75), (12, 0, 20)), 40, 160, 90)  # both bodies out of view
        plain = dict(id="framed", actor="victim", check="in_frame", range=[0.0, 1.0], span={})
        for exp, moved in ((plain, False), (dict(plain, acknowledge=True), True)):
            checks = R.frame_checks({}, shapes, away, trace(shapes, away), [self.contact()], held=True)
            R.acknowledge(checks, 0.0, 0.0, [exp], None)
            flags, notes = {f["key"] for f in checks["flags"]}, {n["key"]: n for n in checks["notes"]}
            with self.subTest(acknowledge=moved):
                self.assertEqual("in_frame:victim" in notes, moved)
                self.assertEqual("in_frame:victim" in flags, not moved)
                self.assertTrue({"in_frame:caster", "contact:grip"} <= flags)  # only what it names
        self.assertEqual(notes["in_frame:victim"]["acknowledged"], "framed")
        outside = dict(plain, acknowledge=True, range=[0.5, 1.0])  # a value outside the range stays flagged
        checks = R.frame_checks({}, shapes, away, trace(shapes, away), [self.contact()], held=True)
        R.acknowledge(checks, 0.0, 0.0, [outside], None)
        self.assertIn("in_frame:victim", {f["key"] for f in checks["flags"]})

    def test_a_contact_expectation_acknowledges_only_its_own_side(self):
        shapes = self.sunk_limb()
        away = PinholeCamera(CF.look_at((12, 0, -0.75), (12, 0, 20)), 40, 160, 90)  # hand and surface hidden
        hand = dict(id="hand_off", check="contact_hand", contact="grip", range=[0.0, 1.0], span={}, acknowledge=True)
        surface = dict(hand, id="surface_off", check="contact_surface")
        for declared, moved in (([hand], False), ([surface], False), ([hand, surface], True)):
            checks = R.frame_checks({}, shapes, away, trace(shapes, away), [self.contact()], held=True)
            self.assertEqual(next(f for f in checks["flags"] if f["key"] == "contact:grip")["sides"],
                             ["hand", "surface"])
            R.acknowledge(checks, 0.0, 0.0, declared, None)
            with self.subTest(declared=[e["id"] for e in declared]):
                self.assertEqual("contact:grip" in {f["key"] for f in checks["flags"]}, not moved)
                if moved:
                    note = next(n for n in checks["notes"] if n["key"] == "contact:grip")
                    self.assertEqual(note["acknowledged"], "hand_off, surface_off")

    def test_a_wall_in_front_hides_the_grip_and_is_named(self):
        shapes = self.sunk_limb()
        wall = Shape("box", "set", "Wall", CF((6, 0, -0.75), CF.identity().r), (0.2, 3, 3), index=2)
        row = R.contact_visibility(self.contact(), {}, shapes + [wall], self.side_camera())
        self.assertEqual(row["hand"], 0.0)
        self.assertEqual(row["surface"], 0.0)
        self.assertIn("set Wall", {b["shape"] for b in row["blockers"]})
        cam = self.side_camera(width=96, height=54)
        checks = R.frame_checks({}, shapes + [wall], cam, trace(shapes + [wall], cam), [self.contact()], held=True)
        self.assertEqual([f["key"] for f in checks["flags"]][:1], ["contact:grip"])
        self.assertIn("set Wall", checks["flags"][0]["message"])

    def test_silhouette_overlap_and_face_cover(self):
        rig = self.rig
        front = _pose("a", rig, CF((0, 3, 0), CF.identity().r))
        behind = _pose("b", rig, CF((0, 3, -6), CF.identity().r))
        cam = PinholeCamera(CF.look_at((0, 4, 12), (0, 3, 0)), 40, 120, 68)
        shapes = actor_shapes({"a": front, "b": behind})
        buf = trace(shapes, cam)
        ov = R.silhouette_overlap(buf, "a", "b")
        self.assertGreater(ov["value"], 0.95)  # the far body hides entirely behind the near one
        side = _pose("b", rig, CF((8, 3, 0), CF.identity().r))
        shapes = actor_shapes({"a": front, "b": side})
        self.assertEqual(R.silhouette_overlap(trace(shapes, cam), "a", "b")["value"], 0.0)
        # an arm held across the face, between it and the lens
        head = Shape("cylinder", "a", "Head", CF((0, 4.5, 0), CF.identity().r), (0.62, 0.625, 0.62), index=0)
        arm = Shape("box", "a", "Right Arm", CF((0, 4.5, -0.9), CF.identity().r), (0.5, 1, 0.5), index=1)
        cam_front = PinholeCamera(CF.look_at((0, 4.5, -40), (0, 4.5, 0)), 10, 320, 180)
        fc = R.face_cover(trace([head, arm], cam_front), [head, arm], "a")
        # a distant lens: the 1-stud arm covers (1/38.6)/(1.24/40) = 0.836 of the head's width, all its height
        self.assertGreater(fc["value"], 0.79)
        self.assertLess(fc["value"], 0.88)
        self.assertEqual(R.face_cover(trace([head], cam_front), [head], "a")["value"], 0.0)

    def test_back_to_the_lens_is_noted_only_in_held_frames(self):
        rig = self.rig
        a = _pose("a", rig, CF((0, 3, 0), CF.identity().r))  # faces -Z
        b = _pose("b", rig, CF((4, 3, -3), CF.identity().r))
        shapes = actor_shapes({"a": a, "b": b})
        behind = PinholeCamera(CF.look_at((0, 4, 12), (0, 3, 0)), 40, 96, 54)
        held = R.frame_checks({"a": a, "b": b}, shapes, behind, trace(shapes, behind), [], held=True)
        self.assertIn("back_to_lens:a", {n["key"] for n in held["notes"]})
        moving = R.frame_checks({"a": a, "b": b}, shapes, behind, trace(shapes, behind), [], held=False)
        self.assertNotIn("back_to_lens:a", {n["key"] for n in moving["notes"]})
        # a body the shot does not show is not noted, whichever way it faces
        away = PinholeCamera(CF.look_at((0, 4, 12), (0, 4, 40)), 40, 96, 54)
        unseen = R.frame_checks({"a": a, "b": b}, shapes, away, trace(shapes, away), [], held=True)
        self.assertEqual(unseen["in_frame"]["a"]["inside"], 0)
        self.assertFalse([n for n in unseen["notes"] if n["check"] == "facing"], unseen["notes"])

    def test_turned_away_past_side_on_is_noted_short_of_back_to_lens(self):
        rig = self.rig
        a = _pose("a", rig, CF((0, 3, 0), CF.identity().r))  # faces -Z
        b = _pose("b", rig, CF((4, 3, -3), CF.identity().r))
        shapes = actor_shapes({"a": a, "b": b})
        for degrees, expected in ((80, set()), (100, {"turned_away:a"}), (130, {"back_to_lens:a"})):
            yaw = math.radians(degrees)  # the lens this far round from where the torso faces
            eye = (12 * math.sin(yaw), 4, -12 * math.cos(yaw))
            camera = PinholeCamera(CF.look_at(eye, (0, 3, 0)), 40, 96, 54)
            out = R.frame_checks({"a": a, "b": b}, shapes, camera, trace(shapes, camera), [], held=True)
            facing = {n["key"] for n in out["notes"] if n["check"] == "facing" and n["key"].endswith(":a")}
            with self.subTest(degrees=degrees):
                self.assertEqual(facing, expected)
                self.assertAlmostEqual(out["facing"]["a"]["lens_deg"], degrees, places=4)

    def test_facing_angles_in_the_ground_plane(self):
        rig = self.rig
        a = _pose("a", rig, CF((0, 3, 0), CF.identity().r))  # faces -Z
        b = _pose("b", rig, CF((5, 3, 0), CF.identity().r))
        for camera_pos, expected in (((0, 4, -10), 0.0), ((0, 4, 10), 180.0), ((10, 4, 0), 90.0)):
            f = R.facing({"a": a, "b": b}, camera_pos)["a"]
            self.assertTrue(f["upright"])
            self.assertAlmostEqual(f["lens_deg"], expected, places=6)
            self.assertAlmostEqual(f["partner_deg"], 90.0, places=6)
        lying = _pose("a", rig, CF((0, 1, 0), CF.from_quat((0, 0, 0), K.q_axis_angle((1, 0, 0), math.radians(80))).r))
        f = R.facing({"a": lying, "b": b}, (0, 4, -10))["a"]
        self.assertFalse(f["upright"])
        self.assertNotIn("lens_deg", f)

    def test_in_frame_share(self):
        rig = self.rig
        a = _pose("a", rig, CF((0, 3, 0), CF.identity().r))
        centred = PinholeCamera(CF.look_at((0, 2.5, 14), (0, 2.5, 0)), 40, 160, 90)
        self.assertAlmostEqual(R.in_frame(actor_shapes({"a": a}), centred)["a"]["value"], 1.0)
        # aim so the body's centre line sits on the image's left edge
        half_width_angle = math.atan(centred.tan_x)
        offset = 14 * math.tan(half_width_angle)
        edge = PinholeCamera(CF.look_at((offset, 2.5, 14), (offset, 2.5, 0)), 40, 160, 90)
        share = R.in_frame(actor_shapes({"a": a}), edge)["a"]["value"]
        self.assertGreater(share, 0.4)
        self.assertLess(share, 0.6)

    def test_image_pass_and_check_intersector_agree(self):
        import random

        rng = random.Random(7)
        shapes = []
        for i in range(6):
            q = K.qnorm((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1)))
            frame = CF.from_quat((rng.uniform(-3, 3), rng.uniform(1, 5), rng.uniform(-14, -6)), q)
            kind = "cylinder" if i % 3 == 0 else "box"
            half = (0.62, 0.625, 0.62) if kind == "cylinder" else (rng.uniform(0.3, 1), rng.uniform(0.3, 1.2), rng.uniform(0.3, 1))
            shapes.append(Shape(kind, f"a{i % 2}", f"p{i}", frame, half, index=i))
        cam = PinholeCamera(CF.look_at((0, 3, 0), (0, 3, -10)), 60, 120, 68)
        buf = trace(shapes, cam)
        mismatches = 0
        for py in range(0, cam.height, 3):
            for px in range(0, cam.width, 3):
                d = cam.ray(px + 0.5, py + 0.5)
                best, best_t = -1, math.inf
                for s in shapes:
                    hit = s.interval(cam.position, d)
                    if hit and hit[1] > 0 and 0 < hit[0] < best_t:
                        best, best_t = s.index, hit[0]
                i = py * cam.width + px
                if best != buf.shape[i] or (best >= 0 and abs(best_t - buf.depth[i]) > 1e-9):
                    mismatches += 1
        self.assertEqual(mismatches, 0)

    def test_contact_sheet_rows_fit_their_tallest_frame(self):
        # a frame with an extra check line is taller; its text must not slide under the next row
        from PIL import Image

        frames = [Image.new("RGB", (100, 50), (10, 10, 10)), Image.new("RGB", (100, 80), (200, 0, 0)),
                  Image.new("RGB", (100, 50), (0, 200, 0))]
        sheet = SR.contact_sheet(frames, columns=2)
        self.assertEqual(sheet.size, (204, 80 + 4 + 50))
        self.assertEqual(sheet.getpixel((150, 79)), (200, 0, 0))  # the tall frame's last row survives
        self.assertEqual(sheet.getpixel((50, 84)), (0, 200, 0))  # the next row starts below it

    def test_shapes_behind_the_lens_are_culled(self):
        cam = PinholeCamera(CF.look_at((0, 0, 0), (0, 0, -10)), 60, 64, 36)
        behind = Shape("box", "a", "Torso", CF((0, 0, 10), CF.identity().r), (1, 1, 1))
        self.assertIsNone(cam.screen_bounds(behind.corners()))
        straddling = Shape("box", "a", "Torso", CF((0, 0, 0.5), CF.identity().r), (1, 1, 1))
        self.assertEqual(cam.screen_bounds(straddling.corners()), (0, 64, 0, 36))

    def test_ray_caster_intersections(self):
        box = Shape("box", "a", "Torso", CF((0, 0, -10), CF.identity().r), (1, 1, 1))
        hit = box.interval((0, 0, 0), (0, 0, -1))
        self.assertAlmostEqual(hit[0], 9)
        self.assertAlmostEqual(hit[1], 11)
        self.assertEqual(hit[2], 3)  # entered through the +Z face
        cyl = Shape("cylinder", "a", "Head", CF((0, 0, -10), CF.identity().r), (0.62, 0.625, 0.62))
        hit = cyl.interval((0, 0, 0), (0, 0, -1))
        self.assertAlmostEqual(hit[0], 10 - 0.62)
        top = cyl.interval((0, 5, -10), (0, -1, 0))
        self.assertAlmostEqual(top[0], 5 - 0.625)
        self.assertEqual(top[2], 5)
        self.assertIsNone(cyl.interval((0, 0.7, 0), (0, 0, -1)))
        box.index, cyl.index = 0, 1
        self.assertIs(first_blocker([box, cyl], (0, 0, -20), (0, 0, 0)), box)  # the box's face comes first
        self.assertIs(first_blocker([box, cyl], (0, 0, -20), (0, 0, 0), exclude=(0,)), cyl)
        self.assertIsNone(first_blocker([box, cyl], (0, 0, -20), (0, 0, -15)))
        # coverage of a box filling a known part of the image
        cam = PinholeCamera(CF.look_at((0, 0, 0), (0, 0, -10)), 90, 400, 400)
        buf = trace([box], cam)
        covered = sum(buf.coverage["a"])
        # the near face spans +-1 at depth 9: 1/9 of the half-width on each side
        expected = (400 * (1 / 9)) ** 2
        self.assertLess(abs(covered - expected) / expected, 0.03)


if __name__ == "__main__":
    unittest.main()
