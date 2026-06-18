# OpenCode and ZCode Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add idempotent OpenCode and ZCode onboarding to the Windows installer without changing animation-mcp server behavior.

**Architecture:** Extend the existing PowerShell client dispatch with an OpenCode JSON merger and a ZCode import instruction that reuses the OpenCode entry. Add early-exit checks to existing client writers so an existing `animation-mcp` entry is preserved and produces no backup or write.

**Tech Stack:** PowerShell 5.1, Python 3.10+, JSON, TOML text blocks, `uv`

---

## File Map

- Modify `install.ps1`: recognize OpenCode/ZCode, merge OpenCode config, and skip existing server entries for every supported client.
- Modify `scripts/test_installer.py`: test OpenCode output, ZCode preparation, and repeat-install preservation in temporary homes.
- Create `docs/client-configs/opencode.config.json`: provide a manual OpenCode template.
- Modify `scripts/doctor.py`: print the OpenCode snippet alongside existing client snippets.
- Modify `README.md`: name OpenCode/ZCode in installer output and add their shortest setup path.
- Modify `docs/INSTALLER.md`: document client names, skip behavior, and ZCode's one-click import.
- Modify `docs/INTEGRATIONS.md`: document OpenCode's official schema and ZCode's supported import flow.
- Modify `docs/GETTING_STARTED.md`: include both clients in the beginner path.

No files under `server/`, `assets/`, `roblox/`, `blender/`, or `examples/` will change.

### Task 1: Lock Idempotent Client Behavior With Tests

**Files:**
- Modify: `scripts/test_installer.py`
- Test: `scripts/test_installer.py`

- [ ] **Step 1: Add helpers for temporary config installation**

Add a helper that supplies the common safe installer flags:

```python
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
```

- [ ] **Step 2: Write the failing OpenCode and ZCode test**

Add a test that runs `-Clients ZCode`, expects the official OpenCode shape at
`.config/opencode/opencode.json`, and expects the ZCode import instruction:

```python
def test_zcode_prepares_opencode_import_source() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        result = install_to(tmp, "ZCode")
        assert_success(result)
        config = json.loads(
            (Path(tmp) / ".config" / "opencode" / "opencode.json").read_text(
                encoding="utf-8"
            )
        )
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
```

- [ ] **Step 3: Write the failing repeat-install preservation test**

Seed custom Codex, Cursor, and OpenCode entries, run the installer, and assert
the files remain byte-for-byte identical with no `.bak-*` files:

```python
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
            '[mcp_servers.animation-mcp]\ncommand = "custom"\n', encoding="utf-8"
        )
        cursor.write_text(
            json.dumps({"mcpServers": {"animation-mcp": {"command": "custom"}}}),
            encoding="utf-8",
        )
        opencode.write_text(
            json.dumps({"mcp": {"animation-mcp": {"type": "local", "command": ["custom"]}}}),
            encoding="utf-8",
        )
        before = {path: path.read_bytes() for path in (codex, cursor, opencode)}

        result = install_to(tmp, "Codex,Cursor,OpenCode")
        assert_success(result)

        assert result.stdout.count("Already configured - skipped") == 3
        assert all(path.read_bytes() == content for path, content in before.items())
        assert not list(home.rglob("*.bak-*"))
```

- [ ] **Step 4: Register both tests in `main()`**

Append both test functions to the existing `tests` list.

- [ ] **Step 5: Run tests and verify RED**

Run: `uv run python scripts/test_installer.py`

Expected: the new tests fail because `OpenCode` and `ZCode` are unknown clients
and existing entries are currently rewritten.

- [ ] **Step 6: Commit the failing tests**

```powershell
git add -- scripts/test_installer.py
git commit -m "Test idempotent OpenCode and ZCode setup"
```

### Task 2: Implement Skip Detection for Existing Clients

**Files:**
- Modify: `install.ps1`
- Test: `scripts/test_installer.py`

- [ ] **Step 1: Add JSON and TOML presence checks**

