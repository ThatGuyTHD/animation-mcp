"""Verify assets/poses/movement_poses.json and the grammar's cycle templates:
loading, mirroring, limit-safe composition, a rendered pose sheet, and
compose_move-built walk/run/idle loops that must pass loop_seam /
joint_integrity / scale gates.

Foot-slide gates are relaxed for the cycle checks: in-place locomotion
deliberately sweeps planted feet backward (the Humanoid drives travel).

  python scripts/verify_movement_poses.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))

from animation_mcp import kinematics as K  # noqa: E402
from animation_mcp.compiler import compile_plan  # noqa: E402
from animation_mcp.composer import compose_move  # noqa: E402
from animation_mcp.critique import critique  # noqa: E402
from animation_mcp.engine_fallback import FallbackEngine  # noqa: E402
from animation_mcp.library import Library  # noqa: E402
from animation_mcp.schemas import Beat, Plan, StyleSpec  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
EXPORTS = os.path.join(ROOT, "exports")

MOVEMENT_POSES = [
    "idle_neutral", "idle_weight_shift",
    "walk_contact_l", "walk_down_l", "walk_passing_l", "walk_up_l",
    "run_contact_l", "run_down_l", "run_passing_l", "run_air_l",
    "jump_rise", "fall_loop", "crouch_idle",
]
CYCLE_RELAXED = {"foot_slide_warn": 99.0, "foot_slide_fail": 999.0}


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

    print("== load / mirror / compose ==")
    for p in MOVEMENT_POSES:
        check(p in lib.poses, f"pose '{p}' loaded")
    mirrored = lib.pose("walk_contact_r")  # not authored: must mirror from _l
    check(mirrored["joints"]["RightUpperLeg"][0] == 27,
          "walk_contact_r mirrors (right leg now leads)")
    check("run_air_r" not in lib.poses and lib.pose("run_air_r") is not None,
          "run_air_r resolves via mirroring")
    rig = lib.rig("r15_blocky")
    for p in MOVEMENT_POSES:
        raw = lib.pose(p)
        quats, _ = lib.compose_pose(rig, p)
        for j, e in raw.get("joints", {}).items():
            clamped = K.euler_deg_from_q(quats[j])
            drift = max(abs(a - b) for a, b in zip(e, clamped))
            check(drift < 1.0, f"{p}.{j} survives limit clamping (drift {drift:.2f} deg)")

    print("== pose sheet (every pose held, rendered) ==")
    sheet = Plan(name="movement_pose_sheet", timing_profile="snappy_m1",
                 style=StyleSpec(base="grounded_realistic"))
    for i, p in enumerate(MOVEMENT_POSES):
        sheet.beats.append(Beat(id=f"p{i+1}_{p}", role="custom", pose=p, dur=0.12, hold=0.06))
    prog, eng, bake, _ = solve(lib, sheet)
    rep = critique(bake, prog, sheet, rig, CYCLE_RELAXED)  # sheet jumps poses; slide n/a
    hard = [f for f in rep["findings"] if f["severity"] == "fail"
            and f["gate"] in ("joint_integrity", "scale_sanity")]
    check(not hard, f"pose sheet has no joint/scale failures ({len(rep['findings'])} total findings)")
    pv = eng.preview(os.path.join(EXPORTS, "movement_pose_sheet", "preview"),
                     mode="contact_sheet", every_n=11)
    print(f"  sheet: {pv.get('contact_sheet')}")

    for tname, beats_expected, prio, cycle_s, markers_expected in (
        ("walk_cycle", 9, "Movement", 1.04, {"FootL", "FootR"}),
        ("run_cycle", 9, "Movement", 0.63, {"FootL", "FootR"}),
        ("idle_cycle", 3, "Idle", 4.1, set()),
    ):
        print(f"== compose_move template '{tname}' ==")
        plan, warns = compose_move(lib, f"{tname}_check", tname, [])
        check(len(plan.beats) == beats_expected, f"{len(plan.beats)} beats (expect {beats_expected})")
        check(plan.loop, "loop=true")
        check(plan.priority == prio, f"priority {plan.priority} (expect {prio})")
        check(not plan.foot_locks and not plan.ik, "no foot locks / IK on a cycle")
        check({m.name for m in plan.markers} == markers_expected,
              f"markers {sorted(m.name for m in plan.markers)}")
        check(plan.beats[-1].pose == plan.beats[0].pose, "loop_close repeats key 1")
        prog, eng, bake, _ = solve(lib, plan)
        rep = critique(bake, prog, plan, rig, CYCLE_RELAXED)
        gates = {f["gate"] for f in rep["findings"] if f["severity"] == "fail"}
        check("loop_seam" not in gates, "loop seam closes")
        check("joint_integrity" not in gates, "joints within limits through the cycle")
        check("scale_sanity" not in gates, "no scale/NaN issues")
        check("export_rules" not in gates, f"{prio} priority accepted for a no-hit cycle")
        secs = (bake.frames - 1) / bake.fps
        check(abs(secs - cycle_s) < 0.25, f"cycle length {secs:.2f}s (target ~{cycle_s}s)")
        pv = eng.preview(os.path.join(EXPORTS, f"{tname}_check", "preview"), mode="both", every_n=4)
        print(f"  score={rep['quality_score']} warns={warns} findings="
              f"{[(f['severity'], f['gate']) for f in rep['findings']]}")
        print(f"  sheet: {pv.get('contact_sheet')}")

    print("== target_duration retiming ==")
    slow, _ = compose_move(lib, "walk_slow_check", "walk_cycle", [], target_duration=1.4)
    prog, _, bake, _ = solve(lib, slow)
    secs = (bake.frames - 1) / bake.fps
    check(abs(secs - 1.4) < 0.12, f"walk_cycle retimed to {secs:.2f}s (target 1.4s)")
    ignored, warns = compose_move(lib, "warn_check", "walk_cycle", ["jab_l"])
    check(any("ignored" in w for w in warns), "strikes-on-cycle warning emitted")

    print("\nMOVEMENT POSES VERIFIED")


if __name__ == "__main__":
    main()
