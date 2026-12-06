"""Review images an AI can read: labelled multi-view key poses, an onion-skin
motion summary with spacing trails, and speed graphs.

Rendered directly from solved samples and measured part bounds (flat-shaded
boxes; a stick figure for rigs without measured parts), so Blender and the
built-in solver produce the same evidence, quickly. These are schematic
offline views for judging poses, arcs, spacing and timing - not a substitute
for watching playback on the final model.
"""

from __future__ import annotations

import math
import os
from typing import Any, Optional

from . import kinematics as K
from .geometry import world_transforms

BACKGROUND = (30, 31, 36)
PANEL = (38, 40, 46)
GRID = (62, 65, 74)
FLOOR = (96, 100, 112)
TEXT = (226, 228, 234)
MUTED = (150, 154, 166)
ACCENT = (255, 214, 102)
HIT = (255, 92, 92)
SIDE_COLORS = {"right": (232, 132, 98), "left": (98, 156, 232), "center": (186, 188, 196)}
TRAIL_COLORS = {"right_hand": (255, 160, 64), "left_hand": (72, 214, 255), "right_foot": (230, 96, 120),
                "left_foot": (120, 120, 255), "head": (255, 232, 120), "pelvis": (230, 230, 230)}
CAMERAS = {
    # Where the camera sits relative to the character, and screen-up.
    "front": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
    "back": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "side": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "left": ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "top": ((0.0, 1.0, 0.0), (0.0, 0.0, -1.0)),
    "three_quarter": ((0.62, 0.38, -0.72), (0.0, 1.0, 0.0)),
    "three_quarter_left": ((-0.62, 0.38, -0.72), (0.0, 1.0, 0.0)),
    "low_side": ((0.74, -0.26, -0.62), (0.0, 1.0, 0.0)),  # low, 50 deg off the front: where straight arms mislead
}
VIEW_NOTES = {"front": "front (character's right on screen left)", "back": "back",
              "side": "side from character's right (facing screen right)", "left": "side from character's left",
              "top": "top (forward = up)", "three_quarter": "three-quarter",
              "three_quarter_left": "three-quarter from the left", "low_side": "low, 50 deg to the right"}


def _font(size):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


class Camera:
    def __init__(self, view: str):
        if view not in CAMERAS:
            raise ValueError(f"view must be one of {sorted(CAMERAS)}")
        position, up = CAMERAS[view]
        self.view = view
        self.look = K.vnorm(K.vscale(position, -1.0))
        up = K.vsub(up, K.vscale(self.look, K.vdot(up, self.look)))
        self.up = K.vnorm(up)
        self.right = K.vnorm(K.vcross(self.look, self.up))
        self.center = (0.0, 0.0, 0.0)
        self.scale = 1.0
        self.width = self.height = 1
        self.offset_y = 0.0
        self.light = K.vnorm(K.vadd(K.vadd(K.vscale(self.look, -0.65), K.vscale(self.up, 0.6)),
                                    K.vscale(self.right, -0.35)))

    def uv(self, p):
        d = K.vsub(p, self.center)
        return K.vdot(d, self.right), K.vdot(d, self.up), K.vdot(d, self.look)

    def fit(self, points, width, height, margin=18, top=34, bottom=8):
        us, vs = zip(*[self.uv(p)[:2] for p in points])
        du, dv = max(max(us) - min(us), 0.5), max(max(vs) - min(vs), 0.5)
        self.width, self.height = width, height
        self.scale = min((width - 2 * margin) / du, (height - top - bottom - margin) / dv)
        mid_u, mid_v = (max(us) + min(us)) / 2, (max(vs) + min(vs)) / 2
        self.center = K.vadd(self.center, K.vadd(K.vscale(self.right, mid_u), K.vscale(self.up, mid_v)))
        self.offset_y = (top - bottom) / 2

    def px(self, p, ox=0, oy=0):
        u, v, depth = self.uv(p)
        return ox + self.width / 2 + u * self.scale, oy + self.height / 2 + self.offset_y - v * self.scale, depth


# ------------------------------------------------------------------ geometry
def _side(joint: str, sides: dict[str, str]) -> str:
    if joint in sides:
        return sides[joint]
    low = joint.lower()
    if "right" in low or low.endswith(("_r", ".r")):
        return "right"
    if "left" in low or low.endswith(("_l", ".l")):
        return "left"
    return "center"


