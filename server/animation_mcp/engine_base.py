"""Engine protocol. Two implementations:

  engine_fallback.FallbackEngine - pure python FK + analytic 2-bone IK.
      Deterministic, zero dependencies, runs anywhere (CI, no Blender).
  engine_blender.BlenderEngine   - drives a headless Blender daemon over a
      local socket: native F-curves, IK constraints, baking, real renders,
      FBX export.

Both consume the same compiled Program and return the same BakeResult, so the
critique gates validate either path identically.
"""
from __future__ import annotations

from typing import Any, Optional, Protocol

from .schemas import BakeResult, Program


class Engine(Protocol):
    name: str

    def new_scene(self, rig_profile: dict[str, Any], fps: int) -> None: ...

    def solve(self, program: Program) -> dict[str, Any]:
        """Load the program into the scene (keys, IK, locks). Returns summary."""
        ...

    def bake(self) -> BakeResult: ...

    def preview(self, out_dir: str, mode: str = "contact_sheet",
                every_n: int = 0, size: int = 220) -> dict[str, Any]: ...

    def export_fbx(self, path: str) -> Optional[str]: ...

    def close(self) -> None: ...


class EngineUnavailable(RuntimeError):
    pass
