"""animation-mcp: original rig and Blender scene animation authoring for AI agents.

Layers:
  schemas      - the semantic Animation Plan (what the AI edits)
  library      - pose / fragment / style / timing / grammar / reference assets
  compiler     - Plan -> Program (engine-agnostic keyframe + IK directives)
  engines      - fallback (pure python FK/IK) and Blender (bpy daemon)
  critique     - motion quality checks on baked samples
  roblox_export- KeyframeSequence JSON, marker sidecar, combat config, Luau
  server       - the MCP surface (tools + resources)
"""

__version__ = "0.4.0"
