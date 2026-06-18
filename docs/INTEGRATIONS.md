# MCP Client Integrations

The server command is the same everywhere:

```text
uv --directory "C:\path\to\Animation MCP" run animation-mcp
```

Use `uv run python scripts/doctor.py --configs` to print snippets with your real
path.

For most Windows users, the easier path is:

```powershell
.\install.ps1
```

The installer adds missing project-local, Codex, Cursor, and OpenCode config,
registers Claude Code when the `claude` CLI is available, and prepares ZCode's
import source. Existing `animation-mcp` entries are left unchanged. See
[INSTALLER.md](INSTALLER.md) for the `irm` publishing command and installer switches.

## Claude Code

Recommended user-level install:

```powershell
claude mcp add animation-mcp --scope user -- uv --directory "C:\path\to\Animation MCP" run animation-mcp
claude mcp list
```

Project-level install:

```powershell
cd "C:\path\to\Animation MCP"
claude mcp add animation-mcp --scope project -- uv --directory "." run animation-mcp
```

Claude Code stores project-scoped MCP config in `.mcp.json`. This repo includes
one so people opening Claude Code from the repo can start quickly.

Useful checks:

```powershell
claude mcp list
claude mcp get animation-mcp
```

## Codex

Codex reads MCP servers from `config.toml`. User config usually lives at
`~/.codex/config.toml`; project config can live at `.codex/config.toml`.

```toml
[mcp_servers.animation-mcp]
command = "uv"
args = ["--directory", "C:/path/to/Animation MCP", "run", "animation-mcp"]
startup_timeout_sec = 30
tool_timeout_sec = 300

[mcp_servers.animation-mcp.env]
ANIMMCP_ENGINE = "auto"
```

Notes:

- Use `/` in paths or escaped Windows backslashes.
- If you use the project `.codex/config.toml`, open Codex from this repository
  and trust the project so Codex loads the local config layer.
- `tool_timeout_sec = 300` gives Blender-heavy renders enough time.

## Cursor

Cursor supports MCP config through `mcp.json`. This repo includes
`.cursor/mcp.json` using `${workspaceFolder}` so it works when the repo folder is
open.

Global or manual config:

```json
{
  "mcpServers": {
    "animation-mcp": {
      "command": "uv",
      "args": ["--directory", "C:/path/to/Animation MCP", "run", "animation-mcp"],
      "env": {
        "ANIMMCP_ENGINE": "auto"
      }
    }
  }
}
```

In Cursor:

1. Open Settings.
2. Go to Features > Model Context Protocol.
3. Confirm `animation-mcp` is enabled.
4. Open MCP Logs if the server fails to start.

Cursor CLI users can also inspect MCP state with:

```powershell
agent mcp list
agent mcp list-tools animation-mcp
```

## OpenCode

Recommended install:

```powershell
.\install.ps1 -Clients OpenCode
```

OpenCode's user config lives at `~/.config/opencode/opencode.json`. Manual
config uses this shape:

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

Check the connection with:

```powershell
opencode mcp list
```

## ZCode

ZCode can import MCP servers from OpenCode. Run:

```powershell
.\install.ps1 -Clients ZCode
```

The installer prepares the OpenCode source without modifying ZCode's private
configuration. In ZCode, open **Settings > MCP Servers > Import**, select
`animation-mcp` from the OpenCode source, and click **Import**.

## Claude Desktop and other JSON MCP clients

Most stdio MCP clients use this shape:

```json
{
  "mcpServers": {
    "animation-mcp": {
      "command": "uv",
      "args": ["--directory", "C:/path/to/Animation MCP", "run", "animation-mcp"],
      "env": {
        "ANIMMCP_ENGINE": "auto"
      }
    }
  }
}
```

If the client has separate fields, map them like this:

| Client field | Value |
|---|---|
| Name | `animation-mcp` |
| Transport | `stdio` |
| Command | `uv` |
| Args | `--directory`, `C:/path/to/Animation MCP`, `run`, `animation-mcp` |
| Environment | `ANIMMCP_ENGINE=auto` |

## Optional Blender setup

Blender is only required for real rendered previews, MP4, FBX, and `.blend`
exports. The fallback engine works without it.

If Blender is not on PATH, add this environment variable to your MCP config:

```json
"env": {
  "ANIMMCP_ENGINE": "auto",
  "ANIMMCP_BLENDER_PATH": "C:/Program Files/Blender Foundation/Blender 5.1/blender.exe"
}
```

Use `ANIMMCP_ENGINE=fallback` if you want to force the pure-Python engine.

## Security notes for new users

Only connect MCP servers you trust. This server runs local Python code from this
repository, reads assets from `assets/`, and writes generated animation output to
`exports/` by default. Review config before sharing it with another project.

## Official docs

- [Claude Code MCP](https://code.claude.com/docs/en/mcp)
- [Codex config basics](https://developers.openai.com/codex/config-basic)
- [Codex config reference](https://developers.openai.com/codex/config-reference)
- [Cursor MCP](https://cursor.com/docs/mcp)
- [OpenCode MCP servers](https://opencode.ai/docs/mcp-servers/)
- [ZCode MCP servers](https://zcode.z.ai/en/docs/mcp-services)
