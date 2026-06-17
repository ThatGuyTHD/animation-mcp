"""Tiny localhost file server over the exports directory so the Roblox Studio
companion plugin can fetch anim.json / combat_config.json via HttpService.
"""
from __future__ import annotations

import http.server
import os
import threading
from functools import partial
from typing import Optional

_server: Optional[http.server.ThreadingHTTPServer] = None
_port = 0


def serve_exports(export_dir: str, port: int = 8973) -> str:
    global _server, _port
    if _server is not None:
        return f"http://127.0.0.1:{_port}"
    os.makedirs(export_dir, exist_ok=True)
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=export_dir)
    for p in (port, 0):
        try:
            _server = http.server.ThreadingHTTPServer(("127.0.0.1", p), handler)
            break
        except OSError:
            continue
    assert _server is not None
    _port = _server.server_address[1]
    t = threading.Thread(target=_server.serve_forever, daemon=True)
    t.start()
    return f"http://127.0.0.1:{_port}"


def stop() -> None:
    global _server
    if _server is not None:
        _server.shutdown()
        _server = None
