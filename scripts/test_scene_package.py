"""Whole scenes (M6): solving every actor in dependency order, and the scene package with its Luau
loader, on small synthetic fixtures."""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import kinematics as K
from animation_mcp import scene as SC
from animation_mcp import scene_context as CX
from animation_mcp import scene_package as PK
from animation_mcp import server as api
from animation_mcp.game_context import CF, CameraTrack, Clock
from test_game_context import call, synthetic_context_dict
from test_scene_context import GRIP, ContextBase

LUNE = shutil.which("lune") or (str(Path.home() / ".aftman" / "bin" / "lune.exe")
                                if (Path.home() / ".aftman" / "bin" / "lune.exe").is_file() else None)
RBXMX_READER = """local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local model = roblox.deserializeModel(fs.readFile(process.args[1]))
local loader = model[1]
print(loader.Name, loader.ClassName, loader:FindFirstChild("Data").Name)
"""
HOLD = [{"id": "hold", "kind": "position", "chain": "arm_l", "from_beat": "pose_0", "to_beat": "pose_1",
         "target_partner": {"actor": "caster", "point": "Right ArmTip"}}]


class SolveScene(ContextBase):
    def test_partners_are_solved_first_and_what_depends_on_them_is_re_taken(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        call("set_object_constraints", session_id=victim, objects={}, constraints=HOLD)
        call("edit_poses", session_id=caster, beats=["pose_1"], add={"right_hand.at": [0.3, 0, 0]})
        self.assertTrue(call("get_session_status", session_id=victim)["scene_context"]["stale"])
        out = call("solve_scene", scene_id=scene["scene_id"])
        self.assertEqual(out["order"], ["caster", "victim"])
        rows = {r["actor"]: r for r in out["clips"]}
        self.assertNotIn("refreshed", rows["caster"])  # no context of its own
        self.assertEqual(rows["victim"]["refreshed"], dict(context=True, partner_targets=["partner_caster_Right_ArmTip"]))
        self.assertFalse(call("get_session_status", session_id=victim)["scene_context"]["stale"])
        session = api.registry.resolve(victim)
        _, fresh = CX.materialise_partner(session.plan.context, {"actor": "caster", "point": "Right ArmTip"},
                                          session.plan.fps, session.program.frames, victim)
        self.assertEqual(session.plan.objects["partner_caster_Right_ArmTip"]["keys"], fresh["keys"])
        again = call("solve_scene", scene_id=scene["scene_id"])  # nothing moved: nothing re-taken
        self.assertFalse(any("refreshed" in r for r in again["clips"]))

    def test_a_gaze_on_a_partner_keeps_its_eye_shift_when_re_taken(self):
        scene, caster, victim = self.scene_with()
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        call("hold_gaze", session_id=victim, from_beat="pose_0", to_beat="pose_1",
             target_partner={"actor": "caster"})  # the default point: the head's centre
        before = api.registry.resolve(victim).plan.objects["gaze_target"]
        call("edit_poses", session_id=caster, beats=["pose_0"], add={"pelvis.turn": 5})
        call("solve_scene", scene_id=scene["scene_id"])
        after = api.registry.resolve(victim).plan.objects["gaze_target"]
        self.assertEqual(after["partner"]["shift"], before["partner"]["shift"])
        session = api.registry.resolve(victim)
        _, fresh = CX.materialise_partner(session.plan.context, {"actor": "caster"},
                                          session.plan.fps, session.program.frames, victim)
        self.assertEqual(fresh["partner"]["point"], {"joint": "Head", "offset": [0.0, 0.5, 0.0]})
        shift = before["partner"]["shift"]
        self.assertEqual(after["keys"][0]["position"], [round(a + b, 6) for a, b in zip(fresh["keys"][0]["position"], shift)])

    def test_a_gaze_on_a_pinned_head_shows_stale_at_once_and_solve_scene_settles_it(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])  # the victim's root follows its head
        call("set_scene_context", session_id=victim, scene_id=scene["scene_id"])
        call("solve_animation", session_id=victim)
        out = call("hold_gaze", session_id=victim, from_beat="pose_0", to_beat="pose_1",
                   target_partner={"actor": "caster"})
        early = out["scene_context"]  # the gaze will turn the head that places the root the target was taken from
        self.assertTrue(early["stale"], early)
        self.assertTrue(any(row["what"] == "own pose" for row in early["changed"]), early)
        rows = {r["clip"]: r for r in call("solve_scene", scene_id=scene["scene_id"])["clips"]}
        status = call("get_session_status", session_id=victim)["scene_context"]
        self.assertFalse(status["stale"], (status, rows["V_Hang"].get("refreshed")))  # one call settles it

    def test_a_scene_pinned_revision_is_skipped(self):
        scene, caster, victim = self.scene_with()
        rev = call("get_session_status", session_id=caster)["revision"]
        call("update_scene", scene_id=scene["scene_id"], clips={"C_Move": rev})
        out = call("solve_scene", scene_id=scene["scene_id"], critique=True)
        rows = {r["clip"]: r for r in out["clips"]}
        self.assertIn("pins", rows["C_Move"]["skipped"])
        self.assertIn(rows["V_Hang"]["critique"]["mechanical_status"], ("passed", "warning", "failed"))


