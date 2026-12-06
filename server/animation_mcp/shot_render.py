"""render_shot: frames of a scene through a perspective camera on the game's clock.

Frames are chosen by real time, story time (rendered at real(s), the earliest
real time story reaches s), clock-window name or "held" (story speed at or
below 0.3, freezes included: the poses an audience stares at). The camera is
the game's shot camera, a named custom camera, or one given inline. The image
and the readability checks come from one ray-cast pass over the same solids.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Optional

from . import kinematics as K
from .game_context import CF
from .raycast import PinholeCamera, Shape, actor_shapes, trace
from . import readability as R

ACTOR_COLORS = [(238, 138, 92), (92, 152, 238), (126, 206, 120), (214, 120, 214)]
PART_SHADE = {"Torso": 1.0, "Head": 1.12, "Right Arm": 0.96, "Left Arm": 0.8, "Right Leg": 0.86, "Left Leg": 0.72}
SKY_TOP, SKY_BOTTOM = (22, 24, 30), (44, 48, 58)
FLOOR, FLOOR_LINE, FLOOR_MAJOR, FOG = (58, 61, 70), (92, 97, 110), (124, 130, 146), (44, 48, 58)
TEXT, MUTED, FLAG, NOTE, OK = (236, 238, 242), (160, 165, 176), (255, 96, 96), (255, 206, 92), (110, 220, 140)


# ------------------------------------------------------------------ frame selection
def _times(values, what):
    out = []
    for v in values or []:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ValueError(f"{what} must be finite numbers of seconds")
        out.append(float(v))
    return out


def held_at(clock, r: float) -> bool:
    """Whether the audience stares at the pose at r: story speed <= held_speed on either side of r
    (a pose at the very start of a freeze is held for the whole freeze)."""
    limit = R.THRESHOLDS["held_speed"] + 1e-9
    return min(clock.scale(r), clock.speed_after(r)) <= limit


def select_frames(clock, *, real_times=None, story_times=None, window: Optional[str] = None, held: bool = False,
                  max_frames: int = 12) -> tuple[list[dict[str, Any]], int]:
    """Real times to render, each with why it was chosen, and how many picks were left out."""
    if not isinstance(max_frames, int) or isinstance(max_frames, bool) or not 1 <= max_frames <= 64:
        raise ValueError("max_frames is a whole number from 1 to 64")
    picks: list[dict[str, Any]] = []
    for r in _times(real_times, "real_times"):
        picks.append(dict(r=r, reason="real time", keep=True))
    for s in _times(story_times, "story_times"):
        picks.append(dict(r=clock.real(s), reason=f"story {s:.4f}", keep=True))
    if window is not None or held:
        spans = clock.held_spans(R.THRESHOLDS["held_speed"])
        if window is not None:
            w = clock.window(window)
            spans = [(max(a, w["rStart"]), min(b, w["rEnd"])) for a, b in spans
                     if b > w["rStart"] + 1e-9 and a < w["rEnd"] - 1e-9]
            if not spans:  # a window that never slows to a hold: its anchor and end
                picks += [dict(r=w["rAt"], reason=f"{window} anchor"), dict(r=w["rEnd"], reason=f"{window} end")]
        for span, (a, b) in enumerate(spans):
            for pick in _held_picks(clock, a, b):
                pick["span"] = span
                picks.append(pick)
    picks.sort(key=lambda p: p["r"])
    unique: list[dict[str, Any]] = []
    for p in picks:
        if unique and abs(unique[-1]["r"] - p["r"]) < 1e-6:
            continue
        unique.append(p)
    dropped = 0
    if len(unique) > max_frames:
        # Keep what was asked for by time, every freeze, and one frame per held span before the rest.
        ranked = sorted(range(len(unique)), key=lambda i: (
            0 if unique[i].get("keep") else 1 if unique[i]["reason"] == "freeze" else 2, i))
        chosen, spans_seen = [], set()
        for i in ranked:
            span = unique[i].get("span")
            if unique[i].get("keep") or unique[i]["reason"] == "freeze" or span not in spans_seen:
                chosen.append(i)
                spans_seen.add(span)
        rest = [i for i in range(len(unique)) if i not in chosen]
        room = max(0, max_frames - len(chosen))
        if room and rest:
            step = len(rest) / room
            chosen += [rest[int(k * step)] for k in range(min(room, len(rest)))]
        chosen = sorted(chosen[:max(max_frames, len([i for i in chosen if unique[i].get("keep")]))])
        dropped = len(unique) - len(chosen)
        unique = [unique[i] for i in chosen]
    for p in unique:
        p.pop("keep", None)
        p.pop("span", None)
    return unique, dropped


def _held_picks(clock, a: float, b: float) -> list[dict[str, Any]]:
    """Within one held span: one frame per freeze (story stands still), the start, middle and
    end of each constant slow hold, and the middle of any slow ramp tail."""
    out = []
    for seg in clock.segments:
        lo, hi = max(seg.r0, a), min(seg.r1, b)
        if hi - lo <= 1e-9:
            continue
        if seg.a == seg.b == 0:
            out.append(dict(r=(lo + hi) / 2, reason="freeze"))
        elif seg.a == seg.b:
            out += [dict(r=lo + 1e-4, reason="hold start"), dict(r=(lo + hi) / 2, reason="hold middle"),
                    dict(r=hi - 1e-4, reason="hold end")]
        else:
            out.append(dict(r=(lo + hi) / 2, reason="slow ramp"))
    return out


# ------------------------------------------------------------------ cameras
def resolve_camera(spec: Optional[dict[str, Any]], record: dict[str, Any], poser, r: float) -> tuple[CF, float, str]:
    """The camera for real time r: the game camera (default), {"shot": name}, {"time": r},
    {"name": saved camera}, or inline {position, look_at | cframe, fov}."""
    spec = dict(spec or {})
    if "name" in spec:
        saved = (record.get("custom_cameras") or {}).get(spec["name"])
        if saved is None:
            raise ValueError(f"no saved camera {spec['name']!r}; saved: {sorted(record.get('custom_cameras') or {})}")
        spec = dict(saved, label=spec["name"])
    if not spec or "shot" in spec or "time" in spec:
        cam = poser.camera
        events = poser.clock.events()
        if "time" in spec:
            frame, fov, shot = cam.at(float(spec["time"]), events)
            return frame, fov, f"{shot}@{float(spec['time']):.2f}"
        if "shot" in spec:
            r0, r1 = cam.shot_span(spec["shot"])
            frame, fov, _ = cam.at(min(max(r, r0), r1), events)
            return frame, fov, spec["shot"]
        return cam.at(r, events)
    fov = float(spec.get("fov", 70))
    if "cframe" in spec:
        return CF.from_components(spec["cframe"]), fov, spec.get("label", "custom")
    if "position" in spec and "look_at" in spec:
        return CF.look_at(tuple(spec["position"]), tuple(spec["look_at"])), fov, spec.get("label", "custom")
    raise ValueError("camera is {shot}, {time}, {name}, or {position, look_at | cframe, fov}")


def validate_camera_spec(spec: dict[str, Any]) -> dict[str, Any]:
    out = {}
    if "cframe" in spec:
        CF.from_components(spec["cframe"])
        out["cframe"] = [float(v) for v in spec["cframe"]]
    elif "position" in spec and "look_at" in spec:
        for key in ("position", "look_at"):
            if not (isinstance(spec[key], (list, tuple)) and len(spec[key]) == 3
                    and all(isinstance(v, (int, float)) and math.isfinite(v) for v in spec[key])):
                raise ValueError(f"camera {key} must be three finite numbers")
            out[key] = [float(v) for v in spec[key]]
        CF.look_at(tuple(out["position"]), tuple(out["look_at"]))
    else:
        raise ValueError("a saved camera needs position + look_at, or cframe")
    fov = spec.get("fov", 70)
    if not (isinstance(fov, (int, float)) and 1 <= fov < 179):
        raise ValueError("fov is the vertical field of view in degrees (1..179)")
    out["fov"] = float(fov)
    if spec.get("note"):
        out["note"] = str(spec["note"])[:400]
    return out


# ------------------------------------------------------------------ the image
def _font(size: int):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _silhouette_pixels(buffers):
    """The game's impact-frame look: every body flat white on black, no edges between them."""
    return [(255, 255, 255) if i >= 0 else (0, 0, 0) for i in buffers.shape]


