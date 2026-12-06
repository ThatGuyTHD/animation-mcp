"""Scene context in a session's plan: the game's root track, clock and partners as solve inputs.

A session whose solve uses scene context stores {scene_id, scene_revision, blob hashes, partner
revisions} in plan.context, so the context is part of its source_hash. What it stores:
  - the scene's captured root track for this actor (the HumanoidRootPart CFrames game code
    drives), by blob hash: the same blob the scene uses;
  - for each pin that holds this actor (Moonshot: the victim's head at the caster's hand), the
    target's world points on the story grid, taken from the partner clip at its revision.
At solve time the pinned root is re-derived from this session's own current pose, exactly as the
game pins at runtime: rotation from the captured track, translation so the pinned point sits on
the target. So editing this session never makes its own context stale (a session never depends on
its own revision); only the scene or a partner moving on does, and results then say so.
Refreshing is an explicit call (set_scene_context again).

Only the Torso (the clip's root joint) and the limbs ever change because of a context, never the
HumanoidRootPart, which the game drives.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, Optional

from . import kinematics as K
from .game_context import CF, Clock, Track, rotation_angle_deg

AIRBORNE_HEIGHT = 3.2  # HRP above the floor by more than this is airborne (R6 stands at 3)
MOVING_SPEED = 0.5  # studs/s of HRP travel that counts as game-driven motion
TURNING_SPEED = 15.0  # deg/s of HRP turn that counts as game-driven motion
HELD_SPEED = 0.3
_HEX32 = re.compile(r"[a-f0-9]{32}")
_HEX64 = re.compile(r"[a-f0-9]{64}")


def _overlaps(a0: float, a1: float, b0: float, b1: float) -> bool:
    return a0 < b1 - 1e-9 and b0 < a1 - 1e-9


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# ------------------------------------------------------------------ building and validating
def find_clip(record: dict[str, Any], session_id: str, actor: Optional[str] = None,
              clip: Optional[str] = None) -> tuple[str, dict[str, Any]]:
    matches = [(a, c) for a, v in record["actors"].items() for c in v["clips"]
               if c["session_id"] == session_id and actor in (None, a) and clip in (None, c["name"])]
    if not matches:
        raise ValueError("this session is not a clip of that scene; pass actor/clip that match it, "
                         "or add the session to the scene")
    if len(matches) > 1:
        raise ValueError("this session plays several clips in the scene; pass clip")
    return matches[0]


def build_context(record: dict[str, Any], session_id: str, actor: Optional[str] = None,
                  clip: Optional[str] = None) -> dict[str, Any]:
    """The context for one session's clip in a scene (stored in its plan)."""
    from . import scene as SC

    actor, entry = find_clip(record, session_id, actor, clip)
    poser = SC.ScenePoser(record)
    clock = poser.clock
    own = poser.actors[actor]
    clip_bake = next(c for c in own.clips if c.name == entry["name"])
    root = record["actors"][actor]["root"]
    fps = float(root["fps"])
    last = int(round(clock.story_end * fps))
    pins, partners = [], {}
    for pin in record.get("pins", []):
        if pin["actor"] != actor:
            continue
        spans = [[float(a), float(b)] for a, b in pin["spans"]]
        if not spans:
            continue
        i0 = max(0, int(math.floor(min(a for a, _ in spans) * fps)) - 1)
        i1 = min(last, int(math.ceil(max(b for _, b in spans) * fps)) + 1)
        points = []
        leader = poser.actors[pin["target_actor"]]
        for i in range(i0, i1 + 1):
            pose = poser.pose(i / fps)[pin["target_actor"]]
            points.append([round(v, 6) for v in pose.point(pin["target"]["joint"], pin["target"]["offset"])])
        for bake in leader.clips:
            if any(_overlaps(bake.start, bake.start + bake.length + 1e-6, a, b) for a, b in spans):
                partners[bake.name] = dict(actor=pin["target_actor"], session_id=bake.session_id,
                                           revision=bake.revision, source_hash=bake.source_hash,
                                           requested=bake.requested, reason=f"pin {pin['id']}")
        pins.append(dict(id=pin["id"], target_actor=pin["target_actor"], spans=spans,
                         point=dict(joint=pin["point"]["joint"], offset=list(pin["point"]["offset"])),
                         target=dict(blob=SC.put_blob(dict(fps=fps, i0=i0, points=points)))))
    # pins this actor anchors (its landmark holds another actor): what moving that limb would move
    anchors = [dict(id=pin["id"], joint=pin["target"]["joint"], holds=f"{pin['actor']} {pin['point']['joint']}",
                    spans=[[float(a), float(b)] for a, b in pin["spans"]])
               for pin in record.get("pins", []) if pin["target_actor"] == actor and pin["spans"]]
    return dict(scene_id=record["scene_id"], scene_revision=record["revision"], actor=actor, clip=entry["name"],
                start=float(clip_bake.start), floor_y=float(record.get("floor_y", 0.0)),
                hrp_offset=list(SC.hrp_offset(clip_bake.rig)),
                root=dict(blob=root["blob"], fps=fps, s0=float(root.get("s0", 0.0))),
                clock=dict(blob=SC.put_blob(record["clock"])), pins=pins, partners=partners,
                **({"anchors": anchors} if anchors else {}))


