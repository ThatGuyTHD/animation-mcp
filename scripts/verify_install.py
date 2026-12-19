"""Would a fresh install work? The project's own .venv has hidden a broken install before (an mcp
release that renamed FastMCP), so this starts from nothing.

    python scripts/verify_install.py            build, install, check, start the server, clean up
    python scripts/verify_install.py --keep     leave the folder for looking at

1. builds the wheel into a temporary folder (the project's .venv and uv.lock are not touched)
2. makes a new virtual environment and installs only the wheel, so dependencies resolve as a user's would
3. runs scripts/verify_wheel.py with that environment
4. starts the installed `animation-mcp` command from an unrelated folder and talks to it over stdio:
   lists the tools, reads the manual and makes a clip

Needs uv, and network access the first time (to fetch dependencies). Everything it writes is in the
temporary folder.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

CLIENT = '''
import asyncio, importlib.metadata, importlib.util, json, os, re, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    server = StdioServerParameters(command=sys.argv[1], args=[], env=dict(os.environ))
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = sorted(t.name for t in (await session.list_tools()).tools)
            guide = await session.call_tool("guide", {"topic": "animate"})
            clip = await session.call_tool("animate", {"name": "InstallCheck", "poses": [
                {"id": "ready", "hold": 4, "arms": "guard", "legs": "fight_l"},
                {"id": "hit", "in": 4, "move": "strike", "stop": 4, "hold": 6, "hit": "r_hand", "r_arm": "punch"}]})
            text = "".join(c.text for c in clip.content if c.type == "text")
            print(json.dumps(dict(
                tools=tools, guide_ok=not guide.isError and bool(guide.content),
                clip_ok=not clip.isError, picture=any(c.type == "image" for c in clip.content),
                session=bool(re.search(r"session_id=[a-f0-9]{32}", text)), said=text[:400],
                mcp=importlib.metadata.version("mcp"), package=importlib.util.find_spec("animation_mcp").origin)))

asyncio.run(asyncio.wait_for(main(), 180))
'''


def step(title: str, command: list[str], **kwargs) -> str:
    print(f"\n== {title}", flush=True)
    run = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                         stdin=subprocess.DEVNULL, timeout=900, **kwargs)
    if run.returncode != 0:
        print(run.stdout[-3000:])
        print(run.stderr[-3000:])
        raise SystemExit(f"FAILED: {title} (exit {run.returncode})")
    return run.stdout


def main() -> int:
    ap = argparse.ArgumentParser(description="fresh-environment install check")
    ap.add_argument("--keep", action="store_true", help="do not delete the temporary folder")
    args = ap.parse_args()
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv is not on PATH")
    work = Path(tempfile.mkdtemp(prefix="animmcp-install-"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANIMMCP_") and k not in ("VIRTUAL_ENV", "PYTHONPATH")}
    if not env.get("UV_NATIVE_TLS"):
        env["UV_SYSTEM_CERTS"] = "1"  # a PC whose antivirus inspects TLS needs the system's certificates
    try:
        step("build the wheel", [uv, "build", "--wheel", "--out-dir", str(work / "dist")], cwd=REPO, env=env)
        wheel = next((work / "dist").glob("*.whl"))
        version = f"{sys.version_info.major}.{sys.version_info.minor}"
        step("new virtual environment", [uv, "venv", "--python", version, str(work / "venv")], cwd=work, env=env)
        bin_dir = work / "venv" / ("Scripts" if os.name == "nt" else "bin")
        python = bin_dir / ("python.exe" if os.name == "nt" else "python")
        step("install only the wheel", [uv, "pip", "install", "--python", str(python), str(wheel)], cwd=work, env=env)
        step("dependency check", [uv, "pip", "check", "--python", str(python)], cwd=work, env=env)
        report = step("wheel check in the new environment",
                      [str(python), str(REPO / "scripts" / "verify_wheel.py"), str(wheel), "--output", str(work / "wheelcheck")],
                      cwd=work, env=env)
        wheel_report = json.loads(report[report.index("{"):])
        print(f"{len(wheel_report['checks'])} checks passed, {wheel_report['tool_count']} tools, "
              f"{wheel_report['source_files_compared']} packaged files match the source")
        for line in wheel_report["checks"]:
            if line.startswith("SKIPPED"):
                print(line)

        (work / "client.py").write_text(CLIENT, encoding="utf-8")
        served = dict(env, ANIMMCP_STATE_DIR=str(work / "run" / "state"), ANIMMCP_EXPORT_DIR=str(work / "run" / "exports"),
                      ANIMMCP_WORKSPACE=str(work / "run"), ANIMMCP_ENGINE="fallback")
        command = bin_dir / ("animation-mcp.exe" if os.name == "nt" else "animation-mcp")
        out = step("start the installed command and use it over stdio", [str(python), "-I", str(work / "client.py"), str(command)],
                   cwd=work, env=served)
        said = json.loads(out.strip().splitlines()[-1])
        sys.path.insert(0, str(REPO / "server"))
        from animation_mcp.tool_surface import CORE

        problems = []
        if said["tools"] != sorted(CORE):
            problems.append(f"tools listed differ from tool_surface: {sorted(set(said['tools']) ^ set(CORE))}")
        problems += [f"{key} failed" for key in ("guide_ok", "clip_ok", "picture", "session") if not said[key]]
        if int(said["mcp"].split(".")[0]) >= 2:
            problems.append(f"mcp {said['mcp']} was installed; 2.x renamed FastMCP")
        if not Path(said["package"]).resolve().is_relative_to((work / "venv").resolve()):
            problems.append(f"the server's package is not the installed one: {said['package']}")
        print(f"server lists {len(said['tools'])} tools, made a clip with a picture: {said['picture']}, mcp {said['mcp']}")
        if problems:
            print(said["said"])
            raise SystemExit("FAILED: " + "; ".join(problems))
        print("\nFresh install works.")
        return 0
    finally:
        if args.keep:
            print(f"left in {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
