"""Moonshot acceptance (M1): runs only when ANIMMCP_MOONSHOT_DIR points at the Moonshot project.

The game data stays out of this repository. The five clip sessions are copied (read-only) from
ANIMMCP_MOONSHOT_SESSIONS (default: this repo's exports/.sessions) into a temporary state
directory, so no saved session is ever opened in place. Set ANIMMCP_ACCEPTANCE_OUT to keep the
report and renders.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_scene_package, viewer_capture

MOONSHOT = os.environ.get("ANIMMCP_MOONSHOT_DIR")
REPO = Path(__file__).resolve().parents[1]
CLIPS = {"C_Open": 43, "C_Finale": 61, "V_Open": 11, "V_Flight": 18, "V_Finale": 14}
ACTORS = {"caster": ["C_Open", "C_Finale"], "victim": ["V_Open", "V_Flight", "V_Finale"]}
# Two stand-ins for the old 7.12 "air rush" shot (captures/moonshot_rework_sheet.jpg, round-2 build), whose
# camera numbers are gone. By the brief's words: behind the caster's left shoulder (5.8 left, 1.0 above the
# root, 7.5 back), aimed just under the grip. By the panel (the brief's definition: matched to the panel by
# eye): fitted to the caster's head, torso, size and the horizon, constrained behind his left shoulder; it
# lands 63.5 deg round toward his left at FOV 70. They disagree on r51: the words stand-in notes the caster's
# back (about 122 deg from the lens), the panel fit does not (about 96 deg), and its grip flag is marginal.
STANDIN = {"position": [5.8, 4.0, -280.5], "look_at": [-0.302, 4.5, -271.43], "fov": 46}
PANEL_FIT = {"position": [5.22, 3.6, -275.532], "look_at": [0.816, 3.908, -270.066], "fov": 70}


def _drop(sid):
    """Forget a live session, closing its engine (a Blender process) rather than leaking it."""
    from animation_mcp import server as api

    session = api.registry.live.pop(sid, None)
    if session is not None and session.engine:
        session.engine.close()


def call(tool_name, **args):
    import asyncio
    import inspect
    from animation_mcp import server as api

    result = api.mcp._tool_manager.get_tool(tool_name).fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    if isinstance(result, list):
        return json.loads(result[-1])
    return json.loads(result) if isinstance(result, str) else result


@unittest.skipUnless(MOONSHOT, "set ANIMMCP_MOONSHOT_DIR to the Moonshot project to run its acceptance")
class MoonshotAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        context = Path(MOONSHOT) / "notes" / "animmcp" / "moonshot_context.json"
        cls.context = json.loads(context.read_text(encoding="utf-8"))
        sources = cls.context["notes"]["clip_sources"]
        source_dir = Path(os.environ.get("ANIMMCP_MOONSHOT_SESSIONS", REPO / "exports" / ".sessions"))
        cls.temp = tempfile.TemporaryDirectory()
        state = Path(cls.temp.name) / "state"
        state.mkdir()
        for clip, revision in CLIPS.items():
            sid = sources[clip]["session_id"]
            (state / sid).mkdir(exist_ok=True)
            shutil.copy2(source_dir / sid / f"r{revision}.json", state / sid / f"r{revision}.json")
            if clip == "C_Finale":
                shutil.copy2(source_dir / sid / "r51.json", state / sid / "r51.json")
            shutil.copy2(source_dir / sid / f"r{revision}.json", state / f"{sid}.json")
        out = os.environ.get("ANIMMCP_ACCEPTANCE_OUT")
        cls.out = Path(out) if out else Path(cls.temp.name) / "exports"
        cls.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": str(state), "ANIMMCP_EXPORT_DIR": str(cls.out)})
        cls.env.start()
        beats = cls.context["clock"]["beats"]
        pin = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
               "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]},
               "spans": [[beats["grab"], beats["release"]], [beats["catch"], beats["moonRelease"]]]}
        cls.scene = call("load_game_context", path=str(context), actors=ACTORS, pins=[pin], name="Moonshot")
        call("update_scene", scene_id=cls.scene["scene_id"],
             cameras={"old_air_rush_standin": STANDIN, "old_air_rush_panelfit": PANEL_FIT})

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.temp.cleanup()

    def test_convention_test_within_tolerance(self):
        report = call("verify_scene", scene_id=self.scene["scene_id"])
        self.assertTrue(report["passed"], report)
        for clip, row in report["clips"].items():
            self.assertLess(row["position"]["max"], 0.05, clip)
            self.assertLess(row["rotation_deg"]["max"], 1.5, clip)
        self.assertEqual({r["clip"]: r["revision"] for r in report["revisions"]}, CLIPS)

    def test_clock_resolves_exactly_like_the_game(self):
        from animation_mcp.game_context import Clock

        built = Clock.build(self.context["clock"]["windows"], self.context["clock"]["story_end"])
        game = Clock(self.context["clock"])
        for a, b in zip(built.segments, game.segments):
            self.assertAlmostEqual(a.r1, b.r1, places=9)
            self.assertAlmostEqual(a.s1, b.s1, places=9)

    def matrix_cell(self, revision, camera):
        result = call("render_shot", scene_id=self.scene["scene_id"], window="catch", camera=camera,
                      clip_revisions={"C_Finale": revision}, label=f"matrix_r{revision}_{list(camera.values())[0]}")
        return set(result["summary"]["flagged"]), set(result["summary"]["noted"]), result

    def test_matrix_r61_current_shot_flags_nothing(self):
        flags, notes, result = self.matrix_cell(61, {"shot": "catch"})
        self.assertEqual(flags, set(), result["summary"])
        self.assertNotIn("turned_away:caster", notes)  # 77-79 deg: short of side-on
        facing = [f["facing"]["caster"] for f in result["frames"]]
        self.assertTrue(all(70 < f["lens_deg"] < 86 and 35 < f["partner_deg"] < 47 for f in facing))

    def test_matrix_r51_standin_hides_the_grip_with_back_to_lens(self):
        flags, notes, _ = self.matrix_cell(51, {"name": "old_air_rush_standin"})
        self.assertIn("contact:grip", flags)
        self.assertIn("back_to_lens:caster", notes)

    def test_matrix_r51_panel_fit_stand_in_flags_the_grip(self):
        flags, notes, result = self.matrix_cell(51, {"name": "old_air_rush_panelfit"})
        self.assertIn("contact:grip", flags)
        # seen past side-on here (about 96 deg from the lens): short of the back-to-lens note (120 deg),
        # so the brief's fallback check notes him turned away; r61 through the current shot is not
        lens = [f["facing"]["caster"]["lens_deg"] for f in result["frames"]]
        self.assertTrue(all(90 < v < 105 for v in lens), lens)
        self.assertNotIn("back_to_lens:caster", notes)
        self.assertIn("turned_away:caster", notes)

    def test_the_frozen_catch_beat_by_story_time_is_the_catch_camera_and_held(self):
        result = call("render_shot", scene_id=self.scene["scene_id"], story_times=[3.3], label="story_catch")
        frame = result["frames"][0]
        self.assertEqual(frame["shot"], "catch")
        self.assertTrue(frame["held"])
        self.assertEqual(result["summary"]["flagged"], [])

    def test_camera_behind_the_victim_along_the_arm_flags_overlap(self):
        from animation_mcp import scene as SC
        from animation_mcp import kinematics as K

        record = SC.load_scene(self.scene["scene_id"])
        poser = SC.ScenePoser(record)
        poses = poser.pose(poser.clock.story(7.113))
        arm_down = K.vscale(poses["caster"].part_frame("Right Arm").up, -1.0)
        grip = poses["victim"].point("Head", (0, 0.5, 0))
        camera = {"position": list(K.vadd(K.vadd(grip, K.vscale(arm_down, 7.0)), (0, 0.6, 0))),
                  "look_at": list(poses["caster"].point("Right Arm", (0, 0, 0))), "fov": 50}
        result = call("render_shot", scene_id=self.scene["scene_id"], window="catch", camera=camera,
                      label="behind_victim")
        self.assertIn("overlap", result["summary"]["flagged"])


def _copy_sessions(context, state):
    """Copies of the five clip sessions (plus C_Finale r51) in a fresh state dir: nothing is opened in place."""
    sources = context["notes"]["clip_sources"]
    source_dir = Path(os.environ.get("ANIMMCP_MOONSHOT_SESSIONS", REPO / "exports" / ".sessions"))
    for clip, revision in CLIPS.items():
        sid = sources[clip]["session_id"]
        (state / sid).mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_dir / sid / f"r{revision}.json", state / sid / f"r{revision}.json")
        if clip == "C_Finale":
            shutil.copy2(source_dir / sid / "r51.json", state / sid / "r51.json")
        shutil.copy2(source_dir / sid / f"r{revision}.json", state / f"{sid}.json")
    return {clip: sources[clip]["session_id"] for clip in CLIPS}


@unittest.skipUnless(MOONSHOT, "set ANIMMCP_MOONSHOT_DIR to the Moonshot project to run its acceptance")
class MoonshotContextAcceptance(unittest.TestCase):
    """M2 on the real clips: world feet on the coil turn, the whirl's root-driven dynamics, and the
    hand socket read back through Luau. Sessions are edited, so this class has its own copies."""

    @classmethod
    def setUpClass(cls):
        from animation_mcp import server as api

        path = Path(MOONSHOT) / "notes" / "animmcp" / "moonshot_context.json"
        cls.context = json.loads(path.read_text(encoding="utf-8"))
        cls.temp = tempfile.TemporaryDirectory()
        state = Path(cls.temp.name) / "state"
        cls.sessions = _copy_sessions(cls.context, state)
        out = os.environ.get("ANIMMCP_ACCEPTANCE_OUT")
        cls.out = Path(out) / "m2" if out else Path(cls.temp.name) / "exports"
        cls.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": str(state), "ANIMMCP_EXPORT_DIR": str(cls.out)})
        cls.env.start()
        api.registry.shutdown()
        api.registry.live.clear()
        beats = cls.context["clock"]["beats"]
        pin = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
               "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]},
               "spans": [[beats["grab"], beats["release"]], [beats["catch"], beats["moonRelease"]]]}
        cls.scene = call("load_game_context", path=str(path), actors=ACTORS, pins=[pin], name="Moonshot M2")
        # partners stay at the captured revisions however the tests edit the sessions
        call("update_scene", scene_id=cls.scene["scene_id"], clips=dict(CLIPS))
        cls.scene = call("get_scene", scene_id=cls.scene["scene_id"])
        cls.measured = {}

    @classmethod
    def tearDownClass(cls):
        from animation_mcp import server as api

        if os.environ.get("ANIMMCP_ACCEPTANCE_OUT"):
            cls.out.mkdir(parents=True, exist_ok=True)
            (cls.out / "m2_measured.json").write_text(json.dumps(cls.measured, indent=1), encoding="utf-8")
        api.registry.shutdown()
        api.registry.live.clear()
        cls.env.stop()
        cls.temp.cleanup()

    @classmethod
    def restore(cls, clip):
        """Put a clip's session back to the copied revision (another test edited it)."""
        sid = cls.sessions[clip]
        _drop(sid)
        state = Path(os.environ["ANIMMCP_STATE_DIR"])
        shutil.copy2(state / sid / f"r{CLIPS[clip]}.json", state / f"{sid}.json")

    def solved(self, sid):
        from animation_mcp import server as api

        call("solve_animation", session_id=sid)
        session = api.registry.resolve(sid)
        return session.program, session.bake, session.lib.rig(session.plan.rig)

    def test_coil_turn_world_feet_stay_planted_and_step_within_the_twist_limit(self):
        self.addCleanup(self.restore, "C_Open")
        sid = self.sessions["C_Open"]
        call("set_scene_context", session_id=sid, scene_id=self.scene["scene_id"])
        prog, _, _ = self.solved(sid)
        before = call("critique_motion", session_id=sid, detail=True)["stats"]["world_foot_slide"]
        # The clip's own foot locks hold the feet in clip space, which is exactly what slides on the
        # game's floor while the game turns the root: replace the ones over the turn with world plants.
        plan = call("get_plan", session_id=sid)["plan"]
        span = (round(0.60 * prog.fps), round(0.95 * prog.fps))
        kept = [spec for spec, lock in zip(plan["foot_locks"], prog.locks)
                if lock.end < span[0] or lock.start > span[1]]
        replaced = len(plan["foot_locks"]) - len(kept)
        call("lock_feet", session_id=sid, spans=kept)
        call("plant_feet_world", session_id=sid, plants=[{"foot": "right", "start": 0.60, "end": 0.95},
                                                         {"foot": "left", "start": 0.60, "end": 0.95}])
        prog, bake, rig = self.solved(sid)
        plants = [d for d in bake.diagnostics if d.get("kind") == "world_plant"]
        self.assertEqual(len(plants), 2)
        for row in plants:
            self.assertLessEqual(row["max_slide"], 0.1, row)
            self.assertLessEqual(row["max_twist_deg"], row["twist_limit_deg"] + 1e-6, row)
            # measured against the floor: a planted foot neither hovers nor sinks past the tolerance
            self.assertLessEqual(row["max_vertical_error"], 0.1, row)
            self.assertEqual(row["status"], "passed", row)
        # what an animator sees on the game's floor through the turn and the release after it
        from animation_mcp import kinematics as K
        from animation_mcp.geometry import world_transforms
        from animation_mcp.scene_context import bake_world_roots
        from animation_mcp.world_feet import lowest_corner
        import math

        roots, hrp = bake_world_roots(prog, rig, bake), tuple(prog.context["hrp_offset"])
        floor = prog.context.get("floor_y", 0.0)
        lo, hi = span[0] - 1, min(bake.frames - 1, span[1] + 7)
        feet, speed, turn = {}, {}, {}
        for f in range(lo, hi + 1):
            pos, rot = world_transforms(rig, {j: bake.local_quats[j][f] for j in bake.joints}, bake.root_pos[f])
            for leg in ("Right Leg", "Left Leg"):
                tip = roots[f].point(K.vsub(K.vadd(pos[leg], K.qrot(rot[leg], tuple(rig.leaf_tail(leg)))), hrp))
                low = roots[f].point(K.vsub(lowest_corner(rig, leg, pos, rot), hrp))[1] - floor
                q = K.qmul(roots[f].quat(), rot[leg])
                if f > lo:
                    (pt, _, pq) = feet[leg][-1]
                    speed[leg] = max(speed.get(leg, 0.0), math.hypot(tip[0] - pt[0], tip[2] - pt[2]) * prog.fps)
                    turn[leg] = max(turn.get(leg, 0.0), K.q_angle_deg(pq, q))
                feet.setdefault(leg, []).append((tip, low, q))
        # no leg flips through its hip (the re-review measured 104 deg and 199 studs/s in a frame);
        # a two-frame step on this 600-760 deg/s spin still moves fast
        self.assertLess(max(turn.values()), 80.0, turn)
        self.assertLess(max(speed.values()), 160.0, speed)
        from animation_mcp.engine_fallback import FallbackEngine
        from animation_mcp.schemas import Program

        bare = Program.from_dict(prog.to_dict())
        bare.world_plants = []
        engine = FallbackEngine()
        engine.new_scene(rig.raw, prog.fps)
        engine.solve(bare)
        authored = engine.bake()
        offset = [bake.root_pos[f][1] - authored.root_pos[f][1] for f in range(bake.frames)]
        torso = max(abs(offset[f] - offset[f - 1]) for f in range(lo + 1, hi + 1))
        self.assertLess(torso, 0.1)  # the planting eases the Torso up and down, it does not jolt it
        both_up = [lo + i for i, (r, l) in enumerate(zip(feet["Right Leg"], feet["Left Leg"]))
                   if r[1] > 0.03 and l[1] > 0.03]
        self.assertLessEqual(len(both_up), 8, both_up)  # brief overlaps between quick steps, not a hop
        after = call("critique_motion", session_id=sid, detail=True)["stats"]["world_foot_slide"]
        self.measured["coil_turn"] = dict(
            locks_replaced=replaced,
            plants=[{k: row.get(k) for k in ("foot", "start", "end", "steps", "shuffles", "max_slide", "max_twist_deg",
                                             "max_vertical_error", "max_root_adjustment", "max_step_lift",
                                             "step_floor_travel", "shuffle_travel", "release_frames", "status",
                                             "failed_because")} for row in plants],
            max_foot_speed=round(max(speed.values()), 1), max_leg_turn_per_frame=round(max(turn.values()), 1),
            max_torso_step=round(torso, 4), frames_both_feet_up=both_up,
            world_foot_slide_before=before, world_foot_slide_after=after)

    def test_whirl_root_dynamics_swing_the_hands_and_feet_out(self):
        from animation_mcp import kinematics as K
        from animation_mcp import scene as SC
        from animation_mcp.scene_context import bake_world_roots
        from animation_mcp.geometry import world_transforms
        from animation_mcp.engine_fallback import FallbackEngine
        from animation_mcp.schemas import Program
        import math

        self.addCleanup(self.restore, "V_Open")
        sid = self.sessions["V_Open"]
        call("set_scene_context", session_id=sid, scene_id=self.scene["scene_id"])
        settings = dict(regions={"arms": 0.8, "legs": 1.2}, max_angle=20)
        call("set_polish", session_id=sid, **settings)
        prog, polished, rig = self.solved(sid)
        bare = Program.from_dict(prog.to_dict())
        bare.polish = {}
        engine = FallbackEngine()
        engine.new_scene(rig.raw, prog.fps)
        engine.solve(bare)
        authored = engine.bake()
        record = SC.load_scene(self.scene["scene_id"])
        poser = SC.ScenePoser(record)

        def spread(bake, roots, f):
            axis = poser.pose(f / prog.fps)["caster"].root.p
            pose = {j: bake.local_quats[j][f] for j in bake.joints}
            pos, rot = world_transforms(rig, pose, bake.root_pos[f])
            d = []
            for j in ("Right Arm", "Left Arm", "Right Leg", "Left Leg"):
                tip = roots[f].point(K.vsub(K.vadd(pos[j], K.qrot(rot[j], rig.leaf_tail(j))), (0, 3, 0)))
                d.append(math.hypot(tip[0] - axis[0], tip[2] - axis[2]))
            return sum(d) / 4

        roots_p, roots_a = bake_world_roots(prog, rig, polished), bake_world_roots(prog, rig, authored)
        frames = range(int(round(1.05 * prog.fps)), int(round(1.35 * prog.fps)) + 1)
        gains = [spread(polished, roots_p, f) - spread(authored, roots_a, f) for f in frames]
        mean = sum(gains) / len(gains)
        polish = next(d for d in polished.diagnostics if d.get("kind") == "polish")
        self.measured["whirl"] = dict(settings=dict(prog.polish), frames=[frames[0], frames[-1]],
                                      mean_gain=round(mean, 4), min_gain=round(min(gains), 4),
                                      max_gain=round(max(gains), 4), polish=polish)
        self.assertGreater(min(gains), 0.0, gains)
        self.assertGreaterEqual(mean, 0.1, gains)
        for region in polish["regions"].values():
            self.assertLessEqual(region["peak_offset_deg"], settings["max_angle"] + 1e-6)

    def test_hand_socket_through_luau_matches_the_games_hand_point(self):
        import shutil as sh
        import subprocess
        from animation_mcp.game_context import CF

        lune = sh.which("lune") or str(Path.home() / ".aftman" / "bin" / "lune.exe")
        if not Path(lune).is_file() and not sh.which("lune"):
            self.skipTest("Lune is not installed")
        story = self.context["story"]
        clips = self.context["clock"]["clips"]
        exports = {}
        for clip in ("C_Open", "C_Finale"):
            # the capture was made from the clips as exported: no scene context in their solve
            call("set_scene_context", session_id=self.sessions[clip], clear=True)
            exports[clip] = call("export_socket_tracks", session_id=self.sessions[clip], landmarks=["Right ArmTip"])
        times = {clip: [] for clip in exports}
        rows = []
        for i in range(len(story["s"])):
            s = i / story["fps"]  # the stored s is rounded to 1e-3; samples are i / fps
            clip = "C_Finale" if s >= clips["C_Finale"]["start"] - 1e-6 else "C_Open"
            t = min(max(s - clips[clip]["start"], 0.0), clips[clip]["length"])
            times[clip].append(t)
            rows.append((i, clip, len(times[clip]) - 1))
        harness = Path(self.temp.name) / "hand_socket.luau"
        harness.write_text(HAND_HARNESS, encoding="utf-8")
        args = Path(self.temp.name) / "hand_socket_args.json"
        args.write_text(json.dumps({clip: dict(module=exports[clip]["luau"], times=times[clip]) for clip in exports}))
        result = subprocess.run([lune, "run", str(harness), str(args)], capture_output=True, text=True,
                                encoding="utf-8", timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        sampled = json.loads(result.stdout)
        worst, worst_at = 0.0, None
        for i, clip, k in rows:
            socket = CF.from_components(sampled[clip][k])
            world = (CF.from_components(story["caster"]["root"][i]) * socket).p
            truth = story["caster"]["right_hand_end"][i]
            err = max(abs(a - b) for a, b in zip(world, truth))
            if err > worst:
                worst, worst_at = err, round(i / story["fps"], 4)
        self.measured["hand_socket"] = dict(samples=len(rows), max_error=round(worst, 5), worst_story_time=worst_at,
                                            files={clip: exports[clip]["luau"] for clip in exports})
        self.assertLess(worst, 0.05)


CATCH_BEATS = ["ready", "catch", "shudder", "shudder_back", "still", "hold_end"]


@unittest.skipUnless(MOONSHOT, "set ANIMMCP_MOONSHOT_DIR to the Moonshot project to run its acceptance")
class MoonshotWorkflowAcceptance(unittest.TestCase):
    """The brief's target workflow on scratch copies, from C_Finale r52 to a dry-run import, counting
    the calls; plus M3's edit acceptance against the real history (r53-r58 made by hand)."""

    @classmethod
    def setUpClass(cls):
        from animation_mcp import server as api

        cls.path = Path(MOONSHOT) / "notes" / "animmcp" / "moonshot_context.json"
        cls.context = json.loads(cls.path.read_text(encoding="utf-8"))
        cls.temp = tempfile.TemporaryDirectory()
        state = Path(cls.temp.name) / "state"
        cls.sessions = _copy_sessions(cls.context, state)
        sid = cls.sessions["C_Finale"]
        source_dir = Path(os.environ.get("ANIMMCP_MOONSHOT_SESSIONS", REPO / "exports" / ".sessions"))
        # The brief's setup copies the whole history; r53 and r54 (the user's hand-made fixes) are
        # what a baseline read by revision number would wrongly compare with.
        for rev in (52, 53, 54, 58):
            shutil.copy2(source_dir / sid / f"r{rev}.json", state / sid / f"r{rev}.json")
        shutil.copy2(source_dir / sid / "r52.json", state / f"{sid}.json")  # the state the user reported
        out = os.environ.get("ANIMMCP_ACCEPTANCE_OUT")
        cls.out = Path(out) / "workflow" if out else Path(cls.temp.name) / "exports"
        cls.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": str(state), "ANIMMCP_EXPORT_DIR": str(cls.out)})
        cls.env.start()
        api.registry.shutdown()
        api.registry.live.clear()
        cls.calls = []
        cls.results = cls.run_workflow()

    @classmethod
    def tearDownClass(cls):
        from animation_mcp import server as api

        if os.environ.get("ANIMMCP_ACCEPTANCE_OUT"):
            cls.out.mkdir(parents=True, exist_ok=True)
            summary = dict(calls=cls.calls, results={k: v for k, v in cls.results.items() if k != "edit_raw"})
            (cls.out / "workflow.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        api.registry.shutdown()
        api.registry.live.clear()
        cls.env.stop()
        cls.temp.cleanup()

    @classmethod
    def call(cls, tool_name, **args):
        cls.calls.append(dict(tool=tool_name, args={k: v for k, v in args.items() if k not in ("path",)}))
        return call(tool_name, **args)

    @classmethod
    def run_workflow(cls):
        import asyncio
        import inspect
        from animation_mcp import server as api

        beats = cls.context["clock"]["beats"]
        sid = cls.sessions["C_Finale"]
        pin = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
               "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]},
               "spans": [[beats["grab"], beats["release"]], [beats["catch"], beats["moonRelease"]]]}
        out = {}
        # 1. load the scene: the caster plays C_Open then C_Finale (at r52), the victim its three clips
        out["scene"] = cls.call("load_game_context", path=str(cls.path), actors=ACTORS, pins=[pin], name="Moonshot workflow")
        scene_id = out["scene"]["scene_id"]
        # 2. render the catch through the game's camera, on its clock, at the held frames
        out["catch"] = cls.call("render_shot", scene_id=scene_id, window="catch", label="1_catch_r52")
        # 3. the shot the user saw: from behind the caster's left shoulder (the words stand-in)
        out["old_shot"] = cls.call("render_shot", scene_id=scene_id, window="catch", camera=STANDIN, label="2_old_shot_r52")
        # not one of the six: the same frames through the panel fit, so the record shows both readings of the panel
        out["old_shot_panel_fit"] = call("render_shot", scene_id=scene_id, window="catch", camera=PANEL_FIT,
                                         label="2b_old_shot_r52_panel_fit")
        # 4. fix the six catch beats in one call, naming the revision the scene showed (r52; this
        # code opens it as r53, the same plan, and that revision is the edit's baseline)
        shown = next(r["revision"] for r in out["old_shot"]["revisions"] if r["clip"] == "C_Finale")
        args = dict(session_id=sid, expected_revision=shown, beats=CATCH_BEATS,
                    add={"pelvis.turn": 14, "right_hand.at": [0.65, 0.05, 0]})
        cls.calls.append(dict(tool="edit_poses", args={k: v for k, v in args.items()}))
        result = api.mcp._tool_manager.get_tool("edit_poses").fn(**args)
        out["edit_raw"] = asyncio.run(result) if inspect.isawaitable(result) else result
        out["edit"] = json.loads(out["edit_raw"])
        # 5. re-render
        out["catch_fixed"] = cls.call("render_shot", scene_id=scene_id, window="catch", label="3_catch_fixed")
        # 6. import as a dry run to the stable path the game references
        out["import"] = cls.call("import_animation_to_studio", studio_id="", session_id=sid,
                                 expected_revision=out["edit"]["revision"], target_path="ReplicatedStorage.Moonshot.Clips",
                                 name="C_Finale", replace=True, dry_run=True)
        return out

    def test_six_calls_from_the_reported_state_to_an_import_payload(self):
        # every tool call the workflow makes goes through cls.call or is appended there: six in all
        self.assertEqual([c["tool"] for c in self.calls],
                         ["load_game_context", "render_shot", "render_shot", "edit_poses", "render_shot",
                          "import_animation_to_studio"])
        self.assertEqual(self.calls[3]["args"]["expected_revision"], 52)

    def test_the_edit_diffs_against_the_reported_plan_not_the_hand_made_history(self):
        sid = self.sessions["C_Finale"]
        state = Path(os.environ["ANIMMCP_STATE_DIR"])
        source_dir = Path(os.environ.get("ANIMMCP_MOONSHOT_SESSIONS", REPO / "exports" / ".sessions"))
        r52 = json.loads((source_dir / sid / "r52.json").read_text(encoding="utf-8"))["plan"]
        parent = json.loads((state / sid / "r53.json").read_text(encoding="utf-8"))
        from animation_mcp.schemas import Plan

        same = Plan.from_dict(parent["plan"]).to_dict() == Plan.from_dict(r52).to_dict()
        self.assertTrue(same)  # the opened r52 (in this code's schema), saved as r53 before the edit
        edit = self.results["edit"]
        self.assertEqual(edit["revision"], 54)
        self.assertNotIn("warnings_baseline", edit)

    def test_the_shot_the_user_saw_flags_the_grip_and_notes_the_back_to_the_lens(self):
        summary = self.results["old_shot"]["summary"]
        self.assertIn("contact:grip", summary["flagged"])
        self.assertIn("back_to_lens:caster", summary["noted"])
        caster = self.results["old_shot"]["revisions"]
        self.assertTrue(any(r["clip"] == "C_Finale" and r.get("solved_in_memory") for r in caster))

    def test_one_edit_reproduces_the_hand_made_r58_and_reports_only_what_changed(self):
        import math

        sid = self.sessions["C_Finale"]
        plan = call("get_plan", session_id=sid)["plan"]
        source_dir = Path(os.environ.get("ANIMMCP_MOONSHOT_SESSIONS", REPO / "exports" / ".sessions"))
        r58 = json.loads((source_dir / sid / "r58.json").read_text(encoding="utf-8"))["plan"]
        mine = {b["id"]: b["body"] for b in plan["beats"] if b["id"] in CATCH_BEATS}
        theirs = {b["id"]: b["body"] for b in r58["beats"] if b["id"] in CATCH_BEATS}
        turn = max(abs(mine[b]["pelvis"]["turn"] - theirs[b]["pelvis"]["turn"]) for b in CATCH_BEATS)
        hand = max(math.dist(mine[b]["right_hand"]["at"], theirs[b]["right_hand"]["at"]) for b in CATCH_BEATS)
        self.assertLess(turn, 0.5)
        self.assertLess(hand, 0.02)
        for b in CATCH_BEATS:  # lean, tilt and offset untouched
            self.assertEqual({k: v for k, v in mine[b]["pelvis"].items() if k != "turn"},
                             {k: v for k, v in theirs[b]["pelvis"].items() if k != "turn"})
        raw = self.results["edit_raw"]
        self.assertLess(len(raw.encode("utf-8")), 1500)
        edit = self.results["edit"]
        self.assertEqual(edit["warnings"], [])  # nothing new; worsened ones by key, unchanged only counted
        self.assertGreater(edit["warnings_unchanged"], 0)
        self.__class__.measured = dict(turn=round(turn, 4), hand=round(hand, 4), bytes=len(raw.encode("utf-8")))
        self.results["edit_measured"] = self.measured

    def test_the_fixed_catch_reads_through_the_game_camera(self):
        fixed = self.results["catch_fixed"]["summary"]
        before = self.results["catch"]["summary"]
        self.results["catch_flags"] = dict(r52=before, fixed=fixed)
        self.assertNotIn("contact:grip", fixed["flagged"])

    def test_dry_run_import_payload_targets_the_stable_path(self):
        imp = self.results["import"]
        self.assertEqual(imp["status"], "dry_run")
        self.assertFalse(imp["studio_touched"])
        self.assertEqual(imp["target"], "ReplicatedStorage.Moonshot.Clips.C_Finale")
        self.assertEqual(imp["attributes"]["AnimMCPRevision"], self.results["edit"]["revision"])
        self.assertTrue(Path(imp["payload_file"]).is_file())


TIMEMAP_HARNESS = r'''
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local process = require("@lune/process")
local args = serde.decode("json", fs.readFile(process.args[1]))
local Beats = luau.load(fs.readFile(args.beats), { debugName = "Beats" })()
-- the game's own TimeMap, requiring the exported module as its sibling Beats
local env = setmetatable({ script = { Parent = { Beats = "Beats" } }, require = function() return Beats end },
	{ __index = _G })
local TimeMap = luau.load(fs.readFile(args.timemap), { debugName = "TimeMap", environment = env })()
local tm = TimeMap.new()
local out = { story = {}, real = {}, duration = tm.duration, windows = #Beats.windows }
for i, r in args.r do out.story[i] = tm:story(r) end
for i, s in args.s do out.real[i] = tm:real(s) end
print(serde.encode("json", out))
'''


@unittest.skipUnless(MOONSHOT, "set ANIMMCP_MOONSHOT_DIR to the Moonshot project to run its acceptance")
class MoonshotChainAcceptance(unittest.TestCase):
    """M5 on the real clips: the chains' seams measured (the victim's first one fixed), and the game's
    beat sheet (the context's clock) round-tripped through import and export, the exported Beats
    module driving the game's own TimeMap under Lune. Sessions are edited, so this class has copies."""

    SEAMS = {"victim": {"V_Open>V_Flight": "continuous", "V_Flight>V_Finale": "continuous"},
             "caster": {"C_Open>C_Finale": "cut"}}
    ALIASES = {"catch": ["Caught"], "moonRelease": ["Launch", "release"]}

    @classmethod
    def setUpClass(cls):
        from animation_mcp import server as api

        cls.path = Path(MOONSHOT) / "notes" / "animmcp" / "moonshot_context.json"
        cls.context = json.loads(cls.path.read_text(encoding="utf-8"))
        cls.temp = tempfile.TemporaryDirectory()
        state = Path(cls.temp.name) / "state"
        cls.sessions = _copy_sessions(cls.context, state)
        out = os.environ.get("ANIMMCP_ACCEPTANCE_OUT")
        cls.out = Path(out) / "m5" if out else Path(cls.temp.name) / "exports"
        cls.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": str(state), "ANIMMCP_EXPORT_DIR": str(cls.out)})
        cls.env.start()
        api.registry.shutdown()
        api.registry.live.clear()
        cls.scene = call("load_game_context", path=str(cls.path), actors=ACTORS, name="Moonshot M5",
                         seams=cls.SEAMS)["scene_id"]
        cls.measured = {}

    @classmethod
    def tearDownClass(cls):
        from animation_mcp import server as api

        if os.environ.get("ANIMMCP_ACCEPTANCE_OUT"):
            cls.out.mkdir(parents=True, exist_ok=True)
            (cls.out / "m5_measured.json").write_text(json.dumps(cls.measured, indent=1), encoding="utf-8")
        api.registry.shutdown()
        api.registry.live.clear()
        cls.env.stop()
        cls.temp.cleanup()

    def seams(self, actor):
        report = call("check_chain", scene_id=self.scene, actor=actor, clip_revisions=dict(CLIPS))
        return report, {s["seam"]: s for s in report["chains"][actor]["seams"]}

    def test_the_victims_continuous_seams_are_measured(self):
        report, seams = self.seams("victim")
        self.assertEqual(sorted(seams), ["V_Flight>V_Finale", "V_Open>V_Flight"])
        for name, seam in seams.items():
            with self.subTest(seam=name):
                self.assertEqual(seam["kind"], "continuous")
                self.assertLess(seam["pose_deg"][0], 0.01)  # the clips meet in pose
                self.assertGreater(seam["velocity_jump_deg_s"][0], 60)  # but not in angular velocity
                self.assertTrue(any("angular velocity changes" in f for f in seam["flags"]))
        self.assertIn("the game camera cuts at the handoff, which hides most of it", seams["V_Flight>V_Finale"]["notes"])
        self.__class__.measured["victim_seams"] = {n: dict(pose_deg=s["pose_deg"], velocity_jump_deg_s=s["velocity_jump_deg_s"],
                                                           camera=s.get("camera"), handoff=s["handoff"])
                                                   for n, s in seams.items()}
        if os.environ.get("ANIMMCP_ACCEPTANCE_OUT"):
            self.out.mkdir(parents=True, exist_ok=True)
            shutil.copy2(report["report_file"], self.out / "victim_seam_report.json")

    def test_the_casters_cut_is_noted_and_small_on_screen(self):
        _, seams = self.seams("caster")
        seam = seams["C_Open>C_Finale"]
        self.assertEqual(seam["flags"], [])
        self.assertGreater(seam["pose_deg"][0], 90)  # C_Open's held dash pose against C_Finale's landing
        self.assertTrue(seam["outgoing"]["held"])
        self.assertLess(seam["camera"]["screen_height"], 0.1)
        self.__class__.measured["caster_seam"] = dict(pose_deg=seam["pose_deg"], camera=seam["camera"],
                                                      notes=seam["notes"])

    def test_fix_seam_closes_the_victims_first_seam(self):
        sid = self.sessions["V_Flight"]
        try:
            out = call("fix_seam", session_id=sid, scene_id=self.scene, seam="V_Open>V_Flight")
            self.assertGreater(out["before"]["velocity_jump_deg_s"], 1000)
            self.assertLess(out["after"]["velocity_jump_deg_s"], 60)
            self.assertLess(out["after"]["pose_deg"], 0.05)
            self.assertEqual(out["after"]["flags"], [])
            sheet = call("render_chain", scene_id=self.scene, actor="victim", label="fixed")
            self.__class__.measured["fix_seam"] = {k: out[k] for k in ("side", "mode", "span", "matched",
                                                                        "peak_offset_deg", "before", "after")}
            self.__class__.measured["fix_seam"]["chain_sheet"] = sheet["sheet"]
        finally:
            _drop(sid)
            state = Path(os.environ["ANIMMCP_STATE_DIR"])
            shutil.copy2(state / sid / f"r{CLIPS['V_Flight']}.json", state / f"{sid}.json")

    def test_the_games_beat_sheet_round_trips_and_drives_the_games_timemap(self):
        import subprocess

        imported = call("import_beat_sheet", scene_id=self.scene, path=str(self.path), aliases=self.ALIASES)
        self.assertTrue(imported["changes"]["same"])
        exported = call("export_beat_sheet", scene_id=self.scene, out_dir=str(self.out / "beat_sheet"))
        sheet = json.loads(Path(exported["json"]).read_text(encoding="utf-8"))
        self.assertEqual(sheet, self.context["clock"])  # without loss
        clock = self.context["clock"]
        rs = [i * clock["real_duration"] / 400 for i in range(401)]
        ss = [i * clock["story_end"] / 400 for i in range(401)]
        args = Path(self.temp.name) / "timemap_args.json"
        args.write_text(json.dumps(dict(beats=exported["luau"], r=rs, s=ss,
                                        timemap=str(Path(MOONSHOT) / "src" / "Moonshot" / "TimeMap.luau"))))
        harness = Path(self.temp.name) / "timemap_check.luau"
        harness.write_text(TIMEMAP_HARNESS, encoding="utf-8")
        lune = shutil.which("lune") or str(Path.home() / ".aftman" / "bin" / "lune.exe")
        result = subprocess.run([lune, "run", str(harness), str(args)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lua = json.loads(result.stdout)
        from animation_mcp.game_context import Clock

        python = Clock(clock)
        story = max(abs(a - python.story(r)) for a, r in zip(lua["story"], rs))
        real = max(abs(a - python.real(s)) for a, s in zip(lua["real"], ss))
        self.assertLess(story, 0.001)
        self.assertLess(real, 0.001)
        self.assertEqual(lua["windows"], len(clock["windows"]))
        self.__class__.measured["beat_sheet"] = dict(
            identical=True, story_max_err=story, real_max_err=real, files=dict(json=exported["json"], luau=exported["luau"]),
            clips={c: dict(markers=r["markers"], key_poses_off=r["key_poses_off"],
                           retime={k: v for k, v in (r.get("retime") or {}).items()
                                   if k in ("moves", "left_out", "applicable", "why", "would_leave_off")})
                   for c, r in imported["clips"].items()})


@unittest.skipUnless(MOONSHOT, "set ANIMMCP_MOONSHOT_DIR to the Moonshot project to run its acceptance")
class MoonshotPackageAcceptance(unittest.TestCase):
    """M6 on the real scene: every clip solved in dependency order, then the scene exported as one
    package that reloads into an identical scene, its Luau loader checked against Python under Lune."""

    @classmethod
    def setUpClass(cls):
        from animation_mcp import server as api

        cls.path = Path(MOONSHOT) / "notes" / "animmcp" / "moonshot_context.json"
        cls.context = json.loads(cls.path.read_text(encoding="utf-8"))
        cls.temp = tempfile.TemporaryDirectory()
        state = Path(cls.temp.name) / "state"
        cls.sessions = _copy_sessions(cls.context, state)
        out = os.environ.get("ANIMMCP_ACCEPTANCE_OUT")
        cls.out = Path(out) / "m6" if out else Path(cls.temp.name) / "exports"
        cls.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": str(state), "ANIMMCP_EXPORT_DIR": str(cls.out)})
        cls.env.start()
        api.registry.shutdown()
        api.registry.live.clear()
        beats = cls.context["clock"]["beats"]
        pin = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
               "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]},
               "spans": [[beats["grab"], beats["release"]], [beats["catch"], beats["moonRelease"]]]}
        cls.scene = call("load_game_context", path=str(cls.path), actors=ACTORS, pins=[pin], name="Moonshot",
                         seams=MoonshotChainAcceptance.SEAMS)["scene_id"]
        cls.measured = {}

    @classmethod
    def tearDownClass(cls):
        from animation_mcp import server as api

        if os.environ.get("ANIMMCP_ACCEPTANCE_OUT"):
            cls.out.mkdir(parents=True, exist_ok=True)
            (cls.out / "m6_measured.json").write_text(json.dumps(cls.measured, indent=1), encoding="utf-8")
        api.registry.shutdown()
        api.registry.live.clear()
        cls.env.stop()
        cls.temp.cleanup()

    def test_the_scene_exports_and_reloads_identically_with_a_loader_that_matches(self):
        import subprocess
        import time

        from animation_mcp import kinematics as K
        from animation_mcp import scene as SC
        from animation_mcp import scene_package as PK
        from animation_mcp.game_context import Clock

        folder = self.out / "scene_package"
        if folder.exists():
            shutil.rmtree(folder)
        started = time.perf_counter()
        out = call("export_scene_package", scene_id=self.scene, out_dir=str(folder),
                   target_path="ReplicatedStorage.Moonshot.Clips")
        seconds = time.perf_counter() - started
        self.assertEqual(out["clips"]["C_Finale"]["path"], "ReplicatedStorage.Moonshot.Clips.C_Finale")
        back = call("load_scene_package", path=str(folder))
        self.assertTrue(back["identical"])
        source, loaded = SC.ScenePoser(SC.load_scene(self.scene)), SC.ScenePoser(SC.load_scene(back["scene_id"]))
        worst = 0.0
        for i in range(0, 625, 5):
            a, b = source.pose(i / 60), loaded.pose(i / 60)
            for actor in a:
                for part in ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"):
                    worst = max(worst, K.vdist(a[actor].part_frame(part).p, b[actor].part_frame(part).p))
        self.assertEqual(worst, 0.0)
        manifest = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        clock = Clock(json.loads((folder / "clock.json").read_text(encoding="utf-8")))
        rs = [i * clock.duration / 300 for i in range(301)]
        ss = [i * clock.story_end / 300 for i in range(301)]
        args = Path(self.temp.name) / "loader_args.json"
        args.write_text(json.dumps(dict(dir=str(folder / "luau"), r=rs, s=ss, actors=list(manifest["actors"]),
                                        landmarks=manifest["landmarks"])))
        from test_scene_package import LOADER_HARNESS, _components, _gap

        harness = Path(self.temp.name) / "loader_check.luau"
        harness.write_text(LOADER_HARNESS, encoding="utf-8")
        lune = shutil.which("lune") or str(Path.home() / ".aftman" / "bin" / "lune.exe")
        result = subprocess.run([lune, "run", str(harness), str(args)], capture_output=True, text=True, timeout=600)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
        lua = json.loads(result.stdout)
        roots = {a: json.loads((folder / "roots" / f"{a}.json").read_text()) for a in manifest["actors"]}
        sockets = {a: json.loads((folder / "sockets" / f"{a}.json").read_text()) for a in manifest["actors"]}
        camera = json.loads((folder / "camera.json").read_text())
        meta = dict(actors=manifest["actors"])
        errors = dict(
            story=max(abs(x - clock.story(r)) for x, r in zip(lua["story"], rs)),
            real=max(abs(x - clock.real(s)) for x, s in zip(lua["real"], ss)),
            root=max(_gap(lua["root"][a][i], _components(*PK.sample_root(roots[a], s)))
                     for a in roots for i, s in enumerate(ss)),
            socket=max(_gap(lua["socket"][f"{a}|{m}"][i], _components(*PK.sample_socket(meta, sockets[a], a, m, s)))
                       for a in roots for m in manifest["landmarks"][a] for i, s in enumerate(ss)),
            camera=max(_gap(lua["camera"][i][0], _components(*PK.camera_at(camera, r)[:2])) for i, r in enumerate(rs)))
        for key, value in errors.items():
            with self.subTest(sampler=key):
                self.assertLess(value, 0.001)
        # between its 60 Hz samples the packaged root is a lerp; the scene's own root is a curve
        between = max(K.vdist(PK.sample_root(roots[a], (i + 0.5) / 60)[0], source.pose((i + 0.5) / 60)[a].root.p)
                      for a in roots for i in range(0, 624, 3))
        self.__class__.measured["package"] = dict(
            folder=str(folder), export_seconds=round(seconds, 2), files=out["files"], identical=back["identical"],
            reload_max_part_distance=worst, luau_vs_python=errors, root_between_samples_vs_scene=between,
            luau_kb={p.name: round(p.stat().st_size / 1024) for p in (folder / "luau").rglob("*.luau")})

    def test_solve_scene_solves_the_caster_before_the_victim(self):
        out = call("solve_scene", scene_id=self.scene)
        self.assertEqual(out["order"], ["caster", "victim"])
        solved = [r["clip"] for r in out["clips"]]
        self.assertEqual(solved, ["C_Open", "C_Finale", "V_Open", "V_Flight", "V_Finale"])
        self.__class__.measured["solve_scene"] = [{k: r.get(k) for k in ("clip", "revision", "engine", "frames",
                                                                         "warnings_unchanged")} for r in out["clips"]]


@unittest.skipUnless(MOONSHOT, "set ANIMMCP_MOONSHOT_DIR to the Moonshot project to run its acceptance")
class MoonshotViewerAcceptance(unittest.TestCase):
    """M7 on the real scene: the scrubbable viewer exports and serves, every frame is the scene at its camera
    sample, and the catch plays from the catch camera with frames that match render_shot's at the samples
    (headless Chrome or Edge; skipped without one)."""

    @classmethod
    def setUpClass(cls):
        from animation_mcp import server as api

        cls.path = Path(MOONSHOT) / "notes" / "animmcp" / "moonshot_context.json"
        cls.context = json.loads(cls.path.read_text(encoding="utf-8"))
        cls.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # a browser may linger a moment
        state = Path(cls.temp.name) / "state"
        _copy_sessions(cls.context, state)
        out = os.environ.get("ANIMMCP_ACCEPTANCE_OUT")
        cls.out = Path(out) / "m7" if out else Path(cls.temp.name) / "exports"
        cls.env = patch.dict(os.environ, {"ANIMMCP_STATE_DIR": str(state), "ANIMMCP_EXPORT_DIR": str(cls.out)})
        cls.env.start()
        api.registry.shutdown()
        api.registry.live.clear()
        beats = cls.context["clock"]["beats"]
        pin = {"id": "grip", "actor": "victim", "point": {"joint": "Head", "offset": [0, 0.5, 0]},
               "target": {"actor": "caster", "landmark": "Right ArmTip", "offset": [0, -0.47, 0]},
               "spans": [[beats["grab"], beats["release"]], [beats["catch"], beats["moonRelease"]]]}
        cls.scene = call("load_game_context", path=str(cls.path), actors=ACTORS, pins=[pin], name="Moonshot",
                         seams=MoonshotChainAcceptance.SEAMS)["scene_id"]
        call("update_scene", scene_id=cls.scene,
             cameras={"old_air_rush_standin": STANDIN, "old_air_rush_panelfit": PANEL_FIT})
        from animation_mcp import http_serve

        real = http_serve._bind  # any free port: a running MCP server keeps 8973 for the Studio plugin
        cls.binding = patch.object(http_serve, "_bind", lambda root, port: real(root, 0))
        cls.binding.start()
        cls.viewer = call("export_scene_viewer", scene_id=cls.scene)
        cls.measured = {}

    @classmethod
    def tearDownClass(cls):
        from animation_mcp import http_serve
        from animation_mcp import server as api

        if os.environ.get("ANIMMCP_ACCEPTANCE_OUT"):
            cls.out.mkdir(parents=True, exist_ok=True)
            (cls.out / "m7_measured.json").write_text(json.dumps(cls.measured, indent=1), encoding="utf-8")
        http_serve.stop()
        cls.binding.stop()
        api.registry.shutdown()
        api.registry.live.clear()
        cls.env.stop()
        cls.temp.cleanup()

    def data(self):
        text = (Path(self.viewer["folder"]) / "data.js").read_text(encoding="utf-8")
        return json.loads(text[text.index("{"):text.rindex("}") + 1])

    def test_the_viewer_exports_serves_and_every_frame_is_the_scene(self):
        import urllib.request

        from animation_mcp import kinematics as K
        from animation_mcp import scene as SC
        from animation_mcp import scene_viewer as VW
        from animation_mcp.shot_render import resolve_camera

        out = self.viewer
        self.assertEqual(out["cameras"][:2], ["game", "old_air_rush_standin"])
        self.assertEqual(out["cameras"][-1], "orbit")
        self.assertEqual(out["seams"], 3)
        for name in ("index.html", "data.js", "viewer.js", "viewer.css"):
            with urllib.request.urlopen(out["url"].replace("index.html", name), timeout=20) as r:
                self.assertEqual(r.status, 200)
        data = self.data()
        record = SC.load_scene(self.scene)
        poser = SC.ScenePoser(record)
        worst = dict(position=0.0, angle=0.0, camera=0.0)
        for k in range(0, data["frames"], 7):
            r = data["r0"] + k / data["rate"]
            poses = poser.pose(poser.clock.story(r))
            for a in data["actors"]:
                for part in a["parts"]:
                    mine, exact = VW.part_at(data, a["name"], part["name"], k), poses[a["name"]].part_frame(part["name"])
                    worst["position"] = max(worst["position"], K.vdist(mine.p, exact.p))
                    worst["angle"] = max(worst["angle"], K.q_angle_deg(mine.quat(), exact.quat()))
            frame, fov, shot = VW.camera_at(data, k)
            game, game_fov, game_shot = resolve_camera(None, record, poser, r)
            self.assertEqual((fov, shot), (game_fov, game_shot))
            worst["camera"] = max(worst["camera"], K.vdist(frame.p, game.p))
        self.assertLess(worst["position"], 1e-4)
        self.assertLess(worst["angle"], 0.01)
        self.assertLess(worst["camera"], 1e-4)
        folder = Path(out["folder"])
        self.__class__.measured["export"] = dict(
            seconds=out["seconds"], frames=out["samples"], url=out["url"], serve_command=out["serve_command"],
            kb={p.name: round(p.stat().st_size / 1024, 1) for p in folder.iterdir()},
            flags=out["flags"], notes=out["notes"], markers=out["markers"], seams=out["seams"],
            seams_flagged=out["seams_flagged"], frame_vs_scene=worst)

    def test_the_catch_plays_from_the_catch_camera_and_matches_render_shot_at_the_samples(self):
        import math

        from PIL import Image, ImageChops, ImageDraw

        import viewer_capture as VC
        from animation_mcp import scene as SC
        from animation_mcp.raycast import PinholeCamera
        from animation_mcp.shot_render import render_frame, resolve_camera

        chrome = VC.browser()
        if not chrome:
            self.skipTest("no Chrome or Edge for the headless capture (set ANIMMCP_CHROME)")
        record = SC.load_scene(self.scene)
        poser = SC.ScenePoser(record)
        clock = poser.clock
        data = self.data()
        rate = data["rate"]
        catch = clock.window("catch")
        first = math.ceil((catch["rStart"] - data["r0"]) * rate - 1e-6)
        last = math.floor((catch["rEnd"] - data["r0"]) * rate + 1e-6)
        samples = sorted({first + round(i * (last - first) / 7) for i in range(8)})
        width, height = 480, 270
        rs = [i * clock.duration / 300 for i in range(301)]
        ss = [i * clock.story_end / 300 for i in range(301)]
        folder = Path(self.viewer["folder"])
        base = SC.export_base().resolve()
        root = self.viewer["url"][:self.viewer["url"].index("/", len("http://"))]
        work = Path(self.temp.name) / "capture"

        def play(camera, name):
            return VC.capture(chrome, folder, base, root, dict(camera=camera, play=True, first=first, last=last,
                                                               samples=samples, width=width, height=height, r=rs, s=ss),
                              work, name)
        shot = play("shot:catch", "catch_camera")
        game = play("game", "game_camera")
        clock_err = dict(story=max(abs(a - clock.story(r)) for a, r in zip(shot["clock"]["story"], rs)),
                         real=max(abs(a - clock.real(s)) for a, s in zip(shot["clock"]["real"], ss)))
        self.assertLess(max(clock_err.values()), 1e-9)
        # every frame of the window was shown once, in order, at 1x, through either camera
        self.assertEqual(shot["visited"], list(range(first, last + 1)))
        self.assertEqual(game["visited"], list(range(first, last + 1)))
        self.assertEqual(shot["end"]["shot"], "catch")
        rows, sheets = [], []
        for k in samples:
            frame = shot["frames"][str(k)]
            r = data["r0"] + k / rate
            cam_frame, fov, _ = resolve_camera({"shot": "catch"}, record, poser, r)
            cam = PinholeCamera(cam_frame, fov, width, height)
            poses = poser.pose(clock.story(r))
            ref, _, _ = render_frame(poses, cam, floor_y=poser.floor_y, contacts=[], held=False, label_lines=[],
                                     checks=False, annotate=False)
            ref = ref.convert("RGB")
            view = frame["image"]
            diff = VC.difference(view, ref)
            projection = max(abs(a - b) for actor, pose in poses.items() for part in pose.rig.raw["parts"]
                             for a, b in zip(cam.project(pose.part_frame(part).p)[:2], frame["projection"][f"{actor}|{part}"]))
            through_game = game["frames"][str(k)]
            row = dict(r=round(r, 4), s=round(clock.story(r), 4), shot=frame["state"]["shot"], fov=frame["state"]["fov"],
                       game_camera_shot=through_game["state"]["shot"],
                       game_camera_same_image=VC.difference(through_game["image"], view)["identical_pct"] == 100.0,
                       projection_px=projection, **diff)
            rows.append(row)
            with self.subTest(r=r):
                self.assertEqual((row["shot"], row["fov"]), ("catch", fov))
                # inside the catch the game camera is the catch camera: the same frame, pixel for pixel
                self.assertEqual(row["game_camera_shot"], "catch")
                self.assertTrue(row["game_camera_same_image"])
                # only edges and rounding differ from render_shot's frame
                self.assertLess(row["over2_pct"], 0.5)
                self.assertLess(row["over24_pct"], 0.5)
                self.assertLess(projection, 0.01)
            sheet = Image.new("RGB", (width * 3 + 8, height + 22), (12, 12, 16))
            for i, img in enumerate((ref, view, ImageChops.difference(view, ref).point(lambda v: min(255, v * 4)))):
                sheet.paste(img, (i * (width + 4), 22))
            draw = ImageDraw.Draw(sheet)
            draw.text((6, 5), f"render_shot  r {r:.3f}  s {row['s']:.3f}  shot camera catch", fill=(236, 238, 242))
            draw.text((width + 10, 5), f"viewer  identical {row['identical_pct']}%", fill=(236, 238, 242))
            draw.text((2 * width + 14, 5), f"difference x4  >2 levels: {row['over2_pct']}%", fill=(236, 238, 242))
            sheets.append(sheet)
        capture = self.out / "m7_capture"
        capture.mkdir(parents=True, exist_ok=True)
        full = Image.new("RGB", (sheets[0].width, (sheets[0].height + 4) * len(sheets)), (0, 0, 0))
        for i, sheet in enumerate(sheets):
            full.paste(sheet, (0, i * (sheet.height + 4)))
        full.save(capture / "catch_viewer_vs_render_shot.png")
        # the findings shown follow the camera: through the stand-in for the shot the user saw, the grip is hidden
        standin = VC.capture(chrome, folder, base, root, dict(camera="saved:old_air_rush_standin", samples=[first, samples[3]],
                                                              width=width, height=height), work, "standin")
        found = {k: sorted({f["key"] for f in v["checks"]["flags"]}) for k, v in standin["frames"].items()}
        for k, v in standin["frames"].items():
            with self.subTest(standin_frame=k):
                self.assertEqual(v["checks"]["source"], "saved camera old_air_rush_standin")
                self.assertIn("contact:grip", found[k])
        self.__class__.measured["catch"] = dict(frames=rows, page_clock_vs_python=clock_err, browser=Path(chrome).name,
                                                played=dict(first=first, last=last, shown=len(shot["visited"]),
                                                            seconds_at_1x=round((last - first) / rate, 3)),
                                                standin_flags=found, sheet=str(capture / "catch_viewer_vs_render_shot.png"))


HAND_HARNESS = r'''
local roblox = require("@lune/roblox")
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local process = require("@lune/process")
local args = serde.decode("json", fs.readFile(process.args[1]))
local env = setmetatable({ CFrame = roblox.CFrame }, { __index = _G })
local out = {}
for clip, job in args do
	local Sockets = luau.load(fs.readFile(job.module), { debugName = clip, environment = env })()
	local rows = {}
	for _, t in job.times do
		table.insert(rows, { Sockets.sample("Right ArmTip", t):GetComponents() })
	end
	out[clip] = rows
end
print(serde.encode("json", out))
'''


if __name__ == "__main__":
    unittest.main()
