"""Fast looks at a clip that need no 3D engine: an evenly timed filmstrip with foot contacts, a
multi-view playback video, a loop seen across its seam, and several clips side by side.

The review sheet (review_render) shows key poses. These show time: every column of a strip is the
same interval, so spacing, holds and foot contacts read directly, and the video is what a person
watches. All of it is drawn from the solved frames with the measured part boxes.
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess

from . import leg_report
from .review_render import (ACCENT, BACKGROUND, CAMERAS, HIT, MUTED, TEXT, _Scene, _draw_body, _draw_floor, _font,
                            _new_panel)

RIGHT, LEFT = (226, 128, 92), (88, 148, 232)


def _check_views(views):
    views = list(dict.fromkeys(views))
    for v in views:
        if v not in CAMERAS:
            raise ValueError(f"views must be from {sorted(CAMERAS)}")
    return views


def _scene(rig, prog, bake, frames):
    """The review scene with a pose for every frame asked for (the review picks at most twelve)."""
    from .review_render import frame_pose
    scene = _Scene(rig, prog, bake, list(frames)[:12])
    for f in frames:
        if f not in scene.poses:
            scene.poses[f] = frame_pose(rig, bake, f)
    return scene


def _standing(rig, bake):
    """{side: [bool per frame]} from the solved frames (lowest corner near the floor)."""
    legs = leg_report.leg_joints(rig)
    out = {side: [] for side, *_ in legs}
    for f in range(bake.frames):
        feet = leg_report.frame_feet(rig, bake.pose(f), bake.root_pos[f], legs)
        for side, *_ in legs:
            out[side].append(feet[side]['height'] <= leg_report.ON_FLOOR)
    return out


def followed(bake):
    """The same clip with the root's travel over the floor taken out, for display: a clip that
    walks ten studs otherwise shrinks to a row of specks. Returns (bake to draw, studs removed)."""
    x0, _, z0 = bake.root_pos[0]
    far = max(math.hypot(p[0] - x0, p[2] - z0) for p in bake.root_pos)
    if far < 2.0:
        return bake, 0.0
    from .schemas import BakeResult
    still = BakeResult(fps=bake.fps, frames=bake.frames, joints=bake.joints, local_quats=bake.local_quats,
                       root_pos=[(x0, p[1], z0) for p in bake.root_pos], world_pos={}, engine=bake.engine,
                       local_pos=bake.local_pos)
    return still, far


def even_frames(count, first, last):
    if last <= first:
        return [first]
    count = max(2, min(count, last - first + 1))
    return sorted({first + round(i * (last - first) / (count - 1)) for i in range(count)})


def strip(rig, prog, bake, out_path, views=('side', 'front'), frames=None, count=12, panel=(170, 215), title=None,
          note=None):
    """Evenly timed poses, one column per frame shown, one row per view, with a foot bar under each
    column (filled square = that foot stands; orange right, blue left). Returns the frames shown."""
    from PIL import Image, ImageDraw

    views = _check_views(views)
    chosen = sorted(set(frames)) if frames else even_frames(count, 0, bake.frames - 1)
    bake, travelled = followed(bake)
    if travelled:
        note = (note + '  |  ' if note else '') + f'the camera follows the root ({travelled:.1f} studs of travel not shown)'
    scene = _scene(rig, prog, bake, chosen)
    standing = _standing(rig, bake) if leg_report.leg_joints(rig) else {}
    w, h = panel
    bar = 16 if standing else 0
    head = 22
    sheet = Image.new('RGB', (len(chosen) * w, head + len(views) * h + bar + 22), BACKGROUND)
    small, tiny = _font(13), _font(11)
    cams = {v: scene.camera(v, w - 2, h - 2, top=22) for v in views}
    top = ImageDraw.Draw(sheet)
    top.text((6, 4), title or prog.name, fill=TEXT, font=small)
    for i, f in enumerate(chosen):
        for r, view in enumerate(views):
            img, draw = _new_panel(w - 2, h - 2)
            cam = cams[view]
            _draw_floor(draw, cam, scene.ground_y, scene.extent, 0, 0, w - 2, h - 2)
            pos, rot = scene.poses[f]
            _draw_body(draw, rig, pos, rot, cam, scene.sides, scene.parts, 0, 0)
            if r == 0:
                marks = scene.marker_at.get(f, [])
                draw.text((5, 3), f"f{f} {f / bake.fps:.2f}s", fill=ACCENT if marks else TEXT, font=tiny)
                if marks:
                    draw.text((5, 15), ' '.join(marks)[:24], fill=HIT, font=tiny)
            if i == 0:
                draw.text((w - 8, 3), view, fill=MUTED, font=tiny, anchor='ra')
            sheet.paste(img.convert('RGB'), (i * w + 1, head + r * h + 1))
        if standing:
            y = head + len(views) * h + 3
            for k, (side, color) in enumerate((('left', LEFT), ('right', RIGHT))):
                if side not in standing:
                    continue
                x = i * w + w // 2 - 14 + k * 16
                box = [x, y, x + 10, y + 10]
                if standing[side][f]:
                    top.rectangle(box, fill=color)
                else:
                    top.rectangle(box, outline=color)
    footer = (f"{bake.frames}f @ {bake.fps}fps ({(bake.frames - 1) / bake.fps:.2f}s)  |  columns are evenly timed  |  "
              f"squares: foot on the floor (blue left, orange right){'  |  ' + note if note else ''}")
    top.text((6, sheet.height - 18), footer, fill=MUTED, font=tiny)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    sheet.save(out_path, optimize=True)
    return chosen


def seam_strip(rig, prog, bake, out_path, views=('side', 'front'), around=4, panel=(170, 215)):
    """A loop across its seam: the last `around` frames, then the first `around` frames, in play
    order, so a pop or a change of speed where the clip repeats is visible as a jump between two
    neighbouring columns."""
    last = bake.frames - 1
    # the last frame of a loop repeats the first: show it once
    before = list(range(max(0, last - around), last))
    after = list(range(0, min(last, around + 1)))
    from PIL import Image, ImageDraw

    views = _check_views(views)
    order = before + after
    scene = _scene(rig, prog, bake, sorted(set(order)))
    w, h = panel
    sheet = Image.new('RGB', (len(order) * w, 22 + len(views) * h + 22), BACKGROUND)
    small, tiny = _font(13), _font(11)
    cams = {v: scene.camera(v, w - 2, h - 2, top=22) for v in views}
    top = ImageDraw.Draw(sheet)
    top.text((6, 4), f"{prog.name}: across the loop seam", fill=TEXT, font=small)
    for i, f in enumerate(order):
        for r, view in enumerate(views):
            img, draw = _new_panel(w - 2, h - 2)
            cam = cams[view]
            _draw_floor(draw, cam, scene.ground_y, scene.extent, 0, 0, w - 2, h - 2)
            pos, rot = scene.poses[f]
            _draw_body(draw, rig, pos, rot, cam, scene.sides, scene.parts, 0, 0)
            if r == 0:
                draw.text((5, 3), f"f{f}", fill=ACCENT if f == 0 else TEXT, font=tiny)
            if i == 0:
                draw.text((w - 8, 3), view, fill=MUTED, font=tiny, anchor='ra')
            sheet.paste(img.convert('RGB'), (i * w + 1, 22 + r * h + 1))
    x = len(before) * w
    top.line([x, 22, x, 22 + len(views) * h], fill=HIT, width=2)
    top.text((6, sheet.height - 18), 'red line = where the clip repeats; neighbouring columns are neighbouring frames',
             fill=MUTED, font=tiny)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    sheet.save(out_path, optimize=True)
    return order


def playback(rig, prog, bake, out_path, views=('three_quarter', 'side', 'front'), repeat=1, size=360, step=None, hold_end=0.0):
    """A multi-view playback video (mp4 through ffmpeg; a GIF where ffmpeg is missing). Views play
    side by side on one shared framing; repeat plays a loop several times round. Returns the file
    written and its frame rate."""
    from PIL import Image, ImageDraw

    views = _check_views(views)
    step = step or (1 if bake.frames <= 150 else 2)
    bake, _ = followed(bake)
    frames = list(range(0, bake.frames, step))
    looping = bool(getattr(prog, 'loop', False))
    if looping and frames[-1] == bake.frames - 1 and len(frames) > 1:
        frames = frames[:-1]            # the last frame repeats the first
    scene = _scene(rig, prog, bake, frames)
    cams = {v: scene.camera(v, size, size, top=26) for v in views}
    tiny = _font(12)
    width, height = size * len(views), size
    width += width % 2; height += height % 2
    images = []
    for f in frames:
        canvas = Image.new('RGB', (width, height), BACKGROUND)
        for i, view in enumerate(views):
            img, draw = _new_panel(size, size)
            cam = cams[view]
            _draw_floor(draw, cam, scene.ground_y, scene.extent, 0, 0, size, size)
            pos, rot = scene.poses[f]
            _draw_body(draw, rig, pos, rot, cam, scene.sides, scene.parts, 0, 0)
            marks = scene.marker_at.get(f, [])
            draw.text((6, 4), f"{view}  f{f}", fill=ACCENT if marks else MUTED, font=tiny)
            if marks and i == 0:
                draw.text((6, 20), ' '.join(marks)[:30], fill=HIT, font=tiny)
            canvas.paste(img.convert('RGB'), (i * size, 0))
        images.append(canvas)
    fps = bake.fps / step
    sequence = images * max(1, int(repeat))
    if hold_end > 0:
        sequence = sequence + [images[-1]] * int(round(hold_end * fps))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg:
        command = [ffmpeg, '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}',
                   '-r', f'{fps:g}', '-i', '-', '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '20', out_path]
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for image in sequence:
                process.stdin.write(image.tobytes())
            process.stdin.close()
            error = process.stderr.read().decode('utf-8', 'replace')
            if process.wait() != 0:
                raise RuntimeError(f'ffmpeg failed: {error[:300]}')
        finally:
            if process.poll() is None:
                process.kill()
        return dict(file=out_path, fps=fps, frames=len(sequence), kind='mp4')
    gif = os.path.splitext(out_path)[0] + '.gif'
    sequence[0].save(gif, save_all=True, append_images=sequence[1:], duration=round(1000 / fps), loop=0)
    return dict(file=gif, fps=fps, frames=len(sequence), kind='gif', note='ffmpeg is not on PATH; wrote a GIF')


def compare(clips, out_path, view='side', count=8, panel=(150, 190)):
    """Several clips in one image: one row per clip, the same number of evenly timed poses each.
    clips: [(label, rig, prog, bake)]. For choosing among variations before working on one."""
    from PIL import Image, ImageDraw

    _check_views([view])
    w, h = panel
    label_w = 150
    sheet = Image.new('RGB', (label_w + count * w, len(clips) * h + 22), BACKGROUND)
    small, tiny = _font(13), _font(11)
    top = ImageDraw.Draw(sheet)
    for row, (label, rig, prog, bake) in enumerate(clips):
        chosen = even_frames(count, 0, bake.frames - 1)
        bake, travelled = followed(bake)
        scene = _scene(rig, prog, bake, chosen)
        cam = scene.camera(view, w - 2, h - 2, top=18)
        top.text((6, row * h + 6), str(label)[:20], fill=TEXT, font=small)
        top.text((6, row * h + 24), f"{bake.frames}f {(bake.frames - 1) / bake.fps:.2f}s", fill=MUTED, font=tiny)
        if travelled:
            top.text((6, row * h + 38), f"travels {travelled:.1f} studs", fill=MUTED, font=tiny)
            top.text((6, row * h + 52), "(camera follows)", fill=MUTED, font=tiny)
        for i, f in enumerate(chosen):
            img, draw = _new_panel(w - 2, h - 2)
            _draw_floor(draw, cam, scene.ground_y, scene.extent, 0, 0, w - 2, h - 2)
            pos, rot = scene.poses[f]
            _draw_body(draw, rig, pos, rot, cam, scene.sides, scene.parts, 0, 0)
            marks = scene.marker_at.get(f, [])
            draw.text((5, 3), f"f{f}", fill=ACCENT if marks else MUTED, font=tiny)
            sheet.paste(img.convert('RGB'), (label_w + i * w + 1, row * h + 1))
    top.text((6, sheet.height - 18), f"{view} view  |  each row: {count} evenly timed poses of one clip", fill=MUTED, font=tiny)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    sheet.save(out_path, optimize=True)
    return out_path
