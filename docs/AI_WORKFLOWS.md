# AI Workflow Prompts

Use these after your MCP client shows `animation-mcp` as connected.

## First animation

```text
Use animation-mcp to create a fast anime 4-hit Roblox M1 combo for an R15 blocky
rig. Read animmcp://docs/style-bible and animmcp://docs/quality-gates first.
Use references before composing. Solve it, render a contact sheet, critique it,
repair mechanical issues if needed, and export Roblox files with serve=true.
```

## Heavier finisher

```text
Use animation-mcp to create a heavy single-hit finisher for an R15 blocky Roblox
rig. Make the windup readable, add hit pause, camera shake, hitbox markers, and
a clear recovery. Render a contact sheet, critique the motion, repair mechanical
issues, and export Roblox files.
```

## Locomotion cycle

```text
Use animation-mcp to create a looping run cycle for an R15 blocky Roblox rig.
Use the movement pose library and keep it suitable for Humanoid-driven travel.
Solve it, render a contact sheet or GIF, critique it as a loop, repair issues,
and export Roblox files.
```

## Custom style pass

```text
Use animation-mcp to make the current move feel more anime and snappy without
breaking Roblox readability. Inspect the style and timing resources, adjust
timing/style modifiers, solve, render, critique, repair if needed, and show me
what changed before exporting.
```

## What the AI should not do

```text
Do not manually invent raw bone rotations, CFrames, or per-joint math. Use the
MCP's semantic tools: poses, fragments, IK targets, root motion, markers, timing,
style modifiers, critique, repair, and export.
```

## Expected tool order

```text
create_rig_session
read animmcp://docs/style-bible
read animmcp://docs/quality-gates
search_motion_reference and/or list_pose_library
compose_move
apply_pose_fragments / set_ik_targets / apply_motion_path / add_hit_pause / add_markers
solve_animation
render_preview
critique_motion
repair_animation or refine manually
export_for_roblox
```
