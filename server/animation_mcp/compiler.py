"""Plan -> Program compilation.

All timeline math lives here so both engines agree exactly: beat time
resolution, hit-pause timeline expansion, style application (exaggeration,
overshoot easing, follow-through drag, settle keys, vibration), IK directive
resolution against rig anchors, foot-lock spans, marker frame resolution and
gameplay root-motion sampling.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from typing import Any, Optional

from . import easing as E
from . import kinematics as K
from .library import Library
from .schemas import Beat, FKKey, HitPause, IKTask, LockTask, Plan, Program, ResolvedMarker

ROLE_EASE_FALLBACK = {
    "idle": "sine_in_out",
    "windup": "sine_in_out",
    "strike": "snap",
    "contact": "linear",
    "recover": "cubic_out",
    "settle": "sine_in_out",
    "custom": "cubic_in_out",
}
EXAGGERATED_ROLES = ("windup", "strike", "contact")

# Root-motion kinds that are round trips: displacement returns to zero by the
# end of the segment (hop = up and back down, recoil = back and return).
# The others (lunge/dash/step/drift) translate and stay.
ROUND_TRIP_ROOT_KINDS = ("hop", "recoil")


def _motion_clock(windows):
    """Remove declared hold intervals without counting overlaps twice."""
    merged=[]
    for start,end in sorted(windows):
        if end<=start:continue
        if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else:merged.append((start,end))
    starts=[a for a,b in merged];prefix=[];total=0
    for a,b in merged:prefix.append(total);total+=b-a
    def clock(frame):
        i=bisect_right(starts,frame)-1
        if i<0:return frame
        return frame-prefix[i]-min(frame-merged[i][0],merged[i][1]-merged[i][0])
    return clock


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
    return {
        "windup": style.get("windup_ease", "sine_in_out"),
        "strike": style.get("strike_ease", "snap"),
        "recover": style.get("recover_ease", "cubic_out"),
        "settle": style.get("recover_ease", "sine_in_out"),
    }.get(beat.role, ROLE_EASE_FALLBACK.get(beat.role, "cubic_in_out"))


def resolve_beat_times(
    plan: Plan, profile: dict[str, Any], style: dict[str, Any]
) -> tuple[dict[str, tuple[float, float, float]], list[str]]:
    """Returns {beat_id: (start_s, key_s, end_s)} pre-hit-pause, plus warnings.
    key_s = the moment the pose is fully reached; end_s = key_s + holds."""
    roles = profile.get("roles", {})
    fmult = profile.get("finisher_mult", {})
    warnings: list[str] = []
    times: dict[str, tuple[float, float, float]] = {}
    cursor = 0.0
    for b in plan.beats:
        dur = b.dur
        if dur is None:
            dur = float(roles.get(b.role, 0.15)) * plan.time_scale
            if "finisher" in b.tags:
                dur *= float(fmult.get(b.role, 1.0))
        if b.t is not None:
            cursor = b.t
        start = cursor
        key = start + dur
        hold = b.hold
        if b.role == "contact":
            hold += float(style.get("contact_hold_extra", 0.0))
        end = key + hold
        times[b.id] = (start, key, end)
        cursor = end
        if b.role == "windup" and dur < 4.0 / plan.fps:
            warnings.append(
                f"beat '{b.id}': windup {dur * 1000:.0f}ms is under the 4-frame floor; "
                f"the strike will read as a teleport (anticipation_floor rule)."
            )
    # A pose reached or held past the next timed pose would be keyed after it (the
    # character would snap back to it), and a hold ending on the next pose's frame
    # is overwritten by that key: reject both instead of playing them wrong. Beats
    # without a hold may share a frame (simultaneous strikes, events).
    fps = plan.fps
    for prev, nxt in zip(plan.beats, plan.beats[1:]):
        if nxt.t is None:
            continue
        _, key, end = times[prev.id]
        next_frame = round(times[nxt.id][1] * fps)
        if key > nxt.t + 1e-6:
            if prev.t is not None and prev.t > nxt.t + 1e-6:
                cause = (f"beat '{nxt.id}' is timed at {nxt.t:.3f}s, before the previous beat '{prev.id}' "
                         f"at {prev.t:.3f}s; keep beats in time order")
            elif prev.t is None:
                cause = (f"beat '{prev.id}' has no time of its own, so it follows the beats before it and "
                         f"reaches its pose at {key:.3f}s, after '{nxt.id}' at {nxt.t:.3f}s; shorten the "
                         f"holds or durations before it, or move '{nxt.id}' later")
            else:
                cause = (f"beat '{prev.id}' reaches its pose at {key:.3f}s, after the next beat '{nxt.id}' "
                         f"starts at {nxt.t:.3f}s; shorten its dur or move '{nxt.id}' later")
            raise ValueError(cause)
        if end - key > 1e-6 and (end > nxt.t + 1e-6 or round(end * fps) >= next_frame):
            room = max(0.0, min(nxt.t, (next_frame - 1) / fps) - (end - prev.hold))
            where = "past" if end > nxt.t + 1e-6 else "up to"
            raise ValueError(
                f"pose '{prev.id}' holds until {end:.3f}s, {where} the next pose '{nxt.id}' at {nxt.t:.3f}s, "
                f"leaving no frame to move; shorten its hold to at most {room:.3f}s or move the later poses")
    return times, warnings


def check_timing(plan: Plan, lib: Library) -> None:
    """Raise if any beat is reached or held past the next explicitly timed beat."""
    resolve_beat_times(plan, lib.timing_profile(plan.timing_profile),
                       lib.style(plan.style.base, plan.style.overrides))


def _plant_body_feet(plan, rig, prog, beat_meta, foot_track) -> list[tuple[Any, Any, dict]]:
    """Lock feet that body controls keep at one placement across consecutive body
    beats, so interpolation between key poses cannot slide them. Explicit
    foot_locks on the same leg take precedence. Returns (lock, limb, placement)
    for each automatic lock on a bendable leg."""
    from .body_pose import anatomy, toe_offset

    a = anatomy(rig)
    made = []

    def same(p, q):
        # Same toe contact: the foot may pivot on its toe and the heel may lift
        # or drop within one plant (a cross or hook pivots the back foot).
        return p is not None and q is not None and K.vdist(p["toe"], q["toe"]) < 0.02

    for key, track in foot_track.items():
        limb = a.limbs.get(key)
        if limb is None:
            continue
        explicit = [(lk.start, lk.end) for lk in prog.locks if lk.chain == limb.chain]
        runs, run = [], []
        for beat_id, placement in track:
            usable = placement is not None and placement.get("lock", True)
            if run and usable and same(placement, run[-1][1]):
                run.append((beat_id, placement))
                continue
            if len(run) >= 2:
                runs.append(run)
            run = [(beat_id, placement)] if usable else []
        if len(run) >= 2:
            runs.append(run)
        for run in runs:
            start, end = beat_meta[run[0][0]]["frame"], beat_meta[run[-1][0]]["end"]
            if end <= start or any(s <= end and start <= e for s, e in explicit):
                continue
            placement = run[0][1]
            if limb.rigid:
                # Rigid legs are posed with their lowest corner on the floor at every
                # key. Their fixed length cannot follow arbitrary in-between body
                # motion, and support locks would fight those keys; leave them keyed
                # (craft review reports visible skating) or use lock_feet explicitly.
                continue
            else:
                # Pin the toe edge. A flat run keeps the sole flat; a run that lifts
                # the heel lets the authored foot pitch rotate about the pinned toe.
                rolling = any(p.get("heel_up", 0.0) > 0 or abs(p["turn"] - placement["turn"]) > 1e-3
                              for _, p in run)
                # Straight standing legs sit at full reach; let the pelvis drop a hair
                # rather than lift a planted foot (or fail the contact).
                lock = LockTask(chain=limb.chain, start=start, end=end, anchor=tuple(placement["toe"]),
                                effector_offset=tuple(toe_offset(rig, limb)),
                                orientation="free" if rolling else "flat", tolerance=0.02,
                                root_adjustment="vertical", max_root_adjustment=0.08)
            prog.locks.append(lock)
            prog.plants.append(dict(control=key, beat=run[0][0], through=run[-1][0], frames=[start, end]))
            made.append((lock, limb, placement))
    return made


AIMS = {"at", "direction", "planted", "free", "look_at"}


def _merge_body(pose_body: dict, own: dict) -> dict:
    """A library pose's controls under the beat's own: a control the beat aims anew
    (at, direction, planted, free, look_at) replaces the pose's; one that only adds or
    changes fields (a path, a lift, a turn) is merged into the pose's control."""
    body = dict(pose_body)
    for key, control in own.items():
        base = pose_body.get(key)
        if isinstance(control, dict) and isinstance(base, dict) and not (set(control) & AIMS):
            body[key] = {**base, **control}
        else:
            body[key] = control
    return body


