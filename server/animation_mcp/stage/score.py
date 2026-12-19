"""One source of time, named spatial samples and repeatable post-solve measurements."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .. import kinematics as K
from ..geometry import Pose, part_bottom, world_transforms
from ..paths import resource_dir
from . import bridge
from .direction import ZERO, frame


def _row(p, q):
    return [round(value, 7) for value in (*p, *q)]


def _pose(bake, f):
    return Pose({j: qs[f] for j, qs in bake.local_quats.items()}, {j: vs[f] for j, vs in bake.local_pos.items()})


def _hook(spec):
    return spec.get("offset", ZERO), K.q_from_euler_deg(spec.get("rotate", ZERO))


def manifest(rig, prog, bake):
    """Local joint samples. Interpolate the joints, then solve the hierarchy at query time."""
    sheet, _, puppet = bridge.performance(rig, prog.sheet)
    bones = []
    parts = rig.raw.get("parts", {})
    for j in rig.order:
        parent = rig.parent(j)
        pivot = rig.pivot(j)
        base = K.vsub(pivot, rig.pivot(parent)) if parent else pivot
        info = parts.get(j, {})
        cf = info.get("rest_cframe")
        bind = K.quat_from_mat([cf[3:6], cf[6:9], cf[9:12]]) if cf else K.IDENTITY
        offset = K.vsub(info.get("center", pivot), pivot)
        rows = []
        for f in range(bake.frames):
            delta = bake.root_pos[f] if not parent else bake.local_pos[j][f] if j in bake.local_pos else ZERO
            rows.append(_row(K.vadd(base, delta), bake.local_quats[j][f]))
        bones.append(dict(name=j, parent=parent or "", bind=_row(offset, bind), frames=rows))
    sockets = {key: dict(joint=spec["joint"], cf=_row(*_hook(spec))) for key, spec in (prog.sheet.get("hooks") or {}).items()}
    from ..timeline import build_cue_timeline
    return dict(schema="animmcp-performance/1", name=prog.name, rig=rig.name, fps=bake.fps,
                endMarker=build_cue_timeline(prog)["end_marker"]["name"],
                last=bake.frames - 1, floor=puppet.floor, loop=prog.loop, bones=bones,
                poses=prog.beat_frames, events=sheet.events, hooks=sockets,
                clock=[int(p) for p in sheet.clock], parts=sheet.parts,
                travel=bridge.journey(sheet) if prog.sheet.get("travel") == "game" else [])


def report(rig, prog, bake, at=None):
    sheet, perf, puppet = bridge.performance(rig, prog.sheet)
    hooks = prog.sheet.get("hooks") or {}
    explicit = [frame(sheet, ref) for ref in (at or [])]
    requested = set(explicit + [c["frame"] for c in sheet.events])
    paths = bridge.path(sheet) if prog.sheet.get("travel") == "game" else None
    positions, turns, drift, frozen = {}, [], [], []
    frozen_angles = []
    pins = []
    if sheet.direction:
        for j, a, b, _, name, offset, floor_pin, _ in sheet.direction.pins:
            pins.append(dict(hook=name, start=a, stop=b, floor=floor_pin, drift=0., samples=0))
    floor, peak, last, prior = {}, {}, {}, {}
    for f in range(bake.frames):
        pos, rot = world_transforms(rig, _pose(bake, f), bake.root_pos[f])
        for pin in pins:
            if not pin["start"] <= sheet.clock[f] <= pin["stop"]:
                continue
            hook = hooks[pin["hook"]]
            j = hook["joint"]
            point = K.vadd(pos[j], K.qrot(rot[j], _hook(hook)[0]))
            if paths:
                x, z, yaw = paths[f]
                point = K.vadd(K.qrot(bridge.yaw_q(yaw), point), (x, 0, -z))
            target = pin.setdefault("target", [point[0], puppet.floor if pin["floor"] else point[1], point[2]])
            pin["drift"] = max(pin["drift"], round(K.vdist(point, target), 7))
            pin["samples"] += 1
        if f in requested:
            positions[f] = {j: _row(pos[j], rot[j]) for j in rig.order}
            for name, hook in hooks.items():
                v, q = _hook(hook)
                j = hook["joint"]
                positions[f][name] = _row(K.vadd(pos[j], K.qrot(rot[j], v)), K.qmul(rot[j], q))
        for j in rig.order:
            if f:
                ang = K.q_angle_deg(prev_rot[j], rot[j])
                turns.append((ang, f, j))
                if sheet.clock[f] == sheet.clock[f - 1]:
                    frozen.append(K.vdist(prev[j], pos[j]))
                    frozen_angles.append(ang)
                velocity = K.vsub(pos[j], prev[j])
                if j in prior:
                    peak[j] = max(peak.get(j, (0., f)), (K.vdist(prior[j], velocity), f))
                prior[j] = velocity
            if j in rig.raw.get("parts", {}) and "size" in rig.raw["parts"][j]:
                h = part_bottom(rig, j, pos[j], rot[j]) - puppet.floor
                if h < -.001:
                    floor[j] = min(floor.get(j, (0., f)), (round(h, 4), f))
        if sheet.parts == "all":
            for side in "rl":
                if perf.planted[f][side] < .995:
                    last.pop(side, None)
                    continue
                if puppet.rigid:
                    j = puppet.limb["leg", side]
                    toe = (0., -puppet.block[j][1] / 2, -puppet.block[j][2] / 2)
                    info = rig.raw.get("parts", {}).get(j, {})
                    toe = K.vadd(toe, K.vsub(info.get("center", rig.pivot(j)), rig.pivot(j)))
                else:
                    j = puppet.limbs["leg", side].effector
                    toe = K.vadd(puppet.sole[side], (0, 0, -puppet.toe_depth[side]))
                contact = K.vadd(pos[j], K.qrot(rot[j], toe))
                if prog.sheet.get("travel") == "game":
                    b = paths[f]
                    contact = K.vadd(K.qrot(bridge.yaw_q(b[2]), contact), (b[0], 0, -b[1]))
                initial, start = last.setdefault(side, (contact, f))
                drift.append((math.hypot(initial[0] - contact[0], initial[2] - contact[2]), side, start, f))
        prev, prev_rot = pos, rot
    step, f, j = max(turns, default=(0, 0, ""))
    slip, side, a, b = max(drift, default=(0, "", 0, 0))
    result = dict(clip=prog.name, fps=sheet.fps, last=sheet.frames - 1, poses=prog.beat_frames,
                  peak_rotation=dict(degrees=round(step, 3), frame=f, joint=j),
                  acceleration_peaks=sorted([dict(joint=j, frame=f, studs_per_frame2=round(v, 4)) for j, (v, f) in peak.items()],
                                            key=lambda r: -r["studs_per_frame2"])[:4],
                  toe_drift=dict(studs=round(slip, 5), side=side, start=a, worst=b, samples=len(drift)),
                  floor_minima=floor, frozen_delta=round(max(frozen, default=0), 7),
                  frozen_degrees=round(max(frozen_angles, default=0), 5),
                  pins=pins,
                  events=[dict(e, transform=positions[e["frame"]][e["hook"]]) for e in sheet.events],
                  samples={str(f): positions[f] for f in explicit})
    return result


def runtime_sources():
    return {name: (resource_dir("roblox") / (name + ".luau")).read_text(encoding="utf-8")
            for name in ("Performance", "ImpactEffects")}


def write(directory, name, score):
    root = Path(directory)
    path = root / (name + ".performance.json")
    path.write_text(json.dumps(score, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    files = {"performance": str(path)}
    for key, text in runtime_sources().items():
        path = root / (key + ".luau")
        path.write_text(text, encoding="utf-8")
        files[key] = str(path)
    return files
