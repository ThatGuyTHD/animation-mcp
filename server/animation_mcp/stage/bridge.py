"""Where the stage meets the rest of the server: a pose chart as the compiled program and baked samples
every reviewing, exporting and Studio tool already reads."""

from __future__ import annotations

import math
from typing import Any

from .. import kinematics as K
from ..schemas import BakeResult, Program, ResolvedMarker
from .model import puppet_for, yaw_q
from .motion import perform
from .sheet import LIMB_LONG, read


def sheet_of(plan, lib):
    """(Sheet, puppet) of a plan made with animate."""
    puppet = puppet_for(lib.rig(plan.rig))
    return read({**plan.sheet, "name": plan.name, "fps": plan.fps, "loop": plan.loop}, puppet), puppet


def program(plan, lib) -> Program:
    sheet, _ = sheet_of(plan, lib)
    prog = Program(fps=plan.fps, frames=sheet.frames, rig=plan.rig, loop=plan.loop, priority=plan.priority, name=plan.name)
    last = sheet.frames - 1
    hits = 0
    for i, pose in enumerate(sheet.poses):
        limb = next((LIMB_LONG.get(h) for h in pose.hit if h in LIMB_LONG), "right_hand" if pose.hit else None)
        before = sheet.poses[i - 1].leave if i else 0
        prog.beat_frames[pose.id] = pose.arrive
        prog.beat_meta[pose.id] = dict(frame=pose.arrive, start=before, end=min(last, pose.leave), role="strike" if pose.hit else "custom",
                                       effector=limb, pose=None, tags=[f"effector:{limb}"] if limb else [])
        for m in pose.marks:
            prog.markers.append(ResolvedMarker(frame=max(0, min(last, pose.arrive + m["at"])), name=m["name"], value=m["value"]))
        if pose.hit and not any(m["name"] == "Hit" for m in pose.marks):
            hits += 1
            prog.markers.append(ResolvedMarker(frame=pose.arrive, name="Hit", value=str(hits)))
        for m in prog.markers:
            if m.name == "Hit" and m.frame == pose.arrive and limb and not any(h["frame"] == m.frame for h in prog.hits):
                prog.hits.append(dict(frame=m.frame, effector=limb, index=m.value or "1", beat=pose.id))
        if pose.stop:
            prog.pauses.append((pose.arrive, min(last, pose.arrive + pose.stop)))
    for event in sheet.events:
        prog.markers.append(ResolvedMarker(frame=event["frame"], name=event["name"], value=event["id"]))
        if "finish" in event:
            prog.markers.append(ResolvedMarker(frame=event["finish"], name=event["name"] + ".End", value=event["id"]))
    prog.markers.sort(key=lambda m: m.frame)
    prog.sheet = {**plan.sheet, "name": plan.name, "fps": plan.fps, "loop": plan.loop}
    if plan.sheet.get("travel") == "game":
        prog.gameplay_root = [(f, (x, 0.0, -z)) for f, (x, z, _) in enumerate(path(sheet))]
    return prog


def path(sheet) -> list[tuple[float, float, float]]:
    """(right, forward, degrees turned to the right) of the character's spot on every frame: where the game
    carries it when the clip leaves that to the game. Only the turn it is left with: whole spins stay in the clip, so the
    character itself is not whirled round."""
    from .motion import Timing, root_at

    timing = Timing(sheet)
    out = []
    for f in range(sheet.frames):
        p = min(sheet.p_frames - 1, int(sheet.clock[f]))
        x, _, z, face, *_ = root_at(timing, sheet, p, wobble=0.0)
        out.append((x, z, face))
    first, total = out[0][2], out[-1][2] - out[0][2]
    spins = math.copysign(math.floor(abs(total) / 360.0 + 0.5 - 1e-6), total)
    share = (total - 360.0 * spins) / total if abs(total) > 1e-6 else 0.0
    return [(x, z, first + (face - first) * share) for x, z, face in out]