R15_TO_R6 = {"Head": "Head", "UpperTorso": "Torso", "LowerTorso": "Torso", "HumanoidRootPart": "HumanoidRootPart",
             "RightUpperArm": "Right Arm", "RightLowerArm": "Right Arm", "RightHand": "Right Arm",
             "LeftUpperArm": "Left Arm", "LeftLowerArm": "Left Arm", "LeftHand": "Left Arm",
             "RightUpperLeg": "Right Leg", "RightLowerLeg": "Right Leg", "RightFoot": "Right Leg",
             "LeftUpperLeg": "Left Leg", "LeftLowerLeg": "Left Leg", "LeftFoot": "Left Leg"}


def _joint_hint(rig, unknown) -> str:
    """For R15 joint names on an R6 rig: which R6 part stands in for each."""
    pairs = sorted({(j, R15_TO_R6[j]) for j in unknown if R15_TO_R6.get(j) in rig.joints})
    if not pairs:
        return ""
    return (". This rig is R6: one straight part per limb and one torso, so " +
            ", ".join(f"{j} -> '{r6}'" for j, r6 in pairs[:6]) +
            "; bends cannot be shown - aim the straight part instead (body controls do this)")


def _struck_with(plan, rig, beat_meta, snapshots, beat_id) -> Optional[str]:
    """A Hit marker on a beat without an effector tag: the hand or foot that moved
    furthest relative to the body into that pose is the strike."""
    from .body_pose import anatomy
    from .limb_paths import strike_limb

    i = plan.beat_index(beat_id)
    after = snapshots.get(beat_meta[beat_id]["frame"])
    if after is None:
        return None
    if i == 0:
        before = ({j: K.IDENTITY for j in rig.order}, (0.0, 0.0, 0.0))
    else:
        before = snapshots.get(beat_meta[plan.beats[i - 1].id]["end"])
    if before is None:
        return None
    eff = strike_limb(rig, anatomy(rig), before, after)
    if eff:
        beat_meta[beat_id]["effector"] = eff
        beat_meta[beat_id]["inferred_effector"] = True
    return eff


def _route_limbs(plan, rig, prog, beat_meta, snapshots, bodies) -> None:
    """Paths for hands and feet into each key pose (limb_paths): the author's
    path/via, and over the top for rigid arms whose strike would swing low."""
    from .body_pose import anatomy
    from .curves import Curve
    from .geometry import world_transforms
    from .limb_paths import plan_route, rerouted, route_jump, tip_vector

    a = anatomy(rig)
    key_frames: dict[str, list[int]] = {}
    channel_keys: dict[str, list] = {}
    root_keys = []
    for k in prog.fk_keys:
        if k.quat is not None:
            key_frames.setdefault(k.joint, []).append(k.frame)
            channel_keys.setdefault(k.joint, []).append((k.frame, tuple(k.quat), k.ease, k.overshoot))
        if k.pos is not None:
            root_keys.append((k.frame, tuple(k.pos), k.ease, k.overshoot))
    channels: dict[str, Curve] = {}
    root_curve = Curve(root_keys, loop=plan.loop)

    def sampled(joint, first, last):
        """The joint's local rotations as the engines sample its keys, first..last."""
        if joint not in channels:
            channels[joint] = Curve(channel_keys.get(joint, []), rotation=True, loop=plan.loop)
        return [channels[joint].sample(fr) for fr in range(first, last + 1)]

    def tip_track(limb, first, last, turns=None):
        """The limb tip's world positions as the engines sample the keys, first..last, with the
        limb root's own rotations replaced by ``turns`` when given (the root carries the body)."""
        chain, j = [], limb.joints[0]
        while j:
            chain.append(j)
            j = rig.parent(j)
        rotations = {j: sampled(j, first, last) for j in chain}
        if turns is not None:
            rotations[limb.joints[0]] = turns
        vector = tip_vector(rig, limb)
        out = []
        for i, fr in enumerate(range(first, last + 1)):
            pos, rot = world_transforms(rig, {j: rotations[j][i] for j in chain}, root_curve.sample(fr))
            out.append(K.vadd(pos[limb.joints[0]], K.qrot(rot[limb.joints[0]], vector)))
        return out
    swinging = {(s["control"], fr) for s in prog.steps for fr in range(*s["frames"])}
    struck = {(h["beat"], h["effector"]) for h in prog.hits}
    reports = {r["beat"]: r["controls"] for r in prog.body}
    for b in plan.beats:
        meta = beat_meta[b.id]
        kf = meta["frame"]
        after = snapshots.get(kf)
        if after is None:
            continue
        for key, limb in a.limbs.items():
            control = bodies.get(b.id, {}).get(key)
            spec = control if isinstance(control, dict) else {}
            joint = limb.joints[0]
            earlier = [fr for fr in key_frames.get(joint, []) if fr < kf]
            if not earlier or earlier[-1] not in snapshots or (key, kf - 1) in swinging:
                continue
            start = earlier[-1]
            # A strike is a strike or contact beat, a Hit on this limb, or this limb's effector
            # tag on a beat that is not a load or a recovery (templates tag windups too).
            striking = (meta["role"] in ("strike", "contact") and limb.kind == "arm"
                        and meta.get("effector") in (None, key)) \
                or (b.id, key) in struck \
                or (meta.get("effector") == key and meta["role"] not in ("windup", "recover", "settle", "idle"))
            route = plan_route(rig, a, limb, spec, snapshots[start], after, striking)
            if route is None:
                continue
            refuse = getattr(prog, "_refuse", frozenset())
            if (spec.get("path") is None and spec.get("via") is None
                    and ("limb_route" in refuse or f"limb_route:{key}@{b.id}" in refuse)):
                entry = dict(control=key, status="refused", kind="limb_route", path="direct",
                             note=f"refused limb_route: the {key} takes the shortest swing; it would have gone "
                                  f"{route['path']} ({route['reason']})")
                if b.id in reports:
                    reports[b.id].append(entry)
                else:
                    prog.body.append(dict(beat=b.id, frame=kf, controls=[entry]))
                    reports[b.id] = prog.body[-1]["controls"]
                continue
            route.update(start=start, end=kf, beat=b.id)
            # A longer arc played on the same eased progress covers its extra distance where the ease
            # is fastest: a route that makes a one-frame jump the shortest swing does not have is
            # reported, and only taken when the author asked for it.
            jump = route_jump(tip_track(limb, start, kf, rerouted(sampled(joint, start, kf), tuple(route["via_quat"]),
                                                                  route["tip"])),
                              tip_track(limb, start, kf))
            jumps = (f"covers {jump[0]:.2f} studs in one frame (the shortest swing {jump[1]:.2f}) with ease "
                     f"'{b.ease}' over {kf - start} frames" if jump else "")
            if jump and spec.get("path") is None and spec.get("via") is None:
                entry = dict(control=key, status="adjusted", path="direct",
                             note=f"kept the shortest swing ({route['reason']}): going {route['path']} {jumps}. "
                                  f"Add a pose on the way, give the move more frames, or set path '{route['path']}' "
                                  "with ease spline or sine_in_out")
                if b.id in reports:
                    reports[b.id].append(entry)
                else:
                    prog.body.append(dict(beat=b.id, frame=kf, controls=[entry]))
                    reports[b.id] = prog.body[-1]["controls"]
                prog.warnings.append(f"beat '{b.id}' {key}: {entry['note']}")
                continue
            if jump:
                route["still"] = [*route.get("still", []), jumps]
            prog.routes.append(route)
            entry = dict(control=key, status="routed", path=route["path"],
                         note=f"swings {route['path']}" + (f": {route['reason']}" if route["reason"] else ""))
            if route.get("still"):
                entry.update(status="adjusted",
                             note=entry["note"] + "; the route still " + " and ".join(route["still"]))
            if b.id in reports:
                reports[b.id].append(entry)
            else:
                prog.body.append(dict(beat=b.id, frame=kf, controls=[entry]))
                reports[b.id] = prog.body[-1]["controls"]
            if entry["status"] == "adjusted":
                prog.warnings.append(f"beat '{b.id}' {key}: path {route['path']} - {entry['note']}")