_SCENE_ANCHORS: dict[tuple, list[dict[str, Any]]] = {}


def scene_anchors(session_id: str, fps: float, frames: int) -> list[dict[str, Any]]:
    """For a session without a scene context: the pins of every scene that plays it as a clip in which
    its own landmark holds another actor, as clip-frame spans [{id, joint, holds, frames, scene}] (what
    turning that limb would move in that scene). Unreadable scenes are skipped."""
    from . import scene as SC

    paths = sorted(SC.scenes_dir().glob("*.json")) if SC.scenes_dir().is_dir() else []
    key = (session_id, fps, frames, tuple((p.name, p.stat().st_mtime_ns) for p in paths))
    if key in _SCENE_ANCHORS:
        return _SCENE_ANCHORS[key]
    out = []
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            uses = [(a, c) for a, v in record.get("actors", {}).items() for c in v.get("clips", [])
                    if c.get("session_id") == session_id]
            for actor, clip in uses:
                story = [float(clip["start"]) + f / fps for f in range(frames)]
                for pin in record.get("pins", []):
                    if pin.get("target_actor") != actor or not pin.get("spans"):
                        continue
                    spans = _flag_spans([any(a - 1e-9 <= s < b - 1e-9 for a, b in pin["spans"]) for s in story])
                    if spans:
                        out.append(dict(id=pin["id"], joint=pin["target"]["joint"], frames=spans,
                                        holds=f"{pin['actor']} {pin['point']['joint']}",
                                        scene=record.get("name") or record.get("scene_id")))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if len(_SCENE_ANCHORS) > 256:
        _SCENE_ANCHORS.clear()
    _SCENE_ANCHORS[key] = out
    return out


def validate_context(context: Any) -> list[str]:
    if context in (None, {}):
        return []
    if not isinstance(context, dict):
        return ["context must be an object (set it with set_scene_context)"]
    problems = []
    if not _HEX32.fullmatch(str(context.get("scene_id", ""))):
        problems.append("context.scene_id is invalid")
    if not isinstance(context.get("scene_revision"), int) or isinstance(context.get("scene_revision"), bool):
        problems.append("context.scene_revision must be a whole number")
    for key in ("root", "clock"):
        if not _HEX64.fullmatch(str((context.get(key) or {}).get("blob", ""))):
            problems.append(f"context.{key} needs a blob hash")
    for key in ("start", "floor_y"):
        if not _num(context.get(key)):
            problems.append(f"context.{key} must be a number")
    offset = context.get("hrp_offset")
    if not isinstance(offset, list) or len(offset) != 3 or not all(_num(v) for v in offset):
        problems.append("context.hrp_offset must be three numbers")
    for i, pin in enumerate(context.get("pins", [])):
        point = pin.get("point") if isinstance(pin, dict) else None
        if (not isinstance(point, dict) or not isinstance(point.get("joint"), str)
                or not isinstance(point.get("offset"), list) or len(point["offset"]) != 3
                or not _HEX64.fullmatch(str((pin.get("target") or {}).get("blob", "")))
                or not isinstance(pin.get("spans"), list)
                or not all(isinstance(s, list) and len(s) == 2 and all(_num(v) for v in s) for s in pin["spans"])):
            problems.append(f"context.pins[{i}] needs point {{joint, offset}}, spans and a target blob")
    return problems


