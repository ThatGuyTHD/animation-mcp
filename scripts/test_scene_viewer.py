"""The scene viewer (M7): its frames against the scene's own poses and render_shot's camera, the page
run under Node against Python, the static files, and serving, on small synthetic fixtures."""

import json
import math
import re
import shutil
import socket
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import http_serve
from animation_mcp import kinematics as K
from animation_mcp import scene as SC
from animation_mcp import scene_viewer as VW
from animation_mcp.raycast import PinholeCamera
from animation_mcp.shot_render import resolve_camera
from test_game_context import call
from test_scene_context import GRIP, ContextBase
import viewer_capture as VC

NODE = shutil.which("node")
BROWSER = VC.browser()
SIDE = {"position": [0.0, 5.0, 12.0], "look_at": [1.5, 3.0, -1.0], "fov": 50}  # a saved camera
# A page for Node: every element and drawing context is a stub that accepts anything, and there is no
# WebGL, so the viewer runs its clock, frames, cameras and timeline logic without drawing.
NODE_HARNESS = r'''
const fs = require("fs");
const args = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const ctx2d = new Proxy({}, { get: (t, p) => (p === "measureText" ? () => ({ width: 10 }) : () => {}), set: () => true });
const stub = new Proxy(() => {}, {
  get(t, p) {
    if (p === "getContext") return (kind) => (kind === "2d" ? ctx2d : null);
    if (["offsetHeight", "offsetWidth", "clientWidth", "clientHeight"].includes(p)) return 800;
    if (p === "getBoundingClientRect") return () => ({ left: 0, top: 0, width: 800, height: 300, bottom: 300 });
    if (p === Symbol.toPrimitive) return () => 0;
    return stub;
  },
  set: () => true,
  apply: () => stub,
});
globalThis.window = globalThis;
window.devicePixelRatio = 1;
window.addEventListener = () => {};
globalThis.document = stub;
globalThis.location = { search: args.search };
let rafCb = null;  // the page's animation loop, driven below with 60 Hz timestamps
globalThis.requestAnimationFrame = (cb) => { rafCb = cb; return 1; };
eval(fs.readFileSync(args.data, "utf8"));
if (args.shift_window) window.SCENE.clock.windows[args.shift_window.name].rStart += args.shift_window.by;
if (args.marker_name) window.SCENE.markers.forEach((m) => { m.name = args.marker_name; });
eval(fs.readFileSync(args.viewer, "utf8"));
const v = window.viewer;
const out = { start: v.state() };
if (args.wrap) {
  // the loop goes round from the window's first frame and never shows the frame before it
  const w = window.SCENE.clock.windows[args.wrap.window];
  out.first = v.firstFrameFrom(w.rStart);
  v.setFrame(out.first); v.setLoop(true); v.play(true);
  out.loop_frames = [];
  for (let i = 0; i < args.wrap.steps; i++) out.loop_frames.push(v.advance(1 / 60).frame);
} else {
  Object.assign(out, { story: args.r.map(v.story), real: args.s.map(v.real), speed: args.r.map(v.speedAfter),
    frames: [], projections: [], shots: [] });
  v.setCamera("game");
  for (const r of args.times) {
    const st = v.setTime(r);
    out.frames.push([st.frame, st.r, st.s, st.shot, st.fov]);
    out.projections.push(v.project(480, 270));
  }
  for (const [shot, r] of args.shot_times) {
    v.setCamera("shot:" + shot);
    const st = v.setTime(r);
    out.shots.push({ state: st, projection: v.project(480, 270) });
  }
  // playback: 1x and 1/2x from a frame, the loop round a window, and the end
  const k0 = args.play_from;
  v.setFrame(k0); v.play(true); out.play_1x = v.advance(0.5);
  v.setRate(0.5); v.setFrame(k0); v.play(true); out.play_half = v.advance(0.5); v.setRate(1);
  v.setLoop(true); v.setFrame(k0); v.play(true); out.play_loop = v.advance(args.loop_by); v.setLoop(false);
  v.setFrame(window.SCENE.frames - 3); v.play(true); out.play_end = v.advance(1);
  // the page's own loop: requestAnimationFrame at 60 Hz for half a second
  v.setFrame(k0); v.play(true);
  for (let i = 0; i <= 30; i++) rafCb(1000 + (i * 1000) / 60);
  out.raf = v.play(false);
  // ] lands on each beat's and marker's first frame
  v.setFrame(0); out.jumps = [];
  for (let i = 0; i < 60; i++) { const st = v.jump(1); if (out.jumps.includes(st.frame)) break; out.jumps.push(st.frame); }
  // the findings shown belong to the camera on screen
  out.checks = {};
  for (const [cam, r] of args.check_at) { v.setCamera(cam); v.setTime(r); out.checks[cam] = v.checks(); }
  out.tooltips = v.tooltips();
}
process.stdout.write(JSON.stringify(out));
'''