Add focused helpers after `Write-TextFile`:

```powershell
function Get-JsonConfig {
    param([string]$Path, [string]$RootProperty)
    if (Test-Path -LiteralPath $Path) {
        return Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
    }
    $root = [pscustomobject]@{}
    $root | Add-Member -MemberType NoteProperty -Name $RootProperty -Value ([pscustomobject]@{})
    return $root
}

function Test-JsonServerConfigured {
    param([object]$Root, [string]$RootProperty)
    $container = $Root.PSObject.Properties[$RootProperty].Value
    return ($null -ne $container -and
        $container.PSObject.Properties.Name -contains "animation-mcp")
}

function Test-CodexServerConfigured {
    param([string]$Text)
    return $Text -match '(?m)^\[mcp_servers\.animation-mcp(?:\.|\])'
}

function Write-AlreadyConfigured {
    Write-Host "Already configured - skipped" -ForegroundColor Yellow
}
```

- [ ] **Step 2: Make Codex stop before removing an existing block**

In `Install-CodexConfig`, call `Test-CodexServerConfigured $existing`; when
true, call `Write-AlreadyConfigured` and `return`. When absent, keep the current
append behavior so unrelated TOML remains unchanged.

- [ ] **Step 3: Make Cursor stop before replacing an existing property**

Load Cursor JSON through `Get-JsonConfig`. If
`Test-JsonServerConfigured $root "mcpServers"` is true, print the skip message
and return. Otherwise add the missing property and write the merged JSON.

- [ ] **Step 4: Make project-local writers skip files individually**

For `.mcp.json` and `.cursor/mcp.json`, parse each existing file and skip it
when `mcpServers.animation-mcp` exists. For `.codex/config.toml`, skip when the
TOML header exists. Only create a missing file or append a missing entry.

- [ ] **Step 5: Make Claude Code query before adding**

Before `claude mcp add`, run the read-only command with output suppressed:

```powershell
& $claude.Source mcp get animation-mcp *> $null
if ($LASTEXITCODE -eq 0) {
    Write-AlreadyConfigured
    return
}
```

Keep the existing behavior when the CLI is unavailable.

- [ ] **Step 6: Run the installer tests**

Run: `uv run python scripts/test_installer.py`

Expected: the existing Codex/Cursor tests pass; the preservation assertions
pass; the ZCode test still fails because its clients are not implemented yet.

### Task 3: Add OpenCode and ZCode Installer Support

**Files:**
- Modify: `install.ps1`
- Test: `scripts/test_installer.py`

- [ ] **Step 1: Extend client normalization**

Update `Get-ClientList` so `All` expands to:

```powershell
@("project", "codex", "cursor", "claudecode", "opencode", "zcode")
```

Add these cases:

```powershell
"open-code" { $normalized += "opencode" }
"opencode" { $normalized += "opencode" }
"z-code" { $normalized += @("opencode", "zcode") }
"zcode" { $normalized += @("opencode", "zcode") }
```

The shared `Select-Object -Unique` return prevents duplicate OpenCode writes.

- [ ] **Step 2: Add the documented OpenCode JSON writer**

Add `Install-OpenCodeConfig` targeting
`$HomePath\.config\opencode\opencode.json`. Load or create its `mcp` object,
skip an existing `animation-mcp`, and otherwise add:

```powershell
$server = [pscustomobject]@{
    type = "local"
    command = @("uv", "--directory", (ConvertTo-ConfigPath $RootPath), "run", "animation-mcp")
    enabled = $true
    environment = [pscustomobject]@{
        ANIMMCP_ENGINE = $Engine
    }
}
```

Preserve all unrelated root properties and MCP entries before calling
`Write-TextFile`.

- [ ] **Step 3: Add the ZCode instruction handler**

Add a handler that makes no private ZCode writes:

