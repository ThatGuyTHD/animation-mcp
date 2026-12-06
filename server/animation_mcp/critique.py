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
from .schemas import BakeResult, Plan, Program

EFFECTOR_TIP = {
    "right_hand": "RightHandTip",
    "left_hand": "LeftHandTip",
    "right_foot": "RightFootTip",
    "left_foot": "LeftFootTip",
}
SEVERITY_COST = {"fail": 15, "warn": 5, "info": 1}
FOOT_JOINT = {"right_foot": "RightFoot", "left_foot": "LeftFoot"}


def body_tracks(rig, world_pos) -> Optional[dict[str, Any]]:
    """This rig's hand and foot tips under the canonical names the combat checks use
    (RightHandTip, LeftFoot...), measured on R15, R6 (the tips of the 2-stud limbs) or
    a custom humanoid. Returns {"points": {name: per-frame positions}, "rest": {foot:
    rest height}, "rigid": {foot: bool}}, or None when a limb or its tip is missing."""
    from .body_pose import anatomy

    limbs = anatomy(rig).limbs
    if set(limbs) != set(EFFECTOR_TIP):
        return None
    points, rest, rigid = {}, {}, {}
    for key, canon in EFFECTOR_TIP.items():
        limb = limbs[key]
        tip = limb.effector + "Tip"
        if tip not in world_pos:
            return None
        points[canon] = world_pos[tip]
        if key in FOOT_JOINT:
            foot = FOOT_JOINT[key]
            # A rigid leg has no ankle: its tip (the bottom of the leg) is the foot.
            points[foot] = world_pos[tip] if limb.rigid else world_pos[limb.effector]
            rest[foot] = rig.raw.get("ground_y", 0.0) if limb.rigid else rig.pivot(limb.effector)[1]
            rigid[foot] = limb.rigid
    return dict(points=points, rest=rest, rigid=rigid)


def _strike_paths(bake, prog, rig, wp) -> list[dict[str, Any]]:
    """A punch's hand on its way in should not swing below the waist (an underhand
    throw) or through the torso. Measured on the solved frames from the previous
    key pose to the Hit frame."""
    from .body_pose import anatomy
    from .geometry import world_transforms

    a = anatomy(rig)
    legs = [limb.joints[0] for limb in a.limbs.values() if limb.kind == "leg"]
    part = rig.raw.get("parts", {}).get(a.chest)
    out = []
    starts = sorted(m["end"] for m in prog.beat_meta.values())
    # A path the author chose (an uppercut's scoop under, a via point) is meant.
    chosen = {(r["beat"], r["control"]) for r in prog.routes if r["path"] in ("under", "via")}
    for hit in prog.hits:
        eff = hit["effector"]
        if not eff.endswith("hand") or eff not in EFFECTOR_TIP or (hit.get("beat"), eff) in chosen:
            continue
        hf = int(hit["frame"])
        f0 = max([s for s in starts if s < hf] or [max(0, hf - 12)])
        if hf - f0 < 2:
            continue
        ps = wp[EFFECTOR_TIP[eff]]
        limb = a.limbs.get(eff)
        if limb is not None and ps[hf][1] > bake.world_pos[limb.joints[0]][hf][1] + 0.3:
            continue  # a rising strike (an uppercut) comes up from below by design
        low_end = min(ps[f0][1], ps[hf][1])
        dips, inside, worst = [], [], 0.0
        for f in range(f0 + 1, hf):
            waist = sum(bake.world_pos[j][f][1] for j in legs) / len(legs) if legs else 0.0
            sag = low_end - ps[f][1]
            if ps[f][1] < waist + 0.25 and sag > 0.3:  # down at the hips or lower
                dips.append(f)
                worst = max(worst, sag)
            if part:
                pos, rot = world_transforms(rig, {j: bake.local_quats[j][f] for j in bake.joints},
                                            bake.root_pos[f])
                local = K.qrot(K.qconj(rot[a.chest]), K.vsub(ps[f], pos[a.chest]))
                centre = K.vsub(tuple(part["center"]), rig.pivot(a.chest))
                if all(abs(local[i] - centre[i]) < part["size"][i] / 2 - 0.05 for i in range(3)):
                    inside.append(f)
        if dips:
            out.append(dict(gate="strike_path", severity="warn", subject=eff, check="dip",
                            message=f"Hit {hit['index']} ({eff}): the hand sags {worst:.2f} studs, down past the "
                                    f"hips, on its way in (frames {dips[0]}-{dips[-1]}) - an underhand throw, "
                                    "not a punch. Give the hand path 'over' or 'outside', a via point, or a "
                                    "higher windup.",
                            frames=dips[:8], metric=worst, bad_example="vacuum_punch"))
        if inside:
            out.append(dict(gate="strike_path", severity="warn", subject=eff, check="torso",
                            message=f"Hit {hit['index']} ({eff}): the hand passes through the torso on its way "
                                    f"in (frames {inside[0]}-{inside[-1]}). Give it path 'outside' or 'over'.",
                            frames=inside[:8]))
    return out