def load_data(folder: Path) -> dict:
    text = (folder / "data.js").read_text(encoding="utf-8")
    assert text.startswith("window.SCENE = ") and text.rstrip().endswith(";")
    return json.loads(text[len("window.SCENE = "):text.rstrip().rindex(";")])


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.headers.get("Content-Type"), r.headers.get("Cache-Control"), r.read()


class ViewerBase(ContextBase):
    def setUp(self):
        super().setUp()
        self.ports = []  # the ports the code asked for; tests bind any free one, leaving 8973 and 8974 alone
        real = http_serve._bind

        def bind(root, port):
            self.ports.append(port)
            return real(root, 0)

        binding = patch.object(http_serve, "_bind", bind)
        binding.start()
        self.addCleanup(binding.stop)

    def tearDown(self):
        http_serve.stop()
        super().tearDown()

    def exported(self, saved=None, **args):
        scene, caster, victim = self.scene_with(pins=[GRIP])
        call("add_markers", session_id=caster, markers=[{"at_beat": "pose_1", "name": "Grip", "offset": 0.05}])
        if saved:
            call("update_scene", scene_id=scene["scene_id"], cameras=saved)
        args.setdefault("out_dir", str(Path(self.temp.name) / "viewer"))
        args.setdefault("serve", False)
        out = call("export_scene_viewer", scene_id=scene["scene_id"], **args)
        return scene, Path(out["folder"]), out, load_data(Path(out["folder"]))


