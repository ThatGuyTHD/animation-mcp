"""Checks that use a session's game context: feet and ground on the game's floor, and the
held frames of slow-motion windows through the game's cameras.

Without a context nothing here applies. With one, a clip is measured the way the game shows it:
the HumanoidRootPart game code drives (pins re-derived from the solved pose) places every part
in world space, so a foot that holds still in the clip but slides as the game turns the root is
caught, and a body the game holds in the air is not mistaken for one sinking into its own floor.
"""

from __future__ import annotations

import math
import time
from typing import Any, Optional

from . import kinematics as K
from .span_tags import GROUNDLESS, frames_with

GROUNDED = 0.1  # a foot whose lowest point is within this of the floor touches it
SLIDE_WARN = 0.6  # studs/s of horizontal travel while touching the floor


class WorldView:
    """Canonical points of a solved clip in game world space."""

    def __init__(self, roots, hrp_offset, floor_y: float):
        self.roots = roots
        self.hrp = tuple(hrp_offset)
        self.floor = float(floor_y)

    def point(self, f: int, canonical: K.Vec3) -> K.Vec3:
        return self.roots[f].point(K.vsub(canonical, self.hrp))


def world_view(prog, rig, bake) -> Optional[WorldView]:
    """The world view of a bake with a scene context (cached on the bake), or None."""
    if not prog.context or not prog.context.get("root_world"):
        return None
    cached = getattr(bake, "_world_view", None)
    if cached is not None and len(cached.roots) == bake.frames:
        return cached
    from .scene_context import bake_world_roots

    view = WorldView(bake_world_roots(prog, rig, bake), prog.context.get("hrp_offset") or (0, 3, 0),
                     prog.context.get("floor_y", 0.0))
    object.__setattr__(bake, "_world_view", view)
    return view


def _world_rotations(rig, bake) -> list[dict[str, K.Quat]]:
    out = []
    for f in range(bake.frames):
        rot = {}
        for j in rig.order:
            par = rig.parent(j)
            q = bake.local_quats[j][f]
            rot[j] = K.qmul(rot[par], q) if par else q
        out.append(rot)
    return out


def foot_patches(rig, bake, world_rot=None) -> dict[str, list[K.Vec3]]:
    """Per foot, the canonical centre of its lowest contact patch each frame (where a foot meets
    the floor; a tilted rigid R6 leg touches with a corner, not its centre tip)."""
    from .body_pose import anatomy

    world_rot = world_rot or _world_rotations(rig, bake)
    parts = rig.raw.get("parts", {})
    out = {}
    for key, limb in anatomy(rig).limbs.items():
        if limb.kind != "leg":
            continue
        joint = limb.joints[0] if limb.rigid else limb.effector
        part = parts.get(joint)
        if not part:
            continue
        rest = part.get("rest_cframe")
        rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
        offset = K.vsub(tuple(part["center"]), rig.pivot(joint))
        sx, sy, sz = part["size"]
        corners = [(dx * sx / 2, dy * sy / 2, dz * sz / 2) for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)]
        rows = []
        for f in range(bake.frames):
            q = world_rot[f][joint]
            centre = K.vadd(bake.world_pos[joint][f], K.qrot(q, offset))
            qq = K.qmul(q, rest_q)
            points = [K.vadd(centre, K.qrot(qq, c)) for c in corners]
            low = min(p[1] for p in points)
            patch = [p for p in points if p[1] < low + 0.03]
            rows.append(K.vscale(tuple(map(sum, zip(*patch))), 1.0 / len(patch)))
        out[key] = rows
    return out


