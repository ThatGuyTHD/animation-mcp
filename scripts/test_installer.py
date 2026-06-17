"""Behavior checks for the Windows installer.

These tests intentionally avoid real user config directories. They run the
installer with a temporary ConfigHome so global Codex/Cursor config writes are
safe to verify.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.ps1"


def run_installer(*args: str) -> subprocess.CompletedProcess[str]:
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(INSTALLER),
        *args,
    ]
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=120)


def assert_success(result: subprocess.CompletedProcess[str]) -> None:
    if result.returncode != 0:
        raise AssertionError(
            f"command failed with {result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


def test_dry_run_does_not_write_config() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        result = run_installer(
            "-RepoPath",
            str(ROOT),
            "-Clients",
            "Codex,Cursor",
            "-ConfigHome",
            tmp,
            "-DryRun",
            "-SkipUvInstall",
            "-SkipUvSync",
            "-SkipDoctor",
        )
        assert_success(result)
        output = result.stdout
        assert "DRY RUN" in output
        assert "Codex" in output
        assert "Cursor" in output
        assert not (Path(tmp) / ".codex" / "config.toml").exists()
        assert not (Path(tmp) / ".cursor" / "mcp.json").exists()


def test_temp_config_install_writes_codex_and_cursor() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        result = run_installer(
            "-RepoPath",
            str(ROOT),
            "-Clients",
            "Codex,Cursor",
            "-ConfigHome",
            tmp,
            "-SkipUvInstall",
            "-SkipUvSync",
            "-SkipDoctor",
        )
        assert_success(result)

        codex_config = Path(tmp) / ".codex" / "config.toml"
        cursor_config = Path(tmp) / ".cursor" / "mcp.json"
        assert codex_config.exists()
        assert cursor_config.exists()

        codex_text = codex_config.read_text(encoding="utf-8")
        assert "[mcp_servers.animation-mcp]" in codex_text
        assert "animation-mcp" in codex_text
        assert ROOT.as_posix() in codex_text

        cursor = json.loads(cursor_config.read_text(encoding="utf-8"))
        server = cursor["mcpServers"]["animation-mcp"]
        assert server["command"] == "uv"
        assert server["args"] == ["--directory", ROOT.as_posix(), "run", "animation-mcp"]
        assert server["env"]["ANIMMCP_ENGINE"] == "auto"


def test_installer_script_parses() -> None:
    command = (
        "$script = Get-Content -Raw -LiteralPath 'install.ps1'; "
        "$null = [scriptblock]::Create($script); "
        "Write-Output 'parse-ok'"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert_success(result)
    assert "parse-ok" in result.stdout


def main() -> int:
    tests = [
        test_dry_run_does_not_write_config,
        test_temp_config_install_writes_codex_and_cursor,
        test_installer_script_parses,
    ]
    failures = 0
    for test in tests:
        try:
            test()
            print(f"ok - {test.__name__}")
        except Exception as exc:
            failures += 1
            print(f"FAIL - {test.__name__}: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