def _shade_pixels(buffers, shapes: list[Shape], camera: PinholeCamera, floor_y: float, actor_index: dict[str, int]):
    w, h = buffers.width, buffers.height
    key = K.vnorm(K.vadd(K.vadd(K.vscale(camera.look, -0.45), K.vscale(camera.up, 0.8)), K.vscale(camera.right, -0.4)))
    fill = K.vnorm(K.vadd(K.vscale(camera.look, -1.0), K.vscale(camera.right, 0.6)))
    colors = []
    for s in shapes:
        base = ACTOR_COLORS[actor_index[s.actor] % len(ACTOR_COLORS)]
        k = PART_SHADE.get(s.part, 0.9)
        colors.append(tuple(min(255.0, c * k) for c in base))
    pixels = [None] * (w * h)
    o = camera.position
    for py in range(h):
        sky = tuple(int(SKY_TOP[k] + (SKY_BOTTOM[k] - SKY_TOP[k]) * py / max(1, h - 1)) for k in range(3))
        for px in range(w):
            i = py * w + px
            index = buffers.shape[i]
            d = camera.ray(px + 0.5, py + 0.5)
            if index >= 0:
                shape = shapes[index]
                p = K.vadd(o, K.vscale(d, buffers.depth[i]))
                n = shape.normal(p, buffers.face[i])
                light = 0.42 + 0.5 * max(0.0, K.vdot(n, key)) + 0.16 * max(0.0, K.vdot(n, fill))
                c = colors[index]
                pixels[i] = (int(min(255, c[0] * light)), int(min(255, c[1] * light)), int(min(255, c[2] * light)))
            elif d[1] < -1e-9 and o[1] > floor_y:
                t = (floor_y - o[1]) / d[1]
                x, z = o[0] + d[0] * t, o[2] + d[2] * t
                dist = t * K.vlen(d)
                width = 0.012 * dist + 0.02
                fx, fz = x / 2.0, z / 2.0
                gx = abs(fx - round(fx)) * 2.0
                gz = abs(fz - round(fz)) * 2.0
                major = min(abs(x / 10.0 - round(x / 10.0)), abs(z / 10.0 - round(z / 10.0))) * 10.0 < width
                line = min(gx, gz) < width
                c = FLOOR_MAJOR if major else FLOOR_LINE if line else FLOOR
                fog = min(1.0, dist / 160.0)
                pixels[i] = tuple(int(c[k] + (FOG[k] - c[k]) * fog) for k in range(3))
            else:
                pixels[i] = sky
    return pixels


