# One-Command Installer

The Windows installer is [install.ps1](../install.ps1). It is meant for people
who should not have to understand MCP config files before using the project.

## Local install

Open PowerShell in the repo and run:

```powershell
.\install.ps1
```

Or use the cmd wrapper:

```cmd
install.cmd
```

The default install does this:

- Finds this animation-mcp checkout
- Installs uv if it is missing
- Runs `uv sync`
- Adds missing project-local config to `.mcp.json`, `.cursor/mcp.json`, and `.codex/config.toml`
- Adds missing user-level Codex config at `~/.codex/config.toml`
- Adds missing user-level Cursor config at `~/.cursor/mcp.json`
- Adds missing OpenCode config at `~/.config/opencode/opencode.json`
- Prepares ZCode's supported OpenCode import source
- Runs `claude mcp add ...` when the Claude Code CLI is available
- Runs `uv run python scripts/doctor.py`

Existing `animation-mcp` entries are skipped without modification. Files are
backed up only when the installer needs to add a missing entry.

## Dry run

```powershell
.\install.ps1 -DryRun
```

Dry run prints the actions without writing files or changing global config.

## Choose clients

```powershell
.\install.ps1 -Clients Codex,Cursor
.\install.ps1 -Clients OpenCode,ZCode
.\install.ps1 -Clients Project
.\install.ps1 -Clients ClaudeCode
```

Allowed clients:

- `All`
- `Project`
- `Codex`
- `Cursor`
- `ClaudeCode`
- `OpenCode`
- `ZCode`

Selecting `ZCode` also prepares the OpenCode entry ZCode imports. After the
installer finishes, open ZCode and choose **Settings > MCP Servers > Import**,
select `animation-mcp` from the OpenCode source, and click **Import**.

## Full verification

```powershell
.\install.ps1 -Smoke
```

This runs the doctor plus the full fallback smoke test.

## Remote `irm` command

Run this from PowerShell:

```powershell
$env:ANIMMCP_REPO_ZIP="https://github.com/ThatGuyTHD/animation-mcp/archive/refs/heads/main.zip"; irm "https://raw.githubusercontent.com/ThatGuyTHD/animation-mcp/main/install.ps1" | iex
```

Why the zip URL? When PowerShell runs a script through `irm ... | iex`, the script
does not know which repository it came from. `ANIMMCP_REPO_ZIP` tells the
installer where to download the project if the user is not already inside a
checkout.

## Advanced options

```powershell
.\install.ps1 -RepoPath "C:\path\to\Animation MCP"
.\install.ps1 -Engine fallback
.\install.ps1 -SkipUvInstall
.\install.ps1 -SkipUvSync
.\install.ps1 -SkipDoctor
```

Test-only option:

```powershell
.\install.ps1 -Clients Codex,Cursor -ConfigHome "$env:TEMP\animmcp-test" -DryRun
```

`-ConfigHome` redirects user config writes and is useful for CI or safe local
testing.