class Frames(ViewerBase):
    def test_every_frame_is_the_scene_at_its_camera_sample(self):
        scene, folder, out, data = self.exported()
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        camera = poser.camera
        self.assertEqual((data["frames"], data["rate"], data["r0"]), (len(camera.r), camera.fps, camera.r[0]))
        self.assertEqual(out["samples"], data["frames"])
        worst = dict(position=0.0, angle=0.0, pixels=0.0)
        for k in range(0, data["frames"], 3):
            r = camera.r[k]
            s = poser.clock.story(r)
            self.assertAlmostEqual(data["s"][k], s, places=6)
            poses = poser.pose(s)
            for a in data["actors"]:
                pose = poses[a["name"]]
                self.assertEqual(a["clips"][a["owner"][k][0]]["name"], pose.clip)
                pinned = any(p["r0"] - 1e-9 <= r <= p["r1"] + 1e-9 for p in a["pinned"])
                self.assertEqual(pinned, pose.pinned_by == "grip", (a["name"], r))
                for part in a["parts"]:
                    mine, exact = VW.part_at(data, a["name"], part["name"], k), pose.part_frame(part["name"])
                    worst["position"] = max(worst["position"], K.vdist(mine.p, exact.p))
                    worst["angle"] = max(worst["angle"], K.q_angle_deg(mine.quat(), exact.quat()))
            frame, fov, shot = VW.camera_at(data, k)
            game, game_fov, game_shot = resolve_camera(None, record, poser, r)
            self.assertLess(K.vdist(frame.p, game.p), 1e-4)
            self.assertLess(K.q_angle_deg(frame.quat(), game.quat()), 0.01)
            self.assertEqual((fov, shot), (game_fov, game_shot))
            # what the page projects is what render_shot's camera sees on that sample
            cam = PinholeCamera(game, game_fov, 480, 270)
            twin = VW.project_parts(data, r, 480, 270)
            for a in data["actors"]:
                for part in a["parts"]:
                    p = cam.project(poses[a["name"]].part_frame(part["name"]).p)
                    q = twin[f"{a['name']}|{part['name']}"]
                    worst["pixels"] = max(worst["pixels"], abs(p[0] - q[0]) + abs(p[1] - q[1]))
        self.assertLess(worst["position"], 1e-4)
        self.assertLess(worst["angle"], 0.01)
        self.assertLess(worst["pixels"], 0.01)
        # the nearest frame, as the page rounds; clamped at the ends
        self.assertEqual(VW.frame_index(data, camera.r[10] + 0.4 / data["rate"]), 10)
        self.assertEqual(VW.frame_index(data, camera.r[10] + 0.6 / data["rate"]), 11)
        self.assertEqual((VW.frame_index(data, -5), VW.frame_index(data, 1e6)), (0, data["frames"] - 1))

    def test_the_timeline_holds_the_clock_shots_clips_pins_markers_and_flags(self):
        scene, folder, out, data = self.exported()
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        clock = poser.clock
        self.assertEqual(data["clock"]["segments"], [[g.r0, g.r1, g.s0, g.s1, g.a, g.b] for g in clock.segments])
        self.assertEqual((data["clock"]["windows"], data["clock"]["beats"]), (clock.window_times, clock.beats))
        self.assertEqual([s["name"] for s in data["shots"]], ["wide", "close"])
        self.assertEqual(out["cameras"], ["game", "orbit"])
        self.assertEqual(data["camera_flags"], {})
        grip = next(m for m in data["markers"] if m["name"] == "Grip")
        self.assertEqual((grip["actor"], grip["clip"]), ("caster", "C_Move"))
        self.assertAlmostEqual(grip["s"], 0.55, places=6)
        self.assertAlmostEqual(grip["r"], clock.real(0.55), places=6)
        victim = next(a for a in data["actors"] if a["name"] == "victim")
        self.assertEqual([p["pin"] for p in victim["pinned"]], ["grip"])
        span = victim["pinned"][0]
        self.assertGreaterEqual(span["s0"], 0.3 - 1e-6)
        self.assertLessEqual(span["s1"], 0.6 + 1e-6)
        self.assertEqual(out["sweep"]["samples"], data["frames"])
        for f in data["flags"]:  # a span ends where its last frame ends
            self.assertIn(f["kind"], ("flag", "note"))
            self.assertGreaterEqual(f["r1"] - f["r0"], 1 / data["rate"] - 1e-6)
        self.assertEqual(out["flags"] + out["notes"], len(data["flags"]))
        quiet = call("export_scene_viewer", scene_id=scene["scene_id"], out_dir=str(folder), serve=False, sweep=False)
        self.assertNotIn("sweep", quiet)
        self.assertEqual(load_data(folder)["flags"], [])

    def test_a_scene_without_a_game_camera_gets_60_hz_frames_and_the_orbit(self):
        scene, folder, out, data = self.exported()
        record = {k: v for k, v in SC.load_scene(scene["scene_id"]).items() if k != "cameras"}
        bare = VW.build(record)
        clock = SC.ScenePoser(record).clock
        self.assertNotIn("camera", bare)
        self.assertEqual((bare["rate"], bare["r0"]), (60.0, 0.0))
        self.assertEqual(bare["frames"], int(round(clock.duration * 60)) + 1)
        self.assertEqual(bare["flags"], [])  # the sweep looks through the game camera
        VW.write(folder, bare)
        if NODE:  # the page starts on the orbit and runs
            args = Path(self.temp.name) / "bare_args.json"
            args.write_text(json.dumps(dict(data=str(folder / "data.js"), viewer=str(folder / "viewer.js"), r=[0.1],
                                            s=[0.1], times=[0.25], shot_times=[], search="?r=abc", play_from=0,
                                            loop_by=0.1, check_at=[["orbit", 0.25]])))
            harness = Path(self.temp.name) / "page.js"
            harness.write_text(NODE_HARNESS.replace('v.setCamera("game");', ""), encoding="utf-8")
            result = subprocess.run([NODE, str(harness), str(args)], capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
            page = json.loads(result.stdout)
            self.assertEqual(page["start"]["camera"], "orbit")
            self.assertEqual(page["start"]["frame"], 0)  # ?r=abc is ignored, not a broken page
            self.assertEqual(page["frames"][0][0], 15)

    def test_the_page_is_static_and_self_contained(self):
        scene, folder, out, data = self.exported()
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["data.js", "index.html", "viewer.css", "viewer.js"])
        self.assertEqual(data["format"], "animmcp-scene-viewer/1")
        page = (folder / "index.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'<script src="([^"]+)"', page), ["data.js", "viewer.js"])
        self.assertEqual(re.findall(r'<link[^>]+href="([^"]+)"', page), ["data:,", "viewer.css"])  # no favicon fetch
        for name in ("index.html", "viewer.js", "viewer.css"):
            text = (folder / name).read_text(encoding="utf-8")
            with self.subTest(file=name):  # no third-party code, no CDN, nothing fetched: it opens from disk too
                self.assertNotRegex(text, r"https?://")
                self.assertNotRegex(text, r"\bfetch\(|XMLHttpRequest|\bimport\b|require\(")
        self.assertIn('python "', out["serve_command"])
        self.assertTrue(out["serve_command"].endswith(f'"{folder}"'))


@unittest.skipUnless(NODE, "Node is not installed")
class PageLogic(ViewerBase):
    def test_the_pages_clock_frames_and_cameras_match_python(self):
        scene, folder, out, data = self.exported(saved={"side": SIDE})
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        clock = poser.clock
        rs = [-0.1 + i * (clock.duration + 0.3) / 200 for i in range(201)]
        ss = [-0.1 + i * (clock.story_end + 0.3) / 200 for i in range(201)]
        times = [0.0, 0.2, 0.4999, 0.51, 0.7 + 0.3 / data["rate"], data["r0"] + (data["frames"] - 1) / data["rate"]]
        shot_times = [["wide", 0.9], ["close", 0.1], ["close", 0.75]]
        args = Path(self.temp.name) / "page_args.json"
        window = clock.window("catch")
        first = math.ceil((window["rStart"] - data["r0"]) * data["rate"] - 1e-6)  # the window's first frame
        flagged = data["flags"][0]["r0"] if data["flags"] else 0.5
        check_at = [["game", flagged], ["orbit", flagged], ["shot:close", 0.1], ["saved:side", flagged]]
        args.write_text(json.dumps(dict(data=str(folder / "data.js"), viewer=str(folder / "viewer.js"), r=rs, s=ss,
                                        times=times, shot_times=shot_times, search="?window=catch&camera=orbit",
                                        play_from=first, loop_by=window["rEnd"] - window["rStart"] + 0.1,
                                        check_at=check_at, marker_name="<img src=x onerror=alert(1)>")))
        harness = Path(self.temp.name) / "page.js"
        harness.write_text(NODE_HARNESS, encoding="utf-8")
        result = subprocess.run([NODE, str(harness), str(args)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        page = json.loads(result.stdout)
        # the URL's window (its first frame) and camera
        self.assertEqual(page["start"]["frame"], first)
        self.assertEqual(page["start"]["camera"], "orbit")
        # 1x walks the frames at the game's rate, 1/2x at half; the loop goes round the window; the end stops
        self.assertEqual(page["play_1x"]["frame"], first + 30)
        self.assertEqual(page["play_half"]["frame"], first + 15)
        self.assertEqual(page["play_loop"]["frame"], first + 5)  # 0.1 s past the last frame's time
        self.assertEqual((page["play_end"]["frame"], page["play_end"]["playing"]), (data["frames"] - 1, False))
        self.assertEqual(page["raf"]["frame"], first + 30)  # the page's own loop, at 60 Hz for 0.5 s
        # ] lands on the first frame at or after each beat and marker
        events = sorted({min(max(math.ceil((t - data["r0"]) * data["rate"] - 1e-6), 0), data["frames"] - 1)
                         for t in [clock.real(s) for s in clock.beats.values()] + [m["r"] for m in data["markers"]]})
        self.assertEqual(page["jumps"], [k for k in events if k > 0])
        # the findings shown belong to the camera on screen
        def active(rows, r):
            k = VW.frame_index(data, r)
            t = data["r0"] + k / data["rate"]
            return [dict(kind=f["kind"], key=f["key"], message=f["message"]) for f in rows
                    if f["r0"] - 1e-9 <= t < f["r1"] - 1e-9]
        checks = page["checks"]
        self.assertEqual((checks["game"]["source"], checks["game"]["measured"]), ("game camera", True))
        self.assertEqual(checks["game"]["flags"], active(data["flags"], flagged))
        self.assertEqual((checks["orbit"]["source"], checks["orbit"]["measured"], checks["orbit"]["flags"]), (None, False, []))
        self.assertFalse(checks["shot:close"]["measured"])  # before its shot: not this camera's sample
        self.assertIn("side", data["camera_flags"])
        self.assertEqual(checks["saved:side"]["source"], "saved camera side")
        self.assertEqual(checks["saved:side"]["flags"], active(data["camera_flags"]["side"], flagged))
        self.assertEqual(out["saved_camera_flags"], {"side": sum(1 for f in data["camera_flags"]["side"] if f["kind"] == "flag")})
        # names from the scene are escaped wherever they become HTML
        self.assertFalse(any("<img" in t for t in page["tooltips"]))
        self.assertTrue(any("&lt;img src=x" in t for t in page["tooltips"]))
        # looping a window that starts between frames goes round from its first frame
        wrap = Path(self.temp.name) / "wrap_args.json"
        span = window["rEnd"] - window["rStart"]
        wrap.write_text(json.dumps(dict(data=str(folder / "data.js"), viewer=str(folder / "viewer.js"), search="",
                                        shift_window=dict(name="catch", by=0.4 / data["rate"]),
                                        wrap=dict(window="catch", steps=int(2.5 * span * data["rate"]) + 4))))
        result = subprocess.run([NODE, str(harness), str(wrap)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        looped = json.loads(result.stdout)
        last = math.floor((window["rEnd"] - data["r0"]) * data["rate"] + 1e-6)
        self.assertEqual(looped["first"], first + 1)  # the shifted start falls between frames
        self.assertGreaterEqual(min(looped["loop_frames"]), looped["first"])
        self.assertLessEqual(max(looped["loop_frames"]), last)
        self.assertGreater(looped["loop_frames"].count(looped["first"]), 1)  # it went round
        self.assertLess(max(abs(a - clock.story(r)) for a, r in zip(page["story"], rs)), 1e-12)
        self.assertLess(max(abs(a - clock.real(s)) for a, s in zip(page["real"], ss)), 1e-12)
        self.assertLess(max(abs(a - clock.speed_after(r)) for a, r in zip(page["speed"], rs)), 1e-12)
        for r, (k, fr, fs, shot, fov), projection in zip(times, page["frames"], page["projections"]):
            with self.subTest(r=r):
                self.assertEqual(k, VW.frame_index(data, r))
                self.assertAlmostEqual(fr, data["r0"] + k / data["rate"], places=9)
                self.assertAlmostEqual(fs, clock.story(fr), places=9)
                self.assertEqual((shot, fov), VW.camera_at(data, k)[1:][::-1])
                twin = VW.project_parts(data, r, 480, 270)
                self.assertLess(max(abs(a - b) for key in twin for a, b in zip(twin[key], projection[key])), 1e-6)
        # a shot camera is render_shot's {"shot": name}: that shot's camera, held at its ends
        for (name, r), row in zip(shot_times, page["shots"]):
            with self.subTest(shot=name, r=r):
                k = VW.frame_index(data, r)
                span = next(s for s in data["shots"] if s["name"] == name)
                held = min(max(k, VW.frame_index(data, span["r0"])), VW.frame_index(data, span["r1"]))
                frame, fov, _ = VW.camera_at(data, held)
                exact, exact_fov, _ = resolve_camera({"shot": name}, record, poser, data["r0"] + k / data["rate"])
                self.assertLess(K.vdist(frame.p, exact.p), 1e-4)
                self.assertLess(K.q_angle_deg(frame.quat(), exact.quat()), 0.01)
                self.assertEqual((row["state"]["shot"], row["state"]["fov"], fov), (name, exact_fov, exact_fov))
                cam = PinholeCamera(frame, fov, 480, 270)
                for a in data["actors"]:
                    for part in a["parts"]:
                        p = cam.project(VW.part_at(data, a["name"], part["name"], k).p)
                        q = row["projection"][f"{a['name']}|{part['name']}"]
                        self.assertLess(abs(p[0] - q[0]) + abs(p[1] - q[1]), 1e-6)


@unittest.skipUnless(BROWSER, "no Chrome or Edge for the headless capture")
class Drawn(ViewerBase):
    def test_a_hand_sunk_into_a_head_draws_as_render_shot_draws_it(self):
        from animation_mcp.shot_render import render_frame

        scene, folder, out, data = self.exported(out_dir="", serve=True)
        record = SC.load_scene(scene["scene_id"])
        poser = SC.ScenePoser(record)
        victim = next(a for a in data["actors"] if a["name"] == "victim")
        held = victim["pinned"][0]
        k = (VW.frame_index(data, held["r0"]) + VW.frame_index(data, held["r1"])) // 2  # the head on the hand
        base = SC.export_base().resolve()
        root = out["url"][:out["url"].index("/", len("http://"))]
        got = VC.capture(BROWSER, folder, base, root, dict(camera="game", samples=[k], width=480, height=270),
                         Path(self.temp.name) / "capture")
        r = data["r0"] + k / data["rate"]
        frame, fov, _ = resolve_camera(None, record, poser, r)
        reference, _, _ = render_frame(poser.pose(poser.clock.story(r)), PinholeCamera(frame, fov, 480, 270),
                                       floor_y=poser.floor_y, contacts=[], held=False, label_lines=[], checks=False,
                                       annotate=False)
        diff = VC.difference(got["frames"][str(k)]["image"], reference.convert("RGB"))
        self.assertLess(diff["over2_pct"], 0.5, diff)
        self.assertLess(diff["over24_pct"], 0.5, diff)


class Serving(ViewerBase):
    def test_a_viewer_outside_the_export_base_never_takes_the_plugins_port(self):
        _, folder, out, _ = self.exported(serve=True)  # out_dir in the temp folder, outside the export base
        self.assertFalse(folder.is_relative_to(SC.export_base().resolve()))
        self.assertEqual(self.ports, [http_serve.SHELL_PORT])  # 8973 stays the export server's
        self.assertTrue(out["url"].endswith("/index.html"), out["url"])

    def test_served_from_the_export_base_with_script_types_and_no_hidden_files(self):
        scene, folder, out, data = self.exported(out_dir="", serve=True)
        self.assertEqual(self.ports, [http_serve.DEFAULT_PORT])  # the export server's, as the plugin expects
        record = SC.load_scene(scene["scene_id"])
        self.assertEqual(folder, (SC.scene_export_dir(record) / "viewer").resolve())
        base = SC.export_base().resolve()
        rel = folder.relative_to(base).as_posix()
        self.assertRegex(out["url"], rf"^http://127\.0\.0\.1:\d+/{re.escape(rel)}/index\.html$")
        types = {"index.html": "text/html", "viewer.js": "text/javascript", "viewer.css": "text/css",
                 "data.js": "text/javascript"}
        for name, kind in types.items():
            with self.subTest(file=name):
                status, ctype, cache, body = get(out["url"].replace("index.html", name))
                self.assertEqual(status, 200)
                self.assertTrue(ctype.startswith(kind), ctype)
                self.assertEqual(cache, "no-cache")
                self.assertEqual(body, (folder / name).read_bytes())
        hidden = base / ".sessions"
        hidden.mkdir(parents=True, exist_ok=True)
        (hidden / "secret.json").write_text("{}")
        root = out["url"][:out["url"].index("/", len("http://"))]
        with self.assertRaises(urllib.error.HTTPError) as caught:
            get(root + "/.sessions/secret.json")
        self.assertEqual(caught.exception.code, 404)

    def test_the_server_takes_any_free_port_when_its_port_is_taken_and_runs_from_a_shell(self):
        folder = Path(self.temp.name) / "page"
        folder.mkdir()
        (folder / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            port = busy.getsockname()[1]
            server = http_serve._bind(str(folder), port)
            try:
                self.assertNotEqual(server.server_address[1], port)
            finally:
                server.server_close()
            script = Path(http_serve.__file__)
            shell = subprocess.Popen([sys.executable, "-I", str(script), str(folder), "--port", str(port)],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                lines = [shell.stdout.readline() for _ in range(3)]
                self.assertIn(f"port {port} is taken", lines[0])
                url = next(line.split()[1] for line in lines if line.startswith("open "))
                self.assertTrue(url.endswith("/index.html"))
                self.assertEqual(get(url)[0], 200)
            finally:
                shell.terminate()
                shell.communicate(timeout=10)
        missing = subprocess.run([sys.executable, "-I", str(script), str(folder / "nope")], capture_output=True,
                                 text=True, timeout=30)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("no such folder", missing.stderr)


if __name__ == "__main__":
    unittest.main()
