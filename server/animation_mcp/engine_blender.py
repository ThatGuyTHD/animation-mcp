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
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from .engine_base import EngineUnavailable
from .schemas import BakeResult, Program

BLENDER_ENV = "ANIMMCP_BLENDER_PATH"


def find_blender() -> Optional[str]:
    p = os.environ.get(BLENDER_ENV) or os.environ.get("BLENDER_PATH")
    if p:
        if not os.path.isfile(p):
            raise EngineUnavailable(f"Explicit Blender executable does not exist: {p}")
        return str(Path(p).resolve())
    w = shutil.which("blender")
    if w:
        return w
    candidates = []
    for root in (
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ):
        candidates.extend(Path(root).glob("Blender Foundation/Blender*/blender.exe"))
    candidates.extend(Path("/Applications").glob("Blender*.app/Contents/MacOS/Blender"))
    candidates.sort(
        key=lambda c: tuple(int(v) for v in re.findall(r"\d+", c.parent.name)), reverse=True
    )
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _repo_paths() -> tuple[str, str]:
    here = os.path.dirname(os.path.abspath(__file__))
    server_dir = os.path.normpath(os.path.join(here, ".."))
    from .paths import resource_dir

    daemon = str(resource_dir("blender") / "animmcp_daemon.py")
    return server_dir, daemon


