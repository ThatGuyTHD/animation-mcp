"""Re-solve the animtests R6 study's saved revisions and measure the defects it reported.

    python scripts/verify_animtests_fixes.py [session_history_dir]

The default is the study's session (exports/.sessions/2a59f13b2c3047a9bce074ee07143b99), whose
revision snapshots hold each clip as it was authored: T1 jab-cross-kick (r2, r4: the cross routed
over the top; r6, r8: the cross's Hit without effector tags; r11: final), T2 ground slam (r20: the
impact hold with carried feet), T3 run (r24), T4 taunt (r29) and T5 Muybridge ball pickup (r32).
Measures the solve the way animtests/tools/metrics.py measures engine samples (arm distal span
-1..0.3 on the part's Y, full-width blocks, the head as a 1.25 block). The unit regressions are in
scripts/test_animtests_regressions.py; this prints numbers to compare with animtests/REPORT.md.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from animation_mcp import kinematics as K  # noqa: E402
from animation_mcp.compiler import compile_plan  # noqa: E402
from animation_mcp.engine_fallback import FallbackEngine  # noqa: E402
from animation_mcp.geometry import world_transforms  # noqa: E402
from animation_mcp.server import Session  # noqa: E402

DEFAULT = ROOT / "exports" / ".sessions" / "2a59f13b2c3047a9bce074ee07143b99"
DISTAL = (-1.0, 0.3)  # the arm's tested span along its part Y (the shoulder end turns beside the torso)


def solve(history: Path, rev: int):
    s = Session()
    s.restore(json.loads((history / f"r{rev}.json").read_text(encoding="utf-8")))
    prog = compile_plan(s.plan, s.lib)
    rig = s.lib.rig(s.plan.rig)
    engine = FallbackEngine()
    engine.new_scene(rig.raw, s.plan.fps)
    engine.solve(prog)
    bake = engine.bake()
    world = [world_transforms(rig, {j: tuple(bake.local_quats[j][f]) for j in bake.joints}, tuple(bake.root_pos[f]))
             for f in range(bake.frames)]
    return s, prog, bake, rig, world


def part(rig, j, pos, rot):
    p = rig.raw["parts"][j]
    return K.vadd(pos[j], K.qrot(rot[j], K.vsub(tuple(p["center"]), rig.pivot(j)))), rot[j], p["size"]


def box(rig, j, pos, rot):
    centre, q, size = part(rig, j, pos, rot)
    m = K.mat_from_quat(q)
    axes = [(m[0][i], m[1][i], m[2][i]) for i in range(3)]
    if "Arm" in j:
        return K.vadd(centre, K.qrot(q, (0.0, sum(DISTAL) / 2, 0.0))), axes, (0.5, (DISTAL[1] - DISTAL[0]) / 2, 0.5)
    if j == "Head":
        return centre, axes, (0.625, 0.625, 0.625)
    return centre, axes, tuple(s / 2 for s in size)


def depth(a, b) -> float:
    t = K.vsub(b[0], a[0])
    best = float("inf")
    for axis in [*a[1], *b[1], *[K.vcross(u, v) for u in a[1] for v in b[1]]]:
        n = K.vlen(axis)
        if n < 1e-6:
            continue
        axis = K.vscale(axis, 1 / n)
        overlap = sum(h * abs(K.vdot(u, axis)) for h, u in zip(a[2], a[1])) + \
            sum(h * abs(K.vdot(u, axis)) for h, u in zip(b[2], b[1])) - abs(K.vdot(t, axis))
        if overlap <= 0:
            return 0.0
        best = min(best, overlap)
    return best


def arms_in_body(rig, world) -> str:
    rows = []
    for arm in ("Right Arm", "Left Arm"):
        for other in ("Torso", "Head"):
            d = [depth(box(rig, arm, *w), box(rig, other, *w)) for w in world]
            rows.append(f"{arm.split()[0]}~{other} {max(d):.2f} ({sum(1 for x in d if x > 0.12)} f)")
    return ", ".join(rows)


def tip(rig, j, pos, rot):
    centre, q, _ = part(rig, j, pos, rot)
    return K.vadd(centre, K.qrot(q, (0.0, -1.0, 0.0)))


def sole_slide(rig, world, leg, f0, f1) -> float:
    floor = float(rig.raw.get("ground_y", 0.0))

    def corners(f):
        centre, q, _ = part(rig, leg, *world[f])
        return [K.vadd(centre, K.qrot(q, (x, -1.0, z))) for x in (-0.5, 0.5) for z in (-0.5, 0.5)]
    total = 0.0
    for f in range(f0 + 1, f1 + 1):
        a, b = corners(f - 1), corners(f)
        common = [i for i in range(4) if a[i][1] < floor + 0.06 and b[i][1] < floor + 0.06]
        if common:
            total += min(math.hypot(b[i][0] - a[i][0], b[i][2] - a[i][2]) for i in common)
    return total


def tilt(q) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, K.qrot(q, (0.0, 1.0, 0.0))[1]))))


def lowest(rig, pos, rot, joints) -> float:
    floor = float(rig.raw.get("ground_y", 0.0))
    out = float("inf")
    for j in joints:
        centre, q, (sx, sy, sz) = part(rig, j, pos, rot)
        out = min(out, min(K.vadd(centre, K.qrot(q, (dx * sx / 2, dy * sy / 2, dz * sz / 2)))[1]
                           for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)) - floor)
    return out


def controls(prog, beat):
    return {c["control"]: c for r in prog.body if r["beat"] == beat for c in r["controls"]}


def main() -> None:
    history = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT
    if not (history / "r32.json").is_file():
        print(f"no animtests session history at {history}; pass the folder holding r2.json..r32.json")
        return
    print("== T5 ball pickup (r32): was root -1.21, torso -98 deg, a leg 0.37 under the floor, 'reached'")
    s, prog, bake, rig, world = solve(history, 32)
    for beat in ("F3", "F5"):
        hand = controls(prog, beat)["right_hand"]
        pos, rot = world[prog.beat_frames[beat]]
        print(f"  {beat}: right_hand {hand['status']} (error {hand['error']}); torso {tilt(rot['Torso']):.0f} deg "
              f"from upright; root y {bake.root_pos[prog.beat_frames[beat]][1]:+.2f}")
    end = prog.beat_frames["F7"]
    print(f"  F1-F7: torso at most {max(tilt(w[1]['Torso']) for w in world[:end + 1]):.0f} deg from upright; legs, "
          f"torso and head at least {min(lowest(rig, *w, ('Right Leg', 'Left Leg', 'Torso', 'Head')) for w in world[:end + 1]):+.3f} "
          "studs above the floor")
    print(f"  arms in the body: {arms_in_body(rig, world)}")
    print(f"  sole slide over the clip R/L: {sole_slide(rig, world, 'Right Leg', 0, bake.frames - 1):.2f} / "
          f"{sole_slide(rig, world, 'Left Leg', 0, bake.frames - 1):.2f} studs (big torso turns in the throw pivot "
          "the stance: REPORT P2)")

    print("== T2 impact hold (r20): was 0.86-1.0 studs of slide while the pose holds")
    s, prog, bake, rig, world = solve(history, 20)
    a, b = prog.beat_meta["slam"]["end"], prog.beat_frames["impact_hold"]
    print(f"  hold f{a}-f{b}: sole slide R {sole_slide(rig, world, 'Right Leg', a, b):.3f} / "
          f"L {sole_slide(rig, world, 'Left Leg', a, b):.3f} studs; slam and hold bodies "
          f"{'match' if controls(prog, 'slam')['pelvis'].get('offset') == controls(prog, 'impact_hold').get('pelvis', {}).get('offset') else 'differ'}")

    print("== T1 cross: r2/r4 routed over the top (3.08 studs in a frame); r6/r8 measured the Hit on the left hand")
    for rev in (2, 4, 6, 8, 11):
        s, prog, bake, rig, world = solve(history, rev)
        f0, f1 = prog.beat_frames["cross_load"], prog.beat_frames["cross"]
        tips = [tip(rig, "Right Arm", *w) for w in world[f0:f1 + 1]]
        steps = [K.vdist(x, y) for x, y in zip(tips, tips[1:])]
        hit = next((h for h in prog.hits if h["beat"] == "cross"), {})
        print(f"  r{rev}: Hit on {hit.get('effector')}{' (inferred)' if hit.get('inferred') else ''}; routes "
              f"{[r['path'] for r in prog.routes if r['beat'] == 'cross'] or 'none'}; fist steps "
              f"{[round(x, 2) for x in steps]} (max {max(steps) * prog.fps:.0f} studs/s)")

    print("== arms in the body on the final clips (was 0.41-0.71 studs in every clip)")
    for rev, name in ((11, "T1"), (20, "T2"), (24, "T3"), (29, "T4"), (32, "T5")):
        s, prog, bake, rig, world = solve(history, rev)
        print(f"  {name} r{rev}: {arms_in_body(rig, world)}")


if __name__ == "__main__":
    main()
