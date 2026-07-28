"""Plan -> Program compilation.

All timeline math lives here so both engines agree exactly: beat time
resolution, hit-pause timeline expansion, style application (exaggeration,
overshoot easing, follow-through drag, settle keys, vibration), IK directive
resolution against rig anchors, foot-lock spans, marker frame resolution and
gameplay root-motion sampling.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from . import easing as E
from . import kinematics as K
from .library import Library, RigProfile
from .schemas import (Beat, FKKey, HitPause, IKTask, LockTask, Plan, Program,
                      ResolvedMarker, canonical_role)

ROLE_EASE_FALLBACK = {
    "idle": "sine_in_out", "windup": "sine_in_out", "strike": "snap",
    "contact": "linear", "recover": "cubic_out", "settle": "sine_in_out",
    "custom": "cubic_in_out",
}
EXAGGERATED_ROLES = ("windup", "strike", "contact")

# Root-motion kinds that are round trips: displacement returns to zero by the
# end of the segment (hop = up and back down, recoil = back and return).
# The others (lunge/dash/step/drift) translate and stay.
ROUND_TRIP_ROOT_KINDS = ("hop", "recoil")


def _rm_envelope(kind: str, easename: str):
    """t in [0,1] -> displacement scale. One-way kinds ramp 0->1 and hold;
    round-trip kinds peak at t=0.5 and return to 0, with the ease shaping
    the rise and a mirrored fall."""
    fn = E.get(easename)
    if kind in ROUND_TRIP_ROOT_KINDS:
        def env(t: float) -> float:
            t = max(0.0, min(1.0, t))
            return fn(t * 2.0) if t < 0.5 else fn(2.0 - t * 2.0)
        return env
    def env(t: float) -> float:
        return fn(max(0.0, min(1.0, t)))
    return env


def _role_ease(beat: Beat, style: dict[str, Any]) -> str:
    if beat.ease:
        return beat.ease
    role = canonical_role(beat.role)
    return {
        "windup": style.get("windup_ease", "sine_in_out"),
        "strike": style.get("strike_ease", "snap"),
        "recover": style.get("recover_ease", "cubic_out"),
        "settle": style.get("recover_ease", "sine_in_out"),
    }.get(role, ROLE_EASE_FALLBACK.get(role, "cubic_in_out"))


def resolve_beat_times(plan: Plan, profile: dict[str, Any], style: dict[str, Any]
                       ) -> tuple[dict[str, tuple[float, float, float]], list[str]]:
    """Returns {beat_id: (start_s, key_s, end_s)} pre-hit-pause, plus warnings.
    key_s = the moment the pose is fully reached; end_s = key_s + holds."""
    roles = profile.get("roles", {})
    fmult = profile.get("finisher_mult", {})
    warnings: list[str] = []
    times: dict[str, tuple[float, float, float]] = {}
    cursor = 0.0
    for b in plan.beats:
        role = canonical_role(b.role)
        dur = b.dur
        if dur is None:
            dur = float(roles.get(role, 0.15)) * plan.time_scale
            if "finisher" in b.tags:
                dur *= float(fmult.get(role, 1.0))
        if b.t is not None:
            cursor = b.t
        start = cursor
        key = start + dur
        hold = b.hold
        if role == "contact":
            hold += float(style.get("contact_hold_extra", 0.0))
        end = key + hold
        times[b.id] = (start, key, end)
        cursor = end
        if role == "windup" and dur < 4.0 / plan.fps:
            warnings.append(f"beat '{b.id}': windup {dur*1000:.0f}ms is under the 4-frame floor; "
                            f"the strike will read as a teleport (anticipation_floor rule).")
    return times, warnings


def compile_plan(plan: Plan, lib: Library) -> Program:
    problems = plan.validate()
    if problems:
        raise ValueError("plan invalid: " + "; ".join(problems))
    rig = lib.rig(plan.rig)
    style = lib.style(plan.style.base, plan.style.overrides)
    profile = lib.timing_profile(plan.timing_profile)
    fps = plan.fps

    times, warnings = resolve_beat_times(plan, profile, style)

    # ---- hit pauses: expand the timeline, remember vibration windows.
    # If the plan authored none, the style's hit_pause_default supplies pauses
    # at contact beats tagged hit:* (styles.json contract). Compile-time only -
    # the plan itself stays untouched.
    hit_pauses = list(plan.hit_pauses)
    if not hit_pauses:
        default_p = int(style.get("hit_pause_default", 0))
        if default_p > 0:
            hit_pauses = [HitPause(at_beat=b.id, frames=default_p)
                          for b in plan.beats
                          if canonical_role(b.role) == "contact"
                          and any(t.startswith("hit:") for t in b.tags)]
    pause_windows: list[tuple[float, float]] = []
    for hp in sorted(hit_pauses, key=lambda h: times[h.at_beat][1]):
        t_pause = times[hp.at_beat][1]
        dur_p = hp.frames / fps
        new_times = {}
        for bid, (s, k, e) in times.items():
            if k > t_pause + 1e-9:
                new_times[bid] = (s + dur_p, k + dur_p, e + dur_p)
            elif bid == hp.at_beat:
                new_times[bid] = (s, k, e + dur_p)
            else:
                new_times[bid] = (s, k, e)
        times = new_times
        pause_windows = [(a + dur_p, b + dur_p) if a > t_pause else (a, b) for a, b in pause_windows]
        pause_windows.append((t_pause, t_pause + dur_p))

    def f(t: float) -> int:
        return max(0, int(round(t * fps)))

    beat_frames = {bid: f(k) for bid, (s, k, e) in times.items()}
    beat_meta = {}
    for b in plan.beats:
        s, k, e = times[b.id]
        eff = next((t.split(":", 1)[1] for t in b.tags if t.startswith("effector:")), None)
        beat_meta[b.id] = {"frame": f(k), "start": f(s), "end": f(e),
                           "role": canonical_role(b.role),
                           "effector": eff, "pose": b.pose, "tags": list(b.tags)}

    prog = Program(fps=fps, rig=plan.rig, loop=plan.loop, priority=plan.priority,
                   name=plan.name, beat_frames=beat_frames, beat_meta=beat_meta)
    prog.warnings.extend(warnings)
    prog.pauses = [(f(a), f(b)) for a, b in pause_windows]

    # ---- overlays: collect per-beat extra fragments
    overlay_for_beat: dict[str, list[dict[str, Any]]] = {}
    for ov in plan.overlays:
        i0, i1 = plan.beat_index(ov.from_beat), plan.beat_index(ov.to_beat)
        for b in plan.beats[min(i0, i1):max(i0, i1) + 1]:
            overlay_for_beat.setdefault(b.id, []).append({"name": ov.fragment, "weight": ov.weight})

    # ---- FK keys per beat
    exaggeration = float(style.get("exaggeration", 0.0))
    overshoot = float(style.get("overshoot", 0.2))
    vibration = float(style.get("vibration", 0.4))
    keymap: dict[tuple[str, int], FKKey] = {}
    root_pose_keys: list[tuple[int, K.Vec3, str, float]] = []   # frame, offset, ease, overshoot
    prev_pose_quats: Optional[dict[str, K.Quat]] = None
    prev_beat: Optional[Beat] = None

    last_key_quat: dict[str, K.Quat] = {}

    def _osh_for_excess(q: float) -> float:
        """Invert the back-ease overshoot curve: the peak excess fraction for
        back easing with parameter s is 4s^3 / (27(s+1)^2), and s = 17.0158*osh
        (easing.py's mapping: osh 0.10 <-> the classic s=1.70158 <-> 10%).
        Returns the largest osh whose peak excess stays <= q (bisection -
        the curve is monotonic and superlinear, a linear estimate under-caps)."""
        if q <= 0.0:
            return 0.0
        lo_s, hi_s = 0.0, 17.0158  # osh 1.0
        for _ in range(24):
            mid = (lo_s + hi_s) / 2.0
            if 4.0 * mid ** 3 / (27.0 * (mid + 1.0) ** 2) <= q:
                lo_s = mid
            else:
                hi_s = mid
        return lo_s / 17.0158

    def limit_overshoot(joint: str, quat: K.Quat, osh: float, ease: str = "") -> float:
        """Back-ease overshoot extrapolates PAST a key pose, so a big swing
        near a joint limit would hyperextend (elbows bending backward). Cap
        each key's overshoot so the peak excess stays inside the limit with
        ~2 deg to spare. back_out overshoots past the TARGET; back_in's
        excursion (same magnitude curve) dips past the PREVIOUS key opposite
        the travel direction, so headroom is measured at the matching end.
        Both engines consume the per-key value, so they stay in agreement."""
        lim = rig.limits.get(joint)
        if not lim or osh <= 0.0:
            return osh
        prev = last_key_quat.get(joint, (0.0, 0.0, 0.0, 1.0))  # rest until keyed
        e_p = K.euler_deg_from_q(prev)
        e_t = K.euler_deg_from_q(quat)
        back_in = (ease or "").lower() == "back_in"
        for i, ax in enumerate(("x", "y", "z")):
            if ax not in lim:
                continue
            d_i = e_t[i] - e_p[i]
            if abs(d_i) < 1.0:
                continue
            lo, hi = lim[ax]
            if back_in:
                headroom = (e_p[i] - lo) if d_i > 0 else (hi - e_p[i])
            else:
                headroom = (hi - e_t[i]) if d_i > 0 else (e_t[i] - lo)
            osh = min(osh, _osh_for_excess(max(0.0, headroom - 2.0) / abs(d_i)))
        return osh

    def put(joint: str, frame: int, quat: K.Quat, ease: str, osh: float) -> None:
        osh = limit_overshoot(joint, quat, osh, ease)
        keymap[(joint, frame)] = FKKey(joint=joint, frame=frame, quat=quat, ease=ease, overshoot=osh)
        last_key_quat[joint] = quat

    for b in plan.beats:
        role = canonical_role(b.role)
        s, k, e = times[b.id]
        kf, ef = f(k), f(e)
        frs = [{"name": fr.name, "weight": fr.weight} for fr in b.fragments]
        frs += overlay_for_beat.get(b.id, [])
        ex = exaggeration if role in EXAGGERATED_ROLES and "no_exagg" not in b.tags else 0.0
        quats, root_off = lib.compose_pose(rig, b.pose, frs, exaggeration=ex)
        ease = _role_ease(b, style)
        osh = overshoot if role == "strike" else 0.12
        for j, q in quats.items():
            put(j, kf, q, ease, osh)
        root_pose_keys.append((kf, root_off, ease, osh))

        if ef > kf:  # hold: freeze the pose (with vibration if inside a hit pause)
            in_pause = any(pa <= kf < pb for pa, pb in prog.pauses)
            if in_pause and vibration > 0:
                pb_end = next(pb for pa, pb in prog.pauses if pa <= kf < pb)
                amp0 = 1.6 * vibration
                for i, vf in enumerate(range(kf + 1, min(ef, pb_end) + 1)):
                    amp = amp0 * (0.55 ** i)
                    jq = K.q_axis_angle((1, 0, 0), math.radians(amp if i % 2 == 0 else -amp))
                    for j in ("UpperTorso", "Head"):
                        if (j, kf) in keymap:
                            put(j, vf, K.qmul(keymap[(j, kf)].quat, jq), "linear", 0.0)
            for j, q in quats.items():
                put(j, ef, q, "linear", 0.0)
            root_pose_keys.append((ef, root_off, "linear", 0.0))

        # settle counter-key after contact holds (torso only), if room before next beat
        if role == "contact" and float(style.get("settle", 0)) > 0 and prev_pose_quats:
            idx = plan.beat_index(b.id)
            next_key = f(times[plan.beats[idx + 1].id][1]) if idx + 1 < len(plan.beats) else None
            sf = ef + 3
            if next_key is None or next_key - sf >= 4:
                amt = 0.10 * float(style["settle"])
                for j in ("UpperTorso", "Head"):
                    if j in quats and j in prev_pose_quats:
                        put(j, sf, K.qslerp(quats[j], prev_pose_quats[j], amt), "sine_in_out", 0.0)
        if role != "contact":
            prev_pose_quats = quats
        prev_beat = b

    # ---- follow-through drag: shift extremity keys later, except the striking
    # chain during its own strike/contact beats (the hit must land on time)
    drag = float(style.get("drag_frames", 0.0))
    if drag > 0.01:
        depth = rig.raw.get("drag_depth", {})
        chain_joints: dict[str, set[str]] = {}
        for cname, c in rig.chains.items():
            chain_joints[cname] = set(c["joints"]) | {c["effector"]}
        frame_to_beat: dict[int, str] = {}
        for bid, m in beat_meta.items():
            frame_to_beat[m["frame"]] = bid
            frame_to_beat.setdefault(m["end"], bid)
        shifted: dict[tuple[str, int], FKKey] = {}
        for (j, fr), key in keymap.items():
            d = depth.get(j, 0)
            shift = int(round(drag * max(0, d - 1) * 0.5))
            if shift and fr > 2:
                bid = frame_to_beat.get(fr)
                if bid is not None:
                    m = beat_meta[bid]
                    eff = m.get("effector")
                    if m["role"] in ("strike", "contact") and eff:
                        cname = rig.chain_for_effector(eff)
                        if j in chain_joints.get(cname, set()):
                            shift = 0
            nf = fr + shift
            key.frame = nf
            shifted[(j, nf)] = key
        keymap = shifted

    prog.fk_keys = sorted(keymap.values(), key=lambda kk: (kk.joint, kk.frame))

    # ---- root translation curve: pose offsets + visual root motion
    root_pose_keys.sort(key=lambda x: x[0])
    dedup: dict[int, tuple[int, K.Vec3, str, float]] = {}
    for item in root_pose_keys:
        dedup[item[0]] = item
    rp_keys = sorted(dedup.values(), key=lambda x: x[0])

    def sample_pose_offset(frame: float) -> K.Vec3:
        if not rp_keys:
            return (0.0, 0.0, 0.0)
        if frame <= rp_keys[0][0]:
            return rp_keys[0][1]
        if frame >= rp_keys[-1][0]:
            return rp_keys[-1][1]
        for i in range(1, len(rp_keys)):
            if rp_keys[i][0] >= frame:
                f0, v0, _, _ = rp_keys[i - 1]
                f1, v1, easename, osh = rp_keys[i]
                t = (frame - f0) / max(1, (f1 - f0))
                return K.vlerp(v0, v1, E.get(easename, osh)(t))
        return rp_keys[-1][1]

    visual_segs = []
    for rm in plan.root_motion:
        f0, f1 = beat_frames[rm.from_beat], beat_frames[rm.to_beat]
        if f1 < f0:
            f0, f1 = f1, f0
        env = _rm_envelope(rm.kind, rm.ease)
        if rm.mode in ("visual", "both"):
            visual_segs.append((f0, f1, tuple(rm.vector), env))
        if rm.mode in ("gameplay", "both"):
            for fr in range(f0, f1 + 1):
                t = (fr - f0) / max(1, f1 - f0)
                prog.gameplay_root.append((fr, K.vscale(tuple(rm.vector), env(t))))

    def visual_rm(frame: float) -> K.Vec3:
        total = (0.0, 0.0, 0.0)
        for f0, f1, vec, env in visual_segs:
            if frame <= f0:
                continue
            t = (frame - f0) / max(1, f1 - f0)
            total = K.vadd(total, K.vscale(vec, env(t)))
        return total

    root_frames = sorted({fr for fr, *_ in rp_keys}
                         | {fr for f0, f1, *_ in visual_segs for fr in range(f0, f1 + 1, 2)}
                         | {fr for f0, f1, *_ in visual_segs for fr in (f0, f1)})
    root_keys: list[tuple[int, K.Vec3, str, float]] = []
    for fr in root_frames:
        base = sample_pose_offset(fr)
        item = dedup.get(fr)
        ease, osh = (item[2], item[3]) if item else ("linear", 0.0)
        root_keys.append((fr, K.vadd(base, visual_rm(fr)), ease, osh))

    if plan.smooth_root and len(root_keys) >= 3:
        vals = [v for _, v, _, _ in root_keys]
        sm = [vals[0]] + [K.vscale(K.vadd(K.vadd(vals[i - 1], K.vscale(vals[i], 2.0)), vals[i + 1]), 0.25)
                          for i in range(1, len(vals) - 1)] + [vals[-1]]
        root_keys = [(fr, sm[i], e, o) for i, (fr, _, e, o) in enumerate(root_keys)]

    root_j = rig.root_joint
    for fr, v, ease, osh in root_keys:
        kk = keymap.get((root_j, fr))
        if kk is not None:
            kk.pos = v
        else:
            prog.fk_keys.append(FKKey(joint=root_j, frame=fr, quat=None, ease=ease, overshoot=osh, pos=v))  # type: ignore[arg-type]
    prog.fk_keys.sort(key=lambda kk: (kk.joint, kk.frame))

    # ---- IK tasks
    arc_bias = float(style.get("arc_bias", 0.0))
    for d in plan.ik:
        chain = rig.chain_for_effector(d.effector)
        f0, f1 = beat_frames[d.from_beat], beat_frames[d.to_beat]
        if f1 <= f0:
            prog.warnings.append(f"ik on '{d.effector}': from_beat '{d.from_beat}' is not before "
                                 f"to_beat '{d.to_beat}'; skipped.")
            continue
        target = K.vadd(rig.anchor(d.anchor), tuple(d.offset))
        bow = d.bow if d.bow > 1e-4 else (arc_bias if d.shape != "straight" else 0.0)
        to_b = plan.beat(d.to_beat)
        prog.ik_tasks.append(IKTask(chain=chain, start=f0, end=f1, target=target,
                                    shape=d.shape, bow=bow, ease=_role_ease(to_b, style),
                                    overshoot=overshoot, keep_orientation=d.keep_orientation))

    # ---- markers (+ guaranteed Start/End added at export)
    last_frame = max([m["end"] for m in beat_meta.values()] + [k.frame for k in prog.fk_keys] + [1])
    prog.frames = last_frame + 3

    # ---- foot locks (after frames: a lock reaching the final beat's end must
    # cover the baked tail too, or the last frames revert to unlocked FK legs
    # and every looping plan pops at the seam)
    for fl in plan.foot_locks:
        chain = "leg_l" if fl.foot == "left" else "leg_r"
        f0 = beat_meta[fl.from_beat]["start"]
        f1 = beat_meta[fl.to_beat]["end"]
        if f1 >= last_frame:
            f1 = prog.frames - 1
        if f1 > f0:
            prog.locks.append(LockTask(chain=chain, start=f0, end=f1))
    for m in plan.markers:
        fr = beat_frames[m.at_beat] + int(round(m.offset * fps))
        prog.markers.append(ResolvedMarker(frame=max(0, min(prog.frames - 1, fr)),
                                           name=m.name, value=m.value))
        if m.name == "Hit":
            eff = beat_meta[m.at_beat].get("effector")
            if eff:
                prog.hits.append({"frame": prog.markers[-1].frame, "effector": eff,
                                  "index": m.value or "1", "beat": m.at_beat})
    prog.markers.sort(key=lambda mm: mm.frame)

    if plan.loop:
        first_pose = plan.beats[0].pose
        last_pose = plan.beats[-1].pose
        if first_pose != last_pose:
            prog.warnings.append(f"loop=true but first pose '{first_pose}' != last pose "
                                 f"'{last_pose}' - loop_seam gate will fail. Fix: close_loop repair.")
    return prog
