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


def install_to(config_home: str, clients: str) -> subprocess.CompletedProcess[str]:
    return run_installer(
        "-RepoPath",
        str(ROOT),
        "-Clients",
        clients,
        "-ConfigHome",
        config_home,
        "-SkipUvInstall",
        "-SkipUvSync",
        "-SkipDoctor",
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


def test_zcode_prepares_opencode_import_source() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        result = install_to(tmp, "ZCode")
        assert_success(result)

        config_path = Path(tmp) / ".config" / "opencode" / "opencode.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        server = config["mcp"]["animation-mcp"]
        assert server["type"] == "local"
        assert server["command"] == [
            "uv",
            "--directory",
            ROOT.as_posix(),
            "run",
            "animation-mcp",
        ]
        assert server["enabled"] is True
        assert server["environment"]["ANIMMCP_ENGINE"] == "auto"
        assert "Settings > MCP Servers > Import" in result.stdout


def test_existing_client_entries_are_skipped_without_backups() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        codex = home / ".codex" / "config.toml"
        cursor = home / ".cursor" / "mcp.json"
        opencode = home / ".config" / "opencode" / "opencode.json"
        codex.parent.mkdir(parents=True)
        cursor.parent.mkdir(parents=True)
        opencode.parent.mkdir(parents=True)

        codex.write_text(
            '[mcp_servers.animation-mcp]\ncommand = "custom"\n',
            encoding="utf-8",
        )
        cursor.write_text(
            json.dumps(
                {"mcpServers": {"animation-mcp": {"command": "custom"}}}
            ),
            encoding="utf-8",
        )
        opencode.write_text(
            json.dumps(
                {
                    "mcp": {
                        "animation-mcp": {
                            "type": "local",
                            "command": ["custom"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        before = {path: path.read_bytes() for path in (codex, cursor, opencode)}

        result = install_to(tmp, "Codex,Cursor,OpenCode")
        assert_success(result)

        assert result.stdout.count("Already configured - skipped") == 3
        assert all(path.read_bytes() == content for path, content in before.items())
        assert not list(home.rglob("*.bak-*"))


def test_all_clients_dry_run_reaches_every_integration() -> None:
    result = run_installer(
        "-RepoPath",
        str(ROOT),
        "-Clients",
        "All",
        "-DryRun",
        "-SkipUvInstall",
        "-SkipUvSync",
        "-SkipDoctor",
    )
    assert_success(result)
    assert "Clients: project, codex, cursor, claudecode, opencode, zcode" in result.stdout
    assert "Settings > MCP Servers > Import" in result.stdout


def test_json_client_merges_preserve_unrelated_settings() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        cursor_path = home / ".cursor" / "mcp.json"
        opencode_path = home / ".config" / "opencode" / "opencode.json"
        cursor_path.parent.mkdir(parents=True)
        opencode_path.parent.mkdir(parents=True)
        cursor_path.write_text(
            json.dumps(
                {
                    "theme": "custom",
                    "mcpServers": {"existing": {"command": "existing"}},
                }
            ),
            encoding="utf-8",
        )
        opencode_path.write_text(
            json.dumps(
                {
                    "model": "custom/model",
                    "mcp": {
                        "existing": {
                            "type": "local",
                            "command": ["existing"],
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        result = install_to(tmp, "Cursor,OpenCode")
        assert_success(result)

        cursor = json.loads(cursor_path.read_text(encoding="utf-8"))
        opencode = json.loads(opencode_path.read_text(encoding="utf-8"))
        assert cursor["theme"] == "custom"
        assert cursor["mcpServers"]["existing"]["command"] == "existing"
        assert "animation-mcp" in cursor["mcpServers"]
        assert opencode["model"] == "custom/model"
        assert opencode["mcp"]["existing"]["command"] == ["existing"]
        assert "animation-mcp" in opencode["mcp"]


def test_doctor_prints_opencode_config() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/doctor.py", "--configs"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert_success(result)
    assert "== OpenCode opencode.json ==" in result.stdout
    assert '"type": "local"' in result.stdout
    assert '"environment"' in result.stdout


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
        test_zcode_prepares_opencode_import_source,
        test_existing_client_entries_are_skipped_without_backups,
        test_all_clients_dry_run_reaches_every_integration,
        test_json_client_merges_preserve_unrelated_settings,
        test_doctor_prints_opencode_config,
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