def _place_channel_keys(plan, rig, a, jobs, keymap, put, root_pose_keys, held_keys, prog, fps, bodies,
                        beat_frames, refuse=frozenset()) -> list[dict[str, Any]]:
    """Pass 2 of per-channel control (channels.py): solve each channel key on the pose the clip actually
    has at its frame (every other channel's own curve), and key only the joints its controls drive.
    Offsets map through hit pauses; in a loop they wrap across the seam. Then every channel is frozen
    through each hit pause and held keys are refreshed. Returns the placed jobs."""
    from .body_pose import body_rotation, solve_body
    from .channels import angle_track, angles_at, driven_joints, primary_joint
    from .curves import Curve

    pauses = sorted(prog.pauses)
    by_frame = {}
    for bid, fr in beat_frames.items():
        by_frame.setdefault(fr, bid)
    period = beat_frames[plan.beats[-1].id] if plan.loop and plan.beats else None
    legs = {j for limb in a.limbs.values() if limb.kind == "leg" for j in (*limb.joints, limb.effector)}
    tracks = {}
    if not a.spine:  # one-part torso (R6): pelvis and spine share it, each keeps its own timeline
        tracks = {c: angle_track(plan, bodies, beat_frames, c) for c in ("pelvis", "spine")}

    def out_frame(src_seconds, offset):
        fr = int(round(src_seconds * fps)) + offset
        for pa, pb in pauses:
            if fr > pa:
                fr += pb - pa
        return fr

    for job in jobs:
        if job["kind"] == "offset":
            job["frame"] = out_frame(job["src"], job["offset"])
            job["wrapped"] = False
            if period and not 0 < job["frame"] < period:
                job["wrapped"] = True
                job["frame"] = job["frame"] % period
            elif job["frame"] < 0:
                raise ValueError(f"beat '{job['beat']}': {job['control']}.offset_frames {job['offset']} puts its key "
                                 f"before the clip starts (frame {job['frame']})")
    jobs.sort(key=lambda j: (j["frame"], j["kind"] != "channels"))

    def curves():
        by = {}
        for (j, fr), kk in keymap.items():
            if kk.quat is not None:
                by.setdefault(j, []).append((fr, kk.quat, kk.ease, kk.overshoot))
        return {j: Curve(v, rotation=True, loop=plan.loop) for j, v in by.items()}

    def run(job):
        fr, ctl = job["frame"], job["controls"]
        torso = bool(ctl & {"pelvis", "spine", "feet"})
        # A held pose holds until its own hold ends: an offset moves when a channel arrives, not when the
        # pose lets go (a channel arriving after the hold has ended does not hold).
        release = fr + job["hold"] if job["kind"] == "channels" else (job["release"] if job["hold"] else fr)
        # The pose the clip has here, every other channel on its own curve. Sampled before this key's own
        # keys are dropped: they only hold joints it solves again.
        cs = curves()
        base = {j: (cs[j].sample(fr) if j in cs else K.IDENTITY) for j in rig.order}
        root = Curve(root_pose_keys, loop=plan.loop).sample(fr)
        mine = job.get("placed_keys") or (job["keyed"] if job["kind"] == "channels" else set())
        for j in mine:  # pass 1 (or the first sweep) keyed these: drop them, re-solve
            keymap.pop((j, fr), None)
            if release > fr:
                keymap.pop((j, release), None)
        if torso and (job["kind"] == "channels" or job.get("placed_keys")):
            root_pose_keys[:] = [k for k in root_pose_keys if k[0] not in (fr, release)]
        if job["kind"] == "offset" and not job.get("placed_keys"):
            # an offset key stays strictly between its channel's own neighbouring keys
            p = primary_joint(rig, a, sorted(job["controls"])[0])
            own = out_frame(job["src"], 0)
            others = sorted(kfr for (j, kfr) in keymap if j == p)
            if job["wrapped"]:
                inner = [x for x in others if 0 < x < period]
                hit = (inner[0] if job["offset"] > 0 else inner[-1]) if inner else None
                bad = hit is not None and (fr >= hit if job["offset"] > 0 else fr <= hit)
            else:
                prev = [x for x in others if x < own]
                nxt = [x for x in others if x > own]
                hit = prev[-1] if prev and fr <= prev[-1] else (nxt[0] if nxt and fr >= nxt[0] else None)
                bad = hit is not None
            if bad:
                raise ValueError(
                    f"beat '{job['beat']}': {job['control']}.offset_frames {job['offset']:+d} puts its key at frame "
                    f"{fr}, at or past the {job['control']}'s neighbouring key at frame {hit}"
                    + (f" (beat '{by_frame[hit]}')" if hit in by_frame else "")
                    + "; an offset must stay between the channel's own keys: shorten it or move that key")
        state = dict(job["state"] or {})
        if tracks:
            if "pelvis" in ctl and "spine" not in ctl:
                state["spine_q"] = body_rotation(*angles_at(tracks["spine"], fr))
            if "spine" in ctl and "pelvis" not in ctl:
                state["pelvis_q"] = body_rotation(*angles_at(tracks["pelvis"], fr))
        solved = solve_body(rig, job["spec"], base, root, state, job["beat"], explicit=job["explicit"],
                            pinned=job["pinned"], only=ctl, refuse=refuse)
        if job.get("pose_quats"):  # offset_keeps "pose": the beat's own joint pose, shifted in time
            solved.quats.update(job["pose_quats"])
        keys = set().union(*(driven_joints(rig, a, c) for c in ctl)) if ctl else set()
        if torso:
            keys |= legs & set(solved.quats)
        keys |= set(job.get("explicit_quats", {}))
        if job["kind"] == "channels" and job.get("keyed") is not None and job["offset"] == 0                 and job.get("rest_only"):
            keys &= job["keyed"]
        placed = {}
        for j in sorted(keys):
            q = solved.quats.get(j) or job.get("explicit_quats", {}).get(j) or base.get(j)
            own_ease, own_osh = job["ease_of"].get(j, (None, None))
            put(j, fr, q, own_ease or job["ease"], job["osh"] if own_osh is None else float(own_osh))
            placed[j] = q
            if release > fr:
                put(j, release, q, "linear", 0.0)
        job["placed_keys"] = set(placed)
        if torso:
            root_after = solved.root_offset if solved.root_offset is not None else root
            root_pose_keys.append((fr, root_after, job["ease"], job["osh"]))
            if release > fr:
                root_pose_keys.append((release, root_after, "linear", 0.0))
        if job.get("wrapped"):
            # Across a loop seam: the channel is still on its way at the seam, so the first and last
            # frames take the value it has there (the seam stays closed).
            for j, q in placed.items():
                frames = sorted(kfr for (jj, kfr) in keymap if jj == j and kfr not in (0, period, fr))
                prior = [x for x in frames if x < period and x > fr] or [x for x in frames if x < period]
                if not prior:
                    continue
                pf = prior[-1]
                pk = keymap[(j, pf)]
                own_ease, _ = job["ease_of"].get(j, (None, None))
                seam = Curve([(pf, pk.quat, "linear", 0.0), (period + fr, q, own_ease or job["ease"], job["osh"])],
                             rotation=True).sample(period)
                put(j, period, seam, keymap[(j, period)].ease if (j, period) in keymap else "linear", 0.0)
                put(j, 0, seam, "linear", 0.0)
        job["solved"] = solved

    for job in jobs:
        run(job)
    # A beat's other controls were solved before its late channels had their keys: once more on the
    # finished curves (the hips arriving late move a hand placed from the ground).
    late = {job["beat"] for job in jobs if job["kind"] == "offset" and job["offset"] > 0}
    for job in jobs:
        if job["kind"] == "channels" and job["beat"] in late:
            run(job)
    # Hit pauses freeze every channel together: a channel mid-move holds where it is.
    for pa, pb in pauses:
        cs = curves()
        for j, c in cs.items():
            if (j, pa) in keymap or not c.keys or c.times[0] > pa or c.times[-1] < pb:
                continue
            nxt = next(kk for kk in sorted((kk for (jj, kf2), kk in keymap.items() if jj == j and kf2 > pa),
                                           key=lambda kk: kk.frame))
            v = c.sample(pa)
            put(j, pa, v, nxt.ease, nxt.overshoot)
            put(j, pb, v, "linear", 0.0)
        frames = {k[0] for k in root_pose_keys}
        if pa not in frames and frames and min(frames) < pa and max(frames) > pb:
            v = Curve(root_pose_keys, loop=plan.loop).sample(pa)
            root_pose_keys.extend([(pa, v, "linear", 0.0), (pb, v, "linear", 0.0)])
    # A pose-keyed beat that does not name a channel holds the value that channel had at its previous key.
    joints = {}
    for (j, fr) in keymap:
        joints.setdefault(j, []).append(fr)
    for j, frames in joints.items():
        prev = None
        for fr in sorted(frames):
            kk = keymap[(j, fr)]
            if (j, fr) in held_keys and prev is not None:
                kk.quat = prev.quat
            prev = kk
    return jobs