def _joint_sides(rig) -> dict[str, str]:
    from .body_pose import anatomy
    sides = {}
    for limb in anatomy(rig).limbs.values():
        for j in (*limb.joints, limb.effector):
            sides[j] = "right" if limb.side > 0 else "left"
    return sides


def frame_pose(rig, bake, frame):
    pose = {j: tuple(bake.local_quats[j][frame]) for j in bake.joints}
    return world_transforms(rig, pose, tuple(bake.root_pos[frame]))


def _parts(rig):
    out = []
    for joint, part in rig.raw.get("parts", {}).items():
        if joint not in rig.joints or len(part.get("size", [])) != 3:
            continue
        rest = part.get("rest_cframe")
        q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
        out.append((joint, K.vsub(tuple(part["center"]), rig.pivot(joint)), q, tuple(part["size"])))
    return out


BOX_FACES = (((1, 0, 0), (1, 3, 7, 5)), ((-1, 0, 0), (0, 4, 6, 2)), ((0, 1, 0), (2, 6, 7, 3)),
             ((0, -1, 0), (0, 1, 5, 4)), ((0, 0, 1), (4, 5, 7, 6)), ((0, 0, -1), (0, 2, 3, 1)))


def _polygons(rig, positions, rotations, camera: Camera, sides, parts):
    """Visible faces (or limb sticks) as (depth, points, colour, outline)."""
    polys = []
    if parts:
        for joint, offset, rest_q, size in parts:
            q = K.qmul(rotations[joint], rest_q)
            center = K.vadd(positions[joint], K.qrot(rotations[joint], offset))
            corners = []
            for i in range(8):
                local = ((1 if i & 1 else -1) * size[0] / 2, (1 if i & 2 else -1) * size[1] / 2,
                         (1 if i & 4 else -1) * size[2] / 2)
                corners.append(K.vadd(center, K.qrot(q, local)))
            base = SIDE_COLORS[_side(joint, sides)]
            for normal, idx in BOX_FACES:
                n = K.qrot(q, normal)
                if K.vdot(n, camera.look) >= -1e-6:
                    continue
                shade = 0.42 + 0.58 * max(0.0, K.vdot(n, camera.light))
                pts = [corners[i] for i in idx]
                depth = sum(camera.uv(p)[2] for p in pts) / 4
                fill = tuple(min(255, int(c * shade)) for c in base)
                polys.append((depth, pts, fill, tuple(int(c * 0.45) for c in base)))
    else:
        for joint in rig.order:
            par = rig.parent(joint)
            ends = []
            if par:
                ends.append((positions[par], positions[joint], par))
            tail = rig.leaf_tail(joint)
            if tail:
                ends.append((positions[joint], K.vadd(positions[joint], K.qrot(rotations[joint], tail)), joint))
            for a, b, owner in ends:
                depth = (camera.uv(a)[2] + camera.uv(b)[2]) / 2
                polys.append((depth, [a, b], SIDE_COLORS[_side(owner, sides)], None))
    polys.sort(key=lambda p: -p[0])
    return polys


def _draw_body(draw, rig, positions, rotations, camera, sides, parts, ox, oy, alpha=255):
    for _, pts, fill, outline in _polygons(rig, positions, rotations, camera, sides, parts):
        xy = [camera.px(p, ox, oy)[:2] for p in pts]
        colour = (*fill, alpha)
        if len(xy) == 2:
            draw.line(xy, fill=colour, width=max(3, int(camera.scale * 0.12)))
            for x, y in xy:
                r = max(2, camera.scale * 0.06)
                draw.ellipse([x - r, y - r, x + r, y + r], fill=colour)
        else:
            draw.polygon(xy, fill=colour, outline=(*outline, alpha) if outline else None)


def _draw_floor(draw, camera: Camera, ground_y, extent, ox, oy, w, h):
    if abs(camera.up[1]) > 0.99:  # floor is a horizontal line in side/front/back views
        y = camera.px((0.0, ground_y, 0.0), ox, oy)[1]
        draw.line([(ox + 4, y), (ox + w - 4, y)], fill=FLOOR, width=2)
        span = int(math.ceil(extent)) + 2
        for k in range(-span, span + 1):
            x = camera.px(K.vadd((0.0, ground_y, 0.0), K.vscale(camera.right, k)), ox, oy)[0]
            if ox + 4 < x < ox + w - 4:
                draw.line([(x, y), (x, y + 5)], fill=FLOOR, width=1)
        return
    span = int(math.ceil(extent)) + 2
    for k in range(-span, span + 1):
        for a, b in (((k, ground_y, -span), (k, ground_y, span)), ((-span, ground_y, k), (span, ground_y, k))):
            pa, pb = camera.px(a, ox, oy)[:2], camera.px(b, ox, oy)[:2]
            draw.line([pa, pb], fill=GRID if k else FLOOR, width=1)


