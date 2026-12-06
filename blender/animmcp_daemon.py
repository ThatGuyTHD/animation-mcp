"""animation-mcp Blender daemon.

Runs INSIDE headless Blender:
    blender -b --factory-startup -noaudio --python animmcp_daemon.py -- \
        --port 8977 --server-pkg "<path to repo>/server"

Listens on localhost for newline-delimited JSON commands from the MCP server's
BlenderEngine bridge and executes them with bpy. Shares the pure-python math
(kinematics, easing, schemas) with the server package so both engines compile
and interpolate identically.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import traceback


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--server-pkg", required=True, help="path to the repo's server/ dir")
    args = ap.parse_args(argv)

    sys.path.insert(0, args.server_pkg)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    import bpy_ops  # noqa: E402  (lives next to this file)
    from surface_regions import measure_surface_regions

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", args.port))
    srv.listen(1)
    print(f"[animmcp-daemon] listening on 127.0.0.1:{args.port}", flush=True)

    handlers = {
        "ping": bpy_ops.ping,
        "new_scene": bpy_ops.new_scene,
        "solve": bpy_ops.solve,
        "bake": bpy_ops.bake,
        "preview": bpy_ops.preview,
        "measure_surface_ground": bpy_ops.measure_surface_ground,
        "measure_surface_regions": measure_surface_regions,
        "export_fbx": bpy_ops.export_fbx,
        "save_blend": bpy_ops.save_blend,
    }

    running = True
    while running:
        conn, _ = srv.accept()
        buf = b""
        with conn:
            while True:
                chunk = conn.recv(1 << 16)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        msg = json.loads(line)
                        cmd = msg.pop("cmd")
                        if cmd == "quit":
                            conn.sendall(b'{"ok": true, "result": "bye"}\n')
                            running = False
                            break
                        result = handlers[cmd](**msg)
                        payload = json.dumps({"ok": True, "result": result})
                    except Exception as e:  # report, don't die
                        payload = json.dumps({"ok": False,
                                              "error": f"{type(e).__name__}: {e}",
                                              "trace": traceback.format_exc()[-2000:]})
                    conn.sendall(payload.encode("utf-8") + b"\n")
                if not running:
                    break
    srv.close()
    print("[animmcp-daemon] shutting down", flush=True)


main()