# ------------------------------------------------------------------ resolving per clip frame
def _flag_spans(flags: list[bool]) -> list[list[int]]:
    """Inclusive frame spans where flags are true."""
    out: list[list[int]] = []
    for f, on in enumerate(flags):
        if on and out and out[-1][1] == f - 1:
            out[-1][1] = f
        elif on:
            out.append([f, f])
    return out


def resolve_context(context: dict[str, Any], fps: int, frames: int) -> dict[str, Any]:
    """Per clip frame: the captured world root, the pin targets (None where no pin holds the body),
    and the span tags the context implies."""
    from . import scene as SC

    root = context["root"]
    track = Track.from_components(SC.get_blob(root["blob"]), root["fps"], root.get("s0", 0.0))
    clock = Clock(SC.get_blob(context["clock"]["blob"]))
    start, floor = float(context["start"]), float(context.get("floor_y", 0.0))
    story = [start + f / fps for f in range(frames)]
    world = [track.at(s) for s in story]
    pins = []
    held = [False] * frames
    for pin in context.get("pins", []):
        data = SC.get_blob(pin["target"]["blob"])
        rate, i0, points = float(data["fps"]), int(data["i0"]), data["points"]
        targets: list[Optional[list[float]]] = []
        for f, s in enumerate(story):
            if not any(a - 1e-9 <= s < b - 1e-9 for a, b in pin["spans"]):
                targets.append(None)
                continue
            x = min(max(s * rate - i0, 0.0), len(points) - 1.0)
            lo = min(int(math.floor(x)), len(points) - 1)
            hi = min(lo + 1, len(points) - 1)
            u = x - lo
            targets.append([round(v, 6) for v in K.vlerp(tuple(points[lo]), tuple(points[hi]), u)])
            held[f] = True
        pins.append(dict(id=pin["id"], joint=pin["point"]["joint"], offset=list(pin["point"]["offset"]),
                         targets=targets))
    airborne = [cf.p[1] > floor + AIRBORNE_HEIGHT for cf in world]
    moving = []
    for f in range(frames):
        a, b = max(0, f - 1), min(frames - 1, f + 1)
        dt = max(1, b - a) / fps
        speed = K.vdist(world[a].p, world[b].p) / dt
        turn = rotation_angle_deg(world[a], world[b]) / dt
        moving.append(frames > 1 and (speed > MOVING_SPEED or turn > TURNING_SPEED))
    slow = [False] * frames
    for ra, rb in clock.held_spans(HELD_SPEED):
        sa, sb = clock.story(ra), clock.story(rb)
        inside = [f for f, s in enumerate(story) if sa - 1e-9 <= s <= sb + 1e-9]
        if not inside and sb - sa < 1.0 / fps and story and story[0] - 0.5 / fps <= sa <= story[-1] + 0.5 / fps:
            # a freeze holds one story instant: tag the frame nearest it
            inside = [min(range(frames), key=lambda f: abs(story[f] - sa))]
        for f in inside:
            slow[f] = True
    anchors = [dict(id=a["id"], joint=a["joint"], holds=a.get("holds", ""),
                    frames=_flag_spans([any(x - 1e-9 <= s < y - 1e-9 for x, y in a["spans"]) for s in story]))
               for a in context.get("anchors", [])]
    return dict(root_world=[[round(v, 6) for v in cf.components()] for cf in world], pins=pins,
                **({"anchors": [a for a in anchors if a["frames"]]} if anchors else {}),
                floor_y=floor, start=start, hrp_offset=list(context.get("hrp_offset") or (0.0, 3.0, 0.0)),
                tags=dict(airborne=_flag_spans(airborne), game_driven_root=_flag_spans(moving),
                          held_by_partner=_flag_spans(held), slow_motion_hold=_flag_spans(slow)))