class BlenderEngine:
    name = "blender"

    def __init__(self, blender_path: Optional[str] = None, startup_timeout: float = 120.0):
        self.blender_path = blender_path or find_blender()
        if not self.blender_path:
            raise EngineUnavailable(
                f"Blender not found. Set {BLENDER_ENV} or install Blender / add it to PATH."
            )
        self.startup_timeout = startup_timeout
        self.proc: Optional[subprocess.Popen] = None
        self.sock: Optional[socket.socket] = None
        self._buf = b""
        self._last_program: Optional[Program] = None
        self._lock = threading.RLock()
        self._log_file = None
        self.log_path = None
        self.backend_info = {}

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
        self._log_file = tempfile.NamedTemporaryFile(
            prefix="animmcp-blender-", suffix=".log", mode="w", delete=False
        )
        self.log_path = self._log_file.name
        cmd = [
            self.blender_path,
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "-noaudio",
            "--python",
            daemon,
            "--",
            "--port",
            str(port),
            "--server-pkg",
            server_dir,
        ]
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=self._log_file,
                stderr=self._log_file,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            self.close()
            raise
        deadline = time.monotonic() + self.startup_timeout
        last_err: Optional[Exception] = None
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                code = self.proc.returncode
                self.close()
                raise EngineUnavailable(
                    f"Blender exited during startup (code {code}). Log: {self.log_path}"
                )
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=2.0)
                s.settimeout(min(5.0, max(0.1, deadline - time.monotonic())))
                self.sock = s
                self.backend_info = self.call("ping")
                s.settimeout(240.0)
                return
            except (OSError, EngineUnavailable) as e:
                last_err = e
                if self.sock is not None:
                    self.sock.close()
                self.sock = None
                self._buf = b""
                time.sleep(0.4)
        self.close()
        raise EngineUnavailable(
            f"Could not connect to Blender daemon: {last_err}. Log: {self.log_path}"
        )

    def call(self, cmd: str, **kwargs: Any) -> Any:
        with self._lock:
            return self._call_locked(cmd, **kwargs)

    def _call_locked(self, cmd: str, **kwargs: Any) -> Any:
        self._start()
        assert self.sock is not None
        msg = json.dumps({"cmd": cmd, **kwargs}).encode("utf-8") + b"\n"
        try:
            self.sock.sendall(msg)
            while b"\n" not in self._buf:
                chunk = self.sock.recv(1 << 20)
                if not chunk:
                    raise OSError("Blender daemon closed the connection")
                self._buf += chunk
            line, self._buf = self._buf.split(b"\n", 1)
            resp = json.loads(line)
            if not isinstance(resp, dict) or "ok" not in resp:
                raise ValueError("Invalid daemon response envelope")
        except (OSError, ValueError) as exc:
            # A timed-out call may still be computing. Never consume its late reply
            # as the result of another command or retain an orphaned scene process.
            self.sock.close()
            self.sock = None
            self._buf = b""
            if cmd != "ping":
                if self.proc is not None:
                    self.proc.kill()
                self.close()
            raise EngineUnavailable(
                f"Blender communication failed during {cmd}: {exc}. Re-solve the scene. Log: {self.log_path}"
            ) from exc
        if not resp.get("ok"):
            raise RuntimeError(
                f"blender daemon error in '{cmd}': {resp.get('error')}\n"
                f"{resp.get('trace', '')[-800:]}"
            )
        return resp.get("result")

    def close(self) -> None:
        try:
            if self.sock is not None:
                self.sock.settimeout(1.0)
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
                self.proc.wait(timeout=5)
            self.proc = None
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None
        self._buf = b""

    # ------------------------------------------------------------ protocol
    def new_scene(self, rig_profile: dict[str, Any], fps: int) -> None:
        self._rig_profile = rig_profile
        self._fps = fps
        self.call("new_scene", rig_profile=rig_profile, fps=fps)

    def solve(self, program: Program) -> dict[str, Any]:
        self._last_program = program
        self._contact_diagnostics = []
        # One canonical solve for R6, measured rigs, splines and contacts. Blender
        # displays/bakes these same samples instead of silently using a different
        # quaternion interpolation or IK algorithm for the preview.
        from .engine_fallback import FallbackEngine
        from .schemas import FKKey

        solver = FallbackEngine()
        solver.new_scene(self._rig_profile, self._fps)
        solver.solve(program)
        solved = solver.bake()
        self._contact_diagnostics = solved.diagnostics
        self._slides = solved.local_pos
        program = Program.from_dict(program.to_dict())
        program.constraints, program.ik_tasks, program.locks = [], [], []
        program.pose_layers = []  # Already included in the canonical solved keys.
        # So are polish, world plants and the scene context that drove them: Blender keys the
        # solved rotations as they are, and the per-frame context arrays need not travel.
        program.polish, program.world_plants, program.context = {}, [], {}
        program.routes = []  # limb paths are in the solved rotations too
        program.sheet = {}
        root = self._rig_profile["root_joint"]
        program.fk_keys = [
            FKKey(
                joint=j,
                frame=f,
                quat=solved.local_quats[j][f],
                pos=solved.root_pos[f] if j == root else solved.local_pos[j][f] if j in solved.local_pos else None,
                ease="linear",
                overshoot=0,
            )
            for j in solved.joints
            for f in range(solved.frames)
        ]
        return self.call("solve", program=program.to_dict())

    def bake(self) -> BakeResult:
        result = BakeResult.from_dict(self.call("bake"))
        result.diagnostics = self._contact_diagnostics
        result.local_pos = getattr(self, "_slides", {})
        return result

    def export_fbx(self, path: str) -> Optional[str]:
        return self.call("export_fbx", path=path).get("fbx")

    def save_blend(self, path: str) -> str:
        return self.call("save_blend", path=path).get("blend")

    def preview(
        self, out_dir: str, mode: str = "contact_sheet", every_n: int = 0, size: int = 600
    ) -> dict[str, Any]:
        daemon_mode = {
            "contact_sheet": "frames",
            "gif": "frames",
            "mp4": "mp4",
            "both": "both",
        }.get(mode, "frames")
        result = self.call(
            "preview",
            out_dir=out_dir,
            mode=daemon_mode,
            every_n=(every_n or 1) if mode == "gif" else every_n,
            size=size,
        )
        files: dict[str, Any] = {}
        if "mp4" in result:
            files["mp4"] = result["mp4"]
        frames = result.get("frames") or []
        files["frames"] = frames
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
                    d.text(
                        ((i % cols) * tw + 4, (i // cols) * thh + 3),
                        f"f{int(fr)}",
                        fill=(255, 220, 90),
                    )
                out = os.path.join(out_dir, f"{name}_sheet.png")
                sheet.save(out)
                files["contact_sheet"] = out
                if mode == "gif":
                    gif = os.path.join(out_dir, f"{name}.gif")
                    fps = self._last_program.fps if self._last_program else 60
                    step = every_n or 1
                    imgs2 = [Image.open(p).resize((tw, thh)) for p in frames]
                    imgs2[0].save(
                        gif,
                        save_all=True,
                        append_images=imgs2[1:],
                        duration=int(1000 / fps * step),
                        loop=0,
                    )
                    files["gif"] = gif
            except ImportError:
                files["frames"] = frames
        return files
