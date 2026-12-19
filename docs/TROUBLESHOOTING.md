# Troubleshooting

## The MCP server does not appear in my AI app

First try the automatic installer from the repo root:

```powershell
.\install.ps1 -DryRun
.\install.ps1
```

Then restart your AI app.

Run:

```powershell
uv run python scripts/doctor.py --configs
```

Check that your client config uses:

- command: `uv`
- args: `--directory`, the absolute path to this repository, `run`,
  `animation-mcp`
- transport: `stdio`

Restart the AI app after changing MCP config.

## `uv` is not found

Install uv from https://docs.astral.sh/uv/ and reopen your terminal. Then run:

```powershell
uv --version
uv sync
```

If you prefer pip:

```powershell
python -m pip install -e .
```

Then configure your MCP client with:

```json
{
  "command": "python",
  "args": ["-m", "animation_mcp.server"]
}
```

Use this only after confirming `python -m pip install -e .` succeeded.

## Python package imports fail

Run:

```powershell
uv sync
uv run python scripts/doctor.py
```

If you use pip, run:

```powershell
python -m pip install -e .
python scripts/doctor.py
```

## Blender is missing

This is okay. The fallback engine still solves, critiques, previews, and exports
Roblox JSON.

Install Blender only if you need rendered previews, MP4, FBX, or `.blend`
exports. If Blender is installed but not found, add:

```json
"env": {
  "ANIMMCP_BLENDER_PATH": "C:/Program Files/Blender Foundation/Blender 5.1/blender.exe"
}
```

## The server starts but tools time out

Increase tool timeouts in your client config. Blender rendering can take longer
than normal text tools.

Codex example:

```toml
[mcp_servers.animation-mcp]
tool_timeout_sec = 300
startup_timeout_sec = 30
```

## The AI calls tools in a weird order

Paste this instruction into the conversation:

```text
For animation-mcp: read guide("animate"), ask ideas for a way to stage it, make it with
animate, look hard at the picture that comes back, change one thing at a time with edit, and
look again. Then import_animation_to_studio.
```

If it still reaches for tools like `create_rig_session` or `compose_move`, the app is running an
older copy of the server: quit it completely (on Windows, from the tray too) and start it again.

## Roblox Studio cannot import

Check:

- Game Settings > Security > Allow HTTP Requests is enabled.
- The AI called `export_for_roblox(serve=true)`.
- The returned URL starts with `http://127.0.0.1:`.
- You can open the returned `latest` URL in a browser.
- The Studio plugin is installed from `roblox/AnimMCPImporter.rbxmx`, including
  its child `AnimationIO` ModuleScript. A lone copied UI script is incomplete.

## Full pipeline check

Run:

```powershell
uv run python scripts/smoke_test.py
```

It should end with:

```text
ALL CHECKS PASSED
```
