"""A clip (or a set of them) as one web page a person can turn, scrub and slow down. No install: the page
is a single file with its own 3D drawing, and opens on a phone."""

from __future__ import annotations

import base64
import html
import json
import os
import struct
from typing import Any, Optional, Sequence

from .. import kinematics as K
from .draw import Cast

KIND = {"centre": 0, "right": 1, "left": 2}


def take(rig, prog, bake, label: str = "", say: str = "", chart=None, item: Optional[dict] = None, mates: Sequence[tuple] = ()) -> dict[str, Any]:
    """One clip as the page reads it. mates: others in the scene, each (pictures.Stage, the frame it starts on)."""
    from ..body_pose import anatomy

    cast = Cast(rig, item)
    a = anatomy(rig)
    first = [i for i, b in enumerate(cast.boxes) if b[0] == a.pelvis] or [0]
    order = first + [i for i in range(len(cast.boxes)) if i not in first]  # the torso first: the camera follows it
    boxes, rows = [], []
    frames = max([bake.frames, *(start + stage.bake.frames for stage, start in mates)])
    for f in range(frames):
        g = min(f, bake.frames - 1)
        pos, rot = cast.pose({j: bake.local_quats[j][g] for j in bake.joints}, bake.root_pos[g], {j: r[g] for j, r in bake.local_pos.items()})
        solids = cast.solids(pos, rot)
        solids = [solids[i] for i in order] + solids[len(cast.boxes):]
        own = len(solids)
        for stage, start in mates:
            solids += stage.solids(max(0, min(stage.bake.frames - 1, f - start)))
        if f == 0:
            for k, s in enumerate(solids):
                joint = cast.boxes[order[k]][0] if k < len(order) else ""
                kind = 3 if s.kind == "head" else 4 if s.kind == "item" else KIND.get(cast.sides.get(joint, "centre"), 0)
                boxes.append([*(round(float(v), 3) for v in s.size), kind if k < own or kind >= 3 else 5])
        rows.append([(*s.centre, s.rot) for s in solids])
    most = max(max(abs(v) for v in r[:3]) for row in rows for r in row)
    scale = max(1.0, most) / 32000.0
    data = bytearray()
    for row in rows:
        for x, y, z, q in row:
            data += struct.pack("<7h", *(int(round(v / scale)) for v in (x, y, z)), *(int(round(v * 32000)) for v in K.qnorm(q)))
    hits = {m.frame for m in prog.markers if m.name == "Hit"}
    poses = []
    if chart is not None:
        for p in chart.poses:
            poses.append([p.id, p.arrive, min(frames - 1, p.leave), p.stop, p.move, bool(p.hit)])
    else:
        stops = dict(prog.pauses)
        names = sorted(prog.beat_frames.items(), key=lambda kv: kv[1])
        if len(names) <= 40:
            for name, f in names:
                stop = max(0, stops.get(f, f) - f)
                poses.append([name, f, min(frames - 1, f + stop), stop, "", f in hits])
        poses += [["Hit", f, f, 0, "", True] for f in sorted(hits) if not any(p[1] == f for p in poses)]
        poses.sort(key=lambda p: p[1])
    tips = []
    for limb in a.limbs.values():
        joint = limb.joints[-1] if not limb.rigid else limb.joints[0]
        joint = joint if any(b[0] == joint for b in cast.boxes) else limb.effector
        for k, i in enumerate(order):
            if cast.boxes[i][0] == joint:
                long = boxes[k][1] / 2
                tips.append([k, 1 if limb.side > 0 else 2, [0, -long, 0], [0, long * 0.1, 0]])
    for k, b in enumerate(boxes):
        if b[3] == 4:
            axis = max(range(3), key=lambda i: b[i])
            end = [0.0, 0.0, 0.0]
            end[axis] = -b[axis] / 2
            tips.append([k, 4, end, [0.35 * v for v in end]])
    out = dict(label=label, say=say, fps=bake.fps, frames=frames, loop=bool(prog.loop), boxes=boxes, scale=scale, poses=poses, tips=tips,
               data=base64.b64encode(bytes(data)).decode("ascii"))
    if mates:  # where each of the others' torsos is among the boxes, so the camera can look between them
        at, out["mates"], out["view"] = own, [], "Side"
        for stage, _ in mates:
            names = [b[0] for b in stage.cast.boxes]
            torso = anatomy(stage.rig).pelvis
            out["mates"].append(at + (names.index(torso) if torso in names else 0))
            at += len(stage.solids(0))
    return out


def page(moves: Sequence[dict[str, Any]], title: str = "Animation", src: str = "") -> str:
    """moves: [{"name", "say", "takes": [take(...), ...], "start": which take to open on, "both": offer the first two side by side}].
    src: a file beside the page that holds them instead (a JSON list), for a page that is hosted."""
    from ..paths import resource_dir

    source = (resource_dir("assets") / "stage" / "viewer.html").read_text(encoding="utf-8")
    data = json.dumps(dict(src=src) if src else dict(moves=list(moves)), separators=(",", ":")).replace("</", "<\\/")
    return source.replace("__TITLE__", html.escape(title)).replace("__DATA__", data)


def save(moves, path: str, title: str = "Animation") -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(page(moves, title))
    return path