def _ranges(frames: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for f in sorted(frames):
        if out and f - out[-1][1] <= 1:
            out[-1][1] = f
        else:
            out.append([f, f])
    return out


def foot_tracks(rig, bake, view: WorldView) -> dict[str, tuple[list[K.Vec3], list[float]]]:
    """Per foot, in world space: the foot's tip (the bottom centre of a rigid R6 leg, its planted
    point) and the height of its lowest corner (whether it touches the floor)."""
    from .body_pose import anatomy
    from .review_render import trail_landmarks
    from .world_feet import lowest_corner

    trails = trail_landmarks(rig, bake)
    world_rot = _world_rotations(rig, bake)
    out = {}
    for key, limb in anatomy(rig).limbs.items():
        if limb.kind != "leg" or key not in trails:
            continue
        joint = limb.joints[0] if limb.rigid else limb.effector
        tips, lows = [], []
        for f in range(bake.frames):
            tips.append(view.point(f, bake.world_pos[trails[key]][f]))
            pos = {joint: bake.world_pos[joint][f]}
            low = lowest_corner(rig, joint, pos, world_rot[f]) if rig.raw.get("parts", {}).get(joint) else                 bake.world_pos[trails[key]][f]
            lows.append(view.point(f, low)[1])
        out[key] = (tips, lows)
    return out


def world_steps(bake, key: str) -> list[tuple[int, int]]:
    """Frame spans where world planting steps this foot (the leg swings out, lifting it)."""
    foot = key.split("_")[0]
    return [tuple(s) for d in bake.diagnostics if d.get("kind") == "world_plant" and d.get("foot") == foot
            for s in d.get("steps", [])]


def world_shuffles(bake, key: str) -> list[tuple[int, int]]:
    """Frame spans where world planting shuffles this foot: a step too short for a rigid leg to
    lift slides it along the floor by design (the plant reports how far, shuffle_travel)."""
    foot = key.split("_")[0]
    return [tuple(s) for d in bake.diagnostics if d.get("kind") == "world_plant" and d.get("foot") == foot
            for s in d.get("shuffles", [])]


def world_foot_slide(prog, rig, bake, view: WorldView) -> dict[str, dict[str, Any]]:
    """Per foot: how far its planted point slides on the game's floor while it touches it. A
    step's foot (a declared one, or a world plant's) is skipped only while it is actually up, so a
    step that stays on the floor counts as the slide it is; a world plant's shuffles (which the
    plant reports) are skipped."""
    paused = {f for a, b in prog.pauses for f in range(a, b + 1)}
    out = {}
    for key, (tips, lows) in foot_tracks(rig, bake, view).items():
        swings, steps = prog.swings(key), world_steps(bake, key)
        shuffling = {f for a, b in world_shuffles(bake, key) for f in range(a + 1, b + 1)}
        sliding, worst, distance = [], 0.0, 0.0
        for f in range(1, bake.frames):
            if f in paused or f in shuffling:
                continue
            if max(lows[f], lows[f - 1]) > view.floor + 0.02 and any(a < f <= b for a, b in [*swings, *steps]):
                continue
            touching = max(lows[f], lows[f - 1]) < view.floor + GROUNDED
            step = math.hypot(tips[f][0] - tips[f - 1][0], tips[f][2] - tips[f - 1][2])
            if touching and step * bake.fps > SLIDE_WARN:
                sliding.append(f)
                worst = max(worst, step * bake.fps)
                distance += step
        out[key] = dict(max_speed=round(worst, 3), distance=round(distance, 3), frames=_ranges(sliding)[:8],
                        lowest=round(min(lows) - view.floor, 3))
    return out


def world_ground_clearance(rig, bake, view: WorldView) -> tuple[float, int]:
    """Lowest point of every measured part box relative to the game's floor, and its frame."""
    parts = rig.raw.get("parts", {})
    lowest, lowest_frame = float("inf"), 0
    world_rot = _world_rotations(rig, bake)
    for f in range(bake.frames):
        hrp_rot = view.roots[f].quat()
        for j, part in parts.items():
            if j not in world_rot[f]:
                continue
            q = world_rot[f][j]
            centre = view.point(f, K.vadd(bake.world_pos[j][f], K.qrot(q, K.vsub(tuple(part["center"]), rig.pivot(j)))))
            rest = part.get("rest_cframe")
            rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
            m = K.mat_from_quat(K.qmul(hrp_rot, K.qmul(q, rest_q)))
            bottom = centre[1] - sum(abs(m[1][i]) * part["size"][i] / 2 for i in range(3))
            if bottom < lowest:
                lowest, lowest_frame = bottom, f
    return lowest - view.floor, lowest_frame


def lock_world_slide(contact: dict[str, Any], view: WorldView) -> float:
    """How far a declared lock's planted (canonical) point travels on the game's floor."""
    anchor = tuple(contact.get("offset") or contact.get("anchor") or (0.0, 0.0, 0.0))
    first = None
    worst = 0.0
    for f in range(contact["start"], contact["end"] + 1):
        if f >= len(view.roots):
            break
        p = view.point(f, anchor)
        if first is None:
            first = p
        worst = max(worst, math.hypot(p[0] - first[0], p[2] - first[2]))
    return worst


def groundless_frames(prog) -> set[int]:
    return frames_with(prog, *GROUNDLESS)


# ------------------------------------------------------------------ held frames through the game's cameras
def game_cameras(plan, prog, rig, bake, session_id: str, revision: int, source_hash: str,
                 frames: list[int]) -> Optional[dict[int, list[tuple[str, K.Vec3]]]]:
    """Per clip frame, the game's shot camera position in the clip's character space (for pose
    reads through the shots the game actually frames). None without a context or a camera."""
    if not plan.context:
        return None
    from . import scene as SC
    from .shot_render import resolve_camera

    ctx = plan.context
    try:
        record = SC.load_scene(ctx["scene_id"], ctx["scene_revision"])
    except (OSError, KeyError, ValueError):
        return None
    if not record.get("cameras"):
        return None
    entry = next((c for c in record["actors"][ctx["actor"]]["clips"] if c["name"] == ctx["clip"]), None)
    if entry is None:
        return None
    mine = SC.ClipBake(name=entry["name"], session_id=session_id, start=float(entry["start"]), revision=revision,
                       source_hash=source_hash, engine=bake.engine, bake=bake, rig=rig, requested="this session")
    poser = SC.ScenePoser(record, clip_bakes={entry["name"]: mine})
    out: dict[int, list[tuple[str, K.Vec3]]] = {}
    for f in frames:
        s = mine.start + f / bake.fps
        try:
            r = poser.clock.real(s)
            cam, _, shot = resolve_camera(None, record, poser, r)
        except ValueError:
            continue
        actor = poser.pose(s)[ctx["actor"]]
        local = K.vadd(actor.root.point_to_object(cam.p), actor.hrp_offset)
        out[f] = [(f"game camera ({shot})" if shot else "game camera", local)]
    return out or None


HOLD_FRAMES_PER_WINDOW = 6
HOLD_BUDGET_SECONDS = 10.0


def hold_checks(plan, prog, rig, bake, session_id: str, revision: int, source_hash: str,
                width: int = 480, height: int = 270) -> Optional[dict[str, Any]]:
    """In slow_motion_hold spans, run the readability checks (render_shot's) through the game's
    cameras on at most 6 held frames per window, within 10 s, with this session's current bake
    standing in for its clip. Returns None without a context or a hold."""
    if not plan.context or not prog.tags.get("slow_motion_hold"):
        return None
    from . import readability as R
    from . import scene as SC
    from .raycast import PinholeCamera, actor_shapes, trace
    from .shot_render import held_at, resolve_camera, select_frames

    started = time.perf_counter()
    ctx = plan.context
    record = SC.load_scene(ctx["scene_id"], ctx["scene_revision"])
    actor, entry = ctx["actor"], next(c for c in record["actors"][ctx["actor"]]["clips"] if c["name"] == ctx["clip"])
    mine = SC.ClipBake(name=entry["name"], session_id=session_id, start=float(entry["start"]), revision=revision,
                       source_hash=source_hash, engine=bake.engine, bake=bake, rig=rig, requested="this session")
    poser = SC.ScenePoser(record, clip_bakes={entry["name"]: mine})
    if not record.get("cameras"):
        return dict(skipped="this scene has no game camera", windows=[])
    clock = poser.clock
    start, end = mine.start, mine.start + mine.length
    windows, flags, notes, skipped = [], [], [], []
    for name in clock.window_times:
        picks, _ = select_frames(clock, window=name, max_frames=64)
        picks = [p for p in picks if held_at(clock, p["r"]) and start - 1e-9 <= clock.story(p["r"]) <= end + 1e-9]
        if not picks:
            continue
        if len(picks) > HOLD_FRAMES_PER_WINDOW:
            step = (len(picks) - 1) / (HOLD_FRAMES_PER_WINDOW - 1)
            picks = [picks[round(i * step)] for i in range(HOLD_FRAMES_PER_WINDOW)]
        rows = []
        for pick in picks:
            if time.perf_counter() - started > HOLD_BUDGET_SECONDS:
                skipped.append(dict(window=name, r=round(pick["r"], 4), reason="over the 10 s budget"))
                continue
            r = pick["r"]
            s = clock.story(r)
            cam_frame, fov, shot = resolve_camera(None, record, poser, r)
            cam = PinholeCamera(cam_frame, fov, width, height)
            poses = poser.pose(s)
            shapes = actor_shapes(poses)
            result = R.frame_checks(poses, shapes, cam, trace(shapes, cam), poser.active_contacts(s), True)
            frame = round((s - start) * bake.fps, 2)
            row = dict(r=round(r, 4), s=round(s, 4), frame=frame, shot=shot, reason=pick["reason"],
                       flags=[f["message"] for f in result["flags"]], notes=[n["message"] for n in result["notes"]])
            contacts = [dict(id=c["id"], hand=round(c["hand"], 3), surface=round(c["surface"], 3))
                        for c in result.get("contacts", [])]
            if contacts:
                row["contacts"] = contacts
            facing = (result.get("facing") or {}).get(actor) or {}
            if "lens_deg" in facing:
                row["facing_lens_deg"] = round(facing["lens_deg"], 1)
            rows.append(row)
            for f in result["flags"]:
                flags.append(dict(window=name, frame=frame, r=round(r, 4), key=f["key"], message=f["message"]))
            for n in result["notes"]:
                notes.append(dict(window=name, frame=frame, r=round(r, 4), key=n["key"], message=n["message"]))
        windows.append(dict(window=name, frames=rows))
    out = dict(scene_id=ctx["scene_id"], scene_revision=ctx["scene_revision"], thresholds=R.THRESHOLDS_VERSION,
               windows=windows, flags=flags, notes=notes, seconds=round(time.perf_counter() - started, 2),
               evidence_kind="schematic_game_camera_checks")
    if skipped:
        out["skipped"] = skipped
    return out
