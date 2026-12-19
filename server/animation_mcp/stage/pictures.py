"""Sheets of pictures an AI (or a person) judges a clip by. They work on any solved clip."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
from typing import Any, Optional, Sequence

from .. import kinematics as K
from . import draw as D

if D.np is not None:
    import numpy as np

PANEL = (208, 236)
MOVE_COLOURS = {"ease": (92, 128, 170), "slow": (80, 104, 150), "drift": (74, 92, 130), "float": (112, 120, 178), "settle": (86, 140, 130),
                "pop": (190, 150, 70), "whip": (200, 130, 80), "strike": (226, 110, 80), "snap": (240, 90, 90), "slam": (220, 90, 110),
                "leap": (120, 170, 110), "fall": (110, 150, 100), "cut": (230, 230, 230)}


class Stage:
    """One clip, ready to draw: its figure on every frame asked for, and a camera that suits all of them."""

    def __init__(self, rig, prog, bake, item=None, tint=None, offset=(0.0, 0.0, 0.0), turned=0.0):
        self.rig, self.prog, self.bake = rig, prog, bake
        self.cast = D.Cast(rig, item, tint)
        self._solids: dict[int, list] = {}
        self._fk: dict[int, tuple] = {}
        self.offset, self.turned = offset, turned
        self.names: dict[int, list[str]] = {}
        for name, f in prog.beat_frames.items():
            self.names.setdefault(f, []).append(name)
        self.marks: dict[int, list[str]] = {}
        for m in prog.markers:
            self.marks.setdefault(m.frame, []).append(m.name + (f" {m.value}" if m.value not in (None, "") else ""))
        self.hits = sorted({m.frame for m in prog.markers if m.name == "Hit"})
        self.stopped = {f for a, b in prog.pauses for f in range(a + 1, b + 1)}

    def fk(self, f: int):
        if f not in self._fk:
            b = self.bake
            slides = {j: row[f] for j, row in b.local_pos.items()}
            pos, rot = self.cast.pose({j: b.local_quats[j][f] for j in b.joints}, b.root_pos[f], slides)
            if self.turned or any(self.offset):
                q = K.q_axis_angle((0.0, 1.0, 0.0), math.radians(-self.turned))
                pos = {j: K.vadd(K.qrot(q, p), self.offset) for j, p in pos.items()}
                rot = {j: K.qmul(q, r) for j, r in rot.items()}
            self._fk[f] = (pos, rot)
        return self._fk[f]

    def solids(self, f: int):
        if f not in self._solids:
            self._solids[f] = self.cast.solids(*self.fk(f))
        return self._solids[f]

    def points(self, f: int):
        return np.vstack([s.corners() for s in self.solids(f) if s.kind != "item"])

    @property
    def armed(self) -> bool:
        return bool(self.cast.item) or any(b[5] == "item" for b in self.cast.boxes)

    def held(self, f: int, share: float):
        """So much of what it holds, out from the middle: enough of a blade to see where it points without drawing the figure tiny."""
        return np.vstack([np.array(s.centre) + share * (s.corners() - np.array(s.centre)) for s in self.solids(f) if s.kind == "item"])

    def framing(self, frames: Sequence[int], aspect: float = 1.0):
        """(how far it travels, centre height or None to follow it up, half height) that keeps every frame's
        figure in the picture and large. aspect: the picture's width over its height."""
        lo, hi, xs, zs, wide, tall, long, top = 0.0, 4.0, [], [], 0.0, 0.0, 0.0, 0.0
        for f in frames:
            p = self.points(f)
            lo, hi = min(lo, float(p[:, 1].min())), max(hi, float(p[:, 1].max()))
            tall = max(tall, float(p[:, 1].max() - p[:, 1].min()))
            c = p[:, [0, 2]].mean(axis=0)
            xs.append(c[0]); zs.append(c[1])
            wide = max(wide, float(np.abs(p[:, [0, 2]] - c).max()))
            if self.armed:
                long = max(long, float(np.abs(self.held(f, 0.5)[:, [0, 2]] - c).max()))
                top = max(top, float(self.held(f, 0.1)[:, 1].max()))
        travel = math.hypot(max(xs) - min(xs), max(zs) - min(zs))
        if hi - lo > 8.0:  # a leap: going up with it beats drawing it small
            return max(travel, 2.0), None, max(tall / 2 + 0.6, wide * 0.98 + 0.35, long / aspect, 3.2)
        hi = max(hi, top)
        half = max((hi - lo) / 2 + 0.45, wide * 0.98 + 0.35, long / aspect, 2.9)
        return travel, (hi + lo) / 2 + 0.12, half

    def camera(self, view: str, f: int, frame, follow=True):
        travel, height, half = frame
        p = self.points(f)
        c = p[:, [0, 2]].mean(axis=0) if follow else (0.0, 0.0)
        if height is None:
            height = max(half - 0.6, float(p[:, 1].max() + p[:, 1].min()) / 2)
        return D.Camera(view, centre=(float(c[0]), height, float(c[1])), radius=half)


