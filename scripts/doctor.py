"""Local setup doctor and MCP config printer for animation-mcp.

Run:
  uv run python scripts/doctor.py
  uv run python scripts/doctor.py --configs
  uv run python scripts/doctor.py --smoke
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"


def status(label: str, ok: bool, detail: str) -> bool:
    mark = "ok" if ok else "warn"
    print(f"[{mark}] {label}: {detail}")
    return ok


def path_for_config(path: Path) -> str:
    return path.resolve().as_posix()


def powershell_quote(value: str) -> str:
    escaped = value.replace("`", "``").replace('"', '`"')
    return f'"{escaped}"'


def mcp_json(path: str) -> dict[str, Any]:
    return {
        "mcpServers": {
            "animation-mcp": {
                "command": "uv",
                "args": ["--directory", path, "run", "animation-mcp"],
                "env": {"ANIMMCP_ENGINE": "auto"},
            }
        }
    }


def opencode_json(path: str) -> dict[str, Any]:
    return {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {
            "animation-mcp": {
                "type": "local",
                "command": ["uv", "--directory", path, "run", "animation-mcp"],
                "enabled": True,
                "environment": {"ANIMMCP_ENGINE": "auto"},
            }
        },
    }


def print_configs() -> None:
    root_path = path_for_config(ROOT)
    root_ps = str(ROOT.resolve())

    print("== One-command local installer ==")
    print(r".\install.ps1")
    print(r".\install.ps1 -DryRun")
    print()

    print("== Claude Code ==")
    print(
        "claude mcp add animation-mcp --scope user -- uv --directory "
        f"{powershell_quote(root_ps)} run animation-mcp"
    )
    print("claude mcp list")
    print()

    print("== Codex config.toml ==")
    print("[mcp_servers.animation-mcp]")
    print('command = "uv"')
    print(f'args = ["--directory", "{root_path}", "run", "animation-mcp"]')
    print("startup_timeout_sec = 30")
    print("tool_timeout_sec = 300")
    print()
    print("[mcp_servers.animation-mcp.env]")
    print('ANIMMCP_ENGINE = "auto"')
    print()

    print("== Cursor / generic mcp.json ==")
    print(json.dumps(mcp_json(root_path), indent=2))
    print()

    print("== OpenCode opencode.json ==")
    print(json.dumps(opencode_json(root_path), indent=2))
    print()

    print("Project-local files included in this repo:")
    print(f"  {ROOT / '.mcp.json'}")
    print(f"  {ROOT / '.cursor' / 'mcp.json'}")
    print(f"  {ROOT / '.codex' / 'config.toml'}")


def check_python() -> bool:
    version = sys.version_info
    return status(
        "Python",
        version >= (3, 10),
        f"{version.major}.{version.minor}.{version.micro} at {sys.executable}",
    )


def check_uv() -> bool:
    uv = shutil.which("uv")
    return status("uv", uv is not None, uv or "not found on PATH")


def check_import(module: str, package_hint: str) -> bool:
    found = importlib.util.find_spec(module) is not None
    hint = "importable" if found else f"missing; run uv sync or install {package_hint}"
    return status(module, found, hint)


def check_library() -> bool:
    sys.path.insert(0, str(SERVER_DIR))
    try:
        from animation_mcp.engine_blender import find_blender
        from animation_mcp.library import Library

        lib = Library()
        detail = (
            f"{len(lib.poses)} poses, {len(lib.fragments)} fragments, "
            f"{len(lib.styles)} styles, {len(lib.references)} references"
        )
        ok = status("asset library", True, detail)
        blender = find_blender()
        status("Blender", True, blender or "not found; fallback engine will be used")
        return ok
    except Exception as exc:
        return status("asset library", False, f"{type(exc).__name__}: {exc}")


def run_smoke() -> int:
    uv = shutil.which("uv")
    if uv:
        cmd = [uv, "run", "python", "scripts/smoke_test.py"]
    else:
        cmd = [sys.executable, "scripts/smoke_test.py"]
    print("== running smoke test ==")
    print(" ".join(cmd))
    return subprocess.call(cmd, cwd=ROOT)


def main() -> int:
    parser = argparse.ArgumentParser(description="Check animation-mcp setup.")
    parser.add_argument("--configs", action="store_true", help="print MCP config snippets")
    parser.add_argument("--smoke", action="store_true", help="run the full fallback smoke test")
    args = parser.parse_args()

    if args.configs:
        print_configs()
        return 0

    print("== animation-mcp doctor ==")
    print(f"root: {ROOT}")
    checks = [
        check_python(),
        check_uv(),
        check_import("mcp", "mcp"),
        check_import("PIL", "pillow"),
        check_import("numpy", "numpy"),
        check_library(),
    ]

    print()
    if all(checks):
        print("Ready. Next: connect your AI app with `uv run python scripts/doctor.py --configs`.")
    else:
        print("Some checks need attention. Run `uv sync`, then rerun this doctor.")

    if args.smoke:
        return run_smoke()
    return 0 if all(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
