"""Edit-precision suite evaluator (frozen with suite.json; see README.md).

Bakes the fixture plan ("before") and an edited plan ("after") with the same Animation MCP code (the fallback
engine; its FK agrees with Blender to 0.000 studs in scripts/smoke_test.py) and checks one request:

- every expectation in `expect` (the asked change) within the suite tolerances;
- no collateral change: every channel not allowed by `allowed` stays within 0.5 deg / 0.01 studs on every frame,
  the clip length is unchanged and every resolved marker keeps its frame.

A collateral change fails the request even when the tool reported it, unless `allowed` names it.

usage:
  python evaluate.py <server dir> <suite.json> <request id> <after plan or session .json> [--json out.json]
  python evaluate.py <server dir> <suite.json> --selftest     (after = before for every request: protected
                                                                checks must pass, asked changes must fail)
"""
import json
import math
import sys
from pathlib import Path

ROT_TOL_PROTECTED = 0.5  # deg
POS_TOL_PROTECTED = 0.01  # studs
ROT_TOL_ASKED = 2.0
POS_TOL_ASKED = 0.05
FRAME_TOL_ASKED = 1

GROUPS = {
    "pelvis": ["Torso", "root", "w:Torso"],
    "head": ["Head", "w:Head", "w:HeadTip"],
    "left_hand": ["Left Arm", "w:Left Arm", "w:Left ArmTip"],
    "right_hand": ["Right Arm", "w:Right Arm", "w:Right ArmTip"],
    "left_foot": ["Left Leg", "w:Left Leg", "w:Left LegTip"],
    "right_foot": ["Right Leg", "w:Right Leg", "w:Right LegTip"],
}
ROT_CHANNEL = {"pelvis": "Torso", "head": "Head", "left_hand": "Left Arm", "right_hand": "Right Arm",
               "left_foot": "Left Leg", "right_foot": "Right Leg"}
TIP = {"head": "w:HeadTip", "left_hand": "w:Left ArmTip", "right_hand": "w:Right ArmTip",
       "left_foot": "w:Left LegTip", "right_foot": "w:Right LegTip", "pelvis": "w:Torso"}


def qangle(p, q):
    x1, y1, z1, w1 = p
    x2, y2, z2, w2 = q
    w = w1 * w2 + x1 * x2 + y1 * y2 + z1 * z2
    x = w1 * x2 - x1 * w2 - y1 * z2 + z1 * y2
    y = w1 * y2 + x1 * z2 - y1 * w2 - z1 * x2
    z = w1 * z2 - x1 * y2 + y1 * x2 - z1 * w2
    return math.degrees(2 * math.atan2(math.sqrt(x * x + y * y + z * z), abs(w)))


