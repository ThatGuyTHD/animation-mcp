"""Clip chains: one actor's clips in play order on a scene's story clock, and the seams between them.

A seam is where the next clip takes the actor over: the incoming clip's start on the story clock
(the handoff). The outgoing clip is sampled there; if it already ended it holds its last frame.
Seams are marked 'continuous' (the motion must flow on: pose and angular velocity are checked
and flagged) or 'cut' (the discontinuity is intended, as behind a camera cut: the same numbers are
notes). An unmarked seam is checked like a continuous one.

Measured per seam: each joint's angle between the outgoing pose at the handoff and the incoming
first frame (flag above 1 deg); the change of each joint's angular velocity across the seam
(outgoing backward difference, incoming forward difference, in clip seconds; flag above 60 deg/s);
the clip root's offset (reported); how far the body's parts jump in the game world (pins and the
game root included); and, with the game's camera, whether it cuts at the handoff and how much of
the actor is in frame, so a 'cut' seam the camera does not hide is visible.

A seam is fixed (fix_layer) on one side by an override pose layer, so the plan's poses stay as
authored and the fix stays editable by id: 'blend' crossfades from the other clip's motion (its
frames past the seam, else its pose carried on by its exit velocity, easing to rest), which makes
pose and angular velocity continuous; 'copy' starts from the other clip's boundary pose and fades
back to the clip's own motion by its next key pose.
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional

from . import kinematics as K
from .scene import ClipBake, ScenePoser, sample_bake

KINDS = ("continuous", "cut")
THRESHOLDS = {"angle_deg": 1.0, "angular_velocity_deg_s": 60.0}
WORLD_EPS = 1e-5  # story seconds before the handoff: the outgoing clip still owns the actor (ownership allows 1e-6)


def seam_name(a: str, b: str) -> str:
    return f"{a}>{b}"


def validate_seams(actors: dict[str, Any], seams: Any) -> dict[str, dict[str, str]]:
    """{actor: {"A>B": kind}} for consecutive clips of each actor."""
    if seams is None:
        return {}
    if not isinstance(seams, dict):
        raise ValueError('seams is {actor: {"ClipA>ClipB": "continuous" | "cut"}}')
    out: dict[str, dict[str, str]] = {}
    for actor, marks in seams.items():
        if actor not in actors:
            raise ValueError(f"seams: unknown actor {actor!r}; actors {sorted(actors)}")
        names = [c["name"] for c in actors[actor]["clips"]]
        valid = {seam_name(a, b) for a, b in zip(names, names[1:])}
        if not isinstance(marks, dict):
            raise ValueError(f'seams.{actor} is {{"ClipA>ClipB": kind}}')
        for key, kind in marks.items():
            if key not in valid:
                raise ValueError(f"seams.{actor}: {key!r} is not a seam of {actor}'s chain; seams {sorted(valid)}")
            if kind not in KINDS:
                raise ValueError(f"seams.{actor}.{key}: kind is one of {KINDS}")
        out[actor] = dict(marks)
    return out


def seam_kinds(record: dict[str, Any], actor: str) -> dict[str, str]:
    return dict((record["actors"][actor].get("seams") or {}))


# ------------------------------------------------------------------ measuring
def _log(q: K.Quat) -> K.Vec3:
    """Rotation vector (radians) of a quaternion, shortest way round."""
    x, y, z, w = K.qnorm(q)
    if w < 0:
        x, y, z, w = -x, -y, -z, -w
    s = math.sqrt(max(0.0, 1.0 - w * w))
    if s < 1e-12:
        return (0.0, 0.0, 0.0)
    angle = 2.0 * math.atan2(s, w)
    return (x / s * angle, y / s * angle, z / s * angle)


def _exp(v: K.Vec3) -> K.Quat:
    angle = K.vlen(v)
    if angle < 1e-12:
        return K.IDENTITY
    return K.q_axis_angle(K.vscale(v, 1.0 / angle), angle)


def velocities(bake, t: float, backward: bool) -> tuple[dict[str, K.Vec3], K.Vec3]:
    """Per-joint angular velocity (rad/s, the parent's frame) and root velocity (studs/s) at clip
    time t: the step into t (backward) or out of t (forward), one frame long."""
    dt = 1.0 / bake.fps
    a_t, b_t = (t - dt, t) if backward else (t, t + dt)
    if a_t < -1e-9 or b_t > (bake.frames - 1) / bake.fps + 1e-9:
        return {j: (0.0, 0.0, 0.0) for j in bake.joints}, (0.0, 0.0, 0.0)
    pa, ra, _ = sample_bake(bake, a_t)
    pb, rb, _ = sample_bake(bake, b_t)
    return ({j: K.vscale(_log(K.qmul(pb[j], K.qconj(pa[j]))), 1.0 / dt) for j in bake.joints},
            K.vscale(K.vsub(rb, ra), 1.0 / dt))


def outgoing_time(a: ClipBake, handoff: float) -> tuple[float, bool]:
    """Clip time of the outgoing clip at the handoff, and whether it is holding its last frame."""
    t = handoff - a.start
    held = t > a.length + 1e-9
    return min(max(t, 0.0), a.length), held


def _in_frame(poser: ScenePoser, pose, r: float) -> Optional[dict[str, Any]]:
    """The game camera at real time r: its shot, whether it hard-cuts within a sample of r, and the
    share of the actor's six part centres it sees."""
    from .raycast import PinholeCamera

    if not poser.record.get("cameras"):
        return None
    cam = poser.camera
    frame, fov, shot = cam.at(r, poser.clock.events())
    camera = PinholeCamera(frame, fov, 480, 270)
    parts = [p for p in pose.rig.raw.get("parts", {}) if p in pose.rig.joints]
    seen, ys = 0, []
    for part in parts:
        pr = camera.project(pose.part_frame(part).p)
        seen += pr is not None and 0 <= pr[0] < camera.width and 0 <= pr[1] < camera.height
        cf, size = pose.part_frame(part), pose.rig.raw["parts"][part]["size"]
        for dx in (-1, 1):
            for dy in (-1, 1):
                for dz in (-1, 1):
                    corner = camera.project(cf.point((dx * size[0] / 2, dy * size[1] / 2, dz * size[2] / 2)))
                    if corner is not None:
                        ys.append(corner[1])
    tall = (min(max(ys), camera.height) - max(min(ys), 0.0)) / camera.height if ys else 0.0
    i = int(math.floor((r - cam.r[0]) * cam.fps))
    cuts = [k for k in range(max(0, i - 1), min(len(cam.r) - 1, i + 2)) if cam.is_cut(k)]
    before = cam.shot[max(0, min(len(cam.r) - 1, i))]
    after = cam.shot[max(0, min(len(cam.r) - 1, i + 1))]
    return dict(shot=before if before == after else f"{before}>{after}", cut=bool(cuts),
                in_frame=round(seen / len(parts), 3) if parts else None, screen_height=round(max(0.0, tall), 3))


def measure(poser: ScenePoser, actor: str, a: ClipBake, b: ClipBake, kind: Optional[str]) -> dict[str, Any]:
    """One seam's numbers, flags and notes."""
    handoff = b.start
    t_out, held = outgoing_time(a, handoff)
    pose_a, root_a, frame_a = sample_bake(a.bake, t_out)
    pose_b, root_b, _ = sample_bake(b.bake, 0.0)
    joints = [j for j in a.bake.joints if j in pose_b]
    angles = {j: K.q_angle_deg(pose_a[j], pose_b[j]) for j in joints}
    if held:
        v_out = {j: (0.0, 0.0, 0.0) for j in a.bake.joints}
        rv_out = (0.0, 0.0, 0.0)
    else:
        v_out, rv_out = velocities(a.bake, t_out, backward=True)
    v_in, rv_in = velocities(b.bake, 0.0, backward=False)
    jumps = {j: math.degrees(K.vlen(K.vsub(v_in[j], v_out[j]))) for j in joints}
    worst_angle = max(angles.items(), key=lambda kv: kv[1]) if angles else (None, 0.0)
    worst_jump = max(jumps.items(), key=lambda kv: kv[1]) if jumps else (None, 0.0)
    root = K.vsub(root_b, root_a)
    clock = poser.clock
    before = poser.pose(handoff - WORLD_EPS)[actor]
    after = poser.pose(handoff)[actor]
    parts = [p for p in after.rig.raw.get("parts", {}) if p in after.rig.joints]
    world = max(((K.vdist(before.part_frame(p).p, after.part_frame(p).p), p) for p in parts), default=(0.0, None))
    r = clock.real(handoff)
    row: dict[str, Any] = dict(
        seam=seam_name(a.name, b.name), kind=kind or "unmarked",
        handoff=dict(story=round(handoff, 6), real=round(r, 6), clock_speed=round(clock.speed_after(r), 4)),
        outgoing=dict(clip=a.name, revision=a.revision, clip_time=round(t_out, 6), frame=round(frame_a, 4),
                      held=held, **({"held_for": round(handoff - a.start - a.length, 6)} if held else {})),
        incoming=dict(clip=b.name, revision=b.revision, clip_time=0.0),
        pose=dict(max_deg=round(worst_angle[1], 4), joint=worst_angle[0],
                  joints={j: round(v, 4) for j, v in angles.items()}),
        angular_velocity=dict(max_jump_deg_s=round(worst_jump[1], 2), joint=worst_jump[0],
                              outgoing_deg_s={j: round(math.degrees(K.vlen(v_out[j])), 2) for j in joints},
                              incoming_deg_s={j: round(math.degrees(K.vlen(v_in[j])), 2) for j in joints},
                              jump_deg_s={j: round(v, 2) for j, v in jumps.items()}),
        root=dict(offset=[round(v, 5) for v in root], studs=round(K.vlen(root), 5),
                  velocity_jump=round(K.vdist(rv_in, rv_out), 4)),
        world=dict(max_part_studs=round(world[0], 5), part=world[1]),
    )
    camera = _in_frame(poser, after, r)
    if camera is not None:
        row["camera"] = camera
    flags, notes = [], []
    strict = (kind or "continuous") == "continuous"
    over_angle = sorted(j for j, v in angles.items() if v > THRESHOLDS["angle_deg"])
    over_jump = sorted(j for j, v in jumps.items() if v > THRESHOLDS["angular_velocity_deg_s"])
    if over_angle:
        text = (f"pose jumps {worst_angle[1]:.2f} deg at the seam ({worst_angle[0]}; "
                f"{len(over_angle)} joint{'s' if len(over_angle) > 1 else ''} over {THRESHOLDS['angle_deg']:g} deg)")
        (flags if strict else notes).append(dict(key="pose", message=text, joints=over_angle))
    if over_jump:
        text = (f"angular velocity changes by {worst_jump[1]:.0f} deg/s at the seam ({worst_jump[0]}; "
                f"{len(over_jump)} joint{'s' if len(over_jump) > 1 else ''} over {THRESHOLDS['angular_velocity_deg_s']:g} deg/s)")
        (flags if strict else notes).append(dict(key="velocity", message=text, joints=over_jump))
    if K.vlen(root) > 1e-3:
        notes.append(dict(key="root", message=f"the clip root moves {K.vlen(root):.3f} studs at the seam"))
    if held:
        notes.append(dict(key="held", message=f"{a.name} ended {handoff - a.start - a.length:.3f} s before the "
                                              f"handoff; its last frame holds until {b.name} starts"))
    if kind is None:
        looks = ("continuous" if not over_angle and not over_jump and K.vlen(root) < 1e-3 else
                 "cut" if worst_angle[1] > 10 or held else "either")
        notes.append(dict(key="unmarked", message=f"mark this seam continuous or cut (it looks {looks}: pose within "
                                                  f"{worst_angle[1]:.2f} deg)"))
    if camera is not None and kind == "cut" and not camera["cut"] and (camera["in_frame"] or 0) > 0 and over_angle:
        size = camera["screen_height"]
        notes.append(dict(key="cut_on_screen", message=(
            f"marked cut, but the game camera does not cut here: {actor} is in frame, {size:.0%} of the frame "
            f"tall, so the change is on screen" + (" (small)" if size < 0.1 else ""))))
    if camera is not None and strict and camera["cut"] and (over_angle or over_jump):
        notes.append(dict(key="camera_cut", message="the game camera cuts at the handoff, which hides most of it"))
    speed = clock.speed_after(r)
    if strict and speed < 0.3 and over_jump:
        frozen = speed < 1e-6
        if frozen:  # the motion resumes at the speed after the freeze
            speed = next((v for v in (clock.speed_after(r + k / 100) for k in range(1, 300)) if v > 1e-6), 1.0)
        notes.append(dict(key="slow_clock", message=(
            ("the clock is frozen at the handoff, then runs at " if frozen else "the clock runs at ")
            + f"{speed:.2f}x: on screen the velocity change is {worst_jump[1] * speed:.0f} deg/s")))
    row["flags"], row["notes"] = flags, notes
    return row


def chain_seams(poser: ScenePoser, actor: str) -> list[tuple[ClipBake, ClipBake]]:
    clips = poser.actors[actor].clips
    return list(zip(clips, clips[1:]))


def check(record: dict[str, Any], poser: ScenePoser, actor: Optional[str] = None) -> dict[str, Any]:
    """Every seam of every chain (or one actor's)."""
    actors = [actor] if actor else list(record["actors"])
    for name in actors:
        if name not in record["actors"]:
            raise ValueError(f"no actor {name!r}; actors {sorted(record['actors'])}")
    chains: dict[str, Any] = {}
    for name in actors:
        kinds = seam_kinds(record, name)
        seams = [measure(poser, name, a, b, kinds.get(seam_name(a.name, b.name)))
                 for a, b in chain_seams(poser, name)]
        chains[name] = dict(clips=[c.name for c in poser.actors[name].clips], seams=seams)
    flagged = sorted(f"{s['seam']}:{f['key']}" for c in chains.values() for s in c["seams"] for f in s["flags"])
    noted = sorted(f"{s['seam']}:{n['key']}" for c in chains.values() for s in c["seams"] for n in s["notes"])
    return dict(scene_id=record["scene_id"], scene_revision=record["revision"], thresholds=dict(THRESHOLDS),
                chains=chains, summary=dict(flagged=flagged, noted=noted), revisions=poser.provenance())


def compact(report: dict[str, Any]) -> dict[str, Any]:
    """The decision-relevant part of a check (per-joint tables stay in the report file)."""
    out = {k: v for k, v in report.items() if k != "chains"}
    out["chains"] = {}
    for actor, chain in report["chains"].items():
        rows = []
        for s in chain["seams"]:
            rows.append(dict(seam=s["seam"], kind=s["kind"], handoff=s["handoff"],
                             outgoing={k: s["outgoing"][k] for k in ("clip", "revision", "clip_time", "held")},
                             pose_deg=[s["pose"]["max_deg"], s["pose"]["joint"]],
                             velocity_jump_deg_s=[s["angular_velocity"]["max_jump_deg_s"], s["angular_velocity"]["joint"]],
                             root_offset_studs=s["root"]["studs"], world_jump_studs=s["world"]["max_part_studs"],
                             **({"camera": s["camera"]} if "camera" in s else {}),
                             flags=[f["message"] for f in s["flags"]], notes=[n["message"] for n in s["notes"]]))
        out["chains"][actor] = dict(clips=chain["clips"], seams=rows)
    return out


# ------------------------------------------------------------------ fixing a seam
POLISH_FADE = 0.15  # seconds over which secondary motion (polish) returns after a seam fix


def _settle(u: float) -> float:
    """Share of a pose offset left at u (0 at the seam, 1 at the end of the fix): 1 to 0 with zero
    slope and curvature at both ends."""
    u = min(max(u, 0.0), 1.0)
    return 1.0 - u * u * u * (10.0 - 15.0 * u + 6.0 * u * u)


def _carry(u: float) -> float:
    """Distance (in units of span x velocity) a velocity offset carries the pose at u: slope 1 and
    no acceleration at the seam, so the first frame moves on as the other clip did; back to zero
    offset, velocity and acceleration at the end."""
    u = min(max(u, 0.0), 1.0)
    return u - 6.0 * u ** 3 + 8.0 * u ** 4 - 3.0 * u ** 5


def fix_layer(own: ClipBake, other: ClipBake, side: str, mode: str, duration: Optional[float], root: bool,
              key_times: list[float], handoff: float) -> dict[str, Any]:
    """An override pose layer on `own` (the clip playing `side` of the seam) that makes it continuous
    by inertialization: this clip keeps its own motion plus an offset that starts as the difference
    from the other clip at the seam and settles to nothing over the span. 'blend' matches pose and
    angular velocity (the offset's velocity starts as the velocity difference: the other clip's
    momentum carries on and settles, as follow-through); 'copy' matches the pose only, settling by
    this clip's next key pose (previous, on the outgoing side) unless `duration` is given.
    An outgoing clip that ends before the handoff holds still there, so only its pose is matched.
    Secondary motion (polish) is quiet under the fix and fades back over POLISH_FADE seconds.
    key_times: the reached times of `own`'s key poses (clip seconds)."""
    if side not in ("incoming", "outgoing"):
        raise ValueError("side is 'incoming' or 'outgoing'")
    if mode not in ("blend", "copy"):
        raise ValueError("mode is 'blend' or 'copy'")
    if duration is not None and not (isinstance(duration, (int, float)) and 0 < duration <= 5):
        raise ValueError("duration is seconds, 0..5")
    fps = own.bake.fps
    joints = [j for j in own.bake.joints if j in other.bake.joints]
    zero = {j: (0.0, 0.0, 0.0) for j in joints}
    if side == "incoming":
        seam = 0.0
        t_other, held = outgoing_time(other, handoff)
        later = [t for t in key_times if t > seam + 0.5 / fps]
        span = duration if duration is not None else (
            (later[0] - seam if later else 0.25) if mode == "copy" else 0.25)
        span = min(max(float(span), 1.0 / fps), own.length)
        fade = min(POLISH_FADE, max(0.0, own.length - span))
        other_pose, other_root, _ = sample_bake(other.bake, t_other)
        own_pose, own_root, _ = sample_bake(own.bake, seam)
        if mode == "blend" and not held:
            w_other, v_other = velocities(other.bake, t_other, backward=True)
        else:
            w_other, v_other = zero, (0.0, 0.0, 0.0)
        w_own, v_own = velocities(own.bake, seam, backward=False)
        direction = 1.0
        first, last = seam, seam + span + fade
    else:
        seam, held = outgoing_time(own, handoff)
        earlier = [t for t in key_times if t < seam - 0.5 / fps]
        span = duration if duration is not None else (
            (seam - earlier[-1] if earlier else 0.25) if mode == "copy" else 0.25)
        span = min(max(float(span), 1.0 / fps), seam)
        if span <= 0:
            raise ValueError(f"{own.name} has no frames before the seam to settle over")
        fade = min(POLISH_FADE, max(0.0, seam - span))
        other_pose, other_root, _ = sample_bake(other.bake, 0.0)
        own_pose, own_root, _ = sample_bake(own.bake, seam)
        if mode == "blend" and not held:
            w_other, v_other = velocities(other.bake, 0.0, backward=False)
            w_own, v_own = velocities(own.bake, seam, backward=True)
        else:  # a held outgoing clip stands still at the handoff: match its pose only
            w_other, v_other, w_own, v_own = zero, (0.0, 0.0, 0.0), zero, (0.0, 0.0, 0.0)
        direction = -1.0
        first, last = seam - span - fade, seam
    offset = {j: _log(K.qmul(other_pose[j], K.qconj(own_pose[j]))) for j in joints}  # in the parent's frame
    spin = {j: K.vsub(w_other[j], w_own[j]) if mode == "blend" else (0.0, 0.0, 0.0) for j in joints}
    shift = K.vsub(other_root, own_root)
    drift = K.vsub(v_other, v_own) if mode == "blend" else (0.0, 0.0, 0.0)

    def target(t: float):
        u = abs(t - seam) / span
        keep, carry = _settle(u), direction * span * _carry(u)
        pose, rp, _ = sample_bake(own.bake, t)
        moved = {j: K.qnorm(K.qmul(_exp(K.vadd(K.vscale(offset[j], keep), K.vscale(spin[j], carry))), pose[j]))
                 for j in joints}
        return moved, K.vadd(rp, K.vadd(K.vscale(shift, keep), K.vscale(drift, carry)))

    keys = []
    for f in range(max(0, int(math.floor(first * fps + 1e-9))), min(own.bake.frames - 1, int(math.ceil(last * fps - 1e-9))) + 1):
        t = f / fps
        pose, rp = target(t)
        key: dict[str, Any] = dict(time=round(t, 6), joint_quaternions={j: [round(v, 8) for v in pose[j]] for j in joints})
        if root:
            key["root_offset"] = [round(v, 6) for v in rp]
        keys.append(key)
    if side == "incoming":
        weights = [dict(time=round(seam, 6), weight=1.0, ease="linear"),
                   dict(time=round(seam + span, 6), weight=1.0, ease="linear")]
        if fade > 0:
            weights.append(dict(time=round(seam + span + fade, 6), weight=0.0, ease="cubic_in_out"))
    else:
        weights = ([dict(time=round(first, 6), weight=0.0, ease="linear")] if fade > 0 else []) + [
            dict(time=round(seam - span, 6), weight=1.0, ease="cubic_in_out" if fade > 0 else "linear"),
            dict(time=round(seam, 6), weight=1.0, ease="linear")]
        weights = [w for i, w in enumerate(weights) if i == 0 or w["time"] > weights[i - 1]["time"]]
    layer = dict(id=f"seam:{seam_name(*((other.name, own.name) if side == 'incoming' else (own.name, other.name)))}",
                 mode="override", keys=keys, weight_keys=weights, quiet_polish=True)
    peak = 0.0
    for f in range(len(keys)):
        u = abs(keys[f]["time"] - seam) / span
        if u <= 1.0:
            peak = max(peak, max(math.degrees(K.vlen(K.vadd(K.vscale(offset[j], _settle(u)),
                                                            K.vscale(spin[j], span * _carry(u))))) for j in joints))
    return dict(layer=layer, side=side, mode=mode, span=[round(min(seam, seam + direction * span), 6),
                                                         round(max(seam, seam + direction * span), 6)],
                matched="pose" if mode == "copy" or held else "pose and angular velocity",
                peak_offset_deg=round(peak, 2))


# ------------------------------------------------------------------ the chain preview
EDGES = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]


