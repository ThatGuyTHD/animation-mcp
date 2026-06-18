# OpenCode and ZCode Installer Integration

## Goal

Extend the existing Windows installer so new users can connect animation-mcp to
OpenCode and prepare it for ZCode's supported import flow. Re-running the
installer must preserve any client that already contains an `animation-mcp`
entry.

## Scope

Only installer-facing files will change:

- `install.ps1`
- `scripts/test_installer.py`
- OpenCode and ZCode client configuration templates
- The README and installer/integration documentation where supported clients
  are listed or configured
- `scripts/doctor.py` only if its existing config output must list OpenCode

The MCP server implementation, animation engines, schemas, assets, Roblox
exporter, examples, and tool behavior are explicitly out of scope.

## Client Behavior

### OpenCode

The installer will add `OpenCode` as a valid client and include it in `All`. It
will merge a local stdio server into
`~/.config/opencode/opencode.json` using OpenCode's documented `mcp` schema:

- type: `local`
- command: `uv --directory <absolute repo path> run animation-mcp`
- enabled: `true`
- environment: `ANIMMCP_ENGINE=<selected engine>`

Other OpenCode settings and MCP servers will be preserved.

### ZCode

ZCode officially imports MCP servers from OpenCode. Selecting `ZCode` will
ensure the OpenCode source entry exists, then print the single remaining UI
step: **Settings > MCP Servers > Import**, selecting the OpenCode source.

The installer will not modify ZCode's undocumented private storage. Selecting
both `OpenCode` and `ZCode` will not write the OpenCode entry twice.

## Existing Configuration

Before writing a client configuration, the installer will check whether that
client already contains a server named `animation-mcp`.

If present, it will:

- print `Already configured - skipped`
- leave the existing entry unchanged, including custom command paths,
  environment variables, and timeouts
- avoid creating a backup because no write occurs

This rule applies to Codex, Cursor, Claude Code, OpenCode, and the project-local
configuration files touched by the installer. Missing entries are still added
without changing unrelated configuration.

For Claude Code, the installer will use `claude mcp get animation-mcp` when the
CLI is available and only run `claude mcp add` when the server is absent.

## Error Handling

- Invalid JSON in a target config remains a hard error instead of being
  overwritten.
- Missing parent directories are created only when a new entry must be written.
- ZCode setup remains successful after the OpenCode entry is prepared, while
  clearly stating that one in-app import click is required.

## Verification

Installer tests will use temporary config homes and verify:

- OpenCode receives the documented local MCP shape.
- Existing OpenCode, Cursor, and Codex `animation-mcp` entries are preserved.
- A second installer run makes no configuration changes or backup files.
- ZCode selection prepares the OpenCode import source and prints the import
  instruction.
- Existing unrelated settings and servers survive each merge.
- The PowerShell installer parses successfully.

The existing doctor and smoke tests will be run to prove the scoped installer
change did not affect animation-mcp behavior.
