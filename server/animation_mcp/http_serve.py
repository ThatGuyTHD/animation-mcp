"""Tiny localhost file server over an export directory: the Roblox Studio companion plugin fetches
anim.json / combat_config.json through it, and the scene viewer (export_scene_viewer) is served by it.

The MCP server serves its export directory on port 8973 when free (the plugin's default), else any
free port. From a shell, a folder (a viewer, a package) is served on 8974 when free, leaving 8973 to
the MCP server and the plugin:

    python http_serve.py <folder> [--port 8974]
"""

from __future__ import annotations

import argparse
import http.server
import os
import socket
import sys
import threading
from functools import partial
from pathlib import Path
from typing import Optional

DEFAULT_PORT = 8973  # the MCP server's export server, which the Studio plugin fetches from
SHELL_PORT = 8974    # a folder served from a shell
_servers = {}
_lock = threading.RLock()


class ExportServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(http.server.SimpleHTTPRequestHandler):
    # Fixed types: on Windows the registry can map .js to text/plain, which a browser may refuse to run.
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                      ".css": "text/css; charset=utf-8", ".json": "application/json", ".png": "image/png"}

    def log_message(self, *_):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")  # a re-export shows on reload
        super().end_headers()

    def list_directory(self, path):
        self.send_error(403, "Directory listing disabled")
        return None

    def translate_path(self, path):
        target = Path(super().translate_path(path)).resolve()
        root = Path(self.directory).resolve()
        if not target.is_relative_to(root) or any(
            p.startswith(".") for p in target.relative_to(root).parts
        ):
            return str(root / "__unavailable__")
        return str(target)


def _bind(root: str, port: int) -> ExportServer:
    handler = partial(Handler, directory=root)
    try:
        return ExportServer(("127.0.0.1", port), handler)
    except OSError:
        return ExportServer(("127.0.0.1", 0), handler)


def serve_exports(export_dir: str, port: int = DEFAULT_PORT) -> str:
    """Serve export_dir in the background (once per folder); returns its base URL."""
    root = os.path.realpath(export_dir)
    with _lock:
        if root in _servers:
            return f"http://127.0.0.1:{_servers[root].server_address[1]}"
        os.makedirs(root, exist_ok=True)
        server = _bind(root, port)
        _servers[root] = server
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_address[1]}"


def served_url(path: str) -> Optional[str]:
    """The URL of a file or folder under a folder this process already serves, else None."""
    target = Path(os.path.realpath(path))
    with _lock:
        for root, server in _servers.items():
            if target.is_relative_to(root):
                rel = target.relative_to(root).as_posix()
                return f"http://127.0.0.1:{server.server_address[1]}/" + ("" if rel == "." else rel)
    return None


def stop() -> None:
    with _lock:
        servers = list(_servers.values())
        _servers.clear()
    for server in servers:
        server.shutdown()
        server.server_close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="http_serve",
                                     description="Serve an export folder (a scene viewer, a package) on localhost.")
    parser.add_argument("folder", help="the folder to serve, e.g. a scene viewer export")
    parser.add_argument("--port", type=int, default=SHELL_PORT,
                        help=f"port to try first (default {SHELL_PORT}; 8973 is the MCP server's); "
                             "any free port when it is taken")
    args = parser.parse_args(argv)
    root = os.path.realpath(args.folder)
    if not os.path.isdir(root):
        print(f"no such folder: {root}", file=sys.stderr)
        return 2
    server = _bind(root, args.port)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/" + ("index.html" if os.path.isfile(os.path.join(root, "index.html")) else "")
    if port != args.port:
        print(f"port {args.port} is taken; using {port}")
    print(f"serving {root}\nopen {url}\n(Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