def compile_plan(plan: Plan, lib: Library) -> Program:
    problems = plan.validate()
    if problems:
        raise ValueError("plan invalid: " + "; ".join(problems))
    if plan.sheet:  # a pose chart (the animate tool): performed by the stage, not compiled into keys
        from .stage.bridge import program

        return program(plan, lib)
    rig = lib.rig(plan.rig)
    style = lib.style(plan.style.base, plan.style.overrides)
    profile = lib.timing_profile(plan.timing_profile)
    fps = plan.fps

    times, warnings = resolve_beat_times(plan, profile, style)
    max_frames = int(__import__("os").environ.get("ANIMMCP_MAX_FRAMES", "144000"))
    if max((v[2] for v in times.values()), default=0) * fps + sum(h.frames for h in plan.hit_pauses) + 1 > max_frames:
        raise ValueError("Plan exceeds ANIMMCP_MAX_FRAMES resource budget; split into shots or increase it")

    # ---- hit pauses: expand the timeline, remember vibration windows.
    # If the plan authored none, the style's hit_pause_default supplies pauses
    # at contact beats tagged hit:* (styles.json contract). Compile-time only -
    # the plan itself stays untouched.
    src_times = dict(times)  # before hit pauses: channel offsets count frames on this clock
    hit_pauses = list(plan.hit_pauses)
    if not hit_pauses:
        default_p = int(style.get("hit_pause_default", 0))
        if default_p > 0:
            hit_pauses = [
                HitPause(at_beat=b.id, frames=default_p)
                for b in plan.beats
                if b.role == "contact" and any(t.startswith("hit:") for t in b.tags)
            ]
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
        pause_windows = [
            (a + dur_p, b + dur_p) if a > t_pause else (a, b) for a, b in pause_windows
        ]
        pause_windows.append((t_pause, t_pause + dur_p))

    def f(t: float) -> int:
        return max(0, int(round(t * fps)))

    beat_frames = {bid: f(k) for bid, (s, k, e) in times.items()}
    beat_meta = {}
    for b in plan.beats:
        s, k, e = times[b.id]
        eff = next((t.split(":", 1)[1] for t in b.tags if t.startswith("effector:")), None)
        beat_meta[b.id] = {
            "frame": f(k),
            "start": f(s),
            "end": f(e),
            "role": b.role,
            "effector": eff,
            "pose": b.pose,
            "tags": list(b.tags),
        }

    prog = Program(
        fps=fps,
        rig=plan.rig,
        loop=plan.loop,
        priority=plan.priority,
        name=plan.name,
        beat_frames=beat_frames,
        beat_meta=beat_meta,
    )
    prog.warnings.extend(warnings)
    prog.pauses = [(f(a), f(b)) for a, b in pause_windows]

    # ---- overlays: collect per-beat extra fragments
    overlay_for_beat: dict[str, list[dict[str, Any]]] = {}
    for ov in plan.overlays:
        i0, i1 = plan.beat_index(ov.from_beat), plan.beat_index(ov.to_beat)
        for b in plan.beats[min(i0, i1) : max(i0, i1) + 1]:
            overlay_for_beat.setdefault(b.id, []).append({"name": ov.fragment, "weight": ov.weight})

    # ---- FK keys per beat
    exaggeration = float(style.get("exaggeration", 0.0))
    overshoot = float(style.get("overshoot", 0.2))
    vibration = float(style.get("vibration", 0.4))
    keymap: dict[tuple[str, int], FKKey] = {}
    root_pose_keys: list[tuple[int, K.Vec3, str, float]] = []  # frame, offset, ease, overshoot
    prev_pose_quats: Optional[dict[str, K.Quat]] = None

    def put(joint: str, frame: int, quat: K.Quat, ease: str, osh: float) -> None:
        keymap[(joint, frame)] = FKKey(
            joint=joint, frame=frame, quat=quat, ease=ease, overshoot=osh
        )

    # A sparse channel starts at the rest pose until its first authored change.
    for joint in rig.order:
        put(joint, 0, K.IDENTITY, "linear", 0)
    root_pose_keys.append((0, (0., 0., 0.), "linear", 0.))
    # Latest keyed value of every joint, so body controls solve on the pose
    # the character actually holds at each beat.
    pose_state: dict[str, K.Quat] = {j: K.IDENTITY for j in rig.order}
    body_state: Optional[dict[str, Any]] = None
    # Per body beat: where each foot was planted (None when lifted or free).
    foot_track: dict[str, list[tuple[str, Optional[dict[str, Any]]]]] = {}
    # The first beat's resolved pose, to check that a loop closes.
    held_root: K.Vec3 = (0.0, 0.0, 0.0)
    seam_start: Optional[tuple[dict[str, K.Quat], K.Vec3]] = None
    # The whole pose and body position at each key frame (for limb paths and strikes).
    snapshots: dict[int, tuple[dict[str, K.Quat], K.Vec3]] = {}
    bodies: dict[str, dict[str, Any]] = {}  # each beat's body controls, library pose included
    # Feet an explicit foot lock holds at each beat (lock_feet): the solver leaves their stance alone.
    pinned_feet: dict[str, set[str]] = {}
    order = [b.id for b in plan.beats]
    for fl in plan.foot_locks:
        if fl.from_beat in order and fl.to_beat in order:
            i0, i1 = sorted((order.index(fl.from_beat), order.index(fl.to_beat)))
            for bid in order[i0:i1 + 1]:
                pinned_feet.setdefault(bid, set()).add(f"{fl.foot}_foot")
    from .body_pose import anatomy as _anatomy, channel_timing, without_timing
    from .channels import CONTROLS, driven_joints, keying_of
    a_rig = _anatomy(rig)
    from .channels import refused_set
    refuse = refused_set(plan) if plan.automation else frozenset()
    jobs: list[dict[str, Any]] = []  # channel keys solved after every beat is placed (pass 2)
    warps: list[dict[str, Any]] = []  # offset_keeps "pose": channels retimed between their own neighbours
    held_keys: set[tuple[str, int]] = set()  # keys of joints a pose-keyed beat only holds

    for b in plan.beats:
        s, k, e = times[b.id]
        kf, ef = f(k), f(e)
        frs = [{"name": fr.name, "weight": fr.weight} for fr in b.fragments]
        frs += overlay_for_beat.get(b.id, [])
        ex = exaggeration if b.role in EXAGGERATED_ROLES else 0.0
        if b.pose:
            try:
                lib.check_pose_for_rig(b.pose, rig)
            except ValueError as exc:
                raise ValueError(f"beat '{b.id}': {exc}") from None
        quats, root_off = lib.compose_pose(rig, b.pose, frs, exaggeration=ex)
        unknown = (set(quats) | set(b.joints) | set(b.joint_quaternions)) - set(rig.joints)
        if unknown:
            raise ValueError(f"beat '{b.id}' references unknown joints: {sorted(unknown)}"
                             + _joint_hint(rig, unknown))
        # A library pose written in body controls (the R6 poses) is solved like the beat's
        # own controls; the beat's controls replace the pose's control by control.
        pose_body = lib.pose_body(b.pose)
        body = _merge_body(pose_body, b.body or {})
        body_pose = bool(pose_body)
        bodies[b.id] = body
        # Per-channel control (channels.py): a channels-keyed beat keys only what it names;
        # a control's offset_frames / ease / overshoot time its own key. Beats without either
        # take the original path below unchanged.
        timing = {c: channel_timing(v) for c, v in body.items() if c in CONTROLS and channel_timing(v)}
        channel_beat = bool(body) and keying_of(plan, b) == "channels"
        special = channel_beat or bool(timing)
        named = {c for c in body if c in CONTROLS} if special else set()
        offsets = {c: t["offset_frames"] for c, t in timing.items() if t.get("offset_frames")}
        solve_spec = without_timing(body) if timing else body
        own_joints = set(quats) | set(b.joints) | set(b.joint_quaternions)
        quats.update({j: K.q_from_euler_deg(e) for j, e in b.joints.items()})
        quats.update({j: K.qnorm(q) for j, q in b.joint_quaternions.items()})
        if b.root_offset is not None:
            root_off = tuple(b.root_offset)
        elif b.pose is None and root_pose_keys:
            root_off = root_pose_keys[-1][1]
        body_root = False
        if body:
            from .body_pose import SETTLED, solve_body

            explicit = set(b.joints) | set(b.joint_quaternions)
            if (b.root_offset is not None or (b.pose is not None and not body_pose)) and body_state:
                # An explicit root, or a library pose's own root (a crouch, a weight
                # shift), is the body position the author asked for.
                body_state = {**body_state, "requested_root": tuple(root_off)}
            state_before, root_before = body_state, root_off
            solved = solve_body(rig, solve_spec, {**pose_state, **quats}, root_off, body_state, b.id,
                                explicit=explicit, pinned=pinned_feet.get(b.id),
                                only=named if channel_beat else None, refuse=refuse)
            clash = explicit & set(solved.quats)
            if clash:
                raise ValueError(
                    f"beat '{b.id}': {sorted(clash)} are set both explicitly and by body controls; "
                    "remove one (body controls solve those joints)")
            if special:
                held = set(pose_state) - own_joints - set(solved.quats)
            # A body pose is a whole pose: joints it does not move hold their
            # previous values here, so later poses cannot bleed into this one.
            quats = {**pose_state, **quats, **solved.quats}
            if solved.root_offset is not None:
                root_off = solved.root_offset
            body_root = True
            body_state = solved.state
            prog.body.append(dict(beat=b.id, frame=kf, controls=solved.report))
            for entry in solved.report:
                if entry.get("status") not in (None, *SETTLED):
                    prog.warnings.append(
                        f"beat '{b.id}' {entry['control']}: {entry['status']}"
                        + (f" by {entry['error']} studs" if entry.get("error") else "")
                        + (f" - {entry['note']}" if entry.get("note") else ""))
            for key in ("right_foot", "left_foot"):
                if channel_beat and key not in named and not named & {"pelvis", "spine", "feet"}:
                    continue  # this key leaves the foot alone: its plant runs on through it
                foot_track.setdefault(key, []).append((b.id, solved.planted.get(key)))
            if special:
                # The joints this beat keys at its own frame: everything for a pose-keyed beat; for
                # a channels-keyed one only what its named controls drive (plus the legs over planted
                # feet when the torso moves, and explicit joints). A control with an offset is keyed
                # at its own frame instead (pass 2).
                driven = {c: driven_joints(rig, a_rig, c) for c in CONTROLS}
                legs = {j for limb in a_rig.limbs.values() if limb.kind == "leg" for j in (*limb.joints, limb.effector)}
                if channel_beat:
                    keyed = set(own_joints)
                    for c in named:
                        keyed |= driven.get(c, set())
                    if named & {"pelvis", "spine", "feet"}:
                        keyed |= legs & set(solved.quats)
                else:
                    keyed = set(quats)
                warped = {c for c in offsets if timing[c].get("offset_keeps") == "pose"}
                if warped and any((solve_spec.get(c) or {}).get(k) is not None for c in warped for k in ("path", "via")):
                    raise ValueError(f"beat '{b.id}': offset_keeps 'pose' retimes a channel's own curve and cannot "
                                     "be combined with a path or via on the same control; use offset_keeps 'target'")
                for c in sorted(warped):
                    warps.append(dict(beat=b.id, control=c, offset=offsets[c], src=src_times[b.id][1], kf=kf, ef=ef,
                                      joints=driven[c] | (legs if c in ("pelvis", "spine") else set()),
                                      root=c == "pelvis"))
                offsets = {c: n for c, n in offsets.items() if c not in warped}
                late = set()
                for c in offsets:
                    late |= driven[c] | (legs if c in ("pelvis", "spine") else set())
                keyed -= late
                ease_of = {}
                for c, t in timing.items():
                    for j in driven[c]:
                        ease_of[j] = (t.get("ease"), t.get("overshoot"))
                for j in keyed & held:
                    held_keys.add((j, kf))
                    if ef > kf:
                        held_keys.add((j, ef))
                job_timing = dict(ease=_role_ease(b, style), osh=overshoot if b.role == "strike" else 0.12)
                explicit_quats = {j: quats[j] for j in own_joints if j in quats}
                if offsets and not channel_beat and named - set(offsets):
                    # The rest of this pose lands on its frame against the channels that moved off it
                    # (a hand placed from the ground stays on its target while the hips led): re-solved
                    # in pass 2 on the pose the clip has there. Unnamed joints keep their held keys.
                    rest = named - set(offsets)
                    rest_keys = set().union(*(driven[c] for c in rest)) & keyed
                    jobs.append(dict(beat=b.id, kind="channels", explicit_quats={}, rest_only=True, **job_timing,
                                     src=src_times[b.id][1], offset=0, frame=kf, hold=ef - kf, controls=rest,
                                     spec={c: v for c, v in solve_spec.items() if c in rest}, keyed=rest_keys,
                                     explicit=explicit, pinned=pinned_feet.get(b.id), state=state_before,
                                     root=root_before, ease_of=ease_of, role=b.role))
                if channel_beat:
                    jobs.append(dict(beat=b.id, kind="channels", explicit_quats=explicit_quats, **job_timing, src=src_times[b.id][1], offset=0,
                                     frame=kf, hold=ef - kf, controls=named - set(offsets),
                                     spec={c: v for c, v in solve_spec.items() if c not in offsets},
                                     keyed=keyed, explicit=explicit, pinned=pinned_feet.get(b.id),
                                     state=state_before, root=root_before, ease_of=ease_of, role=b.role))
                keeps_of = {c: timing[c].get("offset_keeps", "target") for c in offsets}
                for n, keeps in sorted({(offsets[c], keeps_of[c]) for c in offsets}):
                    # controls sharing an offset (and what it keeps) arrive together
                    group = {c for c in offsets if offsets[c] == n and keeps_of[c] == keeps}
                    pose_quats = ({j: quats[j] for c in group for j in driven[c] if j in quats}
                                  if keeps == "pose" else None)
                    jobs.append(dict(beat=b.id, kind="offset", control=" and ".join(sorted(group)), **job_timing,
                                     src=src_times[b.id][1], offset=n, keeps=keeps, pose_quats=pose_quats,
                                     release=ef, frame=None, hold=ef - kf, controls=group,
                                     spec={c: solve_spec[c] for c in group},
                                     keyed=None, explicit=set(), pinned=pinned_feet.get(b.id),
                                     state=solved.state, root=root_off, ease_of=ease_of, role=b.role))
        else:
            # A non-body beat that moves a leg, the root or a library pose ends any
            # automatic plant through it (a keyed kick or jump must stay intact).
            from .body_pose import anatomy

            # Fragments without a pose never move the root (it holds its previous
            # key); fragments that turn leg joints are caught below.
            moved_root = b.root_offset is not None or b.pose is not None
            for key, limb in anatomy(rig).limbs.items():
                if limb.kind == "leg" and (moved_root or set(quats) & {*limb.joints, limb.effector}):
                    foot_track.setdefault(key, []).append((b.id, None))
            if moved_root and body_state:
                # Later body beats place the body from where this beat put it.
                body_state = {**body_state, "requested_root": tuple(root_off)}
        pose_state.update(quats)
        snapshots[kf] = (dict(pose_state), tuple(root_off))
        if ef > kf:
            snapshots[ef] = snapshots[kf]
        ease = _role_ease(b, style)
        osh = overshoot if b.role == "strike" else 0.12
        if special and body:
            for j, q in quats.items():
                if j in keyed:
                    own_ease, own_osh = ease_of.get(j, (None, None))
                    put(j, kf, q, own_ease or ease, osh if own_osh is None else float(own_osh))
        else:
            for j, q in quats.items():
                put(j, kf, q, ease, osh)
        has_root = body_root or b.root_offset is not None or b.pose is not None or any(
            "root_offset" in lib.fragment(fr["name"]) for fr in frs)
        if special and body:
            # The root is the pelvis channel's position: keyed where the pelvis is (or a root offset).
            if "pelvis" in offsets:
                has_root = False
            elif channel_beat:
                has_root = "pelvis" in named or b.root_offset is not None or named & {"spine", "feet"} != set()
        if has_root:
            root_pose_keys.append((kf, root_off, ease, osh))
            held_root = root_off
        if seam_start is None:
            seam_start = (dict(pose_state), held_root)

        if ef > kf:  # hold: freeze the pose (with vibration if inside a hit pause)
            in_pause = any(pa <= kf < pb for pa, pb in prog.pauses)
            if in_pause and vibration > 0:
                pb_end = next(pb for pa, pb in prog.pauses if pa <= kf < pb)
                amp0 = 1.6 * vibration
                for i, vf in enumerate(range(kf + 1, min(ef, pb_end) + 1)):
                    amp = amp0 * (0.55**i)
                    jq = K.q_axis_angle((1, 0, 0), math.radians(amp if i % 2 == 0 else -amp))
                    for j in ("UpperTorso", "Head"):
                        if (j, kf) in keymap:
                            put(j, vf, K.qmul(keymap[(j, kf)].quat, jq), "linear", 0.0)
            for j, q in quats.items():
                if not (special and body) or j in keyed:
                    put(j, ef, q, "linear", 0.0)
            if has_root:
                root_pose_keys.append((ef, root_off, "linear", 0.0))

        # settle counter-key after contact holds (torso only), if room before next beat
        if b.role == "contact" and float(style.get("settle", 0)) > 0 and prev_pose_quats:
            idx = plan.beat_index(b.id)
            next_key = f(times[plan.beats[idx + 1].id][1]) if idx + 1 < len(plan.beats) else None
            sf = ef + 3
            if next_key is None or next_key - sf >= 4:
                amt = 0.10 * float(style["settle"])
                for j in ("UpperTorso", "Head"):
                    if j in quats and j in prev_pose_quats:
                        put(j, sf, K.qslerp(quats[j], prev_pose_quats[j], amt), "sine_in_out", 0.0)
        if b.role != "contact":
            prev_pose_quats = quats

    channel_jobs = []
    if jobs:
        channel_jobs = _place_channel_keys(plan, rig, a_rig, jobs, keymap, put, root_pose_keys, held_keys, prog,
                                           fps, bodies, beat_frames, refuse)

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
    # Slopes pinned at keys (edit_poses keep_neighbours): the curve past them stays as it was.
    pins = (plan.metadata or {}).get("tangent_pins") or []
    if pins:
        at_frame = {}
        for kk in prog.fk_keys:
            if kk.quat is not None:
                at_frame[(kk.joint, kk.frame)] = kk
        for pin in pins:
            meta = beat_meta.get(pin.get("beat"))
            if meta is None:
                continue  # the pinned beat is gone
            kk = at_frame.get((pin["joint"], meta["end"] if pin.get("at") == "end" else meta["frame"]))
            if kk is not None:
                kk.tangent = tuple(pin["tangent"])

    # ---- root translation curve: pose offsets + visual root motion
    root_pose_keys.sort(key=lambda x: x[0])
    dedup: dict[int, tuple[int, K.Vec3, str, float]] = {}
    for item in root_pose_keys:
        dedup[item[0]] = item
    rp_keys = sorted(dedup.values(), key=lambda x: x[0])
    from .curves import Curve
    root_curve = Curve(rp_keys, loop=plan.loop)

    def sample_pose_offset(frame: float) -> K.Vec3:
        return root_curve.sample(frame)

    # Root-travel envelopes share the declared hit-stop clock. Baked holds are
    # already present in the source timeline: freeze new travel there without
    # inserting those frames again. Authored pose/gameplay curves remain intact.
    motion_clock=_motion_clock(prog.pauses+[(f(span['start']),f(span['end'])) for span in plan.baked_hit_pauses])
    def travel_envelope(kind,ease,start,end):
        shape=_rm_envelope(kind,ease);first=motion_clock(start);duration=max(1,motion_clock(end)-first)
        return lambda frame:shape((motion_clock(frame)-first)/duration)
    visual_segs, gameplay_segs = [], []
    for rm in plan.root_motion:
        f0, f1 = beat_frames[rm.from_beat], beat_frames[rm.to_beat]
        if f1 < f0:
            f0, f1 = f1, f0
        if f1>f0 and motion_clock(f1)==motion_clock(f0) and any(rm.vector):
            raise ValueError('root_motion interval is entirely paused; choose an interval with moving frames')
        env = travel_envelope(rm.kind,rm.ease,f0,f1)
        if rm.mode in ("visual", "both"):
            visual_segs.append((f0, f1, tuple(rm.vector), env))
        if rm.mode in ("gameplay", "both"):
            gameplay_segs.append((f0, f1, tuple(rm.vector), env))

    def visual_rm(frame: float) -> K.Vec3:
        total = (0.0, 0.0, 0.0)
        for f0, f1, vec, env in visual_segs:
            if frame <= f0:
                continue
            total = K.vadd(total, K.vscale(vec, env(frame)))
        return total

    root_frames = sorted(
        {fr for fr, *_ in rp_keys}
        | {fr for f0, f1, *_ in visual_segs for fr in range(f0, f1 + 1, 2)}
        | {fr for f0, f1, *_ in visual_segs for fr in (f0, f1)}
    )
    # Composite root curves must be evaluated once, then linearly baked. Applying
    # easing again to already sampled displacement changes speed and contact.
    if visual_segs and root_frames:
        root_frames = list(range(root_frames[-1] + 1))
    root_keys: list[tuple[int, K.Vec3, str, float]] = []
    for fr in root_frames:
        base = sample_pose_offset(fr)
        item = dedup.get(fr)
        ease, osh = (item[2], item[3]) if item and not visual_segs else ("linear", 0.0)
        root_keys.append((fr, K.vadd(base, visual_rm(fr)), ease, osh))

    if plan.smooth_root and len(root_keys) >= 3:
        vals = [v for _, v, _, _ in root_keys]
        sm = (
            [vals[0]]
            + [
                K.vscale(K.vadd(K.vadd(vals[i - 1], K.vscale(vals[i], 2.0)), vals[i + 1]), 0.25)
                for i in range(1, len(vals) - 1)
            ]
            + [vals[-1]]
        )
        if visual_segs:
            # Smoothing can otherwise move the first/last sample of a hold.
            # Keep its effect on the authored base curve, while restoring the
            # added travel's constant value throughout each declared hold.
            travel = [visual_rm(fr) for fr, *_ in root_keys]
            for i in range(1, len(root_keys) - 1):
                fr = root_keys[i][0]
                if motion_clock(fr - 1) == motion_clock(fr) or motion_clock(fr) == motion_clock(fr + 1):
                    blurred = K.vscale(K.vadd(K.vadd(travel[i - 1], K.vscale(travel[i], 2.0)), travel[i + 1]), 0.25)
                    sm[i] = K.vadd(K.vsub(sm[i], blurred), travel[i])
        root_keys = [(fr, sm[i], e, o) for i, (fr, _, e, o) in enumerate(root_keys)]

    root_j = rig.root_joint
    for fr, v, ease, osh in root_keys:
        kk = keymap.get((root_j, fr))
        if kk is not None:
            kk.pos = v
        else:
            prog.fk_keys.append(
                FKKey(joint=root_j, frame=fr, quat=None, ease=ease, overshoot=osh, pos=v)
            )  # type: ignore[arg-type]
    prog.fk_keys.sort(key=lambda kk: (kk.joint, kk.frame))

    # ---- IK tasks
    arc_bias = float(style.get("arc_bias", 0.0))
    for d in plan.ik:
        chain = rig.chain_for_effector(d.effector)
        f0, f1 = beat_frames[d.from_beat], beat_frames[d.to_beat]
        if f1 <= f0:
            prog.warnings.append(
                f"ik on '{d.effector}': from_beat '{d.from_beat}' is not before "
                f"to_beat '{d.to_beat}'; skipped."
            )
            continue
        target = K.vadd(rig.anchor(d.anchor), tuple(d.offset))
        bow = d.bow if d.bow > 1e-4 else (arc_bias if d.shape != "straight" else 0.0)
        to_b = plan.beat(d.to_beat)
        prog.ik_tasks.append(
            IKTask(
                chain=chain,
                start=f0,
                end=f1,
                target=target,
                shape=d.shape,
                bow=bow,
                ease=_role_ease(to_b, style),
                overshoot=overshoot,
                keep_orientation=d.keep_orientation,
            )
        )

    last_frame = max([m["end"] for m in beat_meta.values()] + [k.frame for k in prog.fk_keys] + [1])
    # ---- foot locks
    for fl in plan.foot_locks:
        chain = "leg_l" if fl.foot == "left" else "leg_r"
        if chain not in rig.chains:
            raise ValueError(f"foot lock requires measured chain {chain}")
        f0 = beat_meta[fl.from_beat]["start"]
        f1 = beat_meta[fl.to_beat]["end"]
        if f1 < f0:
            raise ValueError("foot lock has a reversed interval")
        from dataclasses import asdict
        options = {k: v for k, v in asdict(fl).items() if k not in ("foot", "from_beat", "to_beat", "fade_placement")}
        if fl.fade_placement == 'outside':
            # Preserve the complete named plant window. Quantize outward, then
            # use those actual durations so acquisition ends exactly at f0 and
            # release starts exactly at f1, including fractional second requests.
            if max(fl.fade_in,fl.fade_out)>(last_frame+1)/fps:
                raise ValueError('Outside foot fades need available animation before/after the named plant window')
            lead=max(1,math.ceil(fl.fade_in*fps-1e-9)) if fl.fade_in else 0
            tail=max(1,math.ceil(fl.fade_out*fps-1e-9)) if fl.fade_out else 0
            if f0-lead<0 or f1+tail>last_frame:
                raise ValueError('Outside foot fades need available animation before/after the named plant window')
            options['fade_in']=lead/fps;options['fade_out']=tail/fps
            f0-=lead;f1+=tail
        prog.locks.append(LockTask(chain=chain, start=f0, end=f1, **options))
    plant_locks = _plant_body_feet(plan, rig, prog, beat_meta, foot_track)
    from .stepping import add_steps
    add_steps(plan, rig, prog, beat_meta, foot_track, plant_locks, bodies)

    # ---- markers (+ guaranteed Start/End added at export)
    prog.frames = last_frame + 1
    if gameplay_segs or plan.gameplay_root_keys:
        gameplay_curve=Curve([(k["time"]*fps,tuple(k["position"]),"linear",0) for k in plan.gameplay_root_keys])
        for fr in range(prog.frames):
            total = gameplay_curve.sample(fr)
            for f0, f1, vec, env in gameplay_segs:
                if fr > f0:
                    total = K.vadd(total, K.vscale(vec, env(fr)))
            prog.gameplay_root.append((fr, total))
    prog.objects = plan.objects
    for c in plan.constraints:
        resolved = dict(c)
        resolved["start"] = beat_meta[c["from_beat"]]["frame"]
        resolved["end"] = beat_meta[c["to_beat"]]["end"]
        if resolved["end"] < resolved["start"]:
            raise ValueError(f"constraint {c.get('id')}: reversed interval")
        prog.constraints.append(resolved)
    from .constraints import validate_constraints
    validate_constraints(rig, prog.objects, prog.constraints)
    if prog.frames > int(__import__("os").environ.get("ANIMMCP_MAX_FRAMES", "144000")):
        raise ValueError(
            "Plan exceeds ANIMMCP_MAX_FRAMES resource budget; split into shots or increase it"
        )
    for m in plan.markers:
        fr = beat_frames[m.at_beat] + int(round(m.offset * fps))
        prog.markers.append(
            ResolvedMarker(frame=max(0, min(prog.frames - 1, fr)), name=m.name, value=m.value)
        )
        if m.name == "Hit":
            eff = beat_meta[m.at_beat].get("effector") or _struck_with(plan, rig, beat_meta, snapshots, m.at_beat)
            if eff:
                prog.hits.append(
                    {
                        "frame": prog.markers[-1].frame,
                        "effector": eff,
                        "index": m.value or "1",
                        "beat": m.at_beat,
                        # no effector on the pose: the limb that drove furthest into it (say which with effector)
                        **({"inferred": True} if beat_meta[m.at_beat].get("inferred_effector") else {}),
                    }
                )
    prog.markers.sort(key=lambda mm: mm.frame)
    for job in channel_jobs:  # the limb a Hit names lands on the Hit frame; the others lead or lag it
        if job["kind"] != "offset":
            continue
        strikes = [(h["effector"], f"the Hit at frame {h['frame']}") for h in prog.hits if h["beat"] == job["beat"]]
        if beat_meta[job["beat"]].get("effector"):
            strikes.append((beat_meta[job["beat"]]["effector"], f"pose '{job['beat']}' (its effector)"))
        for limb, what in strikes:
            if limb in job["controls"]:
                raise ValueError(
                    f"beat '{job['beat']}': {limb} is the striking limb of {what}, so it stays on the pose's "
                    f"frame and cannot take offset_frames; offset the other controls (the hips leading, the head "
                    f"settling late) instead")
    prog._refuse = refuse
    _route_limbs(plan, rig, prog, beat_meta, snapshots, bodies)
    del prog._refuse

    # These holds were already baked into a source clip. Keep their gameplay
    # annotations without expanding or vibrating the sampled performance again.
    for span in plan.baked_hit_pauses:
        start, end = f(span["start"]), f(span["end"])
        if end >= prog.frames:
            raise ValueError("A baked hit pause extends beyond the animation samples")
        if (start, end) not in prog.pauses:
            prog.pauses.append((start, end))
    prog.pauses.sort()

    if plan.loop and plan.beats:
        first_pose = plan.beats[0].pose
        last_pose = plan.beats[-1].pose
        if first_pose != last_pose:
            prog.warnings.append(
                f"loop=true but first pose '{first_pose}' != last pose "
                f"'{last_pose}'; inspect the actual baked loop seam, including any authored joint overrides."
            )
        elif seam_start is not None:
            # Same (or no) library pose: compare the resolved key poses instead.
            angle, joint = max(((K.q_angle_deg(seam_start[0][j], pose_state[j]), j) for j in rig.order),
                               default=(0.0, ""))
            drift = K.vdist(seam_start[1], held_root)
            if angle > 0.5 or drift > 0.01:
                prog.warnings.append(
                    f"loop=true but the last pose differs from the first ({joint} {angle:.1f} deg, root "
                    f"{drift:.2f} studs); end the loop on a copy of the first pose so the cycle closes")
    from .pose_layers import compile_pose_layers
    prog.pose_layers = compile_pose_layers(plan, prog, lib)
    prog.polish = {} if "polish" in refuse else dict(plan.polish)
    # ---- game context: the root game code drives, pins and derived span tags (scene_context.py)
    from .span_tags import merge, resolve_span_tags
    derived = {}
    if plan.context:
        from .scene_context import resolve_context
        prog.context = resolve_context(plan.context, fps, prog.frames)
        derived = prog.context.pop("tags")
    prog.tags = merge(resolve_span_tags(plan.span_tags, beat_meta, fps, prog.frames), derived)
    if plan.world_plants:
        from .world_feet import resolve_world_plants
        prog.world_plants = resolve_world_plants(plan.world_plants, beat_meta, prog)
    if warps:
        _warp_channels(prog, warps, rig, fps, beat_meta)
    if plan.steps:
        from .channels import resolve_steps
        prog.stepped = resolve_steps(plan, beat_meta, fps, prog.frames)
    prog.channel_keys = _channel_rows(plan, bodies, beat_meta, channel_jobs, style, warps)
    return prog