# ------------------------------------------------------------------ selection
def trail_landmarks(rig, bake) -> dict[str, str]:
    from .body_pose import anatomy
    a = anatomy(rig)
    out = {}
    for key, limb in a.limbs.items():
        joint = limb.joints[0] if limb.rigid else limb.effector
        name = joint + "Tip"
        if name in bake.world_pos:
            out[key] = name
    if a.head and a.head + "Tip" in bake.world_pos:
        out["head"] = a.head + "Tip"
    if not out:
        tips = [n for n in bake.world_pos if n.endswith("Tip")]
        out = {n: n for n in tips[:6]}
    out["pelvis"] = rig.root_joint
    return out


def select_frames(prog, bake, limit=12, frames: Optional[list[int]] = None, window=None) -> list[int]:
    F = bake.frames
    lo, hi = window or (0, F - 1)
    if frames:
        picked = sorted({int(f) for f in frames if lo <= int(f) <= hi})
        if not picked:
            raise ValueError(f"frames must lie in {lo}..{hi}")
        return picked[:24]
    keys = {lo, hi}
    keys.update(m["frame"] for m in prog.beat_meta.values() if lo <= m["frame"] <= hi)
    hits = sorted({m.frame for m in prog.markers if m.name == "Hit" and lo <= m.frame <= hi})
    keys.update(hits)
    ordered = sorted(keys)

    def spread(items, count):
        if count <= 0 or not items:
            return []
        if len(items) <= count:
            return list(items)
        return [items[round(i * (len(items) - 1) / max(1, count - 1))] for i in range(count)]

    if len(ordered) > limit:
        # Long clips: keep the ends, at most half the panels for hits, spread the rest.
        must = {lo, hi} | set(spread(hits, max(1, limit // 2)))
        rest = [f for f in ordered if f not in must]
        ordered = sorted(must | set(spread(rest, max(0, limit - len(must)))))
    if len(ordered) < min(8, hi - lo + 1):
        extra = [lo + round(i * (hi - lo) / 7) for i in range(8)]
        ordered = sorted(set(ordered) | set(extra))[:max(limit, 8)]
    return ordered


def _labels(prog, bake):
    beat_at = {}
    for bid, meta in prog.beat_meta.items():
        beat_at.setdefault(meta["frame"], []).append(bid)
    marker_at = {}
    for m in prog.markers:
        marker_at.setdefault(m.frame, []).append(m.name + (f":{m.value}" if m.value else ""))
    paused = {f for a, b in prog.pauses for f in range(a, b + 1)}
    return beat_at, marker_at, paused


# ------------------------------------------------------------------ images
def _body_points(rig, parts, pos, rot):
    """Every pivot, leaf tip and measured part corner, for framing."""
    pts = list(pos.values())
    for joint in rig.order:
        tail = rig.leaf_tail(joint)
        if tail:
            pts.append(K.vadd(pos[joint], K.qrot(rot[joint], tail)))
    for joint, offset, rest_q, size in parts:
        q = K.qmul(rot[joint], rest_q)
        center = K.vadd(pos[joint], K.qrot(rot[joint], offset))
        for i in range(8):
            local = ((1 if i & 1 else -1) * size[0] / 2, (1 if i & 2 else -1) * size[1] / 2,
                     (1 if i & 4 else -1) * size[2] / 2)
            pts.append(K.vadd(center, K.qrot(q, local)))
    return pts


class _Scene:
    """Shared per-render data: poses, framing points and labels."""

    def __init__(self, rig, prog, bake, frames, window=None):
        self.rig, self.prog, self.bake = rig, prog, bake
        self.lo, self.hi = window or (0, bake.frames - 1)
        self.chosen = select_frames(prog, bake, frames=frames, window=(self.lo, self.hi))
        self.sides = _joint_sides(rig)
        self.parts = _parts(rig)
        self.ground_y = float(rig.raw.get("ground_y", 0.0))
        self.beat_at, self.marker_at, self.paused = _labels(prog, bake)
        span = self.hi - self.lo + 1
        self.fit_frames = sorted(set(range(self.lo, self.hi + 1, max(1, span // 60))) | set(self.chosen) | {self.hi})
        self.poses = {}
        for f in sorted(set(self.fit_frames) | set(self.chosen)):
            self.poses[f] = frame_pose(rig, bake, f)
        self.points = {f: _body_points(rig, self.parts, *self.poses[f]) for f in self.poses}
        self.extent = max(1.0, max(abs(c) for pts in self.points.values() for p in pts for c in (p[0], p[2])))

    def camera(self, view, w, h, extra=(), top=36):
        cam = Camera(view)
        pts = [p for f in self.fit_frames for p in self.points[f]]
        pts += [(p[0], self.ground_y, p[2]) for p in pts[::5]]
        cam.fit(pts + list(extra), w, h, top=top)
        return cam


def _new_panel(w, h):
    """An RGB canvas whose RGBA drawing blends (drawing on RGBA would replace pixels)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (w, h), PANEL)
    return img, ImageDraw.Draw(img, "RGBA")


def render_review(rig, prog, bake, out_dir, name, views=("side", "front"), frames=None,
                  panel=(250, 300), overview_views=("side", "front", "top"), window=None,
                  reach_envelope=None) -> dict[str, Any]:
    """window: optional (first_frame, last_frame) to review one section of a long clip.
    reach_envelope: hands ('right_hand', 'left_hand') whose reach is drawn around the shoulder:
    the circle a rigid arm's hand can land on, or the nearest and farthest reach of a bendable one."""
    from PIL import Image, ImageDraw

    os.makedirs(out_dir, exist_ok=True)
    views = list(dict.fromkeys(views))
    overview_views = list(dict.fromkeys(overview_views))
    for v in [*views, *overview_views]:
        if v not in CAMERAS:
            raise ValueError(f"views must be from {sorted(CAMERAS)}")
    if window is not None:
        lo, hi = max(0, int(window[0])), min(bake.frames - 1, int(window[1]))
        if hi <= lo:
            raise ValueError("window must cover at least two frames inside the clip")
        window = (lo, hi)
    scene = _Scene(rig, prog, bake, frames, window)
    chosen = scene.chosen
    envelopes = []
    if reach_envelope:
        from .assists import arm_reach
        from .body_pose import anatomy

        limbs = anatomy(rig).limbs
        for key in reach_envelope:
            if key not in limbs or limbs[key].kind != "arm":
                raise ValueError(f"reach_envelope names hands: {[k for k, l in limbs.items() if l.kind == 'arm']}")
            envelopes.append((limbs[key], arm_reach(rig, limbs[key])))
    w, h = panel
    cols = min(6, len(chosen))
    blocks = math.ceil(len(chosen) / cols)
    sheet = Image.new("RGB", (cols * w, blocks * len(views) * h + 30), BACKGROUND)
    small, tiny = _font(13), _font(11)
    cams = {v: scene.camera(v, w - 2, h - 2) for v in views}
    for i, f in enumerate(chosen):
        block, col = divmod(i, cols)
        for r, view in enumerate(views):
            img, draw = _new_panel(w - 2, h - 2)
            cam = cams[view]
            _draw_floor(draw, cam, scene.ground_y, scene.extent, 0, 0, w - 2, h - 2)
            pos, rot = scene.poses[f]
            _draw_body(draw, rig, pos, rot, cam, scene.sides, scene.parts, 0, 0)
            for limb, (nearest, farthest) in envelopes:
                x, y, _ = cam.px(pos[limb.joints[0]])
                color = (238, 138, 92, 170) if limb.side > 0 else (92, 152, 238, 170)
                for radius in sorted({nearest, farthest}):
                    span = radius * cam.scale
                    draw.ellipse([x - span, y - span, x + span, y + span], outline=color, width=1)
            draw.text((6, 4), f"f{f}  {f / bake.fps:.2f}s", fill=ACCENT if f in scene.marker_at else TEXT, font=small)
            if r == 0:
                tags = scene.beat_at.get(f, [])[:1] + scene.marker_at.get(f, [])[:3]
                if f in scene.paused:
                    tags.append("hit-stop")
                if tags:
                    draw.text((6, 19), " | ".join(tags)[:38],
                              fill=HIT if any(t.startswith("Hit") for t in tags) else MUTED, font=tiny)
            if col == 0:
                draw.text((w - 10, 5), view, fill=MUTED, font=tiny, anchor="ra")
            sheet.paste(img.convert("RGB"), (col * w + 1, (block * len(views) + r) * h + 1))
    draw = ImageDraw.Draw(sheet)
    span = "" if (scene.lo, scene.hi) == (0, bake.frames - 1) else f"  window f{scene.lo}-f{scene.hi}"
    footer = (f"{prog.name}  {bake.frames}f @ {bake.fps}fps ({(bake.frames - 1) / bake.fps:.2f}s){span}  |  "
              f"{'; '.join(VIEW_NOTES[v] for v in views)}  |  orange = character's right, blue = left  |  "
              f"floor ticks 1 stud")
    draw.text((8, sheet.height - 22), footer, fill=MUTED, font=small)
    sheet_path = os.path.join(out_dir, f"{name}_review.png")
    sheet.save(sheet_path, optimize=True)
    overview_path = _overview(scene, out_dir, name, overview_views)
    return dict(review_sheet=sheet_path, motion_overview=overview_path, frames=chosen, views=views,
                overview_views=overview_views, window=[scene.lo, scene.hi])


def _overview(scene, out_dir, name, views):
    from PIL import Image, ImageDraw

    rig, prog, bake = scene.rig, scene.prog, scene.bake
    pw, ph, gh = 420, 400, 360
    image = Image.new("RGB", (pw * len(views), ph + gh), BACKGROUND)
    small, tiny = _font(13), _font(11)
    trails = trail_landmarks(rig, bake)
    span = range(scene.lo, scene.hi + 1)
    hits = sorted(m.frame for m in prog.markers if m.name == "Hit" and scene.lo <= m.frame <= scene.hi)
    hero = hits[0] if hits else scene.chosen[len(scene.chosen) // 2]
    if hero not in scene.poses:
        scene.poses[hero] = frame_pose(rig, bake, hero)
    key_frames = {m["frame"] for m in prog.beat_meta.values()}
    trail_points = [bake.world_pos[n][f] for n in trails.values() for f in span]
    for i, view in enumerate(views):
        cam = scene.camera(view, pw - 2, ph - 2, extra=trail_points, top=40)
        base, draw = _new_panel(pw - 2, ph - 2)
        _draw_floor(draw, cam, scene.ground_y, scene.extent, 0, 0, pw - 2, ph - 2)
        ghosts = Image.new("RGBA", base.size, (0, 0, 0, 0))
        ghost_draw = ImageDraw.Draw(ghosts, "RGBA")
        for f in scene.chosen:
            if f != hero:
                pos, rot = scene.poses[f]
                _draw_body(ghost_draw, rig, pos, rot, cam, scene.sides, scene.parts, 0, 0, alpha=52)
        base = Image.alpha_composite(base.convert("RGBA"), ghosts).convert("RGB")
        draw = ImageDraw.Draw(base, "RGBA")
        pos, rot = scene.poses[hero]
        _draw_body(draw, rig, pos, rot, cam, scene.sides, scene.parts, 0, 0, alpha=225)
        for key, landmark in trails.items():
            colour = TRAIL_COLORS.get(key, ACCENT)
            path = [cam.px(bake.world_pos[landmark][f])[:2] for f in span]
            if len(path) > 1:
                draw.line(path, fill=(*colour, 150), width=2)
            for f, (x, y) in zip(span, path):
                r = 3.4 if f in key_frames else 1.6
                draw.ellipse([x - r, y - r, x + r, y + r], fill=(*colour, 255 if f in key_frames else 185))
        draw.text((6, 4), f"{VIEW_NOTES[view]}", fill=TEXT, font=small)
        draw.text((6, 20), f"trails: dot per frame (big = beat key); solid = f{hero}{' Hit' if hits else ''}",
                  fill=MUTED, font=tiny)
        image.paste(base.convert("RGB"), (i * pw + 1, 1))
    graph, gdraw = _new_panel(image.width - 2, gh - 2)
    _speed_graph(gdraw, prog, bake, trails, 0, 0, image.width - 2, gh - 2, scene.beat_at, scene.marker_at,
                 scene.paused, small, tiny, scene.lo, scene.hi)
    image.paste(graph.convert("RGB"), (1, ph + 1))
    path = os.path.join(out_dir, f"{name}_motion.png")
    image.save(path, optimize=True)
    return path


def speeds(bake, landmark) -> list[float]:
    p = bake.world_pos[landmark]
    return [0.0] + [K.vdist(p[f], p[f - 1]) * bake.fps for f in range(1, bake.frames)]


def _speed_graph(draw, prog, bake, trails, ox, oy, w, h, beat_at, marker_at, paused, small, tiny, lo=0, hi=None):
    left, right, top, bottom = ox + 52, ox + w - 18, oy + 70, oy + h - 46
    hi = bake.frames - 1 if hi is None else hi
    series = {k: speeds(bake, n)[lo:hi + 1] for k, n in trails.items()}
    peak = max([max(s) for s in series.values() if s] + [1.0])
    magnitude = 10 ** math.floor(math.log10(peak))
    top_value = magnitude * math.ceil(peak / magnitude)
    beat_at = {f: v for f, v in beat_at.items() if lo <= f <= hi}
    marker_at = {f: v for f, v in marker_at.items() if lo <= f <= hi}

    def x_of(f):
        return left + (right - left) * (f - lo) / max(1, hi - lo)

    def y_of(v):
        return bottom - (bottom - top) * v / top_value

    for a, b in prog.pauses:
        if b >= lo and a <= hi:
            draw.rectangle([x_of(max(a, lo)), top, x_of(min(b, hi)), bottom], fill=(255, 92, 92, 46))
    for frac in (0.25, 0.5, 0.75, 1.0):
        y = y_of(top_value * frac)
        draw.line([(left, y), (right, y)], fill=GRID, width=1)
        draw.text((left - 6, y), f"{top_value * frac:g}", fill=MUTED, font=tiny, anchor="rm")
    draw.line([(left, bottom), (right, bottom)], fill=FLOOR, width=1)
    if len(beat_at) <= 40:
        for i, (frame, beats) in enumerate(sorted(beat_at.items())):
            x = x_of(frame)
            draw.line([(x, top - 4), (x, bottom)], fill=(120, 124, 138, 90), width=1)
            anchor = "ra" if x > right - 70 else "la"
            draw.text((x + (-2 if anchor == "ra" else 2), top - 18 - 11 * (i % 2)), beats[0][:14],
                      fill=MUTED, font=tiny, anchor=anchor)
    for frame, names in sorted(marker_at.items()):
        x = x_of(frame)
        colour = HIT if any(n.startswith("Hit") for n in names) else ACCENT
        draw.line([(x, bottom), (x, bottom + 8)], fill=colour, width=3)
        draw.text((min(max(x, left + 30), right - 30), bottom + 10), names[0][:16], fill=colour, font=tiny,
                  anchor="ma")
    for key, values in series.items():
        colour = TRAIL_COLORS.get(key, ACCENT)
        pts = [(x_of(lo + i), y_of(v)) for i, v in enumerate(values)]
        if len(pts) > 1:
            draw.line(pts, fill=colour, width=2)
    start, seconds = lo / bake.fps, (hi - lo) / bake.fps
    step = 0.1 if seconds <= 1.5 else 0.25 if seconds <= 4 else 1.0 if seconds <= 12 else 5.0
    first = math.ceil(start / step - 1e-9)
    for i in range(first, int((start + seconds) / step + 1e-6) + 1):
        draw.text((x_of(i * step * bake.fps), bottom + 26), f"{i * step:g}s", fill=MUTED, font=tiny, anchor="ma")
    title = "speed (studs/s): flat = hold, spike = snap or pop, ramp = ease; red band = hit-stop"
    draw.text((ox + 10, oy + 8), title, fill=TEXT, font=small)
    labels = [(key, key.replace("_", " ")) for key in series]
    legend = sum(draw.textlength(label, font=tiny) + 24 for _, label in labels)
    # Share the title row when there is room; otherwise use a row of its own.
    row = oy + 9 if ox + 10 + draw.textlength(title, font=small) + 24 + legend < right else oy + 26
    lx = right
    for key, label in reversed(labels):
        lx -= draw.textlength(label, font=tiny) + 24
        draw.rectangle([lx, row + 2, lx + 10, row + 10], fill=TRAIL_COLORS.get(key, ACCENT))
        draw.text((lx + 14, row), label, fill=MUTED, font=tiny)
