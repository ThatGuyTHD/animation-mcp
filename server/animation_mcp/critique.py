"""Motion quality gates. Runs on the baked Level-3 samples (BakeResult) plus
the Program/Plan for context. Returns structured findings with ready-to-apply
repair ids - the machine half of the AI critique loop.

See assets/docs/quality_gates.md for the human-readable contract.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from . import kinematics as K
from .library import RigProfile
from .schemas import BakeResult, Plan, Program, plan_category

EFFECTOR_TIP = {"right_hand": "RightHandTip", "left_hand": "LeftHandTip",
                "right_foot": "RightFootTip", "left_foot": "LeftFootTip"}
SEVERITY_COST = {"fail": 15, "warn": 5, "info": 1}

# Category-aware gate applicability. Every animation is judged by its own
# rules: treadmill feet are CORRECT on in-place locomotion, low speed contrast
# is CORRECT on an idle, and only categories with hits get impact gates.
FOOT_SLIDE_EXEMPT = ("locomotion", "dance")  # cycles sweep planted feet; dance steps move them
CONTRAST_EXEMPT = ("locomotion", "idle", "cutscene")  # cyclic/ambient motion is uniform by design
CONTRAST_SOFT = ("emote", "dance", "interaction", "reaction")  # accents wanted, gentler norms


def _speed(positions: list[K.Vec3], f: int, fps: int) -> float:
    if f <= 0 or f >= len(positions):
        return 0.0
    return K.vdist(positions[f], positions[f - 1]) * fps


def _xz_speed(positions: list[K.Vec3], f: int, fps: int) -> float:
    if f <= 0 or f >= len(positions):
        return 0.0
    a, b = positions[f - 1], positions[f]
    return math.hypot(b[0] - a[0], b[2] - a[2]) * fps


def critique(bake: BakeResult, prog: Program, plan: Plan, rig: RigProfile,
             thresholds: Optional[dict[str, float]] = None) -> dict[str, Any]:
    th = {
        "foot_slide_warn": 0.6, "foot_slide_fail": 1.5,
        "contrast_warn": 3.0, "contrast_fail": 2.0, "contrast_soft": 1.6,
        "impact_speed_warn": 18.0, "hold_min_frames": 3,
        "cadence_lo": 0.25, "cadence_hi": 0.55,
        "windup_min_frames": 4,
        "silhouette_min_extension": 1.1,
        "pop_deg_per_frame": 40.0,
        "root_jump": 0.5,
        "marker_align_frames": 3,
        "loop_seam_deg": 1.0,
        "idle_min_peak": 0.25, "idle_max_peak": 8.0,
    }
    th.update(thresholds or {})
    F, fps = bake.frames, bake.fps
    category = plan_category(plan)
    findings: list[dict[str, Any]] = []

    def add(gate: str, severity: str, message: str, frames: Optional[list[int]] = None,
            metric: Optional[float] = None, fix: Optional[dict[str, Any]] = None,
            bad_example: Optional[str] = None) -> None:
        findings.append({"gate": gate, "severity": severity, "message": message,
                         "frames": frames or [], "metric": metric, "fix": fix,
                         "bad_example": bad_example})

    pause_frames = {f for a, b in prog.pauses for f in range(a, b + 1)}

    # ----------------------------------------------------- scale sanity (first: NaNs poison everything)
    nan_found = False
    for j, ps in bake.world_pos.items():
        for f, p in enumerate(ps):
            if any(c != c or abs(c) > 1e6 for c in p):
                add("scale_sanity", "fail", f"NaN/explosion in '{j}' world position at frame {f}.", [f])
                nan_found = True
                break
        if nan_found:
            break
    sanity = rig.raw.get("scale_sanity", {})
    if not nan_found:
        max_reach = float(sanity.get("max_reach_from_root", 6.0))
        root_j = rig.root_joint
        worst = 0.0
        for tip in ("LeftHandTip", "RightHandTip", "LeftFootTip", "RightFootTip"):
            for f in range(F):
                d = K.vdist(bake.world_pos[tip][f], bake.world_pos[root_j][f])
                worst = max(worst, d)
                if d > max_reach:
                    add("scale_sanity", "fail",
                        f"'{tip}' is {d:.2f} studs from the root at frame {f} (rig max {max_reach}). "
                        f"Limb detached or IK target unreachable.", [f], d)
                    break
        min_foot = float(sanity.get("min_foot_y", -0.08))
        for tip in ("LeftFootTip", "RightFootTip"):
            below = [f for f in range(F) if bake.world_pos[tip][f][1] < min_foot - 0.10]
            if below:
                add("scale_sanity", "warn",
                    f"'{tip}' goes {min(bake.world_pos[tip][f][1] for f in below):.2f} studs below "
                    f"ground on {len(below)} frames.", below[:8])

    # ----------------------------------------------------- foot sliding
    # In-place locomotion cycles deliberately sweep planted feet backward (the
    # Humanoid drives travel), so the grounded-foot check is meaningless there.
    # Beats tagged 'feet_move' (sitting down, kneeling) legitimately reposition
    # the feet and are exempted frame-by-frame.
    feet_move_frames: set[int] = set()
    for m in prog.beat_meta.values():
        if "feet_move" in m.get("tags", []):
            feet_move_frames.update(range(m["start"], m["end"] + 1))
    lock_spans = {"leg_l": [], "leg_r": []}
    for lk in prog.locks:
        lock_spans.setdefault(lk.chain, []).append((lk.start, lk.end))
    for foot, chain in (() if category in FOOT_SLIDE_EXEMPT
                        else (("LeftFoot", "leg_l"), ("RightFoot", "leg_r"))):
        ps = bake.world_pos[foot]
        rest_y = rig.pivot(foot)[1]
        bad_frames, worst = [], 0.0
        for f in range(1, F):
            if f in pause_frames or f in feet_move_frames:
                continue
            in_lock = any(a < f <= b for a, b in lock_spans.get(chain, []))
            grounded = ps[f][1] < rest_y + 0.15
            if in_lock or grounded:
                sp = _xz_speed(ps, f, fps)
                if sp > th["foot_slide_warn"]:
                    bad_frames.append(f)
                    worst = max(worst, sp)
        # single-frame events below the fail bar are solver noise (<0.02 studs
        # of actual travel) - a visible skate lasts multiple frames
        if bad_frames and (len(bad_frames) >= 2 or worst > th["foot_slide_fail"]):
            sev = "fail" if worst > th["foot_slide_fail"] else "warn"
            add("foot_sliding", sev,
                f"{foot} slides at up to {worst:.2f} studs/s across {len(bad_frames)} grounded frames. "
                f"Feet must plant or visibly step.", bad_frames[:10], worst,
                fix={"id": "pin_feet"}, bad_example="foot_skate")

    # ----------------------------------------------------- floaty / speed contrast
    tip_speeds: list[float] = []
    peak = 0.0
    for tip in ("LeftHandTip", "RightHandTip", "LeftFootTip", "RightFootTip"):
        ps = bake.world_pos[tip]
        for f in range(1, F):
            if f in pause_frames:
                continue
            sp = _speed(ps, f, fps)
            tip_speeds.append(sp)
            peak = max(peak, sp)
    moving = [s for s in tip_speeds if s > 0.5]
    mean_sp = sum(moving) / len(moving) if moving else 0.0
    contrast = peak / mean_sp if mean_sp > 0.1 else 99.0
    if category in CONTRAST_EXEMPT:
        pass  # cyclic/ambient motion is uniform by design
    elif category in CONTRAST_SOFT:
        if contrast < th["contrast_soft"]:
            add("floaty", "warn", f"Speed contrast {contrast:.1f}: even a {category} needs an "
                f"accent - one beat should move visibly faster than the rest.", metric=contrast,
                fix={"id": "retime_strikes"}, bad_example="floaty_everything")
    elif contrast < th["contrast_fail"]:
        add("floaty", "fail", f"Speed contrast {contrast:.1f} (peak {peak:.0f} / mean {mean_sp:.0f} studs/s): "
            f"everything moves at the same speed - underwater feel.", metric=contrast,
            fix={"id": "retime_strikes"}, bad_example="floaty_everything")
    elif contrast < th["contrast_warn"]:
        add("floaty", "warn", f"Speed contrast {contrast:.1f} is low; strikes should spike far above "
            f"the average speed.", metric=contrast, fix={"id": "retime_strikes"},
            bad_example="floaty_everything")

    # ----------------------------------------------------- per-hit impact
    for hit in prog.hits:
        hf, eff = int(hit["frame"]), hit["effector"]
        tip = EFFECTOR_TIP.get(eff)
        if not tip:
            continue
        ps = bake.world_pos[tip]
        w0 = max(1, hf - 6)
        peak_in = max((_speed(ps, f, fps) for f in range(w0, min(hf + 2, F))), default=0.0)
        if peak_in < th["impact_speed_warn"]:
            add("weak_impact", "warn",
                f"Hit {hit['index']} (frame {hf}, {eff}): peak tip speed {peak_in:.0f} studs/s "
                f"in the 6 frames before contact - reads weightless. Bigger windup-to-extension "
                f"distance or shorter strike beat.", [hf], peak_in,
                fix={"id": "increase_extension", "args": {"hit": hit["index"]}}, bad_example="vacuum_punch")
        still = 0
        for f in range(hf + 1, min(hf + 12, F)):
            if _speed(ps, f, fps) < 2.5 or f in pause_frames:
                still += 1
            else:
                break
        if still < th["hold_min_frames"]:
            add("weak_impact", "warn",
                f"Hit {hit['index']}: contact holds only {still} frames - players can't see it land.",
                [hf], float(still), fix={"id": "add_contact_hold", "args": {"hit": hit["index"]}},
                bad_example="mushy_contact")

    # ----------------------------------------------------- timing rhythm
    hit_frames = sorted(int(h["frame"]) for h in prog.hits)
    if len(hit_frames) >= 2:
        gaps = [(b - a) / fps for a, b in zip(hit_frames, hit_frames[1:])]
        for i, g in enumerate(gaps):
            if not (th["cadence_lo"] <= g <= th["cadence_hi"]) and i < len(gaps) - 1:
                add("timing_rhythm", "warn",
                    f"Cadence hit{i+1}->hit{i+2} is {g:.2f}s (combat norm {th['cadence_lo']}-{th['cadence_hi']}s).",
                    [hit_frames[i], hit_frames[i + 1]], g,
                    fix={"id": "retime_beat", "args": {"hint": f"h{i+2}_windup"}}, bad_example="robot_timing")
        if len(gaps) >= 2 and abs(gaps[-1] - gaps[0]) < 0.04 and max(gaps) - min(gaps) < 0.04:
            add("timing_rhythm", "info",
                f"All hit gaps within 40ms of each other - metronomic. The finisher should break rhythm.",
                metric=max(gaps) - min(gaps), bad_example="robot_timing")
    for bid, m in prog.beat_meta.items():
        if m["role"] == "windup" and (m["frame"] - m["start"]) < th["windup_min_frames"]:
            add("timing_rhythm", "warn",
                f"Beat '{bid}' windup is {m['frame'] - m['start']} frames (< {th['windup_min_frames']}): "
                f"the strike will have no tell.", [m["start"]],
                fix={"id": "retime_beat", "args": {"beat_id": bid, "dur": th["windup_min_frames"] / fps + 0.02}})

    # ----------------------------------------------------- silhouette
    torso_hw, torso_lo, torso_hi, torso_hd = 1.0, 1.85, 4.10, 0.5
    for hit in prog.hits:
        hf, eff = int(hit["frame"]), hit["effector"]
        tip = EFFECTOR_TIP.get(eff)
        if not tip:
            continue
        root_p = bake.world_pos[rig.root_joint][hf]
        p = bake.world_pos[tip][hf]
        rel = (p[0] - root_p[0], p[1], p[2] - root_p[2])
        outside = max(abs(rel[0]) - torso_hw, rel[1] - torso_hi, torso_lo - rel[1], abs(rel[2]) - torso_hd)
        if outside < th["silhouette_min_extension"]:
            add("silhouette", "warn",
                f"Hit {hit['index']}: striking tip only {max(0, outside):.2f} studs outside the torso "
                f"box at contact - silhouette won't read from gameplay camera.", [hf], outside,
                fix={"id": "increase_extension", "args": {"hit": hit["index"]}}, bad_example="silhouette_mud")

    # ----------------------------------------------------- joint integrity
    for j, lim in rig.limits.items():
        if j not in bake.local_quats:
            continue
        qs = bake.local_quats[j]
        bad = []
        for f in range(F):
            e = K.euler_deg_from_q(qs[f])
            for i, ax in enumerate(("x", "y", "z")):
                if ax in lim:
                    lo, hi = lim[ax]
                    if e[i] < lo - 6 or e[i] > hi + 6:
                        bad.append(f)
                        break
        if bad:
            add("joint_integrity", "fail",
                f"'{j}' exceeds joint limits on {len(bad)} frames (e.g. frame {bad[0]}: "
                f"{tuple(round(x) for x in K.euler_deg_from_q(qs[bad[0]]))}).",
                bad[:8], fix={"id": "clamp_reach"}, bad_example="popping_elbow")
    chain_of_joint = {jn: cname for cname, c in rig.chains.items()
                      for jn in list(c["joints"]) + [c["effector"]]}
    for j in ("LeftLowerArm", "RightLowerArm", "LeftLowerLeg", "RightLowerLeg"):
        qs = bake.local_quats.get(j)
        if not qs:
            continue
        # exempt frames adjacent to this joint's actual FK keys (drag shifts
        # keys off the beat frames) - a fast-start ease legitimately moves
        # quickly right after its key. But NOT inside an IK/lock span covering
        # this joint's chain: there IK overwrites the FK locals, so a spike
        # near a (dead) FK key is still a real pole flip.
        joint_keys = {k.frame for k in prog.fk_keys if k.joint == j}
        cname = chain_of_joint.get(j)
        ik_spans = [(t.start, t.end) for t in prog.ik_tasks if t.chain == cname]
        ik_spans += [(lk.start, lk.end) for lk in prog.locks if lk.chain == cname]
        spikes = []
        for f in range(1, F):
            if f in pause_frames or (f - 1) in pause_frames:
                continue
            in_ik = any(a <= f <= b for a, b in ik_spans)
            near_key = (any(abs(f - m["frame"]) <= 1 for m in prog.beat_meta.values())
                        or (not in_ik and any(abs(f - kf) <= 1 for kf in joint_keys)))
            dq = K.q_angle_deg(qs[f - 1], qs[f])
            if dq > th["pop_deg_per_frame"] and not near_key:
                spikes.append((f, dq))
        if spikes:
            f0, d0 = max(spikes, key=lambda x: x[1])
            add("joint_integrity", "warn",
                f"'{j}' angular velocity spike {d0:.0f} deg/frame at frame {f0} (pop). Usually an IK "
                f"pole flip near full reach.", [s[0] for s in spikes][:8], d0,
                fix={"id": "clamp_reach"}, bad_example="popping_elbow")

    # ----------------------------------------------------- root motion bounds
    rp = bake.world_pos[rig.root_joint]
    total_travel = K.vdist(rp[0], rp[-1])
    max_travel = float(sanity.get("max_root_travel", 14.0))
    if total_travel > max_travel:
        add("root_motion_bounds", "fail",
            f"Root travels {total_travel:.1f} studs (max {max_travel}). Use gameplay-mode root motion.",
            metric=total_travel, fix={"id": "smooth_root"})
    jumps = [(f, K.vdist(rp[f], rp[f - 1])) for f in range(1, F)
             if K.vdist(rp[f], rp[f - 1]) > th["root_jump"] and f not in pause_frames]
    if jumps:
        f0, d0 = max(jumps, key=lambda x: x[1])
        add("root_motion_bounds", "fail",
            f"Root teleports {d0:.2f} studs in one frame at frame {f0}.", [j[0] for j in jumps][:6], d0,
            fix={"id": "smooth_root"}, bad_example="teleport_root")

    # ----------------------------------------------------- marker alignment
    for hit in prog.hits:
        hf, eff = int(hit["frame"]), hit["effector"]
        tip = EFFECTOR_TIP.get(eff)
        if not tip:
            continue
        w0, w1 = max(0, hf - 8), min(F, hf + 9)
        chain = rig.chain_for_effector(eff)
        task = next((t for t in prog.ik_tasks if t.chain == chain
                     and t.start - 8 <= hf <= t.end + 12), None)
        if task is not None:
            # visual contact = closest approach of the effector to its IK target
            eff_joint = rig.chains[chain]["effector"]
            ps = bake.world_pos[eff_joint]
            best_f = min(range(w0, w1), key=lambda f: K.vdist(ps[f], task.target))
        else:
            ps = bake.world_pos[tip]
            root_ps = bake.world_pos[rig.root_joint]
            best_f = max(range(w0, w1), key=lambda f: K.vdist(ps[f], root_ps[f]))
        if abs(best_f - hf) > th["marker_align_frames"]:
            add("marker_alignment", "warn",
                f"Hit {hit['index']} marker at frame {hf} but peak reach is at {best_f} "
                f"({best_f - hf:+d} frames).", [hf, best_f], float(best_f - hf),
                fix={"id": "align_hit_markers"}, bad_example="marker_drift")

    # ----------------------------------------------------- loop seam
    if plan.loop:
        deltas = [K.q_angle_deg(bake.local_quats[j][0], bake.local_quats[j][-1])
                  for j in bake.joints]
        mean_d = sum(deltas) / len(deltas) if deltas else 0.0
        if mean_d > th["loop_seam_deg"]:
            add("loop_seam", "fail",
                f"Loop seam: first/last poses differ by {mean_d:.1f} deg mean per joint.",
                [0, F - 1], mean_d, fix={"id": "close_loop"}, bad_example="uncapped_root_drift")

    # ----------------------------------------------------- too basic
    # A 2-pose breathing idle is correct, not basic - idles are exempt, and a
    # single-gesture emote legitimately has few poses (combat/general only).
    if category in ("combat", "general"):
        pose_names = {m.get("pose") for m in prog.beat_meta.values() if m.get("pose")}
        if len(pose_names) < 4:
            add("too_basic", "info", f"Only {len(pose_names)} distinct poses - likely reads as a preset. "
                f"Add fragments or vary strikes.", metric=float(len(pose_names)))
    # held-posture locomotion (slides, crawls) legitimately keeps a fixed torso
    if category not in ("idle", "locomotion"):
        ut = bake.local_quats.get("UpperTorso")
        if ut:
            es = [K.euler_deg_from_q(q) for q in ut]
            yaw_range = max(e[1] for e in es) - min(e[1] for e in es)
            pitch_range = max(e[0] for e in es) - min(e[0] for e in es)
            torso_range = max(yaw_range, pitch_range)  # bows are pitch-dominant
            if torso_range < 10.0:
                add("too_basic", "info",
                    f"UpperTorso rotates only {torso_range:.0f} deg (yaw or pitch) across the whole "
                    f"move - no body participation, limb-only animation.", metric=torso_range,
                    bad_example="robotic_emote" if category in ("emote", "dance", "interaction",
                                                                "reaction") else "vacuum_punch")

    # ----------------------------------------------------- idle life (idles only)
    # An idle must be alive but calm: some visible motion (breathing, sway),
    # never fast enough to distract. Peak tip speed is the proxy for both.
    if category == "idle":
        if not plan.loop:
            add("idle_life", "warn", "Idle animations should loop (loop=true).",
                fix={"id": "close_loop"})
        if peak < th["idle_min_peak"]:
            add("idle_life", "warn",
                f"Peak tip speed {peak:.2f} studs/s - a statue, not an idle. Add a breathing "
                f"fragment, weight shift, or head drift.", metric=peak, bad_example="dead_idle")
        elif peak > th["idle_max_peak"]:
            add("idle_life", "warn",
                f"Peak tip speed {peak:.1f} studs/s is action-speed inside an idle - it will "
                f"distract in-game. Slow the accents or lengthen holds.", metric=peak,
                bad_example="hyper_idle")

    # ----------------------------------------------------- export rules
    action_tiers = ("Action", "Action2", "Action3", "Action4")
    if plan.priority not in ("Core", "Idle", "Movement") + action_tiers:
        add("export_rules", "fail",
            f"'{plan.priority}' is not a Roblox AnimationPriority "
            f"(Core/Idle/Movement/Action/Action2-4).")
    elif prog.hits and plan.priority not in action_tiers and category not in ("locomotion", "idle"):
        # explicitly cyclic categories with hits (attack-while-moving cycles)
        # are the author's call; everything else with hits must be Action-tier
        add("export_rules", "fail",
            f"Combat animation (has Hit markers) at priority '{plan.priority}' will be "
            f"overridden by Movement/Idle tracks in game - export at Action.",
            fix=None, bad_example="priority_underride")
    elif category == "locomotion" and plan.priority != "Movement":
        add("export_rules", "warn",
            f"Locomotion cycle at priority '{plan.priority}' - export at Movement so "
            f"action tracks override it and it overrides the idle.")
    elif category == "idle" and plan.priority not in ("Idle", "Core"):
        add("export_rules", "warn",
            f"Idle cycle at priority '{plan.priority}' - export at Idle so every other "
            f"track overrides it.")
    elif category in ("emote", "dance") and plan.priority not in action_tiers:
        add("export_rules", "warn",
            f"{category.capitalize()} at priority '{plan.priority}' - Roblox plays emotes at "
            f"Action tier; lower priorities let movement tracks fight the emote.")
    if F / fps > 10.0:
        add("export_rules", "fail", f"Animation is {F/fps:.1f}s; Roblox caps at 10s.")

    score = 100
    for fd in findings:
        score -= SEVERITY_COST.get(fd["severity"], 1)
    score = max(0, score)
    fails = sum(1 for fd in findings if fd["severity"] == "fail")
    return {
        "engine": bake.engine,
        "category": category,
        "quality_score": score,
        "shippable": fails == 0 and score >= 80,
        "fails": fails,
        "warns": sum(1 for fd in findings if fd["severity"] == "warn"),
        "infos": sum(1 for fd in findings if fd["severity"] == "info"),
        "findings": findings,
        "available_fixes": sorted({fd["fix"]["id"] for fd in findings if fd.get("fix")}),
        "stats": {
            "frames": F, "seconds": round(F / fps, 3), "peak_tip_speed": round(peak, 1),
            "speed_contrast": round(contrast, 2), "root_travel": round(total_travel, 2),
            "hits": len(prog.hits),
        },
    }