def _torso_box(rig) -> tuple[float, float, float, float]:
    """(half width, bottom, top, half depth) of the measured torso parts at rest,
    relative to the root's ground position; R15 proportions when parts are unmeasured."""
    from .body_pose import anatomy

    a = anatomy(rig)
    parts = rig.raw.get("parts", {})
    boxes = [parts[j] for j in (a.pelvis, *a.spine) if j in parts]
    if not boxes:
        return 1.0, 1.85, 4.10, 0.5
    root = rig.pivot(rig.root_joint)
    xs = [abs(b["center"][0] - root[0]) + b["size"][0] / 2 for b in boxes]
    lo = min(b["center"][1] - b["size"][1] / 2 for b in boxes)
    hi = max(b["center"][1] + b["size"][1] / 2 for b in boxes)
    zs = [abs(b["center"][2] - root[2]) + b["size"][2] / 2 for b in boxes]
    return max(xs), lo, hi, max(zs)


def critique(bake, prog, plan, rig, thresholds=None):
    from .mechanical_review import review

    return review(bake, prog, plan, rig, thresholds)


def _striker(hit: dict[str, Any]) -> str:
    """The limb a Hit is measured on, marked when the solve guessed it (no effector on the pose)."""
    return hit["effector"] + (" (inferred striking limb)" if hit.get("inferred") else "")


def _speed(positions: list[K.Vec3], f: int, fps: int) -> float:
    if f <= 0 or f >= len(positions):
        return 0.0
    return K.vdist(positions[f], positions[f - 1]) * fps


def _xz_speed(positions: list[K.Vec3], f: int, fps: int) -> float:
    if f <= 0 or f >= len(positions):
        return 0.0
    a, b = positions[f - 1], positions[f]
    return math.hypot(b[0] - a[0], b[2] - a[2]) * fps


