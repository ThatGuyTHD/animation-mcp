# Animation MCP Client Onboarding

Use this resource when a user has just connected animation-mcp or asks how to
make a Roblox animation with it.

## What this server does

This MCP server lets you author ANY Roblox character animation — combat moves,
locomotion cycles (walk/run/idle/swim/climb/crouch-walk), emotes and dances,
interactions (sit/pickup/drink/reach), and reactions — at the level of
choreography, timing, style, IK targets, hit pause, markers, critique, repair,
and export. Do not invent raw bone rotations or CFrames unless the user
explicitly asks for low-level debugging.

Three template kinds in `compose_move`:
- **strike** templates + `strikes=[...]` for combat (m1_combo, single_heavy...)
- **cycle** templates for loops (walk_cycle, swim_cycle, idle_cycle, groove_cycle...)
- **sequence** templates + `actions=[...]` for emotes/interactions/reactions
  (emote_solo with wave_r / bow_formal / cheer_jump..., interaction, reaction)

## Required first steps

1. Call `create_rig_session`.
2. Read `animmcp://docs/style-bible`.
3. Read `animmcp://docs/quality-gates`.
4. For non-combat work, read `animmcp://docs/animation-categories` (priorities,
   Animate-script slots, loop rules per category).
5. Use `search_motion_reference`, `list_pose_library`, `list_pose_fragments`,
   `get_motion_grammar`, and `list_styles_and_timing` to ground the move.

## Normal production loop

1. `compose_move`
2. Refine with `apply_pose_fragments`, `set_ik_targets`, `apply_motion_path`,
   `add_hit_pause`, `add_markers`, and `apply_style_modifiers`
3. `solve_animation`
4. `render_preview`
5. Inspect the returned image
6. `critique_motion`
7. `repair_animation(auto=true)` or make manual plan edits
8. `export_for_roblox`

## Roblox export expectations

Prefer `export_for_roblox(serve=true)` for Studio plugin workflows. This writes
files under `exports/<move_name>/` and serves `latest/anim.json` on localhost.
Use FBX only when Blender is available and the user needs it; the JSON/plugin
path carries Roblox markers and combat config data that FBX cannot carry.

## Good user-facing summary

After exporting, tell the user where the files are, the quality score, whether
the move is shippable, and the Studio plugin URL if serving is enabled.
