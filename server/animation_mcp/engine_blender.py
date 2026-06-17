"""BlenderEngine: spawns headless Blender running animmcp_daemon.py and speaks
newline-delimited JSON to it over a local socket. Implements the same Engine
protocol as the fallback; adds real renders (PNG frames -> contact sheet, MP4)
and FBX export.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from typing import Any, Optional

from .engine_base import EngineUnavailable
from .schemas import BakeResult, Program

BLENDER_ENV = "ANIMMCP_BLENDER_PATH"
_COMMON_WINDOWS = [
    rf"C:\Program Files\Blender Foundation\Blender {v}\blender.exe"
    for v in ("5.1", "5.0", "4.5", "4.4", "4.3", "4.2", "4.1", "4.0", "3.6")
]


def find_blender() -> Optional[str]:
    p = os.environ.get(BLENDER_ENV)
    if p and os.path.isfile(p):
        return p
    w = shutil.which("blender")
    if w:
        return w
    for c in _COMMON_WINDOWS:
        if os.path.isfile(c):
            return c
    return None


def _repo_paths() -> tuple[str, str]:
    here = os.path.dirname(os.path.abspath(__file__))
    server_dir = os.path.normpath(os.path.join(here, ".."))
    daemon = os.path.normpath(os.path.join(server_dir, "..", "blender", "animmcp_daemon.py"))
    return server_dir, daemon


class BlenderEngine:
    name = "blender"

    def __init__(self, blender_path: Optional[str] = None, startup_timeout: float = 120.0):
        self.blender_path = blender_path or find_blender()
        if not self.blender_path:
            raise EngineUnavailable(
                f"Blender not found. Set {BLENDER_ENV} or install Blender / add it to PATH.")
        self.startup_timeout = startup_timeout
        self.proc: Optional[subprocess.Popen] = None
        self.sock: Optional[socket.socket] = None
        self._buf = b""
        self._last_program: Optional[Program] = None

    # ------------------------------------------------------------ lifecycle
    def _start(self) -> None:
        if self.sock is not None:
            return
        server_dir, daemon = _repo_paths()
        if not os.path.isfile(daemon):
            raise EngineUnavailable(f"daemon script missing: {daemon}")
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        import tempfile
        log_path = os.path.join(tempfile.gettempdir(), "animmcp_blender_startup.log")
        self._log_file = open(log_path, "w")  # noqa: SIM115
        cmd = [self.blender_path, "-b", "--factory-startup", "-noaudio",
               "--python", daemon, "--", "--port", str(port), "--server-pkg", server_dir]
        self.proc = subprocess.Popen(cmd, stdout=self._log_file, stderr=self._log_file)
        deadline = time.time() + self.startup_timeout
        last_err: Optional[Exception] = None
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise EngineUnavailable(
                    f"Blender exited during startup (code {self.proc.returncode}). "
                    f"Run manually to debug: {' '.join(cmd)}")
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=2.0)
                s.settimeout(600.0)
                self.sock = s
                self.call("ping")
                return
            except (ConnectionRefusedError, socket.timeout, OSError) as e:
                last_err = e
                time.sleep(0.4)
        raise EngineUnavailable(f"could not connect to Blender daemon on port {port}: {last_err}")

    def call(self, cmd: str, **kwargs: Any) -> Any:
        self._start()
        assert self.sock is not None
        msg = json.dumps({"cmd": cmd, **kwargs}).encode("utf-8") + b"\n"
        self.sock.sendall(msg)
        while b"\n" not in self._buf:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                self.sock = None
                raise EngineUnavailable("Blender daemon closed the connection")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        resp = json.loads(line)
        if not resp.get("ok"):
            raise RuntimeError(f"blender daemon error in '{cmd}': {resp.get('error')}\n"
                               f"{resp.get('trace', '')[-800:]}")
        return resp.get("result")

    def close(self) -> None:
        try:
            if self.sock is not None:
                self.call("quit")
        except Exception:
            pass
        try:
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass
        self.sock = None
        if self.proc is not None:
            try:
                self.proc.wait(timeout=10)
            except Exception:
                self.proc.kill()
            self.proc = None

    # ------------------------------------------------------------ protocol
    def new_scene(self, rig_profile: dict[str, Any], fps: int) -> None:
        self.call("new_scene", rig_profile=rig_profile, fps=fps)

    def solve(self, program: Program) -> dict[str, Any]:
        self._last_program = program
        return self.call("solve", program=program.to_dict())

    def bake(self) -> BakeResult:
        return BakeResult.from_dict(self.call("bake"))

    def export_fbx(self, path: str) -> Optional[str]:
        return self.call("export_fbx", path=path).get("fbx")

    def save_blend(self, path: str) -> str:
        return self.call("save_blend", path=path).get("blend")

    def preview(self, out_dir: str, mode: str = "contact_sheet",
                every_n: int = 0, size: int = 600) -> dict[str, Any]:
        daemon_mode = {"contact_sheet": "frames", "gif": "frames", "mp4": "mp4",
                       "both": "both"}.get(mode, "frames")
        result = self.call("preview", out_dir=out_dir, mode=daemon_mode,
                           every_n=every_n, size=size)
        files: dict[str, Any] = {}
        if "mp4" in result:
            files["mp4"] = result["mp4"]
        frames = result.get("frames") or []
        if frames:
            try:
                from PIL import Image, ImageDraw
                imgs = [Image.open(p) for p in frames]
                cols = 4
                rows = (len(imgs) + cols - 1) // cols
                w, h = imgs[0].size
                tw, thh = w // 2, h // 2
                sheet = Image.new("RGB", (cols * tw, rows * thh), (20, 20, 24))
                d = ImageDraw.Draw(sheet)
                name = self._last_program.name if self._last_program else "anim"
                for i, im in enumerate(imgs):
                    im = im.resize((tw, thh))
                    sheet.paste(im, ((i % cols) * tw, (i // cols) * thh))
                    fr = os.path.basename(frames[i]).split("_")[1].split(".")[0]
                    d.text(((i % cols) * tw + 4, (i // cols) * thh + 3), f"f{int(fr)}",
                           fill=(255, 220, 90))
                out = os.path.join(out_dir, f"{name}_sheet.png")
                sheet.save(out)
                files["contact_sheet"] = out
                if mode == "gif":
                    gif = os.path.join(out_dir, f"{name}.gif")
                    fps = self._last_program.fps if self._last_program else 60
                    step = every_n or 1
                    imgs2 = [Image.open(p).resize((tw, thh)) for p in frames]
                    imgs2[0].save(gif, save_all=True, append_images=imgs2[1:],
                                  duration=int(1000 / fps * step), loop=0)
                    files["gif"] = gif
            except ImportError:
                files["frames"] = frames
        return files