def load_plan(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["plan"] if "plan" in data else data


def bake(plan_dict):
    from animation_mcp.compiler import compile_plan
    from animation_mcp.engine_fallback import FallbackEngine
    from animation_mcp.library import Library
    from animation_mcp.schemas import Plan

    lib = Library()
    plan = Plan.from_dict(plan_dict)
    prog = compile_plan(plan, lib)
    engine = FallbackEngine()
    engine.new_scene(lib.rig(plan.rig).raw, plan.fps)
    engine.solve(prog)
    b = engine.bake()
    ch = {}
    for j in b.joints:
        ch[j] = ("rot", b.local_quats[j])
    ch["root"] = ("pos", b.root_pos)
    for lm, track in b.world_pos.items():
        ch["w:" + lm] = ("pos", track)
    markers = sorted((m.frame, m.name, m.value) for m in prog.markers)
    return dict(frames=b.frames, ch=ch, markers=markers, beats=dict(prog.beat_frames))


def diff(kind, a, b):
    return qangle(a, b) if kind == "rot" else math.dist(a, b)


def expand(names):
    out = set()
    for n in names:
        out.update(GROUPS.get(n, [n]))
    return out


def allowed_at(req, frame):
    allowed = set()
    for name, (a, b) in req.get("allowed", {}).items():
        if a <= frame <= b:
            allowed |= {"*"} if name == "all" else expand([name])
    for name, (a, b) in req.get("allowed_world", {}).items():
        if a <= frame <= b:
            allowed |= {k for k in ["w:Torso", "w:Head", "w:HeadTip", "w:Left Arm", "w:Left ArmTip", "w:Right Arm",
                                     "w:Right ArmTip", "w:Left Leg", "w:Left LegTip", "w:Right Leg",
                                     "w:Right LegTip"] if k not in req.get("protect_world", [])} if name == "riding" else expand([name])
    return allowed


def arrival(track, kind, target, window):
    a, b = window
    ds = [(diff(kind, track[f], target), f) for f in range(a, b + 1)]
    best = min(d for d, _ in ds)
    tol = 0.5 if kind == "rot" else 0.005
    first = next(f for d, f in ds if d <= best + tol)
    return first, best


def run(req, before, after):
    res = dict(id=req["id"], checks=[], passed=True)

    def check(name, ok, **info):
        res["checks"].append(dict(check=name, ok=bool(ok), **info))
        if not ok:
            res["passed"] = False

    check("same_length", before["frames"] == after["frames"], before=before["frames"], after=after["frames"])
    if before["frames"] != after["frames"]:
        return res
    check("markers_unchanged", before["markers"] == after["markers"],
          before=before["markers"], after=after["markers"])
    # collateral
    worst = {}
    for name, (kind, track) in before["ch"].items():
        tol = ROT_TOL_PROTECTED if kind == "rot" else POS_TOL_PROTECTED
        for f in range(before["frames"]):
            al = allowed_at(req, f)
            if "*" in al or name in al:
                continue
            d = diff(kind, track[f], after["ch"][name][1][f])
            if d > tol and d > worst.get(name, (0, 0))[0]:
                worst[name] = (round(d, 4), f)
    check("no_collateral", not worst, over_tolerance={k: v for k, v in sorted(worst.items(), key=lambda kv: -kv[1][0])})

    for e in req["expect"]:
        t = e["type"]
        if t == "arrival_shift":
            name = ROT_CHANNEL[e["channel"]]
            kind, tb = before["ch"][name]
            target = tb[e["beat_frame"]]
            fb, db = arrival(tb, kind, target, e["window"])
            fa, da = arrival(after["ch"][name][1], kind, target, e["window"])
            shift = fa - fb
            check(f"arrival_shift:{e['channel']}@f{e['beat_frame']}",
                  abs(shift - e["shift"]) <= FRAME_TOL_ASKED and da <= ROT_TOL_ASKED,
                  expected_shift=e["shift"], measured_shift=shift, before_arrival=fb, after_arrival=fa,
                  after_miss_deg=round(da, 3))
        elif t == "pose_hold":
            bad = []
            for f in range(e["from"], e["to"] + 1):
                for name in e.get("channels") or [k for k in before["ch"]]:
                    kind, tb = before["ch"][name]
                    d = diff(kind, tb[e["ref_frame"]], after["ch"][name][1][f])
                    if d > (ROT_TOL_ASKED if kind == "rot" else POS_TOL_ASKED):
                        bad.append((name, f, round(d, 3)))
            check(f"pose_hold:f{e['from']}-{e['to']}=f{e['ref_frame']}", not bad, off=bad[:8], count=len(bad))
        elif t == "landmark_delta":
            name = e["landmark"]
            p0 = before["ch"][name][1][e["frame"]]
            p1 = after["ch"][name][1][e["frame"]]
            axis = {"x": 0, "y": 1, "z": 2}[e["axis"]]
            d = p1[axis] - p0[axis]
            check(f"landmark_delta:{name}.{e['axis']}@f{e['frame']}", abs(d - e["delta"]) <= POS_TOL_ASKED,
                  expected=e["delta"], measured=round(d, 4))
        elif t == "path_above":
            name = e["landmark"]
            a, b = e["window"]
            yb = max(before["ch"][name][1][f][1] for f in range(a, b + 1))
            ya = max(after["ch"][name][1][f][1] for f in range(a, b + 1))
            end_d = math.dist(before["ch"][name][1][b], after["ch"][name][1][b])
            check(f"path_above:{name}", ya - yb >= e["min_rise"] and end_d <= POS_TOL_ASKED,
                  rise=round(ya - yb, 4), min_rise=e["min_rise"], end_moved=round(end_d, 4))
        elif t == "departs_late":
            name = ROT_CHANNEL[e["channel"]]
            kind, tb = before["ch"][name]
            ta = after["ch"][name][1]
            start, hit = e["start_frame"], e["hit_frame"]
            depart = max(f for f in range(start, hit + 1) if diff(kind, ta[f], tb[start]) <= ROT_TOL_ASKED)
            land = diff(kind, ta[hit], tb[hit])
            check(f"departs_late:{e['channel']}", abs((hit - depart) - e["frames"]) <= FRAME_TOL_ASKED
                  and land <= ROT_TOL_ASKED, expected_travel_frames=e["frames"], measured_travel_frames=hit - depart,
                  landing_miss_deg=round(land, 3))
        elif t == "deviation_peak":
            names = [ROT_CHANNEL[c] for c in e["channels"]]
            for name in names:
                kind, tb = before["ch"][name]
                ta = after["ch"][name][1]
                a, b = e["window"]
                peak = max(diff(kind, tb[f], ta[f]) for f in range(a, b + 1))
                end = diff(kind, tb[e["settled_by"]], ta[e["settled_by"]])
                check(f"deviation_peak:{name}", e["min"] <= peak <= e["max"] and end <= e["settle_tol"],
                      peak=round(peak, 3), wanted=[e["min"], e["max"]], at_settle=round(end, 3))
        elif t == "ease_in_shape":
            a, b = e["window"]
            if e["channel"] == "root_y":
                tb = [p[1] for p in before["ch"]["root"][1]]
                ta = [p[1] for p in after["ch"]["root"][1]]
                total = abs(tb[b] - tb[a])
                mid = abs(ta[(a + b) // 2] - ta[a]) / total if total > 1e-6 else 0
                land = abs(ta[b] - tb[b])
                ok_land = land <= POS_TOL_ASKED
            else:
                name = ROT_CHANNEL[e["channel"]]
                tb = before["ch"][name][1]
                ta = after["ch"][name][1]
                total = qangle(tb[a], tb[b])
                mid = qangle(ta[a], ta[(a + b) // 2]) / total if total > 1e-6 else 0
                land = qangle(ta[b], tb[b])
                ok_land = land <= ROT_TOL_ASKED
            check(f"ease_in_shape:{e['channel']}", mid <= e["max_fraction_at_half"] and ok_land,
                  fraction_at_half=round(mid, 3), max_fraction=e["max_fraction_at_half"], landing_miss=round(land, 4))
        elif t == "stepped":
            a, b = e["window"]
            out = {}
            ok = True
            limit = math.ceil((b - a) / e["frames_per_drawing"]) + 2
            for name in e.get("channels") or ["Torso", "Head", "Left Arm", "Right Arm", "root"]:
                kind, ta = after["ch"][name]
                eps = 0.05 if kind == "rot" else 0.001
                moving = sum(1 for f in range(a + 1, b + 1) if diff(kind, ta[f - 1], ta[f]) > eps)
                ends = diff(kind, ta[a], before["ch"][name][1][a]), diff(kind, ta[b], before["ch"][name][1][b])
                tol = ROT_TOL_ASKED if kind == "rot" else POS_TOL_ASKED
                out[name] = dict(moving_frames=moving, limit=limit, ends=[round(x, 3) for x in ends])
                ok &= moving <= limit and max(ends) <= tol
            check(f"stepped:f{a}-{b}", ok, channels=out)
        else:
            check(f"unknown:{t}", False)
    return res


def main():
    server, suite_path = sys.argv[1], sys.argv[2]
    sys.path.insert(0, str(Path(server)))
    import animation_mcp
    assert Path(animation_mcp.__file__).resolve().parent.parent == Path(server).resolve(), animation_mcp.__file__
    suite = json.loads(Path(suite_path).read_text(encoding="utf-8"))
    root = Path(suite_path).parent
    reqs = {r["id"]: r for r in suite["requests"]}
    cache = {}

    def before_of(req):
        fx = req["fixture"]
        if fx not in cache:
            cache[fx] = bake(load_plan(root / "fixtures" / f"{fx}.json"))
        return cache[fx]

    if sys.argv[3] == "--selftest":
        rows = []
        for rid, req in reqs.items():
            b = before_of(req)
            r = run(req, b, b)
            prot = all(c["ok"] for c in r["checks"] if c["check"] in ("same_length", "markers_unchanged", "no_collateral"))
            asked_fail = all(not c["ok"] for c in r["checks"] if c["check"] not in ("same_length", "markers_unchanged", "no_collateral"))
            rows.append((rid, prot, asked_fail))
            print(f"{rid}: protected pass={prot}  asked checks fail on an unedited clip={asked_fail}")
        sys.exit(0 if all(p and a for _, p, a in rows) else 1)
    rid, after_path = sys.argv[3], sys.argv[4]
    req = reqs[rid]
    res = run(req, before_of(req), bake(load_plan(after_path)))
    res["request"] = req["request"]
    text = json.dumps(res, indent=1, default=str)
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