def _warp(anchors, end_slope=1.0):
    """A monotone time map new frame -> old frame through (new, old) anchors (a cubic Hermite with the
    Fritsch-Carlson bound), slope 1 at both ends so the channel leaves and rejoins its curve at its own speed."""
    xs, ys = [a[0] for a in anchors], [a[1] for a in anchors]
    secants = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(len(xs) - 1)]
    tangents = [min(end_slope, 3 * secants[0])]
    for i in range(1, len(xs) - 1):
        a, b = secants[i - 1], secants[i]
        tangents.append(0.0 if a * b <= 0 else min(3 * min(a, b), 2 * a * b / (a + b)))
    tangents.append(min(end_slope, 3 * secants[-1]))

    def w(x):
        if x >= xs[-1] or x <= xs[0]:
            return x
        i = max(0, min(len(xs) - 2, bisect_right(xs, x) - 1))
        h = xs[i + 1] - xs[i]
        u = (x - xs[i]) / h
        h00, h10 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u
        h01, h11 = -2 * u ** 3 + 3 * u ** 2, u ** 3 - u ** 2
        return h00 * ys[i] + h10 * h * tangents[i] + h01 * ys[i + 1] + h11 * h * tangents[i + 1]
    return w


def _warp_anchors(p0, n0, new, kf, ef):
    """(new, old) anchors: the pose arrives on its new frame; a pose that holds still releases on its own frame
    (identity after it), and a channel arriving after the hold has ended reaches the pose late, its hold squeezed."""
    if ef > kf and new < ef:
        return [(p0, p0), (new, kf), (ef, ef)]
    return [(p0, p0), (new, kf), (n0, n0)]