```powershell
function Install-ZCodeConfig {
    Write-Step "ZCode"
    Write-Host "Open ZCode, then choose Settings > MCP Servers > Import."
    Write-Host "Select animation-mcp from the OpenCode source and click Import."
}
```

- [ ] **Step 4: Dispatch the new clients**

Add `opencode` and `zcode` cases to the final installer switch. Update the
description and unknown-client error to list both names.

- [ ] **Step 5: Run tests and verify GREEN**

Run: `uv run python scripts/test_installer.py`

Expected: every installer behavior check prints `ok` and exits 0.

- [ ] **Step 6: Commit installer behavior**

```powershell
git add -- install.ps1 scripts/test_installer.py
git commit -m "Add idempotent OpenCode and ZCode setup"
```

### Task 4: Add Manual Config Output and Focused Documentation

**Files:**
- Create: `docs/client-configs/opencode.config.json`
- Modify: `scripts/doctor.py`
- Modify: `README.md`
- Modify: `docs/INSTALLER.md`
- Modify: `docs/INTEGRATIONS.md`
- Modify: `docs/GETTING_STARTED.md`

- [ ] **Step 1: Add the OpenCode template**

Create `docs/client-configs/opencode.config.json`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "animation-mcp": {
      "type": "local",
      "command": ["uv", "--directory", "C:/path/to/Animation MCP", "run", "animation-mcp"],
      "enabled": true,
      "environment": {
        "ANIMMCP_ENGINE": "auto"
      }
    }
  }
}
```

- [ ] **Step 2: Print the same shape from the doctor**

Add an `opencode_json(path: str)` helper returning the exact documented shape,
then print it under `== OpenCode opencode.json ==` in `print_configs()`.

- [ ] **Step 3: Update only client-facing documentation**

Document:

- `OpenCode` and `ZCode` are accepted `-Clients` values and included in `All`.
- OpenCode uses `~/.config/opencode/opencode.json`.
- ZCode imports the prepared entry through **Settings > MCP Servers > Import**.
- Existing `animation-mcp` entries are skipped without modification.
- The remote `irm` command remains unchanged.

Do not edit architecture, MCP tool, animation, export, Blender, or Roblox
sections except where a generic supported-client list appears.

- [ ] **Step 4: Parse all templates and print doctor configs**

Run:

```powershell
uv run python -c "import json, pathlib; json.loads(pathlib.Path('docs/client-configs/opencode.config.json').read_text()); print('json-ok')"
uv run python scripts/doctor.py --configs
```

Expected: `json-ok`, followed by an OpenCode block using the checkout's absolute
path.

- [ ] **Step 5: Commit documentation**

```powershell
git add -- docs/client-configs/opencode.config.json scripts/doctor.py README.md docs/INSTALLER.md docs/INTEGRATIONS.md docs/GETTING_STARTED.md
git commit -m "Document OpenCode and ZCode integration"
```

### Task 5: Verify Scope and Publish

**Files:**
- Verify all changed files

- [ ] **Step 1: Confirm no MCP implementation files changed**

Run: `git diff --name-only main...HEAD`

Expected: only the design/plan, installer, installer test, doctor, template, and
onboarding documentation listed in this plan.

- [ ] **Step 2: Run full installer verification**

```powershell
uv run python scripts/test_installer.py
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -DryRun -Clients All -SkipUvInstall -SkipUvSync -SkipDoctor
```

Expected: all tests pass; dry run lists project, Codex, Cursor, Claude Code,
OpenCode, and ZCode without writing configuration.

- [ ] **Step 3: Run regression verification**

```powershell
uv run python scripts/doctor.py
uv run python scripts/smoke_test.py
git diff --check
```

Expected: doctor exits 0, smoke test reports `ALL CHECKS PASSED`, and diff check
has no output.

- [ ] **Step 4: Push and open a draft pull request**

```powershell
git push -u origin codex/opencode-zcode-integration
```

Open a draft PR to `main` titled
`[codex] Add OpenCode and ZCode installer support`, describing the idempotent
skip behavior and verification commands.