def world_roots(resolved: dict[str, Any], rig, local_rotations, root_offsets) -> list[CF]:
    """The HumanoidRootPart per clip frame for this pose: the captured root, with any pin
    re-derived from the pose's own pinned point (the game's runtime pin).
    local_rotations[f] is {joint: quat} and root_offsets[f] the root joint offset."""
    from .geometry import world_transforms

    hrp = tuple(resolved.get("hrp_offset") or (0.0, 3.0, 0.0))
    roots = [CF.from_components(c) for c in resolved.get("root_world", [])]
    for pin in resolved.get("pins", []):
        for f, target in enumerate(pin["targets"]):
            if target is None or f >= len(roots):
                continue
            pos, rot = world_transforms(rig, local_rotations[f], root_offsets[f])
            local = K.vsub(K.vadd(pos[pin["joint"]], K.qrot(rot[pin["joint"]], tuple(pin["offset"]))), hrp)
            roots[f] = CF(K.vsub(tuple(target), roots[f].vector(local)), roots[f].r)
    return roots


def bake_world_roots(prog, rig, bake) -> Optional[list[CF]]:
    """world_roots for a solved bake, or None without a context."""
    if not prog.context or not prog.context.get("root_world"):
        return None
    frames = range(bake.frames)
    return world_roots(prog.context, rig, [{j: bake.local_quats[j][f] for j in bake.joints} for f in frames],
                       [bake.root_pos[f] for f in frames])


def to_world(roots: list[CF], hrp_offset, points: list[K.Vec3]) -> list[K.Vec3]:
    """Canonical points (one per frame) in game world space."""
    hrp = tuple(hrp_offset)
    return [roots[f].point(K.vsub(p, hrp)) for f, p in enumerate(points)]


# ------------------------------------------------------------------ staleness and dependencies
def _session_revision(session_id: str) -> Optional[int]:
    from . import scene as SC

    path = SC.state_dir() / f"{session_id}.json"
    if not path.is_file():
        return None
    return SC._read_record(path)["revision"]


OWN_ROOT_MOVED = 0.01  # studs: a pinned actor's own root moved this far stales its partner targets
_SAME_PLAN: dict[tuple[str, int, int], bool] = {}


def _same_plan(session_id: str, used: Optional[int], now: int) -> bool:
    """Whether two saved revisions of a session hold the same plan (a reopen under new code saves a new
    revision of an unchanged plan). Read once per pair: records are large."""
    from . import scene as SC
    from .schemas import Plan
    from .sessions import digest

    key = (session_id, used, now)
    if key not in _SAME_PLAN:
        folder = SC.state_dir() / session_id
        try:
            plans = [json.loads((folder / f"r{r}.json").read_text(encoding="utf-8")).get("plan") for r in (used, now)]
            _SAME_PLAN[key] = all(plans) and len({digest(Plan.from_dict(p).to_dict()) for p in plans}) == 1
        except (OSError, ValueError, TypeError, KeyError):
            _SAME_PLAN[key] = False
    return _SAME_PLAN[key]


def pose_digest(plan) -> str:
    """What a pinned actor's own root depends on: its plan, without the partner tracks and the context."""
    from .sessions import digest

    return digest({k: v for k, v in plan.to_dict().items() if k not in ("objects", "context")})


def stamp_own_pose(plan) -> None:
    """On each partner target taken against this actor's own root, record the plan it was taken from
    (so an edit of the actor's own pose shows as stale before a solve can measure it)."""
    taken = pose_digest(plan)
    for obj in (plan.objects or {}).values():
        meta = obj.get("partner")
        if meta and meta.get("own_root"):
            meta["own_plan"] = taken


