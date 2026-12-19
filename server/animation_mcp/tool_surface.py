"""Which tools a client is shown.

The server has grown to over 130 tools. Listing them all costs an AI about 50,000 tokens before it has done
anything, and leaves it to choose between several generations of ways to do the same thing; across the
recorded sessions a dozen of them made up most of the calls and half were never used. So a client is
shown the ones a clip is made with, and more_tools reaches the rest by name. Nothing was removed: a script
that calls a tool by name still can, and ANIMMCP_TOOLS=full lists everything as before.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

CORE = (
    # making a clip
    "ideas", "animate", "edit", "look", "vary", "react", "vocabulary", "house_style", "guide",
    "performance_guide", "inspect_performance", "install_performance",
    # the work so far
    "list_sessions", "fork_session", "restore_revision",
    # Roblox
    "list_animation_studios", "create_session_from_studio", "import_animation_to_studio", "preview_motion_in_studio",
    "get_studio_motion_preview", "export_game_pack", "export_for_roblox",
    "more_tools",
)

GROUPS = (
    ("older way of posing (clips not made with animate, and rigs that are not people)",
     ("create_rig_session", "author_poses", "edit_poses", "edit_pose", "review_motion", "critique_motion", "sample_motion", "render_preview", "get_plan", "get_dope_sheet",
      "set_polish", "set_steps", "set_keying", "add_markers", "update_marker", "remove_markers", "add_hit_pause", "add_barrage", "lock_feet", "plant_feet_world", "hold_gaze",
      "set_root_motion", "set_object_constraints", "set_automation", "list_adjustments", "query_reach", "repair_animation", "solve_animation", "bake_animation", "set_plan",
      "set_clip", "set_span_tags", "compare_clips", "compare_motion", "record_motion_review", "set_appearance", "inspect_legs", "inspect_motion_landmarks")),
    ("captured, generated and reference motion",
     ("generate_motion", "get_motion_job", "adopt_generated_motion", "import_motion_asset", "inspect_motion_asset", "create_session_from_motion_asset", "retarget_animation",
      "retarget_motion_asset", "import_video_reference", "ground_legs", "make_loop", "trim_animation", "condition_loop", "add_pose_layer", "add_motion_layer", "retime_animation",
      "resample_animation", "fit_model_ground", "fit_model_supports", "inspect_mesh_contacts", "inspect_model_regions", "create_motion_study")),
    ("several clips as one performance, and cutscenes",
     ("assemble_sequence", "find_motion_transition", "evaluate_motion_transitions", "list_scenes", "get_scene", "update_scene", "solve_scene", "verify_scene", "check_chain", "fix_seam",
      "render_chain", "load_game_context", "set_scene_context", "render_shot", "import_beat_sheet", "export_beat_sheet", "export_scene_package", "load_scene_package",
      "export_scene_viewer")),
    ("Blender scenes: creatures, props, simulations",
     ("submit_blender_job", "get_blender_job", "cancel_blender_job", "read_blender_job_image", "inspect_blender_scene", "animate_blender_scene", "render_asset_views")),
    ("into Roblox", ("inspect_rig", "apply_pending_studio_imports", "export_cue_timeline", "export_socket_tracks", "generate_combat_config", "create_marker_sidecar")),
)


def core() -> Optional[set[str]]:
    """The tools to list, or None for all of them."""
    return None if os.environ.get("ANIMMCP_TOOLS", "").strip().lower() in ("full", "all") else set(CORE)


def _line(text: str, limit: int = 120) -> str:
    """A tool's first sentence."""
    flat = " ".join((text or "").split())
    first = re.split(r"(?<=[.:;])\s", flat, maxsplit=1)[0]
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def _arguments(schema: dict[str, Any]) -> str:
    needed = set(schema.get("required", []))
    rows = []
    for name, spec in schema.get("properties", {}).items():
        kinds = [spec] if "type" in spec else spec.get("anyOf", [spec])
        kind = " | ".join(str(k.get("type", "any")) for k in kinds if k.get("type") != "null") or "any"
        rows.append(f"  {name}: {kind}" + (" (required)" if name in needed else f" = {json.dumps(spec['default'])}" if spec.get("default") not in (None, "") else ""))
    return "\n".join(rows)


def install(mcp) -> None:
    shown = core()

    @mcp.tool(structured_output=False)
    async def more_tools(name: str = "", args: Optional[dict[str, Any]] = None, search: str = "") -> Any:
        """The server's other tools: the older way of posing, captured and generated motion, cutscenes, Blender scenes. With nothing: what there
        is. name: how to use that one. name and args: run it, e.g. more_tools("sample_motion", {"session_id": "..."})."""
        tools = {t.name: t for t in await mcp.list_tools()}
        if not name:
            low = search.strip().lower()
            lines, told = [], set()
            for title, names in GROUPS:
                rows = [n for n in names if n in tools and (not low or low in n or low in (tools[n].description or "").lower())]
                told.update(names)
                if rows:
                    lines += [title + ":", *[f"  {n}: {_line(tools[n].description)}" for n in rows]]
            rest = [n for n in tools if n not in told and n not in CORE and (not low or low in n or low in (tools[n].description or "").lower())]
            if rest:
                lines += ["others:", *[f"  {n}: {_line(tools[n].description)}" for n in sorted(rest)]]
            return "\n".join(lines) or f"nothing about {search!r}"
        if name not in tools or name == "more_tools":
            import difflib

            near = difflib.get_close_matches(name, tools, n=4, cutoff=0.4)
            raise ValueError(f"no tool '{name}'{'; closest: ' + ', '.join(near) if near else ''}")
        if args is None:
            tool = tools[name]
            return f"{name}\n{(tool.description or '').strip()}\n\narguments:\n{_arguments(tool.inputSchema)}"
        result = await mcp.call_tool(name, args)
        return list(result[0] if isinstance(result, tuple) else result)

    if shown is None:
        return

    async def listed():
        return [t for t in await mcp.list_tools() if t.name in shown]

    mcp._mcp_server.list_tools()(listed)  # what a client is told; every tool still answers to its name
