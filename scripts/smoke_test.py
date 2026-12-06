"""End-to-end smoke test, no MCP client needed.

  python scripts/smoke_test.py            # fallback engine (pure python)
  python scripts/smoke_test.py --blender  # also run the Blender engine + compare

Builds the canonical example ('fast anime 4-hit M1 combo'), solves, critiques,
repairs, exports, and asserts pipeline invariants (IK reach, foot locking,
marker integrity, export file shapes).
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

from animation_mcp import kinematics as K  # noqa: E402
from animation_mcp.compiler import compile_plan  # noqa: E402
from animation_mcp.composer import compose_move  # noqa: E402
from animation_mcp.critique import critique  # noqa: E402
from animation_mcp.engine_fallback import FallbackEngine  # noqa: E402
from animation_mcp.library import Library  # noqa: E402
from animation_mcp.repair import apply_fix  # noqa: E402
from animation_mcp.roblox_export import export_all  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
EXPORTS = os.environ.get("ANIMMCP_EXPORT_DIR") or os.path.join(ROOT, "exports")


def check(cond: bool, msg: str) -> None:
    status = "ok  " if cond else "FAIL"
    print(f"  [{status}] {msg}")
    if not cond:
        raise SystemExit(f"smoke test failed: {msg}")


def main() -> None:
    print("== library ==")
    lib = Library()
    check(len(lib.poses) >= 20, f"pose library loaded ({len(lib.poses)} poses)")
    check(len(lib.fragments) >= 12, f"fragments loaded ({len(lib.fragments)})")
    check("anime_shonen" in lib.styles, "styles loaded")
    check("m1_combo" in lib.grammar["templates"], "grammar loaded")
    mirrored = lib.pose("jab_extend_r")  # only _l is authored
    check("RightUpperArm" in mirrored["joints"], "pose mirroring works (jab_extend_r)")
    refs = lib.search_references("anime 4 hit combo")
    check(refs and refs[0]["name"] == "anime_rush_4hit", f"reference search ({refs[0]['name']})")

    print("== compose ==")
    plan, warnings = compose_move(
        lib, "m1_anime_4hit", "m1_combo",
        ["jab_l", "cross_r", "hook_l", "uppercut_r"],
        style="anime_shonen", timing_profile="anime_rush")
    print(f"  beats: {[b.id for b in plan.beats]}")
    print(f"  grammar warnings: {warnings}")
    check(len(plan.beats) == 1 + 4 * 3 + 2, f"beat count ({len(plan.beats)})")
    check(len(plan.ik) == 4, "one IK directive per hit")
    check(len(plan.foot_locks) == 2, "both feet locked")
    check(any(h.at_beat == "h4_strike" for h in plan.hit_pauses), "finisher hit pause")
    check(any(m.name == "CameraShake" for m in plan.markers), "finisher camera shake marker")

    print("== compile ==")
    prog = compile_plan(plan, lib)
    print(f"  frames={prog.frames} fk_keys={len(prog.fk_keys)} ik={len(prog.ik_tasks)} "
          f"locks={len(prog.locks)} markers={len(prog.markers)} pauses={prog.pauses}")
    check(prog.frames > 30, "non-trivial length")
    check(len(prog.hits) == 4, "4 resolved hits")
    hit_frames = [h["frame"] for h in prog.hits]
    check(hit_frames == sorted(hit_frames), "hits in order")
    mk_names = {m.name for m in prog.markers}
    check({"SFX", "Hit", "HitboxOn", "HitboxOff"} <= mk_names, "core markers present")

    print("== solve (fallback) ==")
    eng = FallbackEngine()
    rig = lib.rig(plan.rig)
    eng.new_scene(rig.raw, plan.fps)
    eng.solve(prog)
    bake = eng.bake()
    check(bake.frames == prog.frames, "bake covers all frames")

    # IK reach: at each hit frame the striking wrist should be near its target
    for task in prog.ik_tasks:
        chain = rig.chains[task.chain]
        eff = chain["effector"]
        p = bake.world_pos[eff][min(task.end, bake.frames - 1)]
        d = K.vdist(p, task.target)
        reach = chain["lengths"][0] + chain["lengths"][1]
        # target may be beyond reach by design (punch_through); allow that slack
        shoulder = bake.world_pos[chain["joints"][0]][min(task.end, bake.frames - 1)]
        want = K.vdist(shoulder, task.target)
        slack = max(0.06, want - reach * 0.999)
        check(d <= slack + 0.08, f"IK reach {task.chain}: wrist {d:.3f} studs from target "
                                 f"(allowed {slack + 0.08:.3f})")

    # foot locking: ankles stay XZ-planted during locks (vertical heel rise is
    # allowed - the uppercut finisher legitimately lifts the body)
    import math as _m
    for lock in prog.locks:
        foot = rig.chains[lock.chain]["effector"]
        ps = bake.world_pos[foot][lock.start:min(lock.end, bake.frames - 1)]
        drift_xz = max(_m.hypot(p[0] - ps[0][0], p[2] - ps[0][2]) for p in ps)
        check(drift_xz < 0.06, f"{foot} XZ-pinned (drift {drift_xz:.4f} studs)")

    print("== critique ==")
    rep = critique(bake, prog, plan, rig)
    print(f"  score={rep['quality_score']} fails={rep['fails']} warns={rep['warns']} "
          f"infos={rep['infos']}")
    for f in rep["findings"]:
        print(f"    [{f['severity']}] {f['gate']}: {f['message'][:100]}")
    check(rep["fails"] == 0, "no failing gates on the canonical combo")
    check(rep["stats"]["speed_contrast"] > 3.0, f"snappy (contrast {rep['stats']['speed_contrast']})")

    print("== repair loop (simulate weak contact) ==")
    msg = apply_fix(plan, "add_contact_hold", {})
    print(f"  {msg}")
    prog2 = compile_plan(plan, lib)
    check(prog2.frames >= prog.frames, "holds extended the timeline")

    print("== export ==")
    eng2 = FallbackEngine()
    eng2.new_scene(rig.raw, plan.fps)
    eng2.solve(prog2)
    bake2 = eng2.bake()
    files = export_all(EXPORTS, bake2, prog2, plan, lib, rig)
    for k, p in files.items():
        print(f"  {k}: {os.path.relpath(p, ROOT)}")
    with open(files["anim_json"], "r", encoding="utf-8") as f:
        anim = json.load(f)
    check(anim["format"] == "animmcp-keyframes/1", "anim format")
    check(set(anim["keys"].keys()) == set(rig.order), "all 15 joints exported")
    names = [m["name"] for m in anim["markers"]]
    check(names[0] == "Start" and "End" in names and anim["markers"][names.index("End")]["frame"] == bake2.frames - 1
          and anim["markers"][-1]["name"] == anim["cue_end_marker"]["name"],
          "Start/End markers guaranteed (the cue end marker closes the list)")
    total_keys = anim["stats"]["total_keys"]
    dense = bake2.frames * len(rig.order)
    print(f"  key reduction: {dense} dense -> {total_keys} exported "
          f"({100*total_keys/dense:.0f}%)")
    # Reduction is driven by contact accuracy (measured part bounds within the
    # export's position tolerance), so a fast combo legitimately keeps most keys.
    stats = anim["stats"]
    check(total_keys <= dense and stats["pre_serialization_max_position_error"] <= stats["position_tolerance"],
          "keyframe reduction within its position tolerance")
    with open(files["combat_config_json"], "r", encoding="utf-8") as f:
        cfg = json.load(f)
    check(len(cfg["hits"]) == 4, "combat config has 4 hits")
    check(cfg["hits"][3]["hitPauseFrames"] >= 3, "finisher hit pause in config")
    check(cfg["hits"][3]["knockback"][1] > 0, "launcher knockback upward")
    with open(files["combat_config_luau"], "r", encoding="utf-8") as f:
        luau = f.read()
    check("return CombatConfig" in luau and "Vector3.new" in luau, "luau module emitted")

    print("== preview ==")
    pv = eng2.preview(os.path.join(EXPORTS, plan.name, "preview"), mode="both")
    for k, p in pv.items():
        print(f"  {k}: {os.path.relpath(p, ROOT)}")
    check("contact_sheet" in pv, "contact sheet rendered")

    if "--blender" in sys.argv:
        print("== blender engine ==")
        from animation_mcp.engine_blender import BlenderEngine
        be = BlenderEngine()
        try:
            be.new_scene(rig.raw, plan.fps)
            print("  scene built")
            be.solve(prog2)
            print("  solved")
            bbake = be.bake()
            check(bbake.frames == prog2.frames, "blender bake frame count")
            # FK agreement: compare a torso-driven joint world position at beat frames
            worst = 0.0
            for bid, fr in prog2.beat_frames.items():
                fr = min(fr, bbake.frames - 1)
                for j in ("UpperTorso", "Head", "LowerTorso"):
                    d = K.vdist(tuple(bbake.world_pos[j][fr]), bake2.world_pos[j][fr])
                    worst = max(worst, d)
            print(f"  FK agreement (torso/head at beat frames): worst {worst:.3f} studs")
            check(worst < 0.25, "engines agree on FK skeleton")
            brep = critique(bbake, prog2, plan, rig)
            print(f"  blender critique: score={brep['quality_score']} fails={brep['fails']}")
            pv2 = be.preview(os.path.join(EXPORTS, plan.name, "preview_blender"),
                             mode="contact_sheet", every_n=8)
            print(f"  preview: {pv2}")
            fbx = be.export_fbx(os.path.join(EXPORTS, plan.name, f"{plan.name}.fbx"))
            check(fbx is not None and os.path.isfile(fbx), f"fbx exported: {fbx}")
        finally:
            be.close()

    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    main()
