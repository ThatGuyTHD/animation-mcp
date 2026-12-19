# Animation MCP

Create Roblox R6 and R15 animations from timed poses, preview the motion, and sync effects to the frames where hits land.

## Before and after

https://github.com/user-attachments/assets/bc92c53b-b244-42b8-aec7-0c481bb4a954

**Same rig, new motion engine.** The gray side shows the original take. The color side shows the update.

| Time | Watch for |
| --- | --- |
| 0:05 · Landing | The character drops into the landing, absorbs the impact and pushes back up. |
| 0:10 · Nadir Stomp | The lifted leg and tilted torso make the windup easy to read before the foot comes down. |
| 0:24 · Black Flash | The shoulders turn into the punch. A brief freeze holds the hit before the follow-through. |
| 0:29 · Four-hit combo | Watch the second character react to each hit and lift off the ground on the finisher. |

[Get started](docs/GETTING_STARTED.md) · [Pose chart examples](assets/stage/examples.json) · [Commercial use and licensing](#license)

## Write a pose chart

Give `animate` a timing chart of poses and frame counts. It returns a preview and notes on the motion.
For example, these arguments create a short strike with a 12-frame impact freeze.

```json
{
  "name": "BlackFlash",
  "poses": [
    {"id": "coil", "in": 16, "move": "slow", "hold": 7, "body": "wind_r*1.3 low", "r_arm": "low_back", "l_arm": "reach", "legs": "fight_l"},
    {"id": "hit", "in": 3, "move": "strike", "stop": 12, "hit": "r_hand", "go": [0, 2.4], "body": ["throw_r", {"lean": 24}],
     "r_arm": "punch", "l_arm": "swept", "legs": "lunge_l"},
    {"id": "end", "in": 30, "move": "settle", "hold": 14, "body": "tall", "arms": "loose", "legs": "easy"}
  ]
}
```

- **R6 limbs that work.** A block arm that can only turn about its shoulder swings like a pendulum, and a block leg has to do the splits to
  crouch. Here they also slide along their sockets, the way hand animators cheat them, so punches are straight, crouches keep their feet
  together and hands meet. R15 bends its elbows and knees from the same chart.
- **Performed, not interpolated.** What is blended between poses is where the hips, fists and feet are, not joint angles: planted feet stay
  planted, a 720 is two spins, hips lead a strike and loose arms arrive late, hits freeze and jolt, holds breathe. `style` says how much.
- **About 130 pose words, 13 moves, 11 styles, 21 effects**, all freely combined and scaled, plus numbers over any of them and `math` for anything
  there is no word for.
- **A picture and a director's notes with every change**, in about a second: poses over the timing, frame by frame through a hit, motion arcs, a
  silhouette check, two characters in one shot, or a page for the user to turn and slow down.
- **Help not repeating itself.** `ideas` deals unlike ways to stage a move. `vary` makes other takes side by side. Clips that open like the last ones are
  noticed. `house_style` keeps the user's taste, and their characters' signature poses, between sessions and between AIs.
- **Any part, any frame.** A pose can give one arm, the hips or the head its own time (`"timing": {"body": -2, "l_arm": 4}`), and a `breakdown` sends just
  the fist over the top while the rest of the body carries on. `parts: "upper"` makes a clip the legs can walk and run under. Every edit says what it
  changed, so an AI can tell it changed nothing else.
- **Effects that match.** `look(what="hits")` gives where every hit lands, which way it goes and the plane a cut swings in, as CFrames, so slashes, hitboxes
  and knockback go the way the animation does. Game packs carry the same (`anims:onHit`).
- **The other half of the fight.** `react` writes the victim's clip from the attack: frozen on the same frames, thrown the way each hit goes.
- **No snapping back.** `travel: "game"` leaves the clip on the spot and has the game pack's player move the character along the same path.
- **23 tools in the default list.** Use `more_tools` to find and call additional tools, or set `ANIMMCP_TOOLS=full` to list them all.

## Direct motion and sync effects in Studio

Use `direction` to tune balance, lock a supporting foot, shape a jump or add recoil. Attach named
`hooks` to joints and use `events` to cue effects, audio and scripts at a pose or a frame offset.
For example, a flash can start at hand contact and keep moving while the character freezes.

1. Call `performance_guide()` for a complete [landing example](assets/docs/performance.md).
2. Run `inspect_performance` to check foot drift, floor contact, joint turns and hook positions.
3. Use `install_performance` in Studio Edit mode to install the native sequence, score and Luau modules.
   Read the score with `Performance.readScore(pack)` or use `Performance.load(pack, origin)` for playback.
   Both handle long scores stored in multiple parts.

Start with [the manual](assets/docs/animate.md) (`guide("animate")`) and [the example clips](assets/stage/examples.json) (`guide("examples")`).
[How it works inside](docs/STAGE.md).

# v0.4: pose by intent, polish and animator review

An AI animates by describing the body, not by guessing joint angles, then
judges the result from readable renders and an animation lead's notes.

- **Body controls.** `author_poses` and `edit_pose` take per-pose controls:
  - `pelvis {offset, turn, lean, tilt}`, `spine {turn, lean, tilt}`, `head {look_at}`;
  - hands `{at, from, elbow}` or `{direction, reach}`;
  - feet `{at, turn, heel_up, lift}` or `{planted}`; moving a placed foot steps it.

  The server solves the measured rig: hinge-only R15 elbows and knees, aimed R6
  rigid limbs, and custom humanoid chains. Placed feet stay planted and are
  auto-locked between beats; a foot moved to a new spot steps there on a lifted
  arc, heel first off the floor. If the requested pelvis height leaves a planted
  foot short of the floor, the body lowers just enough and the result says so.
  Unreachable targets are reported, never stretched. On R6, planted feet place
  the body.
- **R6 done the R6 way.** R6 has its own pose library (`r6_*`: stances, jab,
  cross, hook, uppercut, chambers, kicks, smash, air, dodge) written for straight
  limbs, and `compose_move` builds R6 moves from it; an R15 pose on R6 fails and
  names its R6 version. A lower body spreads the straight legs front to back, the
  hips turn against the torso so planted feet stay put (big turns pivot the
  stance and back), and results say what R6 cannot show (`r6_translations`).
- **Paths and patterns.** A hand or foot can take `path` (`over`, `under`,
  `outside`, `inside`) or `via` a point between poses; a straight R6 arm punching
  from low goes over the top on its own instead of scooping like a pendulum.
  `add_barrage` lays out a whole rush of alternating punches (shrinking gaps,
  varied heights, counter-turning torso, Hit markers, finisher) in one call.
  Re-authoring a clip keeps its markers and hit-stops on the poses that remain.
- **Polish.** `set_polish(overlap, breathing, ...)` simulates follow-through:
  the head, spine, arms and hands drag behind fast body moves, overshoot and
  settle. Breathing keeps holds alive. Strikes still land where they were posed,
  elbows only swing about their hinge, and feet stay planted.
- **Review renders.** `render_preview` returns two images by default, on either
  engine, in under a second:
  - labelled side and front key poses (beats, Hit markers, hit-stops, floor scale);
  - an onion-skin summary with per-frame spacing trails and a speed graph.
- **Craft critique.** `critique_motion` adds animator's notes for anticipation,
  spacing pops, soft impacts, dead holds, everything stopping at once, arcs,
  twinning, balance, stilts (legs that never move while the body fights), foot
  skating, the hips-to-hand power chain, limbs passing through the body, and how
  each held pose reads from eight angles (and the game's shot camera): T-pose,
  salute, mirror-image arms. Combat checks (weightless strikes, muddy silhouettes,
  robotic cadence, underhand punch paths) run on R6 too and on any clip with Hit
  markers. Each note has frames, why it matters and the edit to make.
- **Your avatar in renders.** `set_appearance` dresses Blender renders in the
  avatar's body colours and classic shirt, pants and face images.
- **Leaner client contract.** Concise server instructions, a tested
  [quickstart](assets/docs/quickstart.md), and compact tool results with no
  duplicated payloads. Use `include_plan` or `detail` when you want everything.

Start with [the quickstart](assets/docs/quickstart.md). Both review images below
come from the quickstart's R15 jab-cross recipe, run through the tools:

![Labelled key poses](docs/images/r15_native_jab_cross_review.png)
![Onion skin, spacing trails and speed graph](docs/images/r15_native_jab_cross_motion.png)

## v0.3 capabilities

The local server supports native R6, measured R15/custom rigs, original pose
authoring, imported authored motion and arbitrary Blender scene animation.
The AI supplies creative direction; no additional hosted AI key is needed.
This is an animation workbench, not a trained text-to-motion generator or an
automatic guarantee of AAA quality.

- Six real R6 joints, measured native attachment bases and rigid limb contacts.
- GLB/glTF/FBX/BVH motion import, original skin/material reuse and measured retargeting.
- Verified joint-data imports from external generators, with an optional NVIDIA Kimodo converter.
- Ground fitting against the actual animated skin, including subframe measurements.
- Smooth pose curves, loop conditioning, editable acting layers before contact solving, and gradual grip/contact transitions.
- Long sequence assembly with quaternion crossfades, editable sources, markers and root travel.

- Original joint poses, custom rigs, moving/attached prop tracks, full grip constraints
  and explicit contact/clearance residuals.
- Isolated asynchronous Blender jobs with arbitrary bpy access, editable .blend
  outputs, source/code hashes, cancellation, timeouts and actual render artifacts.
- Native scene inspection and channel animation for objects, bones, shape keys,
  cameras and constraint properties; assembly views and offline MP4 playback.
- Live Motor6D/AnimationConstraint/Bone rig inspection and native Studio sequence
  import/temporary registration, without manual profile pasting.
- Durable sessions, optimistic revision checks, rollback, exact-revision exports,
  separate mechanical/visual/runtime evidence and a shared cue timeline.
- Reference-first modeling guidance integrated with the local Blender MCP's image
  search, gathering, contact sheets and observation tools.

Start with [R6, sourced motion and choreography](assets/docs/motion_authoring.md),
[current workflows](docs/AI_WORKFLOWS.md) and the
[scene workbench](assets/docs/scene_workbench.md). Server registration is unchanged;
reconnect the MCP client after updating to discover the new tools.

Checks: `python -m unittest discover -s scripts -p 'test_*.py'`,
`python scripts/smoke_test.py --blender` and `python scripts/verify_live_workbench.py`.
These are capability tests, not broad acceptance of a generated performance.
See the [improvement report](docs/QUALITY_UPGRADE_REPORT.md) for exercised behavior,
the independent review results and remaining limitations.

## Original setup and optional combat examples

# animation-mcp

Animation MCP lets an AI coding assistant create Roblox combat animations by
calling tools instead of hand-editing bones, CFrames, or rig math.

If you are new to MCP: think of this project as a local animation workstation for
your AI app. You connect it once in Claude Code, Codex, Cursor, OpenCode, ZCode,
or another MCP client, then ask the AI for moves like "make a fast anime 4-hit
M1 combo." The AI calls this server's tools, previews and critiques the result,
repairs any mechanical issues, and exports Roblox-ready files.

## One-command install

On Windows, open PowerShell in this folder and run:

```powershell
.\install.ps1
```

Or double-click/run:

```cmd
install.cmd
```

That single command installs dependencies, adds missing MCP config for Codex,
Cursor, OpenCode, and project-local clients, tries Claude Code registration when
the `claude` CLI is available, prepares ZCode's import source, and runs the setup
doctor. Clients that already contain `animation-mcp` are left unchanged.

To preview what it would change:

```powershell
.\install.ps1 -DryRun
```

 `irm` remote command:

```powershell
$env:ANIMMCP_REPO_ZIP="https://github.com/ThatGuyTHD/animation-mcp/archive/refs/heads/main.zip"; irm "https://raw.githubusercontent.com/ThatGuyTHD/animation-mcp/main/install.ps1" | iex
```

More installer options are in [docs/INSTALLER.md](docs/INSTALLER.md).

## Manual 5-minute setup

1. Install Python 3.11+ and [uv](https://docs.astral.sh/uv/).
2. Open a terminal in this folder.
3. Install the Python environment:

```powershell
uv sync
```

4. Check that the project is healthy:

```powershell
uv run python scripts/doctor.py
```

5. Print copy/paste config for your AI app:

```powershell
uv run python scripts/doctor.py --configs
```

That command prints ready-to-use snippets for Claude Code, Codex, Cursor,
OpenCode, and generic MCP clients using the exact path to this checkout.

## Connect your AI app

### Claude Code

Run this from any terminal, replacing the path if needed:

```powershell
claude mcp add animation-mcp --scope user -- uv --directory "C:\path\to\Animation MCP" run animation-mcp
claude mcp list
```

This repo also includes a project-scoped `.mcp.json` for Claude Code. If you open
Claude Code from this project folder, Claude can use that local config instead.

### Codex

Add this to `~/.codex/config.toml`, or keep the project-scoped
`.codex/config.toml` in this repo:

```toml
[mcp_servers.animation-mcp]
command = "uv"
args = ["--directory", "C:/path/to/Animation MCP", "run", "animation-mcp"]
startup_timeout_sec = 30
tool_timeout_sec = 300

[mcp_servers.animation-mcp.env]
ANIMMCP_ENGINE = "auto"
```

### Cursor

Cursor can use the included `.cursor/mcp.json` when this folder is open. For a
global install, add this to your Cursor MCP config:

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

### OpenCode

The installer writes OpenCode's user config automatically:

```powershell
.\install.ps1 -Clients OpenCode
```

For manual setup, use
[docs/client-configs/opencode.config.json](docs/client-configs/opencode.config.json)
in `~/.config/opencode/opencode.json` and replace its example path.

### ZCode

Prepare ZCode's supported OpenCode import source:

```powershell
.\install.ps1 -Clients ZCode
```

Then open ZCode and choose **Settings > MCP Servers > Import**. Select
`animation-mcp` from the OpenCode source and click **Import**.

After connecting, open your client's MCP tools view and confirm that
`animation-mcp` exposes tools such as `ideas`, `animate`, `edit`, `look` and
`import_animation_to_studio`.

More complete setup paths live in [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)
and [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md).

## First prompt to try

Paste this into your AI app after the MCP is connected:

```text
Use animation-mcp to make a fast anime four-hit R6 combo. Ask it for ideas first, make it
with animate, look hard at the picture, fix the worst thing with edit, and look again. Then
put it in Studio.
```

The usual way through:

```text
ideas("four hit combo")        unlike ways to stage it, as charts that already play
animate(name, poses)           a picture and notes come back
edit(set={...}, look="both")   one thing at a time; it says what changed and shows before and after
look(what="action" | "arcs" | "pose" | "hits")
vary(), react()                other takes; the victim's side
import_animation_to_studio, export_game_pack or export_for_roblox
```

The older tools (`author_poses`, `compose_move` and the rest) are behind `more_tools`.

Copy/paste workflow prompts are in [docs/AI_WORKFLOWS.md](docs/AI_WORKFLOWS.md).

## Requirements

- Python 3.11+ and `uv` recommended
- Optional: Blender 4.x/5.x for rendered previews, MP4, FBX, and `.blend`
  exports. Without Blender, the built-in pure-Python solver still creates
  animation data and stick-figure contact sheets/GIFs.
- Optional: Roblox Studio plus the companion plugin in
  [roblox/AnimMCPImporter.rbxmx](roblox/AnimMCPImporter.rbxmx)

Optional environment variables:

| Var | Meaning | Default |
|---|---|---|
| `ANIMMCP_ENGINE` | `auto`, `blender`, or `fallback` | `auto` |
| `ANIMMCP_BLENDER_PATH` | Explicit `blender.exe` path | auto-detected |
| `ANIMMCP_EXPORT_DIR` | Output directory | `./exports` |
| `ANIMMCP_ASSETS` | Asset library root | `./assets` |

## Roblox Studio import

1. Insert [roblox/AnimMCPImporter.rbxmx](roblox/AnimMCPImporter.rbxmx) into Studio,
   select its `AnimMCPImporter` Script and use **Save as Local Plugin**. The packaged
   child `AnimationIO` ModuleScript is required. Rebuild the package after adapter
   edits with `python scripts/build_studio_plugin.py`.
2. Enable **Allow HTTP Requests** in Game Settings > Security.
3. Ask your AI to run `export_for_roblox(serve=true)`.
4. In Studio, use **Import Animation** to pull `anim.json` from the local server.
5. Use **Register Temp Id** for quick playtesting, and **Build CombatConfig
   Module** for hit windows, damage, knockback, cancel windows, SFX, VFX, and
   camera shake data.

Outputs land in `exports/<session_id>/r<revision>/<move_name>/`. When serving is enabled, the Studio
plugin reads from `http://127.0.0.1:8973/latest/anim.json`.

## Verify the full pipeline

```powershell
uv run python scripts/smoke_test.py
uv run python scripts/smoke_test.py --blender
```

The first command uses the pure-Python fallback engine. The second also checks
Blender rendering and FBX export when Blender is installed.

## What this MCP gives the AI

- Semantic animation tools: choreography, poses, fragments, IK targets, root
  motion, hit pause, markers, timing, and style
- Resources the AI can read: style bible, combat timing, marker vocabulary,
  export rules, quality gates, bad examples, rigs, poses, grammar, and references
- Quality loop: solve, render, critique, auto-repair mechanical issues, export
- Roblox outputs: `anim.json`, marker sidecar, combat config JSON, Luau module,
  and optional FBX/Blend files through Blender

See [DESIGN.md](DESIGN.md) for the architecture.

## License

Animation MCP is free to use under the [Animation MCP Source-Available License](LICENSE).

- **Games and client work.** You can use the tool for commercial Roblox games, sell animations you create and ship the playback code with your work. No royalties or on-screen credit are required.
- **Private workflows.** You can modify the source and connect it to Claude Code, Studio, Blender or your own internal tools.
- **Bundled assets.** You can use the included original poses, timing studies and examples in your work. Third-party material keeps its own terms.
- **Resale and paid access.** Get written permission from [ThatGuyTHD](https://github.com/ThatGuyTHD) before selling the tool, bundling it in a paid product or charging for access through a wrapper, plugin or hosted service.

See [the full terms](LICENSE) for distribution rights and [the licensing discussion](https://github.com/ThatGuyTHD/animation-mcp/issues/2) for background.