def context_status(context: dict[str, Any], own_session: str, objects: Optional[dict[str, Any]] = None,
                   roots: Optional[list[CF]] = None, own_plan: Optional[str] = None) -> dict[str, Any]:
    """Whether the scene or a partner moved on since the context (or a partner target) was taken; with
    `roots` (this session's current game roots, from a fresh bake), also whether a pinned actor's own
    pose moved the root a partner target was taken against; without them, with `own_plan` (the
    session's pose_digest), whether its pose changed since (until a solve measures the move)."""
    from . import scene as SC

    stale = []
    try:
        record = SC.load_scene(context["scene_id"])
        if record["revision"] != context.get("scene_revision"):
            stale.append(dict(what="scene", used=context.get("scene_revision"), now=record["revision"]))
    except ValueError as error:
        stale.append(dict(what="scene", error=str(error)))
    used = dict(context.get("partners") or {})
    for name, obj in (objects or {}).items():
        for clip, row in ((obj.get("partner") or {}).get("clips") or {}).items():
            used.setdefault(clip, dict(row, reason=f"partner target {name}"))
        taken = (obj.get("partner") or {}).get("own_root")
        if taken and roots is not None:
            moved = max((K.vdist(tuple(row[1:]), roots[row[0]].p) for row in taken if row[0] < len(roots)), default=0.0)
            if moved > OWN_ROOT_MOVED:
                stale.append(dict(what="own pose", reason=f"partner target {name}", moved=round(moved, 3),
                                  note="this actor is pinned, and its own pose moved the root the target was "
                                       "taken against"))
        elif taken and own_plan is not None and own_plan != (obj.get("partner") or {}).get("own_plan"):
            stale.append(dict(what="own pose", reason=f"partner target {name}",
                              note="this actor is pinned and its pose changed since the target was taken; "
                                   "solve to measure how far its root moved (under 0.01 studs is not stale)"))
    reopened = []
    for clip, row in used.items():
        if row.get("session_id") == own_session or row.get("requested") not in (None, "latest"):
            continue  # never a dependency on its own revision; a pinned revision cannot move on
        now = _session_revision(row["session_id"])
        if now is None:
            stale.append(dict(what=clip, error="partner session missing"))
        elif now != row.get("revision"):
            if _same_plan(row["session_id"], row.get("revision"), now):
                reopened.append(f"{clip} r{row.get('revision')} -> r{now} (reopened: the same plan)")
            else:
                stale.append(dict(what=clip, used=row.get("revision"), now=now, reason=row.get("reason")))
    out = dict(scene_id=context["scene_id"], scene_revision=context.get("scene_revision"),
               actor=context.get("actor"), clip=context.get("clip"), stale=bool(stale))
    if reopened:
        out["reopened"] = reopened
    if stale:
        out.update(changed=stale, refresh="call set_scene_context again (and set_object_constraints for "
                                          "partner targets), then solve")
    return out


def depends_on(record: dict[str, Any], actor: str, other: str, seen: Optional[set] = None) -> bool:
    """Whether `actor`'s placement depends on `other` through pins in the scene."""
    seen = set() if seen is None else seen
    for pin in record.get("pins", []):
        if pin["actor"] == actor and pin["target_actor"] not in seen:
            if pin["target_actor"] == other:
                return True
            seen.add(pin["target_actor"])
            if depends_on(record, pin["target_actor"], other, seen):
                return True
    return False


def _plan_of(session_id: str) -> Optional[dict[str, Any]]:
    from . import scene as SC

    path = SC.state_dir() / f"{session_id}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("plan") or {}
    except (OSError, ValueError):
        return None


def _session_depends_on(plan: dict[str, Any], session_id: str) -> bool:
    """Whether a saved plan's context or partner targets use this session."""
    ctx = plan.get("context") or {}
    rows = list((ctx.get("partners") or {}).values())
    for obj in (plan.get("objects") or {}).values():
        rows += list(((obj.get("partner") or {}).get("clips") or {}).values())
    return any(r.get("session_id") == session_id for r in rows)


def refresh_partners(plan, session_id: str, frames: int) -> list[str]:
    """Re-take every partner target of a plan (objects carrying `partner`) from the partners'
    current clips, keeping each object's name and any shift it recorded; returns their names."""
    done = []
    for name, obj in list(plan.objects.items()):
        meta = obj.get("partner")
        if not meta:
            continue
        spec = dict(actor=meta["actor"], point=dict(joint=meta["point"]["joint"], offset=list(meta["point"]["offset"])),
                    offset=list(meta.get("offset", [0, 0, 0])))
        _, fresh = materialise_partner(plan.context, spec, plan.fps, frames, session_id)
        shift = meta.get("shift")
        if shift:
            for key in fresh["keys"]:
                key["position"] = [round(a + b, 6) for a, b in zip(key["position"], shift)]
            fresh["partner"]["shift"] = list(shift)
        plan.objects[name] = dict(obj, keys=fresh["keys"], partner=fresh["partner"])
        done.append(name)
    stamp_own_pose(plan)
    return done


