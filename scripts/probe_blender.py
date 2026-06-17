"""Debug probe: run the canonical combo through the Blender engine and print
full critique findings. Usage: python scripts/probe_blender.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

from animation_mcp.compiler import compile_plan
from animation_mcp.composer import compose_move
from animation_mcp.critique import critique
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.library import Library


def main() -> None:
    lib = Library()
    plan, _ = compose_move(lib, "probe", "m1_combo",
                           ["jab_l", "cross_r", "hook_l", "uppercut_r"],
                           style="anime_shonen", timing_profile="anime_rush")
    prog = compile_plan(plan, lib)
    rig = lib.rig(plan.rig)
    be = BlenderEngine()
    try:
        be.new_scene(rig.raw, plan.fps)
        be.solve(prog)
        bake = be.bake()
        rep = critique(bake, prog, plan, rig)
        print("score", rep["quality_score"], "fails", rep["fails"])
        for f in rep["findings"]:
            print("[{}] {}: {} frames={}".format(
                f["severity"], f["gate"], f["message"][:140], f["frames"][:8]))
        print("stats", rep["stats"])
    finally:
        be.close()


if __name__ == "__main__":
    main()
