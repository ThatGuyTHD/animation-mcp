# Getting Started for Non-MCP Users

This guide assumes you have never installed an MCP server before.

## What you are installing

An MCP server is a local tool provider for an AI app. The AI app is the "client"
or "host" (Claude Code, Codex, Cursor, OpenCode, ZCode, etc.). This project is
the "server." Once connected, the AI can call animation tools from this folder.

Nothing runs in the cloud by default. The server starts locally when your AI app
needs it, talks over stdio, and writes exports into this repository unless you
change `ANIMMCP_EXPORT_DIR`.

## Step 1: Install the project automatically

On Windows, open PowerShell in this folder and run:

```powershell
.\install.ps1
```

That command checks/installs uv, runs `uv sync`, writes MCP config for the common
clients, and runs the doctor.

To see exactly what it would change without writing files:

```powershell
.\install.ps1 -DryRun
```

See [INSTALLER.md](INSTALLER.md) for switches and the `irm` publishing command.

## Manual install

Open a terminal in this folder:

```powershell
cd "C:\path\to\Animation MCP"
uv sync
```

If you do not want to use `uv`, install in editable mode with pip:

```powershell
python -m pip install -e .
```

`uv` is still recommended because most MCP clients can launch the server with
the same `uv --directory ... run animation-mcp` command.

## Step 2: Run the doctor manually

```powershell
uv run python scripts/doctor.py
```

You want to see:

- Python is 3.10 or newer
- `uv` is found
- `mcp` and `Pillow` import successfully
- The asset library loads poses, fragments, styles, grammar, and rigs

Blender is optional. If Blender is missing, the fallback engine still works.

## Step 3: Connect your AI app

Print personalized snippets:

```powershell
uv run python scripts/doctor.py --configs
```

Then follow the section for your app in [INTEGRATIONS.md](INTEGRATIONS.md).
ZCode users have one final in-app step: **Settings > MCP Servers > Import**, then
select `animation-mcp` from the OpenCode source.

## Step 4: Confirm the connection

In your AI app, ask:

```text
List the tools available from animation-mcp.
```

You should see animation tools such as:

- `create_rig_session`
- `list_pose_library`
- `search_motion_reference`
- `compose_move`
- `solve_animation`
- `render_preview`
- `critique_motion`
- `repair_animation`
- `export_for_roblox`

If tools do not show up, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Step 5: Make your first animation

Paste this into your AI app:

```text
Use animation-mcp to create a fast anime 4-hit Roblox M1 combo for the r15_native
rig. Read animmcp://docs/quickstart first and author it with body controls.
Solve it, look at both render_preview images, read the craft notes from
critique_motion, fix what they point out, and export Roblox files.
```

Generated files appear under `exports/<session_id>/r<revision>/<move_name>/`.

## Step 6: Import into Roblox Studio

1. Insert `roblox/AnimMCPImporter.rbxmx`, select its Script and save it as a local
   plugin. Keep the packaged child `AnimationIO` ModuleScript with it.
2. In Studio, enable Game Settings > Security > Allow HTTP Requests.
3. Ask the AI to call `export_for_roblox(serve=true)`.
4. In the plugin, use **Import Animation**.
5. Use **Register Temp Id** for a quick local playtest.

## Common beginner mistakes

- Do not run `animation-mcp` directly and expect a normal CLI. It is a stdio MCP
  server, so your AI app launches it.
- Use absolute paths in global configs. Spaces in `Animation MCP` are fine when
  the path is one JSON/TOML string.
- Restart the AI app after editing MCP config.
- If a client asks for "command" and "args", use `uv` as the command and put
  everything else in args.
- If Blender is not installed, keep `ANIMMCP_ENGINE=auto` or `fallback`.