def _combat_critique(
    bake: BakeResult,
    prog: Program,
    plan: Plan,
    rig: RigProfile,
    thresholds: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    th = {
        "foot_slide_warn": 0.6,
        "foot_slide_fail": 1.5,
        "contrast_warn": 3.0,
        "contrast_fail": 2.0,
        "impact_speed_warn": 18.0,
        "hold_min_frames": 3,
        "cadence_lo": 0.25,
        "cadence_hi": 0.55,
        "windup_min_frames": 4,
        "silhouette_min_extension": 1.1,
        "pop_deg_per_frame": 40.0,
        "root_jump": 0.5,
        "marker_align_frames": 3,
        "loop_seam_deg": 1.0,
    }
    th.update(thresholds or {})
    F, fps = bake.frames, bake.fps
    findings: list[dict[str, Any]] = []
    tracks = body_tracks(rig, bake.world_pos)
    if tracks is None:
        raise ValueError("combat critique needs two arms and two legs with measured tips")
    # Canonical names over this rig's own parts (R6 limbs are measured at their tips).
    wp = {**bake.world_pos, **tracks["points"]}

    def add(
        gate: str,
        severity: str,
        message: str,
        frames: Optional[list[int]] = None,
        metric: Optional[float] = None,
        fix: Optional[dict[str, Any]] = None,
        bad_example: Optional[str] = None,
        subject: Optional[str] = None,
        check: Optional[str] = None,
    ) -> None:
        findings.append(
            {
                "gate": gate,
                "severity": severity,
                "message": message,
                "frames": frames or [],
                "metric": metric,
                "fix": fix,
                "bad_example": bad_example,
                # what and which test, for stable keys (warning_ledger)
                **({"subject": subject} if subject else {}),
                **({"check": check} if check else {}),
            }
        )

    pause_frames = {f for a, b in prog.pauses for f in range(a, b + 1)}
    from .context_checks import world_view
    from .span_tags import frames_with

    snaps = frames_with(prog, "deliberate_snap")
    rush = frames_with(prog, "barrage")  # rapid strikes: no combo cadence or contact hold asked
    world = world_view(prog, rig, bake)
    # Without a scene context, frames the game drives, lifts or holds have no meaningful clip floor.
    unfloored = set() if world is not None else frames_with(prog, "airborne", "held_by_partner", "game_driven_root")

    # ----------------------------------------------------- scale sanity (first: NaNs poison everything)
    nan_found = False
    for j, ps in bake.world_pos.items():
        for f, p in enumerate(ps):
            if any(c != c or abs(c) > 1e6 for c in p):
                add(
                    "scale_sanity",
                    "fail",
                    f"NaN/explosion in '{j}' world position at frame {f}.",
                    [f],
                    subject=j,
                    check="nan",
                )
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
                d = K.vdist(wp[tip][f], wp[root_j][f])
                worst = max(worst, d)
                if d > max_reach:
                    add(
                        "scale_sanity",
                        "fail",
                        f"'{tip}' is {d:.2f} studs from the root at frame {f} (rig max {max_reach}). "
                        f"Limb detached or IK target unreachable.",
                        [f],
                        d,
                        subject=tip,
                        check="reach",
                    )
                    break
        # Measured from the rig's own floor: a rig measured in Studio stands on y = -3 in rig space.
        ground = float(rig.raw.get("ground_y", 0.0))
        min_foot = float(sanity.get("min_foot_y", -0.08))
        for tip in ("LeftFootTip", "RightFootTip"):
            below = [f for f in range(F) if wp[tip][f][1] - ground < min_foot - 0.10]
            if below:
                add(
                    "scale_sanity",
                    "warn",
                    f"'{tip}' goes {ground - min(wp[tip][f][1] for f in below):.2f} studs below "
                    f"the floor on {len(below)} frames.",
                    below[:8],
                    subject=tip,
                    check="below_ground",
                )

    # ----------------------------------------------------- foot sliding
    lock_spans = {"leg_l": [], "leg_r": []}
    for lk in prog.locks:
        lock_spans.setdefault(lk.chain, []).append((lk.start, lk.end))
    # A declared automatic step lifts the foot on purpose: a visible step.
    swing_spans = {}
    if prog.steps:
        from .body_pose import anatomy
        for key, limb in anatomy(rig).limbs.items():
            swing_spans[limb.chain] = prog.swings(key)
    for foot, chain in (("LeftFoot", "leg_l"), ("RightFoot", "leg_r")):
        if tracks["rigid"][foot]:
            # Rigid R6 legs pivot on a corner, so their bottom centre moves while the
            # contact holds; craft review measures their skating at the real contact.
            continue
        ps = wp[foot]
        tip = wp.get(foot + "Tip", ps)
        if world is not None:
            # On the game's floor: the root game code drives carries the feet.
            lift = rig.raw.get("ground_y", 0.0) - world.floor
            same = tip is ps
            ps = [K.vadd(world.point(f, p), (0.0, lift, 0.0)) for f, p in enumerate(ps)]
            tip = ps if same else [K.vadd(world.point(f, p), (0.0, lift, 0.0)) for f, p in enumerate(tip)]
        rest_y = tracks["rest"][foot]
        tail = rig.leaf_tail(foot) if foot in rig.joints else None
        rest_drop = -tail[1] if tail and tip is not ps else 0.0
        bad_frames, worst = [], 0.0
        for f in range(1, F):
            if f in pause_frames or f in unfloored:
                continue
            # A declared step's foot is skipped only while it is actually up.
            in_lock = any(a < f <= b for a, b in lock_spans.get(chain, [])) or                 (max(ps[f][1], ps[f - 1][1]) > rest_y + 0.03 and any(a < f <= b for a, b in swing_spans.get(chain, [])))
            grounded = ps[f][1] < rest_y + 0.15
            # Locked spans are verified exactly by declared_foot_contacts; measuring
            # the ankle there misreads a foot pivoting on its pinned toe as sliding.
            if grounded and not in_lock:
                # Measure the lowest contact: a heel lifting about a planted toe
                # moves the ankle without sliding the foot.
                rolling = tip is not ps and tip[f][1] < ps[f][1] - rest_drop - 0.02
                sp = _xz_speed(tip if rolling else ps, f, fps)
                if sp > th["foot_slide_warn"]:
                    bad_frames.append(f)
                    worst = max(worst, sp)
        if bad_frames:
            sev = "fail" if worst > th["foot_slide_fail"] else "warn"
            add(
                "foot_sliding",
                sev,
                f"{foot} slides at up to {worst:.2f} studs/s across {len(bad_frames)} grounded frames. "
                f"Feet must plant or visibly step.",
                bad_frames[:10],
                worst,
                fix={"id": "pin_feet"},
                bad_example="foot_skate",
                subject=foot,
            )

    # ----------------------------------------------------- floaty / speed contrast
    tip_speeds: list[float] = []
    peak = 0.0
    for tip in ("LeftHandTip", "RightHandTip", "LeftFootTip", "RightFootTip"):
        ps = wp[tip]
        for f in range(1, F):
            if f in pause_frames:
                continue
            sp = _speed(ps, f, fps)
            tip_speeds.append(sp)
            peak = max(peak, sp)
    moving = [s for s in tip_speeds if s > 0.5]
    mean_sp = sum(moving) / len(moving) if moving else 0.0
    contrast = peak / mean_sp if mean_sp > 0.1 else 99.0
    if contrast < th["contrast_fail"]:
        add(
            "floaty",
            "fail",
            f"Speed contrast {contrast:.1f} (peak {peak:.0f} / mean {mean_sp:.0f} studs/s): "
            f"everything moves at the same speed - underwater feel.",
            metric=contrast,
            fix={"id": "retime_strikes"},
            bad_example="floaty_everything",
            subject="body",
        )
    elif contrast < th["contrast_warn"]:
        add(
            "floaty",
            "warn",
            f"Speed contrast {contrast:.1f} is low; strikes should spike far above "
            f"the average speed.",
            metric=contrast,
            fix={"id": "retime_strikes"},
            bad_example="floaty_everything",
            subject="body",
        )

    # ----------------------------------------------------- per-hit impact
    for hit in prog.hits:
        hf, eff = int(hit["frame"]), hit["effector"]
        tip = EFFECTOR_TIP.get(eff)
        if not tip:
            continue
        ps = wp[tip]
        w0 = max(1, hf - 6)
        peak_in = max((_speed(ps, f, fps) for f in range(w0, min(hf + 2, F))), default=0.0)
        if peak_in < th["impact_speed_warn"]:
            add(
                "weak_impact",
                "warn",
                f"Hit {hit['index']} (frame {hf}, {_striker(hit)}): peak tip speed {peak_in:.0f} studs/s "
                f"in the 6 frames before contact - reads weightless. Bigger windup-to-extension "
                f"distance or shorter strike beat.",
                [hf],
                peak_in,
                fix={"id": "increase_extension", "args": {"hit": hit["index"]}},
                bad_example="vacuum_punch",
                subject=eff,
                check="speed",
            )
        if hf in rush:
            continue
        still = 0
        for f in range(hf + 1, min(hf + 12, F)):
            if _speed(ps, f, fps) < 2.5 or f in pause_frames:
                still += 1
            else:
                break
        if still < th["hold_min_frames"]:
            add(
                "weak_impact",
                "warn",
                f"Hit {hit['index']}: contact holds only {still} frames - players can't see it land.",
                [hf],
                float(still),
                fix={"id": "add_contact_hold", "args": {"hit": hit["index"]}},
                bad_example="mushy_contact",
                subject=eff,
                check="hold",
            )

    # ----------------------------------------------------- strike paths
    for fd in _strike_paths(bake, prog, rig, wp):
        add(**fd)

    # ----------------------------------------------------- timing rhythm
    hit_frames = sorted(int(h["frame"]) for h in prog.hits)
    if len(hit_frames) >= 2:
        gaps = [(b - a) / fps for a, b in zip(hit_frames, hit_frames[1:])]
        for i, g in enumerate(gaps):
            if hit_frames[i] in rush and hit_frames[i + 1] in rush:
                continue  # a barrage is faster than a combo on purpose
            if not (th["cadence_lo"] <= g <= th["cadence_hi"]) and i < len(gaps) - 1:
                add(
                    "timing_rhythm",
                    "warn",
                    f"Cadence hit{i + 1}->hit{i + 2} is {g:.2f}s (combat norm {th['cadence_lo']}-{th['cadence_hi']}s).",
                    [hit_frames[i], hit_frames[i + 1]],
                    g,
                    fix={"id": "retime_beat", "args": {"hint": f"h{i + 2}_windup"}},
                    bad_example="robot_timing",
                    subject="hits",
                    check="cadence",
                )
        if len(gaps) >= 2 and abs(gaps[-1] - gaps[0]) < 0.04 and max(gaps) - min(gaps) < 0.04:
            add(
                "timing_rhythm",
                "info",
                "All hit gaps within 40ms of each other - metronomic. The finisher should break rhythm.",
                metric=max(gaps) - min(gaps),
                bad_example="robot_timing",
                subject="hits",
                check="metronomic",
            )
    for bid, m in prog.beat_meta.items():
        if m["role"] == "windup" and (m["frame"] - m["start"]) < th["windup_min_frames"]:
            add(
                "timing_rhythm",
                "warn",
                f"Beat '{bid}' windup is {m['frame'] - m['start']} frames (< {th['windup_min_frames']}): "
                f"the strike will have no tell.",
                [m["start"]],
                fix={
                    "id": "retime_beat",
                    "args": {"beat_id": bid, "dur": th["windup_min_frames"] / fps + 0.02},
                },
                subject=bid,
                check="windup",
            )

    # ----------------------------------------------------- silhouette
    torso_hw, torso_lo, torso_hi, torso_hd = _torso_box(rig)
    from .body_pose import anatomy as _anatomy, limb_length
    arms = [limb_length(rig, limb) for limb in _anatomy(rig).limbs.values() if limb.kind == "arm"]
    # How far out a strike must read scales with the arm (R6 arms are 1.58 studs, R15 about 1.95).
    extension = min(th["silhouette_min_extension"], 0.56 * min(arms)) if arms else th["silhouette_min_extension"]
    for hit in prog.hits:
        hf, eff = int(hit["frame"]), hit["effector"]
        tip = EFFECTOR_TIP.get(eff)
        if not tip:
            continue
        root_p = bake.world_pos[rig.root_joint][hf]
        p = wp[tip][hf]
        # Heights relative to the torso where it is now (a crouch lowers the box too).
        rel = (p[0] - root_p[0], p[1] - (root_p[1] - rig.pivot(rig.root_joint)[1]), p[2] - root_p[2])
        outside = max(
            abs(rel[0]) - torso_hw, rel[1] - torso_hi, torso_lo - rel[1], abs(rel[2]) - torso_hd
        )
        if outside < extension:
            add(
                "silhouette",
                "warn",
                f"Hit {hit['index']} ({_striker(hit)}): striking tip only {max(0, outside):.2f} studs outside the torso "
                f"box at contact - silhouette won't read from gameplay camera.",
                [hf],
                outside,
                fix={"id": "increase_extension", "args": {"hit": hit["index"]}},
                bad_example="silhouette_mud",
                subject=eff,
            )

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
            add(
                "joint_integrity",
                "fail",
                f"'{j}' exceeds joint limits on {len(bad)} frames (e.g. frame {bad[0]}: "
                f"{tuple(round(x) for x in K.euler_deg_from_q(qs[bad[0]]))}).",
                bad[:8],
                fix={"id": "clamp_reach"},
                bad_example="popping_elbow",
                subject=j,
                check="limits",
            )
    from .body_pose import anatomy

    hinged = [limb.joints[1] for limb in anatomy(rig).limbs.values() if not limb.rigid and len(limb.joints) > 1]
    for j in hinged:
        qs = bake.local_quats.get(j)
        if not qs:
            continue
        spikes = []
        for f in range(1, F):
            if f in pause_frames or (f - 1) in pause_frames:
                continue
            near_key = any(abs(f - m["frame"]) <= 1 for m in prog.beat_meta.values())
            dq = K.q_angle_deg(qs[f - 1], qs[f])
            if dq > th["pop_deg_per_frame"] and not near_key and f not in snaps:
                spikes.append((f, dq))
        if spikes:
            f0, d0 = max(spikes, key=lambda x: x[1])
            add(
                "joint_integrity",
                "warn",
                f"'{j}' angular velocity spike {d0:.0f} deg/frame at frame {f0} (pop). Usually an IK "
                f"pole flip near full reach.",
                [s[0] for s in spikes][:8],
                d0,
                fix={"id": "clamp_reach"},
                bad_example="popping_elbow",
                subject=j,
                check="pop",
            )

    # ----------------------------------------------------- root motion bounds
    rp = bake.world_pos[rig.root_joint]
    total_travel = K.vdist(rp[0], rp[-1])
    max_travel = float(sanity.get("max_root_travel", 14.0))
    if total_travel > max_travel:
        add(
            "root_motion_bounds",
            "fail",
            f"Root travels {total_travel:.1f} studs (max {max_travel}). Use gameplay-mode root motion.",
            metric=total_travel,
            fix={"id": "smooth_root"},
            subject="root",
            check="travel",
        )
    jumps = [
        (f, K.vdist(rp[f], rp[f - 1]))
        for f in range(1, F)
        if K.vdist(rp[f], rp[f - 1]) > th["root_jump"] and f not in pause_frames
    ]
    if jumps:
        f0, d0 = max(jumps, key=lambda x: x[1])
        add(
            "root_motion_bounds",
            "fail",
            f"Root teleports {d0:.2f} studs in one frame at frame {f0}.",
            [j[0] for j in jumps][:6],
            d0,
            fix={"id": "smooth_root"},
            bad_example="teleport_root",
            subject="root",
            check="teleport",
        )

    # ----------------------------------------------------- marker alignment
    for hit in prog.hits:
        hf, eff = int(hit["frame"]), hit["effector"]
        if hf in rush:
            continue  # alternating hands at rush speed: each marker sits on its own punch key
        tip = EFFECTOR_TIP.get(eff)
        if not tip:
            continue
        w0, w1 = max(0, hf - 8), min(F, hf + 9)
        chain = rig.chain_for_effector(eff)
        task = next(
            (t for t in prog.ik_tasks if t.chain == chain and t.start - 8 <= hf <= t.end + 12), None
        )
        if task is not None:
            # visual contact = closest approach of the effector to its IK target
            eff_joint = rig.chains[chain]["effector"]
            ps = bake.world_pos[eff_joint]
            best_f = min(range(w0, w1), key=lambda f: K.vdist(ps[f], task.target))
        else:
            # Peak reach toward the target (ahead of the body): an overhead load is far
            # from the root but not where a smash or spike lands.
            # Peak reach along the strike's own line (where the tip is at the hit, from the
            # body): forward for a punch, down for a smash, up for an uppercut.
            ps = wp[tip]
            root_ps = bake.world_pos[rig.root_joint]
            line = K.vsub(ps[hf], root_ps[hf])
            line = K.vnorm(line) if K.vlen(line) > 1e-6 else (0.0, 0.0, -1.0)
            best_f = max(range(w0, w1), key=lambda f: K.vdot(K.vsub(ps[f], root_ps[f]), line))
        if abs(best_f - hf) > th["marker_align_frames"]:
            # A guessed striking limb must not move the cue: the right one may peak on the marker.
            add(
                "marker_alignment",
                "warn",
                f"Hit {hit['index']} marker at frame {hf} but {_striker(hit)} peak reach is at {best_f} "
                f"({best_f - hf:+d} frames)."
                + (f" If another limb strikes on '{hit['beat']}', give that pose an effector (author_poses, "
                   "edit_pose or add_markers) instead of moving the marker." if hit.get("inferred") else ""),
                [hf, best_f],
                float(best_f - hf),
                fix=None if hit.get("inferred") else {"id": "align_hit_markers"},
                bad_example="marker_drift",
                subject=eff,
            )

    # ----------------------------------------------------- loop seam
    if plan.loop:
        deltas = [
            K.q_angle_deg(bake.local_quats[j][0], bake.local_quats[j][-1]) for j in bake.joints
        ]
        mean_d = sum(deltas) / len(deltas) if deltas else 0.0
        if mean_d > th["loop_seam_deg"]:
            add(
                "loop_seam",
                "fail",
                f"Loop seam: first/last poses differ by {mean_d:.1f} deg mean per joint.",
                [0, F - 1],
                mean_d,
                fix={"id": "close_loop"},
                bad_example="uncapped_root_drift",
                subject="pose",
            )

    # ----------------------------------------------------- too basic
    pose_names = {m.get("pose") for m in prog.beat_meta.values() if m.get("pose")}
    # Original authored beats (explicit joints or body controls) are poses too.
    pose_names |= {b.id for b in plan.beats if b.joints or b.joint_quaternions or b.body}
    if len(pose_names) < 4:
        add(
            "too_basic",
            "info",
            f"Only {len(pose_names)} distinct poses - likely reads as a preset. "
            f"Add fragments or vary strikes.",
            metric=float(len(pose_names)),
            subject="body",
            check="poses",
        )
    a = anatomy(rig)
    # The chest's turn: the upper spine joint on R15, the one-part Torso on R6.
    chest = a.spine[-1] if a.spine else a.pelvis
    ut = bake.local_quats.get(chest)
    if ut:
        yaws = [K.euler_deg_from_q(q)[1] for q in ut]
        yaw_range = max(yaws) - min(yaws)
        if yaw_range < 10.0:
            add(
                "too_basic",
                "info",
                f"{chest} yaw range is {yaw_range:.0f} deg across the whole move - no body rotation, "
                f"arm-only animation.",
                metric=yaw_range,
                bad_example="vacuum_punch",
                subject="body",
                check="torso_yaw",
            )

    # ----------------------------------------------------- export rules
    action_tiers = ("Action", "Action2", "Action3", "Action4")
    if plan.priority not in ("Core", "Idle", "Movement") + action_tiers:
        add(
            "export_rules",
            "fail",
            f"'{plan.priority}' is not a Roblox AnimationPriority "
            f"(Core/Idle/Movement/Action/Action2-4).",
            subject="clip",
            check="priority",
        )
    elif prog.hits and plan.priority not in action_tiers:
        add(
            "export_rules",
            "fail",
            f"Combat animation (has Hit markers) at priority '{plan.priority}' will be "
            f"overridden by Movement/Idle tracks in game - export at Action.",
            fix=None,
            bad_example="priority_underride",
            subject="clip",
            check="combat_priority",
        )
    if plan.export_target == "marketplace_emote" and (F - 1) / fps >= 10.0:
        add("export_rules", "fail", "Marketplace emotes must be less than 10 seconds.", subject="clip",
            check="emote_length")

    score = 100
    for fd in findings:
        score -= SEVERITY_COST.get(fd["severity"], 1)
    score = max(0, score)
    fails = sum(1 for fd in findings if fd["severity"] == "fail")
    return {
        "engine": bake.engine,
        "quality_score": score,
        "shippable": False,
        "fails": fails,
        "warns": sum(1 for fd in findings if fd["severity"] == "warn"),
        "infos": sum(1 for fd in findings if fd["severity"] == "info"),
        "findings": findings,
        "available_fixes": sorted({fd["fix"]["id"] for fd in findings if fd.get("fix")}),
        "stats": {
            "frames": F,
            "seconds": round(F / fps, 3),
            "peak_tip_speed": round(peak, 1),
            "speed_contrast": round(contrast, 2),
            "root_travel": round(total_travel, 2),
            "hits": len(prog.hits),
        },
    }