def _warp_channels(prog, warps, rig, fps, beat_meta) -> None:
    """offset_keeps "pose": the channel's own curve between its neighbouring keys is retimed so the beat's
    pose arrives offset_frames earlier or later (holding until the pose's own hold ends); values and the
    curve outside that span are exactly as they were, and no other channel changes."""
    from .curves import Curve

    pauses = sorted(prog.pauses)
    by_frame = {}
    for bid, m in beat_meta.items():
        by_frame.setdefault(m["frame"], bid)

    def out_frame(src_seconds, offset):
        fr = int(round(src_seconds * fps)) + offset
        for pa, pb in pauses:
            if fr > pa:
                fr += pb - pa
        return fr

    root_joint = rig.root_joint
    # A channel is retimed between the neighbouring poses (their key and hold frames); keys the solver added
    # inside that span (R6 stance slides, auto-steps) are carried along with the curve.
    pose_frames = sorted({m["frame"] for m in beat_meta.values()} | {m["end"] for m in beat_meta.values()})
    for wp in warps:
        kf, ef = wp["kf"], wp["ef"]
        new = out_frame(wp["src"], wp["offset"])
        wp["frame"] = new
        for j in sorted(wp["joints"]):
            keys = sorted((k for k in prog.fk_keys if k.joint == j and k.quat is not None), key=lambda k: k.frame)
            frames = [x for x in pose_frames if keys and keys[0].frame <= x <= keys[-1].frame]
            prev = [x for x in frames if x < kf]
            nxt = [x for x in frames if x > max(kf, ef)]
            if not prev or not nxt:
                raise ValueError(f"beat '{wp['beat']}': {wp['control']}.offset_frames {wp['offset']:+d} needs keys of "
                                 f"the {wp['control']} before and after the pose to retime between")
            p0, n0 = prev[-1], nxt[0]
            if not p0 < new < n0:
                hit = p0 if new <= p0 else n0
                raise ValueError(
                    f"beat '{wp['beat']}': {wp['control']}.offset_frames {wp['offset']:+d} puts its key at frame {new}, "
                    f"at or past the {wp['control']}'s neighbouring key at frame {hit}"
                    + (f" (beat '{by_frame[hit]}')" if hit in by_frame else "")
                    + "; an offset must stay between the channel's own keys: shorten it or move that key")
            anchors = _warp_anchors(p0, n0, new, kf, ef)
            warp = _warp(anchors)
            rows = [(k.frame, tuple(k.quat), k.ease, k.overshoot)
                    + ((tuple(k.tangent),) if k.tangent is not None else ()) for k in keys]
            curve = Curve(rows, rotation=True, loop=prog.loop)
            # Live polish is simulated on the channel before its first retime and retimed with it.
            record = prog.polish_warps.setdefault(j, dict(keys=[list(r) for r in rows], maps=[]))
            record["maps"].append([list(a) for a in anchors])
            # Sampled between the channel's own keys around the span (a0 <= p0, b0 >= n0), whose original
            # tangents are fixed: the curve before a0 and after b0 is exactly what it was.
            a0 = max([k.frame for k in keys if k.frame <= p0], default=p0)
            b0 = min([k.frame for k in keys if k.frame >= n0], default=n0)

            def w(fr, p0=p0, n0=n0, warp=warp):
                return warp(fr) if p0 < fr < n0 else fr
            out = []
            for k in prog.fk_keys:
                if k.joint == j and k.quat is not None and a0 < k.frame < b0:
                    if k.pos is not None:  # a root position sharing the key stays on its own key
                        out.append(FKKey(joint=j, frame=k.frame, quat=None, ease=k.ease, overshoot=k.overshoot,
                                         pos=k.pos))
                    continue
                if k.joint == j and k.quat is not None and k.frame in (a0, b0):
                    k.tangent = tuple(curve.tangents[curve.times.index(k.frame)])
                out.append(k)
            out += [FKKey(joint=j, frame=fr, quat=curve.sample(w(fr)), ease="linear", overshoot=0.0)
                    for fr in range(a0 + 1, b0)]
            prog.fk_keys = out
            # The channel's pinned polish (set_polish pin) belongs to its motion: retimed with it.
            for layer in prog.pose_layers:
                if layer.get("id") != "pinned_polish":
                    continue
                lkeys = sorted((k for k in layer["fk_keys"] if k["joint"] == j and k.get("quat") is not None),
                               key=lambda k: k["frame"])
                if not lkeys:
                    continue
                lcurve = Curve([(k["frame"], tuple(k["quat"]), k["ease"], k["overshoot"]) for k in lkeys],
                               rotation=True)
                for k in lkeys:
                    if p0 < k["frame"] < n0:
                        k["quat"] = lcurve.sample(w(k["frame"]))
        if wp["root"]:
            keys = sorted((k for k in prog.fk_keys if k.joint == root_joint and k.pos is not None),
                          key=lambda k: k.frame)
            frames = [x for x in pose_frames if keys and keys[0].frame <= x <= keys[-1].frame]
            prev = [x for x in frames if x < kf]
            nxt = [x for x in frames if x > max(kf, ef)]
            if prev and nxt and prev[-1] < new < nxt[0]:
                p0, n0 = prev[-1], nxt[0]
                w = _warp(_warp_anchors(p0, n0, new, kf, ef))
                rows = [(k.frame, tuple(k.pos), k.ease, k.overshoot) for k in keys]
                curve = Curve(rows, loop=prog.loop)
                prog.polish_warps.setdefault("root_position", dict(keys=[list(r) for r in rows], maps=[]))
                out = []
                for k in prog.fk_keys:
                    if k.joint == root_joint and k.pos is not None and p0 < k.frame < n0:
                        if k.quat is not None:
                            out.append(FKKey(joint=k.joint, frame=k.frame, quat=k.quat, ease=k.ease,
                                             overshoot=k.overshoot))
                        continue
                    out.append(k)
                out += [FKKey(joint=root_joint, frame=fr, quat=None, ease="linear", overshoot=0.0,
                              pos=curve.sample(w(fr))) for fr in range(p0 + 1, n0)]
                prog.fk_keys = out
    # A frame may now carry a rotation key and a position key for the root: merge them (engines read one).
    merged = {}
    for k in prog.fk_keys:
        key = (k.joint, k.frame)
        if key in merged:
            m = merged[key]
            if k.quat is not None and m.quat is None:
                m.quat, m.ease, m.overshoot, m.tangent = k.quat, k.ease, k.overshoot, k.tangent
            if k.pos is not None and m.pos is None:
                m.pos = k.pos
        else:
            merged[key] = FKKey(joint=k.joint, frame=k.frame, quat=k.quat, ease=k.ease, overshoot=k.overshoot,
                                pos=k.pos, tangent=k.tangent)
    prog.fk_keys = sorted(merged.values(), key=lambda k: (k.joint, k.frame))