def journey(sheet, slack: float = 0.02) -> list[list[float]]:
    """That path as a game plays it: [seconds, right, forward, turned], only as many points as it takes to stay
    within ``slack`` studs (or twenty times as many degrees)."""
    rows = [(f / sheet.fps, *r) for f, r in enumerate(path(sheet))]
    keep = {0, len(rows) - 1}
    todo = [(0, len(rows) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        worst, at = 0.0, a
        for i in range(a + 1, b):
            u = (rows[i][0] - rows[a][0]) / (rows[b][0] - rows[a][0])
            off = [abs(rows[i][k] - (rows[a][k] + (rows[b][k] - rows[a][k]) * u)) for k in (1, 2, 3)]
            size = max(off[0], off[1], off[2] / 20.0)
            if size > worst:
                worst, at = size, i
        if worst > slack:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [[round(v, 4) for v in rows[i]] for i in sorted(keep)]


def joints_of(rig, parts: str) -> set[str]:
    """The joints a clip that moves only some of the body has keys for."""
    from ..body_pose import anatomy

    a = anatomy(rig)
    arms = {side: {*a.limbs[key].joints, a.limbs[key].effector} for side, key in (("r", "right_hand"), ("l", "left_hand"))}
    keep = set().union(*(arms[s] for s in "rl" if parts not in ("r_arm", "l_arm") or parts[0] == s))
    if parts in ("upper", "arms"):
        keep |= {a.head, *a.neck} - {None}
    if parts == "upper":
        keep |= {a.chest, *a.spine}
    for j in rig.order:  # and whatever they carry
        if rig.parent(j) in keep and j not in {x for limb in a.limbs.values() for x in (*limb.joints, limb.effector)} | {a.head, a.chest, a.pelvis, *a.spine, *a.neck}:
            keep.add(j)
    return keep


_cache: dict[str, Any] = {}


def performance(rig, doc: dict[str, Any]):
    """(Sheet, Performance) of a clip document on a rig; the last few are kept."""
    import json

    key = json.dumps(doc, sort_keys=True, default=str) + rig.name + str(id(type(rig))) + json.dumps(rig.raw.get("parts", {}), sort_keys=True, default=str)
    if key not in _cache:
        puppet = puppet_for(rig)
        sheet = read(doc, puppet)
        if len(_cache) > 6:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (sheet, perform(sheet, puppet), puppet)
    return _cache[key]


def bake(rig, prog: Program) -> BakeResult:
    from ..geometry import Pose, world_transforms

    sheet, perf, puppet = performance(rig, prog.sheet)
    joints = list(rig.order)
    frames = sheet.frames
    root = list(perf.root)
    quats = {j: [K.qnorm(perf.quats[f].get(j, K.IDENTITY)) for f in range(frames)] for j in joints}
    if prog.sheet.get("travel") == "game":  # the game carries and turns the character, so the clip does neither
        pivot, top = rig.pivot(rig.root_joint), quats[rig.root_joint]
        for f, (x, z, face) in enumerate(path(sheet)):
            back = yaw_q(-face)
            at = K.qrot(back, K.vsub(K.vadd(pivot, root[f]), (x, 0.0, -z)))
            root[f] = K.vsub(at, pivot)
            top[f] = K.qnorm(K.qmul(back, top[f]))
    if sheet.parts != "all" and not puppet.rigid:  # the hips are left alone, so the spine turns for them too
        spine = puppet.spine_joints[0] if puppet.spine_joints else None
        for f in range(frames):
            if spine:
                quats[spine][f] = K.qnorm(K.qmul(quats[puppet.pelvis][f], quats[spine][f]))
            quats[puppet.pelvis][f] = K.IDENTITY
            root[f] = (0.0, 0.0, 0.0)
            for side in "rl":
                for j in (*puppet.limbs["leg", side].joints, puppet.limbs["leg", side].effector):
                    quats[j][f] = K.IDENTITY
    # keep every rotation on the same side of the double cover as the frame before it
    for row in quats.values():
        for f in range(1, frames):
            if K.qdot(row[f], row[f - 1]) < 0:
                row[f] = tuple(-c for c in row[f])
    slid = sorted({j for s in perf.slides for j in s})
    local_pos = {j: [tuple(s.get(j, (0.0, 0.0, 0.0))) for s in perf.slides] for j in slid}
    local_pos = {j: row for j, row in local_pos.items() if any(K.vlen(v) > 1e-5 for v in row)}
    world: dict[str, list] = {j: [] for j in joints}
    marks = rig.landmarks()
    for name in marks:
        world[name] = []
    for f in range(frames):
        pos, rot = world_transforms(rig, Pose({j: quats[j][f] for j in joints}, {j: row[f] for j, row in local_pos.items()}), root[f])
        for j in joints:
            world[j].append(pos[j])
        for name, m in marks.items():
            world[name].append(K.vadd(pos[m["joint"]], K.qrot(rot[m["joint"]], m["offset"])))
    return BakeResult(fps=prog.fps, frames=frames, joints=joints, local_quats=quats, root_pos=[tuple(p) for p in root], world_pos=world,
                      engine="stage", diagnostics=[], local_pos=local_pos)