def choose(prog, bake, limit=12) -> list[int]:
    """Frames that tell the clip's story: each pose as it is reached, the blur before each hit, the long in-betweens."""
    last = bake.frames - 1
    beats = sorted(set(prog.beat_frames.values()))
    hits = sorted({m.frame for m in prog.markers if m.name == "Hit"})
    score: dict[int, float] = {0: 9.0, last: 5.0}
    for f in beats:
        score[min(last, f)] = 8.0
    for f in hits:
        score[f] = 10.0
        if f >= 2:
            score.setdefault(f - 2, 4.5)
        after = next((b for a, b in prog.pauses if a == f), f)
        score.setdefault(min(last, after + 5), 3.0)
    for a, b in zip(beats, beats[1:]):
        if b - a >= 12:
            score.setdefault((a + b) // 2, 2.0 + min(1.5, (b - a) / 60))
    if len(beats) > 60:  # a clip keyed on every frame
        score = {round(i * last / (limit - 1)): 5.0 for i in range(limit)} | {f: 10.0 for f in hits}
    picked = sorted(sorted(score, key=lambda f: -score[f])[:limit])
    while len(picked) < min(6, bake.frames):
        gaps = max(zip(picked, picked[1:] + [last]), key=lambda g: g[1] - g[0])
        mid = (gaps[0] + gaps[1]) // 2
        if mid in picked:
            break
        picked = sorted({*picked, mid})
    return picked


def _label(draw, stage: Stage, f: int, w: int, first: bool):
    small, tiny = D.font(13), D.font(11)
    hit = f in stage.hits
    draw.text((6, 4), f"f{f}", fill=D.HIT if hit else D.TEXT, font=small)
    names = [n for n in stage.names.get(f, []) if not (n.startswith("f") and n[1:].isdigit())]
    if first:
        text = " ".join(names[:1])
        if hit:
            text += "  HIT"
        elif f in stage.stopped:
            text = "(frozen)"
        if text.strip():
            draw.text((w - 6, 4), text.strip()[:20], fill=D.HIT if hit else D.WARM, font=small, anchor="ra")
        other = [m for m in stage.marks.get(f, []) if not m.startswith("Hit")]
        if other:
            draw.text((w - 6, 20), " ".join(other)[:24], fill=D.MUTED, font=tiny, anchor="ra")


def _others(others, f):
    out = []
    for stage, start in others:
        g = min(stage.bake.frames - 1, max(0, f - start))
        out += stage.solids(g)
    return out


def keys(rig, prog, bake, path, views=("game", "side"), frames=None, item=None, limit=10, title="", others=(), panel=PANEL, chart=None,
         cols=0) -> list[int]:
    """Poses side by side, one row per view. Returns the frames shown."""
    from PIL import Image, ImageDraw

    stage = Stage(rig, prog, bake, item)
    shown = sorted({int(f) for f in frames if 0 <= int(f) < bake.frames}) if frames else choose(prog, bake, limit)
    if not shown:
        raise ValueError(f"frames are 0 to {bake.frames - 1}")
    for v in views:
        if v not in D.VIEWS:
            raise ValueError(f"a view is one of {', '.join(D.VIEWS)}; not {v!r}")
    w, h = panel
    wider = stage.armed and panel == PANEL and not others  # a blade needs the room
    if wider:
        w, h = 286, 230
    cols = cols or (len(shown) if len(shown) <= 7 else min(7, math.ceil(len(shown) / 2)))
    cols = min(cols, 5) if wider else cols
    blocks = math.ceil(len(shown) / cols)
    bar = 92 if chart is not None else 0
    sheet = Image.new("RGB", (cols * w, blocks * len(views) * h + bar + 20), D.BACK)
    frame = stage.framing(shown, w / h if wider else 1.0)
    if others:
        pts = np.vstack([stage.points(f) for f in shown] + [s.points(min(s.bake.frames - 1, max(0, f - start))) for s, start in others for f in shown])
        cams = {v: D.frame_on(pts, v, w, h) for v in views}
    for i, f in enumerate(shown):
        block, col = divmod(i, cols)
        for r, view in enumerate(views):
            cam = cams[view] if others else stage.camera(view, f, frame)
            img = D.render([*stage.solids(f), *_others(others, f)], cam, w - 2, h - 2)
            d = ImageDraw.Draw(img)
            _label(d, stage, f, w - 2, r == 0)
            if col == 0:
                d.text((6, h - 20), view, fill=D.MUTED, font=D.font(11))
            sheet.paste(img, (col * w + 1, (block * len(views) + r) * h + 1))
    if bar:
        timeline(sheet, chart, bake, (0, blocks * len(views) * h, sheet.width, bar), stage)
    d = ImageDraw.Draw(sheet)
    note = title or f"{prog.name}  {bake.frames} frames, {(bake.frames - 1) / bake.fps:.2f} s"
    d.text((8, sheet.height - 17), note + "   orange = its right, blue = its left, floor squares 1 stud"
           + ("   (camera follows)" if frame[0] > 1.5 and not others else ""), fill=D.MUTED, font=D.font(11))
    _save(sheet, path)
    return shown


def timeline(image, sheet, bake, box, stage):
    """The clip's rhythm: how long each move, hold and freeze lasts, over how fast the limbs go."""
    from PIL import ImageDraw

    x0, y0, w, h = box
    d = ImageDraw.Draw(image, "RGBA")
    left, right = x0 + 10, x0 + w - 10
    last = max(1, bake.frames - 1)
    tiny = D.font(11)

    def x(f):
        return left + (right - left) * f / last

    base = y0 + h - 8
    top = y0 + 30
    names = [n for n in bake.world_pos if n.endswith("Tip")]
    if names:
        speeds = [0.0] + [max(K.vdist(bake.world_pos[n][f], bake.world_pos[n][f - 1]) for n in names) * bake.fps for f in range(1, bake.frames)]
        peak = max(max(speeds), 20.0)
        pts = [(x(f), base - (base - top) * min(1.0, s / peak)) for f, s in enumerate(speeds)]
        d.polygon([(left, base), *pts, (right, base)], fill=(255, 190, 90, 70))
        d.line(pts, fill=(255, 190, 90, 230), width=2)
        d.text((right - 2, top - 4), f"fastest {peak:.0f} studs/s", fill=D.MUTED, font=tiny, anchor="ra")
    prev = 0
    for pose in sheet.poses:
        colour = MOVE_COLOURS.get(pose.move, (110, 120, 140))
        if pose.keys is not None:  # a breakdown: the rest of the body goes straight on
            continue
        if pose.arrive > prev:
            d.rectangle([x(prev), y0 + 6, x(pose.arrive) - 1, y0 + 22], fill=(*colour, 255))
        if pose.stop:
            d.rectangle([x(pose.arrive), y0 + 6, x(pose.arrive + pose.stop), y0 + 22], fill=(255, 70, 70, 255))
        if pose.leave > pose.arrive + pose.stop:
            d.rectangle([x(pose.arrive + pose.stop), y0 + 10, x(pose.leave), y0 + 18], fill=(72, 77, 90, 255))
        d.line([(x(pose.arrive), y0 + 4), (x(pose.arrive), base)], fill=(*(D.HIT if pose.hit else (120, 126, 140)), 150), width=1)
        prev = pose.leave
    for pose in sheet.poses:
        if pose.keys is not None:
            d.polygon([(x(pose.arrive), y0 + 8), (x(pose.arrive) + 5, y0 + 14), (x(pose.arrive), y0 + 20), (x(pose.arrive) - 5, y0 + 14)],
                      fill=(*(D.HIT if pose.hit else (235, 238, 245)), 255))
    for k, pose in enumerate(sheet.poses):
        nxt = sheet.poses[k + 1].arrive if k + 1 < len(sheet.poses) else last
        if x(nxt) - x(pose.arrive) > 26 or pose.hit:
            d.text((x(pose.arrive) + 3, y0 + 24), pose.id[:12], fill=D.HIT if pose.hit else D.TEXT, font=tiny)


def strip(rig, prog, bake, path, view="game", count=14, frames=None, item=None, title="", panel=(190, 220), cols=7) -> list[int]:
    last = bake.frames - 1
    shown = frames or sorted({round(i * last / max(1, count - 1)) for i in range(max(2, count))})
    return keys(rig, prog, bake, path, views=(view,), frames=shown, item=item, title=title, panel=panel, cols=min(cols, len(shown)))


def action_frames(prog, bake, around=None) -> list[int]:
    """Every frame through a hit (or the fastest moment): what a game's player actually sees of it."""
    hits = sorted({m.frame for m in prog.markers if m.name == "Hit"})
    at = around
    if at is None:
        if hits:
            at = hits[0] if len(hits) == 1 else hits[-1]
        else:
            names = [n for n in bake.world_pos if n.endswith("Tip")]
            at = max(range(1, bake.frames), key=lambda f: max(K.vdist(bake.world_pos[n][f], bake.world_pos[n][f - 1]) for n in names)) if names else bake.frames // 2
    stop = next((b - a for a, b in prog.pauses if a == at), 0)
    frames = [*range(at - 6, at + 1), *(at + stop + k for k in (1, 2, 4, 6, 9, 13, 18))]
    return sorted({f for f in frames if 0 <= f < bake.frames})


def arcs(rig, prog, bake, path, views=("game", "side"), item=None, frames=None, size=(620, 560)) -> None:
    """The paths hands, feet and weapon take, a dot for every frame: smooth arcs or zig-zags, even
    spacing or a snap."""
    from PIL import Image, ImageDraw

    stage = Stage(rig, prog, bake, item)
    shown = frames or choose(prog, bake, 7)
    w, h = size
    sheet = Image.new("RGB", (w * len(views), h + 22), D.BACK)
    hero = stage.hits[-1] if stage.hits else shown[len(shown) // 2]
    from ..body_pose import anatomy

    tracks: dict[str, list] = {}
    short = {"right_hand": "r_hand", "left_hand": "l_hand", "right_foot": "r_foot", "left_foot": "l_foot"}
    offsets = {}
    for key, limb in anatomy(rig).limbs.items():
        j = limb.joints[0] if limb.rigid else limb.effector
        offsets[short[key]] = (j, tuple(rig.chains[limb.chain].get("effector_offset") or rig.leaf_tail(j) or (0, 0, 0)))
    every = range(bake.frames)
    for name, (j, off) in offsets.items():
        tracks[name] = [K.vadd(stage.fk(f)[0][j], K.qrot(stage.fk(f)[1][j], off)) for f in every]
    tip = [stage.cast.item_tip(*stage.fk(f)) for f in every]
    if all(t is not None for t in tip):
        tracks["item"] = tip
    pts = np.vstack([stage.points(f) for f in shown] + [np.array(t) for t in tracks.values()])
    for i, view in enumerate(views):
        cam = D.frame_on(pts, view, w, h)
        ghosts = [(stage.solids(f), 0.16) for f in shown if f != hero]
        img = D.render(stage.solids(hero), cam, w - 2, h - 2, ghosts=ghosts)
        cam.size(w - 2, h - 2)
        d = ImageDraw.Draw(img, "RGBA")
        for name, track in tracks.items():
            px, py, _ = cam.project(np.array(track))
            colour = D.TRAILS[name]
            line = list(zip(px.tolist(), py.tolist()))
            d.line(line, fill=(*colour, 130), width=2)
            for f, (x, y) in enumerate(line):
                r = 3.6 if f in stage.hits else 1.7
                d.ellipse([x - r, y - r, x + r, y + r], fill=(*(D.HIT if f in stage.hits else colour), 240))
        d.text((8, 6), f"{view}   solid: f{hero}", fill=D.TEXT, font=D.font(13))
        sheet.paste(img, (i * w + 1, 1))
    d = ImageDraw.Draw(sheet)
    x = 8
    for name in tracks:
        d.rectangle([x, h + 6, x + 11, h + 16], fill=D.TRAILS[name])
        d.text((x + 16, h + 4), name, fill=D.MUTED, font=D.font(11))
        x += 24 + d.textlength(name, font=D.font(11)) + 12
    d.text((x + 8, h + 4), "a dot is one frame: far apart = fast, bunched = slow; red = a hit", fill=D.MUTED, font=D.font(11))
    _save(sheet, path)


def turnaround(rig, prog, bake, path, frame, item=None, panel=(250, 290)) -> None:
    """One pose from all round: does its silhouette read?"""
    from PIL import Image, ImageDraw

    stage = Stage(rig, prog, bake, item)
    views = ("game", "game_right", "side", "left", "behind", "low")
    w, h = panel
    sheet = Image.new("RGB", (w * len(views), h * 2), D.BACK)
    fr = stage.framing([frame])
    for i, view in enumerate(views):
        cam = stage.camera(view, frame, fr)
        img = D.render(stage.solids(frame), cam, w - 2, h - 2)
        ImageDraw.Draw(img).text((6, 4), f"{view}  f{frame}", fill=D.TEXT, font=D.font(13))
        sheet.paste(img, (i * w + 1, 1))
        # the same pose as a solid shape
        flat = [D.Solid(s.centre, s.rot, s.size, (0, 0, 0), "shape") for s in stage.solids(frame)]
        shape = D.render(flat, cam, w - 2, h - 2, quality=1).convert("L").point(lambda v: 255 if v < 8 else 30)
        sheet.paste(Image.merge("RGB", (shape, shape, shape)), (i * w + 1, h + 1))
    _save(sheet, path)


def rows(clips: Sequence[tuple[str, Any, Any, Any]], path, view="game", count=7, panel=(168, 196), item=None, frames=None) -> None:
    """Several clips, one to a row, to choose between. clips: (label, rig, prog, bake). frames: the ones to show of each."""
    from PIL import Image, ImageDraw

    w, h = panel
    left = 132
    sheet = Image.new("RGB", (left + count * w, len(clips) * h + 20), D.BACK)
    d = ImageDraw.Draw(sheet)
    for r, (label, rig, prog, bake) in enumerate(clips):
        stage = Stage(rig, prog, bake, item)
        shown = [max(0, min(bake.frames - 1, f)) for f in frames[r]][:count] if frames else choose(prog, bake, count)[:count]
        fr = stage.framing(shown)
        y = r * h
        lines = str(label).split("\n")
        d.text((8, y + 10), lines[0][:18], fill=D.TEXT, font=D.font(15))
        for k, line in enumerate(lines[1:7]):
            d.text((8, y + 34 + 15 * k), line[:22], fill=D.MUTED, font=D.font(11))
        for i, f in enumerate(shown):
            img = D.render(stage.solids(f), stage.camera(view, f, fr), w - 2, h - 2)
            _label(ImageDraw.Draw(img), stage, f, w - 2, True)
            sheet.paste(img, (left + i * w + 1, y + 1))
    _save(sheet, path)


def video(rig, prog, bake, path, views=("game", "side"), size=384, item=None, others=(), repeat=1) -> dict[str, Any]:
    """A film of the clip for a person: mp4 where ffmpeg is installed, otherwise a GIF."""
    from PIL import Image, ImageDraw

    stage = Stage(rig, prog, bake, item)
    step = 1 if bake.frames <= 420 else 2
    frames = list(range(0, bake.frames, step))
    if prog.loop and len(frames) > 2:
        frames = frames[:-1]
    probe = frames[::max(1, len(frames) // 24)]
    fr = stage.framing(probe)
    if others:
        pts = np.vstack([stage.points(f) for f in probe] + [s.points(min(s.bake.frames - 1, max(0, f - start))) for s, start in others for f in probe])
        cams = {v: D.frame_on(pts, v, size, size) for v in views}
    quality = 2 if len(frames) * len(views) < 500 else 1

    def one(f):
        canvas = Image.new("RGB", (size * len(views), size), D.BACK)
        for i, view in enumerate(views):
            if others:
                centre = cams[view]
                cam = D.Camera(view, centre=centre.centre, radius=centre.radius)
            else:
                cam = stage.camera(view, f, fr)
            img = D.render([*stage.solids(f), *_others(others, f)], cam, size, size, quality=quality)
            if f in stage.hits or f in stage.stopped:
                ImageDraw.Draw(img).rectangle([0, 0, size - 1, size - 1], outline=D.HIT, width=3)
            canvas.paste(img, (i * size, 0))
        return canvas

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(6, os.cpu_count() or 2)) as pool:  # numpy works outside the interpreter's lock
        images = list(pool.map(one, frames))
    images = images * max(1, repeat)
    fps = bake.fps / step
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size * len(views)}x{size}", "-r", f"{fps:g}", "-i", "-",
               "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", path]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        for im in images:
            p.stdin.write(im.tobytes())
        p.stdin.close()
        error = p.stderr.read().decode("utf-8", "replace")
        if p.wait() == 0:
            return dict(file=path, fps=fps)
        del error
    gif = os.path.splitext(path)[0] + ".gif"
    keep = images[::max(1, round(fps / 25))]
    keep[0].save(gif, save_all=True, append_images=keep[1:], duration=round(1000 / fps * max(1, round(fps / 25))), loop=0)
    return dict(file=gif, fps=fps / max(1, round(fps / 25)))


def _save(image, path: Optional[str]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    image.save(path, optimize=True)