class Package(ContextBase):
    def exported(self, **args):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("add_markers", session_id=caster, markers=[{"at_beat": "pose_1", "name": "Grip", "offset": 0.05}])
        folder = Path(self.temp.name) / "package"
        out = call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(folder), **args)
        return scene, caster, victim, folder, out

    def test_the_package_holds_what_a_game_needs_and_reloads_identically(self):
        scene, caster, victim, folder, out = self.exported(target_path="ReplicatedStorage.Show.Clips")
        manifest = json.loads((folder / "package.json").read_text())
        self.assertEqual(out["clips"]["C_Move"]["path"], "ReplicatedStorage.Show.Clips.C_Move")
        for rel in ("scene.json", "clips/C_Move.anim.json", "clips/V_Hang.anim.json", "cues/C_Move.json",
                    "roots/caster.json", "roots/victim.json", "sockets/caster.json", "markers.json", "camera.json",
                    "clock.json", "Beats.luau", "luau/ScenePackage.luau", "luau/Data/Meta.luau", "ScenePackage.rbxmx",
                    "README.md"):
            with self.subTest(file=rel):
                self.assertTrue((folder / rel).is_file())
        session = api.registry.resolve(caster)
        anim = json.loads((folder / "clips" / "C_Move.anim.json").read_text())
        self.assertEqual(anim["provenance"], dict(session_id=caster, revision=session.revision,
                                                  source_hash=session.provenance()["source_hash"]))
        markers = json.loads((folder / "markers.json").read_text())["markers"]
        grip = next(m for m in markers if m["name"] == "Grip")
        clock = Clock(json.loads((folder / "clock.json").read_text()))
        self.assertAlmostEqual(grip["s"], 0.55, places=6)  # C_Move starts at 0: story = clip time
        self.assertAlmostEqual(grip["r"], clock.real(0.55), places=6)
        # a socket composed with the root is the landmark in the game world, as the scene poses it
        poser = SC.ScenePoser(SC.load_scene(scene["scene_id"]))
        roots = json.loads((folder / "roots" / "caster.json").read_text())
        sockets = json.loads((folder / "sockets" / "caster.json").read_text())
        meta = dict(actors=manifest["actors"])
        landmark = poser.actors["caster"].rig.landmarks()["Right ArmTip"]
        for s in (0.0, 0.3, 0.55, 1.0):
            p, q = PK.sample_root(roots, s)
            sp, _ = PK.sample_socket(meta, sockets, "caster", "Right ArmTip", s)
            world = K.vadd(p, K.qrot(q, sp))
            self.assertLess(K.vdist(world, poser.pose(s)["caster"].point(landmark["joint"], landmark["offset"])), 1e-4)
        back = call("load_scene_package", path=str(folder))
        self.assertTrue(back["identical"])
        self.assertNotIn("sessions_moved_on", back)
        source, loaded = SC.load_scene(scene["scene_id"]), SC.load_scene(back["scene_id"])
        self.assertEqual({k: v for k, v in source.items() if k not in ("scene_id", "revision")},
                         {k: v for k, v in loaded.items() if k not in ("scene_id", "revision")})

    def test_refusals(self):
        scene, caster, victim, folder, out = self.exported()
        with self.assertRaisesRegex(ValueError, "not empty"):
            call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(folder))
        with self.assertRaisesRegex(ValueError, "target_path"):
            call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(folder / "x"), target_path="a..b")
        with self.assertRaisesRegex(ValueError, "package.json"):
            call("load_scene_package", path=str(folder / "luau"))
        blob = next((folder / "blobs").glob("*.json"))
        blob.write_text(json.dumps({"tampered": True}))
        with self.assertRaisesRegex(ValueError, "does not match its hash"):
            call("load_scene_package", path=str(folder))

    def test_a_clip_with_its_own_root_curve_exports_it(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        plan = call("get_plan", session_id=victim)["plan"]
        plan["gameplay_root_keys"] = [{"time": 0.0, "position": [0, 0, 0]}, {"time": 1.0, "position": [0, 0, -2]}]
        call("set_plan", session_id=victim, plan_json=json.dumps(plan))
        call("solve_animation", session_id=victim)
        folder = Path(self.temp.name) / "rooted"
        call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(folder))
        curve = json.loads((folder / "clips" / "V_Hang.root.json").read_text())
        self.assertEqual(len(curve["frames"]), len(curve["positions"]))
        self.assertEqual(curve["frames"], sorted(curve["frames"]))
        self.assertEqual(curve["positions"][-1], [0.0, 0.0, -2.0])

    def test_a_failed_export_leaves_nothing_and_a_retry_writes_the_package(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        folder = Path(self.temp.name) / "retry"
        with patch.object(PK, "write_rbxmx", side_effect=RuntimeError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "disk full"):
                call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(folder))
        self.assertFalse(folder.exists())
        self.assertEqual([q.name for q in folder.parent.iterdir() if q.name.startswith(".retry")], [])
        call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(folder))
        self.assertTrue((folder / "package.json").is_file())

    def test_an_out_dir_that_is_a_file_is_refused(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        afile = Path(self.temp.name) / "afile"
        afile.write_text("x")
        with self.assertRaisesRegex(ValueError, "is a file"):
            call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(afile))
        self.assertEqual(afile.read_text(), "x")

    def test_a_package_held_open_at_its_move_is_moved_when_let_go_or_named_and_cleared_later(self):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        parent = Path(self.temp.name)
        real_rename = Path.rename
        refusals = {"left": 2}

        def busy(path, target):  # another program holds a file in the new package for a moment
            if refusals["left"]:
                refusals["left"] -= 1
                raise PermissionError(13, "Access is denied", str(path))
            return real_rename(path, target)

        with patch.object(Path, "rename", busy), patch.object(PK.time, "sleep"):
            call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(parent / "held"))
        self.assertTrue((parent / "held" / "package.json").is_file())
        self.assertEqual([q.name for q in parent.iterdir() if q.name.startswith(".held")], [])
        # held for good, and the unfinished folder cannot be removed either: the error names it
        refusals["left"] = 99
        with patch.object(Path, "rename", busy), patch.object(PK.time, "sleep"), \
                patch.object(PK.shutil, "rmtree"):
            with self.assertRaisesRegex(OSError, "could not be removed") as caught:
                call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(parent / "stuck"))
        left = [q for q in parent.iterdir() if q.name.startswith(".stuck")]
        self.assertEqual(len(left), 1)
        self.assertIn(str(left[0]), str(caught.exception))
        call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(parent / "stuck"))  # let go: retried
        self.assertTrue((parent / "stuck" / "package.json").is_file())
        self.assertEqual([q.name for q in parent.iterdir() if q.name.startswith(".stuck")], [])
        # an empty folder the caller made is still there when the move fails
        made = parent / "made"
        made.mkdir()
        refusals["left"] = 99
        with patch.object(Path, "rename", busy), patch.object(PK.time, "sleep"), self.assertRaises(OSError):
            call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(made))
        self.assertTrue(made.is_dir())
        self.assertEqual(list(made.iterdir()), [])

    def test_the_rbxmx_is_written_as_studio_writes_them(self):
        scene, caster, victim, folder, out = self.exported()
        raw = (folder / "ScenePackage.rbxmx").read_bytes()
        self.assertTrue(raw.startswith(b"<roblox"))  # no XML declaration
        self.assertNotIn(b"\r", raw)                 # LF line ends
        if LUNE:  # Lune's own Roblox reader takes it
            script = Path(self.temp.name) / "read_rbxmx.luau"
            script.write_text(RBXMX_READER, encoding="utf-8")
            result = subprocess.run([LUNE, "run", str(script), str(folder / "ScenePackage.rbxmx")], capture_output=True,
                                    text=True, timeout=120, cwd=self.temp.name)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout.split(), ["ScenePackage", "ModuleScript", "Data"])

    def test_jumps_and_cuts_are_sampled_as_the_scene_and_render_shot_sample_them(self):
        # the victim's root jumps where the grip takes hold (s 0.3) and lets go (s 0.6); the camera cuts at r 0.5
        caster = self.session("C_Move", [{"time": 0, "body": {"right_hand": {"at": [1.2, 4.2, -1.4]}}},
                                         {"time": 1.0, "body": {"right_hand": {"at": [1.5, 3.6, -1.6]}}}])
        victim = self.session("V_Hang", [{"time": 0, "joints": {"Left Arm": [0, 0, -40]}},
                                         {"time": 1.0, "joints": {"Left Arm": [0, 0, -80]}}])
        data = synthetic_context_dict({})
        far = CF.look_at((-6, 5, 7), (1, 4, -1)).components()
        data["camera"]["cframe"] = [c if r < 0.5 - 1e-9 else far for c, r in zip(data["camera"]["cframe"], data["camera"]["r"])]
        data["notes"]["clip_sources"] = {"C_Move": {"session_id": caster, "revision": None},
                                         "V_Hang": {"session_id": victim, "revision": None}}
        path = Path(self.temp.name) / "edges.json"
        path.write_text(json.dumps(data))
        scene = call("load_game_context", path=str(path), actors={"caster": ["C_Move"], "victim": ["V_Hang"]},
                     pins=[GRIP], name="edges")
        folder = Path(self.temp.name) / "edges_package"
        call("export_scene_package", scene_id=scene["scene_id"], out_dir=str(folder))
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        roots = json.loads((folder / "roots" / "victim.json").read_text())
        self.assertEqual([b[0] for b in roots["breaks"]], [0.3, 0.6])
        near = [edge + k / 600 for edge in (0.3, 0.6) for k in range(-9, 10) if k]
        worst = max(K.vdist(PK.sample_root(roots, t)[0], poser.pose(t)["victim"].root.p) for t in near)
        across = max(K.vdist(PK.sample_root(dict(roots, breaks=[]), t)[0], poser.pose(t)["victim"].root.p) for t in near)
        self.assertLess(worst, 0.01)
        self.assertGreater(across, 0.05)  # interpolating across the jumps is what went wrong
        camera = json.loads((folder / "camera.json").read_text())
        track, events = CameraTrack(SC.get_blob(record["cameras"]["blob"])), list(poser.clock.events())
        self.assertEqual(camera["cuts"], [[29, 0.5]])
        rs = [0.45 + k / 1000 for k in range(101)]
        for r in rs:
            p_, q_, fov, shot = PK.camera_at(camera, r)
            frame, fov_track, shot_track = track.at(r, events)
            self.assertLess(K.vdist(p_, frame.p), 1e-4, r)
            self.assertEqual((round(fov, 4), shot), (round(fov_track, 4), shot_track), r)
        if LUNE:
            args = Path(self.temp.name) / "edges_args.json"
            manifest = json.loads((folder / "package.json").read_text())
            args.write_text(json.dumps(dict(dir=str(folder / "luau"), r=rs, s=near, actors=list(manifest["actors"]),
                                            landmarks=manifest["landmarks"])))
            harness = Path(self.temp.name) / "edges_check.luau"
            harness.write_text(LOADER_HARNESS, encoding="utf-8")
            result = subprocess.run([LUNE, "run", str(harness), str(args)], capture_output=True, text=True, timeout=180,
                                    cwd=self.temp.name)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            lua = json.loads(result.stdout)
            for i, t in enumerate(near):
                self.assertLess(_gap(lua["root"]["victim"][i], _components(*PK.sample_root(roots, t))), 0.001)
            for i, r in enumerate(rs):
                p_, q_, fov, shot = PK.camera_at(camera, r)
                self.assertLess(_gap(lua["camera"][i][0], _components(p_, q_)), 0.001)
                self.assertEqual(lua["camera"][i][2], shot)

    @unittest.skipUnless(LUNE, "Lune is not installed")
    def test_the_luau_loader_matches_python(self):
        scene, caster, victim, folder, out = self.exported()
        manifest = json.loads((folder / "package.json").read_text())
        clock = Clock(json.loads((folder / "clock.json").read_text()))
        rs = [i * clock.duration / 60 for i in range(61)]
        ss = [i * clock.story_end / 60 for i in range(61)]
        args = Path(self.temp.name) / "loader_args.json"
        args.write_text(json.dumps(dict(dir=str(folder / "luau"), r=rs, s=ss, actors=list(manifest["actors"]),
                                        landmarks=manifest["landmarks"])))
        harness = Path(self.temp.name) / "loader_check.luau"
        harness.write_text(LOADER_HARNESS, encoding="utf-8")
        result = subprocess.run([LUNE, "run", str(harness), str(args)], capture_output=True, text=True, timeout=180,
                                cwd=self.temp.name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lua = json.loads(result.stdout)
        roots = {a: json.loads((folder / "roots" / f"{a}.json").read_text()) for a in manifest["actors"]}
        sockets = {a: json.loads((folder / "sockets" / f"{a}.json").read_text()) for a in manifest["actors"]}
        camera = json.loads((folder / "camera.json").read_text())
        meta = dict(actors=manifest["actors"])
        self.assertLess(max(abs(x - clock.story(r)) for x, r in zip(lua["story"], rs)), 0.001)
        self.assertLess(max(abs(x - clock.real(s)) for x, s in zip(lua["real"], ss)), 0.001)
        for actor in roots:
            for i, s in enumerate(ss):
                self.assertLess(_gap(lua["root"][actor][i], _components(*PK.sample_root(roots[actor], s))), 0.001)
                self.assertEqual(lua["clip"][actor][i][0], PK.clip_at(meta, actor, s)[0])
                for landmark in manifest["landmarks"][actor]:
                    expect = _components(*PK.sample_socket(meta, sockets[actor], actor, landmark, s))
                    self.assertLess(_gap(lua["socket"][f"{actor}|{landmark}"][i], expect), 0.001)
        for i, r in enumerate(rs):
            p, q, fov, shot = PK.camera_at(camera, r)
            self.assertLess(_gap(lua["camera"][i][0], _components(p, q)), 0.001)
            self.assertAlmostEqual(lua["camera"][i][1], fov, places=6)
            self.assertEqual(lua["camera"][i][2], shot)
        self.assertEqual(lua["clips"], {c: m["path"] for c, m in manifest["clips"].items()})
        self.assertEqual(lua["markers"], len(json.loads((folder / "markers.json").read_text())["markers"]))


def _components(p, q):
    m = K.mat_from_quat(K.qnorm(q))
    return [*p, m[0][0], m[0][1], m[0][2], m[1][0], m[1][1], m[1][2], m[2][0], m[2][1], m[2][2]]


def _gap(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


LOADER_HARNESS = r'''
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local args = serde.decode("json", fs.readFile(process.args[1]))
local loaded = {}
local function load(path, env)
	if loaded[path] == nil then
		loaded[path] = luau.load(fs.readFile(path), { debugName = path, environment = env })()
	end
	return loaded[path]
end
local data = {}
for _, file in fs.readDir(args.dir .. "/Data") do
	data[string.gsub(file, "%.luau$", "")] = args.dir .. "/Data/" .. file
end
-- the loader requires script.Data children; here they are file paths
local env = setmetatable({ CFrame = roblox.CFrame, script = { Data = data },
	require = function(path) return load(path, nil) end }, { __index = _G })
local Scene = load(args.dir .. "/ScenePackage.luau", env)
local function cf(c)
	local x, y, z, r00, r01, r02, r10, r11, r12, r20, r21, r22 = c:GetComponents()
	return { x, y, z, r00, r01, r02, r10, r11, r12, r20, r21, r22 }
end
local out = { story = {}, real = {}, root = {}, socket = {}, camera = {}, clip = {} }
for i, r in args.r do
	out.story[i] = Scene.story(r)
	local c, fov, shot = Scene.camera(r)
	out.camera[i] = { cf(c), fov, shot }
end
for i, s in args.s do
	out.real[i] = Scene.real(s)
	for _, actor in args.actors do
		out.root[actor] = out.root[actor] or {}
		out.root[actor][i] = cf(Scene.root(actor, s))
		local name, t = Scene.clipAt(actor, s)
		out.clip[actor] = out.clip[actor] or {}
		out.clip[actor][i] = { name, t }
		for _, landmark in args.landmarks[actor] do
			local key = actor .. "|" .. landmark
			out.socket[key] = out.socket[key] or {}
			out.socket[key][i] = cf(Scene.socket(actor, landmark, s))
		end
	end
end
out.clips = Scene.clips
out.markers = #Scene.markers
print(serde.encode("json", out))
'''


if __name__ == "__main__":
    unittest.main()