def _channel_rows(plan, bodies, beat_meta, jobs, style, warps=()) -> list[dict[str, Any]]:
    """The dope sheet's rows: every key of every channel, with where it came from."""
    from .body_pose import channel_timing, without_timing
    from .channels import CONTROLS, keying_of

    rows = []
    offset_jobs = {(j["beat"], c): j for j in jobs if j["kind"] == "offset" for c in j["controls"]}
    offset_jobs.update({(w["beat"], w["control"]): w for w in warps})
    channel_jobs = {j["beat"]: j for j in jobs if j["kind"] == "channels"}
    for b in plan.beats:
        body = bodies.get(b.id) or {}
        meta = beat_meta[b.id]
        beat_ease = _role_ease(b, style)
        keying = keying_of(plan, b)
        hold = {"hold": meta["end"]} if meta["end"] > meta["frame"] else {}
        for c in CONTROLS:
            control = body.get(c)
            if control is not None:
                t = channel_timing(control)
                job = offset_jobs.get((b.id, c))
                rows.append(dict(control=c, frame=job["frame"] if job else meta["frame"], beat=b.id,
                                 source="authored", ease=t.get("ease") or beat_ease,
                                 value=without_timing({c: control})[c], **hold,
                                 **({"offset_frames": t["offset_frames"]} if t.get("offset_frames") else {})))
            elif body and keying == "pose":
                rows.append(dict(control=c, frame=meta["frame"], beat=b.id, source="held", ease=beat_ease,
                                 value="holds its previous value (a pose-keyed beat keys the whole body)", **hold))
            elif (c.endswith("_foot") and b.id in channel_jobs
                  and channel_jobs[b.id]["controls"] & {"pelvis", "spine", "feet"}):
                rows.append(dict(control=c, frame=meta["frame"], beat=b.id, source="dependent", ease=beat_ease,
                                 value="re-solved: the torso moved over the planted foot"))
        for j in (*b.joints, *b.joint_quaternions):
            rows.append(dict(control=f"joint:{j}", frame=meta["frame"], beat=b.id, source="authored",
                             ease=beat_ease, value="explicit rotation", **hold))
    rows.sort(key=lambda r: (r["frame"], r["control"]))
    return rows