def _draw_box_edges(image, pose, camera, color=(90, 220, 255)) -> None:
    """The pose's part boxes as projected edges over an image (no depth test: an outline)."""
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    for part, info in pose.rig.raw.get("parts", {}).items():
        if part not in pose.rig.joints:
            continue
        cf, (sx, sy, sz) = pose.part_frame(part), info["size"]
        corners = [camera.project(cf.point((dx * sx / 2, dy * sy / 2, dz * sz / 2)))
                   for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)]
        for i, j in EDGES:
            if corners[i] is not None and corners[j] is not None:
                draw.line([corners[i][:2], corners[j][:2]], fill=color, width=2)


def _follow_offset(pose, view: str = "three_quarter", distance: float = 10.0) -> K.Vec3:
    """Where the preview camera sits relative to the actor's torso: a fixed direction taken from
    the actor's game root at the handoff (three-quarter front, front or side), a little above."""
    look = pose.root.look
    flat = K.vnorm((look[0], 0.0, look[2])) if math.hypot(look[0], look[2]) > 1e-6 else (0.0, 0.0, -1.0)
    angle = math.radians({"three_quarter": 35.0, "front": 0.0, "side": 90.0}[view])
    direction = (flat[0] * math.cos(angle) - flat[2] * math.sin(angle), 0.0,
                 flat[0] * math.sin(angle) + flat[2] * math.cos(angle))
    return K.vadd(K.vscale(direction, distance), (0.0, distance * 0.25, 0.0))


