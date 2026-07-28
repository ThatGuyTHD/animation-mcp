"""Verify the general-animation path end to end: sequence templates (emotes /
interactions / reactions), the action catalog, alias roles, the new locomotion
cycles (swim / climb / crouch-walk / tread), the dance cycle, category-aware
critique gates, the joint-limit overshoot cap, and action-config export.

  python scripts/verify_general_animation.py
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
from animation_mcp.roblox_export import export_all  # noqa: E402
from animation_mcp.schemas import Plan, canonical_role, plan_category  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
EXPORTS = os.path.join(ROOT, "exports")


def check(cond: bool, msg: str) -> None:
    print(f"  [{'ok  ' if cond else 'FAIL'}] {msg}")
    if not cond:
        raise SystemExit(f"verify failed: {msg}")


def solve(lib: Library, plan: Plan):
    prog = compile_plan(plan, lib)
    rig = lib.rig(plan.rig)
    eng = FallbackEngine()
    eng.new_scene(rig.raw, plan.fps)
    eng.solve(prog)
    return prog, eng, eng.bake(), rig


def main() -> None:
    lib = Library()
    rig = lib.rig("r15_blocky")

    print("== schema: alias roles + categories ==")
    check(canonical_role("anticipation") == "windup", "anticipation -> windup")
    check(canonical_role("action") == "strike", "action -> strike")
    check(canonical_role("hold") == "contact", "hold -> contact")
    check(canonical_role("transition") == "recover", "transition -> recover")
    check(canonical_role("strike") == "strike", "canonical roles pass through")

    print("== grammar: action catalog loaded ==")
    actions = lib.grammar.get("actions", {})
    for a in ("wave_r", "bow_formal", "cheer_jump", "clap_triple", "point_forward_r",
              "shrug", "facepalm", "salute_hold_r", "pickup_ground_r", "drink_r",
              "reach_out_r", "sit_ground_settle", "sit_chair_settle", "scared_jump",
              "collapse_ko"):
        check(a in actions, f"action '{a}' in catalog")
        check(lib.action(a).get("phases"), f"action '{a}' has phases")

    print("== sequence template: emote ==")
    plan, warns = compose_move(lib, "verify_wave", "emote_solo", ["wave_r"])
    check(plan_category(plan) == "emote", "category = emote")
    check(plan.priority == "Action", "Action priority")
    check(plan.beats[0].pose == "idle_neutral" and plan.beats[-1].pose == "idle_neutral",
          "neutral lead-in and settle bookends")
    check(len(plan.foot_locks) == 2, "feet locked for a planted gesture")
    check(any(m.name == "Gesture" for m in plan.markers), "Gesture marker attached")
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(rep["quality_score"] >= 95 and rep["fails"] == 0,
          f"wave critique clean (score {rep['quality_score']})")

    print("== sequence: multi-action chain gets reset beats ==")
    plan, _ = compose_move(lib, "verify_chain", "emote_solo", ["point_forward_r", "shrug"])
    check(any(b.id.startswith("reset") for b in plan.beats), "neutral reset between actions")
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(rep["fails"] == 0, f"chained emote has no failing gates (score {rep['quality_score']})")

    print("== joint-limit overshoot cap ==")
    plan, _ = compose_move(lib, "verify_cheer", "emote_solo", ["cheer_jump"])
    prog, eng, bake, _ = solve(lib, plan)
    lo, hi = rig.limits["RightLowerArm"]["x"]
    worst = min(K.euler_deg_from_q(q)[0] for q in bake.local_quats["RightLowerArm"])
    check(worst >= lo - 6, f"springy style cannot hyperextend the elbow (min {worst:.1f} deg)")
    rep = critique(bake, prog, plan, rig)
    check(rep["fails"] == 0, f"cheer passes all gates (score {rep['quality_score']})")

    print("== feet-releasing actions (sit) ==")
    plan, _ = compose_move(lib, "verify_sit", "interaction", ["sit_ground_settle"])
    moving = {b.id for b in plan.beats if "feet_move" in b.tags}
    ids = [b.id for b in plan.beats]
    for lk in plan.foot_locks:
        span = ids[ids.index(lk.from_beat):ids.index(lk.to_beat) + 1]
        check(not (set(span) & moving),
              f"lock {lk.from_beat}->{lk.to_beat} avoids feet-moving beats")
    check(any("feet_move" in b.tags for b in plan.beats), "sit beats tagged feet_move")
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(rep["fails"] == 0, f"sit passes gates (score {rep['quality_score']})")

    print("== reaction: fast in, slow out ==")
    plan, _ = compose_move(lib, "verify_scare", "reaction", ["scared_jump"])
    check(plan.priority == "Action2", "reactions cut through at Action2")
    check(plan.timing_profile == "reaction_snap", "reaction_snap timing default")
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(rep["fails"] == 0, f"reaction passes gates (score {rep['quality_score']})")

    print("== defensive set (Combat Warriors inventory) ==")
    plan, _ = compose_move(lib, "verify_parry", "reaction", ["parry_guard"])
    check(any(m.name == "ParryWindowStart" for m in plan.markers), "parry window markers")
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(rep["fails"] == 0, f"parry stance passes gates (score {rep['quality_score']})")
    plan, _ = compose_move(lib, "verify_flinch", "reaction", ["hit_flinch"])
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(rep["fails"] == 0, f"hit flinch passes gates (score {rep['quality_score']})")

    print("== new locomotion + dance cycles ==")
    for tname, category, priority in (("swim_cycle", "locomotion", "Movement"),
                                      ("swim_idle_cycle", "locomotion", "Movement"),
                                      ("climb_cycle", "locomotion", "Movement"),
                                      ("crouch_walk_cycle", "locomotion", "Movement"),
                                      ("slide_cycle", "locomotion", "Movement"),
                                      ("crawl_cycle", "locomotion", "Movement"),
                                      ("groove_cycle", "dance", "Action")):
        plan, _ = compose_move(lib, f"verify_{tname}", tname, [])
        check(plan_category(plan) == category, f"{tname}: category {category}")
        check(plan.priority == priority, f"{tname}: priority {priority}")
        check(plan.loop and plan.beats[-1].pose == plan.beats[0].pose,
              f"{tname}: loop seam closed by construction")
        prog, eng, bake, _ = solve(lib, plan)
        rep = critique(bake, prog, plan, rig)
        check(rep["fails"] == 0, f"{tname}: no failing gates (score {rep['quality_score']})")

    print("== category-aware gates ==")
    # a dance's stepping feet must not be judged as foot skate
    plan, _ = compose_move(lib, "verify_groove2", "groove_cycle", [])
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(not any(f["gate"] == "foot_sliding" for f in rep["findings"]),
          "dance exempt from foot_sliding")
    # an idle must be judged by idle_life, not floaty
    plan, _ = compose_move(lib, "verify_idle2", "idle_cycle", [])
    prog, eng, bake, _ = solve(lib, plan)
    rep = critique(bake, prog, plan, rig)
    check(not any(f["gate"] == "floaty" for f in rep["findings"]), "idle exempt from floaty")

    print("== action config export (non-combat) ==")
    plan, _ = compose_move(lib, "verify_export_emote", "emote_solo", ["bow_formal"])
    prog, eng, bake, _ = solve(lib, plan)
    files = export_all(EXPORTS, bake, prog, plan, lib, rig)
    check("action_config_json" in files and "combat_config_json" not in files,
          "non-combat move ships action config, not combat config")
    with open(files["action_config_json"], "r", encoding="utf-8") as f:
        cfg = json.load(f)
    check(cfg["format"] == "animmcp-action-config/1", "action config format")
    check(cfg["category"] == "emote" and cfg["loop"] is False, "category + loop fields")
    check(any(e["name"] == "Gesture" for e in cfg["events"]), "marker events in config")
    with open(files["action_config_luau"], "r", encoding="utf-8") as f:
        luau = f.read()
    check("return ActionConfig" in luau, "ActionConfig.luau emitted")

    print("== combat regression: combat config still ships for hits ==")
    plan, _ = compose_move(lib, "verify_export_combat", "m1_combo", ["jab_l", "cross_r"])
    check(plan_category(plan) == "combat", "strike template stamps category combat")
    prog, eng, bake, _ = solve(lib, plan)
    files = export_all(EXPORTS, bake, prog, plan, lib, rig)
    check("combat_config_json" in files, "combat move still ships combat config")

    print("\nGENERAL ANIMATION VERIFIED")


if __name__ == "__main__":
    main()