def _outline(pixels, buffers, shapes: list[Shape]):
    w, h = buffers.width, buffers.height
    sb = buffers.shape
    out = list(pixels)
    for py in range(h):
        row = py * w
        for px in range(w):
            i = row + px
            a = sb[i]
            right = sb[i + 1] if px + 1 < w else a
            down = sb[i + w] if py + 1 < h else a
            if a == right and a == down:
                continue
            for j, other in ((i, right), (i, down)):
                if other == a:
                    continue
                if a < 0 or other < 0 or shapes[a].actor != shapes[other].actor:
                    out[j] = (12, 12, 16)
                else:
                    c = out[j]
                    out[j] = (int(c[0] * 0.55), int(c[1] * 0.55), int(c[2] * 0.55))
    return out


def render_frame(poses: dict, camera: PinholeCamera, *, floor_y: float, contacts: list[dict[str, Any]],
                 held: bool, label_lines: list[str], checks: bool = True, crop_aspect: Optional[float] = None,
                 annotate: bool = True, style: str = "shaded", acknowledge=None):
    """One frame: the image (PIL) and its check results, from one set of shapes.

    crop_aspect keeps the camera's vertical field of view on the full frame and saves only the
    centre band (to compare with a letterboxed or cropped game screenshot); checks use the full frame."""
    from PIL import Image, ImageDraw

    started = time.perf_counter()
    shapes = actor_shapes(poses)
    buffers = trace(shapes, camera)
    traced = time.perf_counter()
    actor_index = {a: i for i, a in enumerate(poses)}
    if style == "silhouette":
        pixels = _silhouette_pixels(buffers)
    elif style == "shaded":
        pixels = _outline(_shade_pixels(buffers, shapes, camera, floor_y, actor_index), buffers, shapes)
    else:
        raise ValueError("style is 'shaded' or 'silhouette'")
    image = Image.new("RGB", (camera.width, camera.height))
    image.putdata(pixels)
    shaded = time.perf_counter()
    result = R.frame_checks(poses, shapes, camera, buffers, contacts, held) if checks else dict(flags=[], notes=[])
    if checks and acknowledge is not None:
        acknowledge(result)  # flags an expectation declares expected are drawn as notes
    checked = time.perf_counter()
    top = 0
    if crop_aspect and crop_aspect > camera.width / camera.height:
        band = int(round(camera.width / crop_aspect))
        top = (camera.height - band) // 2
        image = image.crop((0, top, camera.width, top + band))
    draw = ImageDraw.Draw(image)

    def project(p):
        pr = camera.project(tuple(p))
        return None if pr is None else (pr[0], pr[1] - top, pr[2])

    flagged = {f.get("contact") for f in result.get("flags", []) if f.get("check") == "contact"}
    for row in result.get("contacts", []):
        for side, fill in (("hand", (255, 255, 255)), ("surface", (120, 230, 255))):
            for p, visible in row.pop("_points_" + side, []):
                pr = project(p) if annotate else None
                if pr:
                    x, y, _ = pr
                    draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=fill if visible else FLAG, outline=(0, 0, 0))
        pr = project(row["hand_point"]) if annotate else None
        if pr:
            x, y, _ = pr
            color = FLAG if row["id"] in flagged else OK
            draw.ellipse((x - 7, y - 7, x + 7, y + 7), outline=(0, 0, 0), width=4)
            draw.ellipse((x - 7, y - 7, x + 7, y + 7), outline=color, width=2)
    if annotate:
        image = _with_bands(image, label_lines, _check_lines(result))
    timing = dict(trace_s=traced - started, shade_s=shaded - traced, checks_s=checked - shaded,
                  total_s=time.perf_counter() - started)
    return image, result, timing