def render_chain(record: dict[str, Any], poser: ScenePoser, actor: str, out_dir, *, around: float = 0.3,
                 frames: int = 6, view: str = "three_quarter", width: int = 320, height: int = 320,
                 label: str = "chain") -> dict[str, Any]:
    """Per seam: frames across the handoff on the real clock (the actor framed by a camera that keeps
    its direction and follows the actor's root, so the body's own continuity reads), an overlay of
    the outgoing pose at the handoff against the incoming first frame, and a strip of the body's
    fastest joint speed across the seam."""
    from PIL import Image, ImageDraw

    from .game_context import CF
    from .raycast import PinholeCamera
    from .shot_render import _font, _with_bands, contact_sheet, render_frame

    fov = 40.0

    if actor not in poser.actors:
        raise ValueError(f"no actor {actor!r}; actors {sorted(poser.actors)}")
    if not 2 <= frames <= 12:
        raise ValueError("frames is 2..12 per seam")
    if not 0.02 <= around <= 2.0:
        raise ValueError("around is 0.02..2 real seconds each side of the handoff")
    out_dir.mkdir(parents=True, exist_ok=True)
    clock = poser.clock
    kinds = seam_kinds(record, actor)
    rows, info = [], []
    for a, b in chain_seams(poser, actor):
        handoff = b.start
        r_h = clock.real(handoff)
        offset = _follow_offset(poser.pose(handoff)[actor], view)
        times = [r_h + around * (k / (frames // 2)) for k in range(-(frames // 2), frames - frames // 2)]
        panels, panel_info = [], []
        for r in times:
            s = clock.story(r)
            poses = poser.pose(s)
            centre = poses[actor].part_frame("Torso").p
            cam = PinholeCamera(CF.look_at(K.vadd(centre, offset), centre), fov, width, height)
            p = poses[actor]
            labels = [f"r {r:.3f}  s {s:.4f}  {clock.speed_after(r):.2f}x",
                      f"{p.clip} f{p.frame:.2f}" + ("  (held)" if p.clip == a.name and s - a.start > a.length + 1e-9 else "")]
            image, _, _ = render_frame({actor: p}, cam, floor_y=poser.floor_y, contacts=[], held=False,
                                       label_lines=labels, checks=False)
            panels.append(image)
            panel_info.append(dict(r=round(r, 4), s=round(s, 5), clip=p.clip, frame=round(p.frame, 3)))
        # the seam itself: the incoming first frame, solid, with the outgoing pose at the handoff drawn
        # over it as box edges (matching poses: edges on edges; a jump: an offset outline)
        before, after = poser.pose(handoff - WORLD_EPS)[actor], poser.pose(handoff)[actor]
        centre = after.part_frame("Torso").p
        cam = PinholeCamera(CF.look_at(K.vadd(centre, offset), centre), fov, width, height)
        overlay, _, _ = render_frame({actor: after}, cam, floor_y=poser.floor_y, contacts=[], held=False,
                                     label_lines=[], checks=False, annotate=False)
        _draw_box_edges(overlay, before, cam)
        overlay = _with_bands(overlay, [f"seam {a.name}>{b.name} ({kinds.get(seam_name(a.name, b.name), 'unmarked')})",
                                        f"solid: {b.name} f0; outline: {a.name} at the handoff"], [])
        panels.append(overlay)
        row = contact_sheet(panels, columns=len(panels))
        # the strip: the actor's fastest joint (deg/s of story time) across the seam
        strip_h = 70
        sample_s = [clock.story(r_h - around + 2 * around * i / 119) for i in range(120)]
        speeds = []
        for s0, s1 in zip(sample_s, sample_s[1:]):
            if s1 - s0 < 1e-6:
                speeds.append(0.0)
                continue
            pa, pb = poser.pose(s0)[actor], poser.pose(s1)[actor]
            speeds.append(max(K.q_angle_deg(pa.rot[j], pb.rot[j]) for j in pa.rot) / (s1 - s0))
        strip = Image.new("RGB", (row.size[0], strip_h), (16, 16, 22))
        draw = ImageDraw.Draw(strip)
        top = max(speeds + [THRESHOLDS["angular_velocity_deg_s"] * 2])
        xs = [int(i * (row.size[0] - 1) / (len(speeds) - 1)) for i in range(len(speeds))]
        ys = [strip_h - 4 - int((strip_h - 16) * min(v, top) / top) for v in speeds]
        draw.line(list(zip(xs, ys)), fill=(240, 190, 90), width=2)
        seam_x = row.size[0] // 2
        draw.line([(seam_x, 0), (seam_x, strip_h)], fill=(230, 90, 90), width=1)
        draw.text((6, 2), f"fastest joint, deg/s of story time (peak {max(speeds):.0f}); red: the handoff",
                  font=_font(11), fill=(200, 200, 210))
        combined = Image.new("RGB", (row.size[0], row.size[1] + strip_h), (0, 0, 0))
        combined.paste(row, (0, 0))
        combined.paste(strip, (0, row.size[1]))
        rows.append(combined)
        info.append(dict(seam=seam_name(a.name, b.name), handoff=dict(story=handoff, real=round(r_h, 4)),
                         frames=panel_info, peak_joint_speed_deg_s=round(max(speeds), 1)))
    if not rows:
        raise ValueError(f"{actor} plays one clip: no seams")
    sheet = contact_sheet(rows, columns=1)
    path = out_dir / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', label)}_{actor}_seams.png"
    sheet.save(path)
    return dict(sheet=str(path), seams=info)