def materialise_partner(context: dict[str, Any], spec: dict[str, Any], fps: int, frames: int,
                        session_id: str) -> tuple[str, dict[str, Any]]:
    """A partner's landmark as a dense object track in this actor's canonical frame:
    p(t) = HRP_A(t)^-1 * world_B(t) + hrp_offset, at every clip frame. Returns (object id, object);
    the object records the partner clips' revisions and source hashes it was taken from."""
    from . import scene as SC

    if not isinstance(spec, dict):
        raise ValueError("target_partner is {actor, point, offset}")
    record = SC.load_scene(context["scene_id"], context["scene_revision"])
    actor, other = context["actor"], spec.get("actor")
    if other not in record["actors"] or other == actor:
        raise ValueError(f"target_partner.actor must be another actor of the scene: "
                         f"{sorted(a for a in record['actors'] if a != actor)}")
    if depends_on(record, other, actor):
        raise ValueError(f"refused: {other} is placed from {actor} in this scene (a pin), so {actor} "
                         f"targeting {other} would be a cycle")
    # this actor's own clip as the session stands (a scene may pin an older revision of it for renders;
    # its own root, which a pin derives from its pose, must come from the pose being edited)
    own_clip = context.get("clip")
    known = {c["name"] for c in record["actors"][actor]["clips"]}
    poser = SC.ScenePoser(record, {own_clip: "latest"} if own_clip in known else None)
    for bake in poser.actors[other].clips:
        theirs = _plan_of(bake.session_id)
        if theirs and _session_depends_on(theirs, session_id):
            raise ValueError(f"refused: {bake.name} already depends on this session (a cycle)")
    rig = poser.actors[other].rig
    if "point" in spec:
        point = SC.resolve_point(rig, spec["point"], "target_partner.point")
    else:  # the head's centre
        from .body_pose import _part_center_offset

        point = dict(joint="Head", offset=[round(v, 6) for v in _part_center_offset(rig, "Head")])
    extra = spec.get("offset", [0, 0, 0])
    if not isinstance(extra, (list, tuple)) or len(extra) != 3 or not all(_num(v) for v in extra):
        raise ValueError("target_partner.offset must be three numbers")
    offset = K.vadd(tuple(point["offset"]), tuple(extra))
    hrp = tuple(context.get("hrp_offset") or (0.0, 3.0, 0.0))
    start = float(context["start"])
    keys, used = [], {}
    # A pinned actor's root comes from its own pose: keep a sample of the one the target is taken against
    pinned = any(pin["actor"] == actor for pin in record.get("pins", []))
    every = max(1, frames // 48)
    own_root = []
    for f in range(frames):
        s = start + f / fps
        poses = poser.pose(s)
        world = poses[other].point(point["joint"], offset)
        p = K.vadd(poses[actor].root.point_to_object(world), hrp)
        keys.append(dict(time=round(f / fps, 6), position=[round(v, 6) for v in p], quaternion=[0, 0, 0, 1]))
        if pinned and f % every == 0:
            own_root.append([f, *[round(v, 5) for v in poses[actor].root.p]])
        bake = next(c for c in poser.actors[other].clips if c.name == poses[other].clip)
        used[bake.name] = dict(actor=other, session_id=bake.session_id, revision=bake.revision,
                               source_hash=bake.source_hash, requested=bake.requested)
    label = spec["point"] if isinstance(spec.get("point"), str) else point["joint"]
    object_id = re.sub(r"[^A-Za-z0-9_]", "_", f"partner_{other}_{label}")[:60]
    return object_id, dict(keys=keys, partner=dict(
        scene_id=record["scene_id"], scene_revision=record["revision"], actor=other, point=point,
        offset=[float(v) for v in extra], clips=used, **({"own_root": own_root} if own_root else {})))