def _wrap(draw, text, font, width):
    words, lines, line = text.split(" "), [], ""
    for word in words:
        trial = (line + " " + word).strip()
        if line and draw.textlength(trial, font=font) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return lines + ([line] if line else [])


def _with_bands(image, header: list[str], footer: list[tuple[str, tuple[int, int, int]]]):
    """The frame with its labels in a band above and its check results in a band below, wrapped to
    the frame's width, so no text covers the actors."""
    from PIL import Image, ImageDraw

    w, h = image.size
    font = _font(max(11, min(14, h // 22)))
    probe = ImageDraw.Draw(image)
    size = font.size if hasattr(font, "size") else 12
    line_h = size + 4
    head = [(t, TEXT if i == 0 else MUTED) for i, line in enumerate(header) for t in _wrap(probe, line, font, w - 12)]
    foot = [(t, c) for line, c in footer for t in _wrap(probe, line, font, w - 12)]
    top, bottom = 6 + line_h * len(head), (6 + line_h * len(foot)) if foot else 0
    out = Image.new("RGB", (w, h + top + bottom), (12, 12, 16))
    out.paste(image, (0, top))
    draw = ImageDraw.Draw(out)
    for i, (text, color) in enumerate(head):
        draw.text((6, 3 + i * line_h), text, font=font, fill=color)
    for i, (text, color) in enumerate(foot):
        draw.text((6, top + h + 3 + i * line_h), text, font=font, fill=color)
    return out


def _check_lines(result: dict[str, Any]) -> list[tuple[str, tuple[int, int, int]]]:
    lines = []
    for row in result.get("contacts", []):
        lines.append((f"{row['id']}: hand {row['hand']:.0%}  surface {row['surface']:.0%} visible", MUTED))
    if result.get("overlap"):
        lines.append((f"silhouette overlap {result['overlap']['value']:.0%}", MUTED))
    parts = []
    for actor, row in (result.get("facing") or {}).items():
        if row.get("upright") and "lens_deg" in row:
            parts.append(f"{actor} {row['lens_deg']:.0f} deg from lens, {row.get('partner_deg', float('nan')):.0f} off partner")
    if parts:
        lines.append(("; ".join(parts), MUTED))
    for item in result.get("notes", []):
        lines.append(("NOTE " + item["message"], NOTE))
    for item in result.get("flags", []):
        lines.append(("FLAG " + item["message"], FLAG))
    return lines


def band_under(path, lines: list[tuple[str, tuple[int, int, int]]]) -> None:
    """Add a band of text lines under a saved sheet (wrapped to its width), in place."""
    from PIL import Image, ImageDraw

    image = Image.open(path).convert("RGB")
    w, h = image.size
    font = _font(14)
    probe = ImageDraw.Draw(image)
    size = font.size if hasattr(font, "size") else 12
    rows = [(t, c) for line, c in lines for t in _wrap(probe, line, font, w - 12)]
    out = Image.new("RGB", (w, h + 8 + (size + 4) * len(rows)), (12, 12, 16))
    out.paste(image, (0, 0))
    draw = ImageDraw.Draw(out)
    for i, (text, color) in enumerate(rows):
        draw.text((6, h + 4 + i * (size + 4)), text, font=font, fill=color)
    out.save(path)


def contact_sheet(images: list, columns: int = 2):
    from PIL import Image

    if not images:
        return None
    columns = max(1, min(columns, len(images)))
    rows = math.ceil(len(images) / columns)
    # Frames carry different numbers of check lines, so each row is as tall as its tallest frame.
    w = max(img.size[0] for img in images)
    heights = [max(img.size[1] for img in images[r * columns:(r + 1) * columns]) for r in range(rows)]
    tops = [sum(heights[:r]) + 4 * r for r in range(rows)]
    sheet = Image.new("RGB", (w * columns + 4 * (columns - 1), sum(heights) + 4 * (rows - 1)), (0, 0, 0))
    for i, img in enumerate(images):
        sheet.paste(img, ((i % columns) * (w + 4), tops[i // columns]))
    return sheet


# ------------------------------------------------------------------ dense checks without images
def sweep(record: dict[str, Any], poser, spans: list[tuple[float, float]], *, camera: Optional[dict[str, Any]] = None,
          width: int = 480, height: int = 270) -> dict[str, Any]:
    """Checks at every camera sample inside the real-time spans (no shading), for findings that
    depend on duration: silhouette overlap above the threshold for overlap_seconds of real time."""
    clock = poser.clock
    rate = poser.camera.fps if record.get("cameras") else 60.0
    samples = []
    for a, b in spans:
        j = math.ceil(a * rate - 1e-9)
        while j / rate <= b + 1e-9:
            samples.append(j / rate)
            j += 1
    rows = []
    for index, r in enumerate(sorted(set(samples))):
        s = clock.story(r)
        speed = clock.scale(r)
        held = held_at(clock, r)
        cam_frame, fov, shot = resolve_camera(camera, record, poser, r)
        cam = PinholeCamera(cam_frame, fov, width, height)
        poses = poser.pose(s)
        shapes = actor_shapes(poses)
        result = R.frame_checks(poses, shapes, cam, trace(shapes, cam), poser.active_contacts(s), held)
        for row in result.get("contacts", []):
            row.pop("_points_hand", None)
            row.pop("_points_surface", None)
        rows.append(dict(index=index, r=r, s=s, speed=speed, held=held, shot=shot, checks=result))
    # overlap held long enough, measured in real time
    threshold, need = R.THRESHOLDS["overlap_max"], R.THRESHOLDS["overlap_seconds"]
    run: list[dict[str, Any]] = []
    for row in rows + [None]:
        over = row is not None and (row["checks"].get("overlap") or {}).get("value", 0) > threshold
        if over and (not run or row["index"] == run[-1]["index"] + 1):
            run.append(row)
            continue
        if run and run[-1]["r"] - run[0]["r"] + 1 / rate >= need - 1e-9:
            seconds = run[-1]["r"] - run[0]["r"] + 1 / rate
            for item in run:
                if not any(f["key"] == "overlap" for f in item["checks"]["flags"]):
                    item["checks"]["flags"].append(dict(check="overlap", key="overlap", message=(
                        f"silhouettes overlap above {threshold:.0%} for {seconds:.2f} s of real time")))
        run = [row] if over else []
    for row in rows:  # flags an expectation declares expected become notes
        R.acknowledge(row["checks"], row["r"], row["s"], record.get("expectations"), clock)
    return dict(rate=rate, samples=len(rows), frames=rows, flagged=R.flagged_spans(rows),
                noted=R.flagged_spans(rows, "notes"))


def sweep_spans(clock, *, window: Optional[str] = None, held: bool = False, spec: Any = None,
                camera_track=None) -> list[tuple[float, float]]:
    """Real-time spans to sweep. spec: [r0, r1], {"shot": name}, {"window": name}, or true for the
    frame selection's own window or held spans."""
    if isinstance(spec, (list, tuple)):
        if len(spec) != 2 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                                     for v in spec) or spec[1] < spec[0]:
            raise ValueError("sweep span is [r0, r1] in real seconds with r1 >= r0")
        return [(float(spec[0]), float(spec[1]))]
    if isinstance(spec, dict):
        if "shot" in spec:
            if camera_track is None:
                raise ValueError("this scene has no game camera to find a shot in")
            return [camera_track.shot_span(spec["shot"])]
        if "window" in spec:
            w = clock.window(spec["window"])
            return [(w["rStart"], w["rEnd"])]
        raise ValueError("sweep is true, [r0, r1], {shot: name} or {window: name}")
    if window is not None:
        w = clock.window(window)
        return [(w["rStart"], w["rEnd"])]
    if held:
        return clock.held_spans(R.THRESHOLDS["held_speed"])
    return []


# ------------------------------------------------------------------ the whole call
def render_shot(record: dict[str, Any], poser, out_dir: Path, *, real_times=None, story_times=None,
                window: Optional[str] = None, held: bool = False, camera: Optional[dict[str, Any]] = None,
                width: int = 480, height: int = 270, max_frames: int = 12, checks: bool = True,
                label: str = "shot", crop_aspect: Optional[float] = None, annotate: bool = True,
                style: str = "shaded") -> dict[str, Any]:
    if not (64 <= width <= 1920 and 36 <= height <= 1080):
        raise ValueError("width 64..1920 and height 36..1080 pixels")
    clock = poser.clock
    picks, dropped = select_frames(clock, real_times=real_times, story_times=story_times, window=window, held=held,
                                   max_frames=max_frames)
    if not picks:
        raise ValueError("choose frames: real_times, story_times, window or held=true")
    out_dir.mkdir(parents=True, exist_ok=True)
    frames, images = [], []
    for index, pick in enumerate(picks):
        r = pick["r"]
        s = clock.story(r)
        speed = clock.scale(r)
        is_held = held_at(clock, r)
        cam_frame, fov, shot = resolve_camera(camera, record, poser, r)
        cam = PinholeCamera(cam_frame, fov, width, height)
        poses = poser.pose(s)
        win = clock.window_at(r)
        labels = [f"r {r:.3f}  s {s:.4f}  shot {shot}  window {win or '-'}  speed {speed:.3f}x" + ("  HELD" if is_held else ""),
                  "  ".join(f"{a}: {p.clip} f{p.frame:.2f}" + (f" pinned:{p.pinned_by}" if p.pinned_by else "")
                            for a, p in poses.items())]
        image, result, timing = render_frame(poses, cam, floor_y=poser.floor_y, contacts=poser.active_contacts(s),
                                             held=is_held, label_lines=labels, checks=checks, crop_aspect=crop_aspect,
                                             annotate=annotate, style=style,
                                             acknowledge=lambda res, r=r, s=s: R.acknowledge(
                                                 res, r, s, record.get("expectations"), clock))
        path = out_dir / f"{label}_{index:02d}_r{r:.3f}.png"
        image.save(path)
        images.append(image)
        frames.append(dict(index=index, r=r, s=s, speed=speed, held=is_held, shot=shot, window=win,
                           reason=pick["reason"], fov=fov, camera=cam_frame.components(),
                           clips={a: dict(clip=p.clip, clip_time=p.clip_time, frame=p.frame,
                                          **({"pinned_by": p.pinned_by} if p.pinned_by else {}))
                                  for a, p in poses.items()},
                           checks=result, file=str(path), seconds=round(timing["total_s"], 3),
                           timing={k: round(v, 3) for k, v in timing.items()}))
    sheet = contact_sheet(images, columns=2 if len(images) > 1 else 1)
    sheet_path = out_dir / f"{label}_sheet.png"
    sheet.save(sheet_path)
    return dict(frames=frames, sheet=str(sheet_path), width=width, height=height, picks_left_out=dropped)
