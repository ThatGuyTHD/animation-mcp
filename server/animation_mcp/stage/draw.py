"""Pictures of a performance: solid, lit, outlined figures that intersect correctly, on a floor with a
shadow, from the game's kind of camera. Drawn with numpy and Pillow; needs no 3D program.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Optional, Sequence

from .. import kinematics as K

try:
    import numpy as np
except ImportError:  # pictures then fall back to the older flat renderer (see tools.py)
    np = None

BACK = (27, 29, 34)
FLOOR = (46, 49, 57)
GRID = (63, 67, 77)
GRID_MAIN = (88, 93, 106)
TEXT = (232, 234, 240)
MUTED = (150, 155, 168)
HIT = (255, 92, 92)
WARM = (255, 206, 92)
COLOURS = {"right": (236, 126, 82), "left": (86, 150, 238), "centre": (196, 199, 208), "head": (238, 205, 160),
           "item": (222, 226, 236)}
TRAILS = {"r_hand": (255, 168, 72), "l_hand": (86, 212, 255), "r_foot": (236, 100, 124), "l_foot": (132, 128, 255),
          "head": (255, 236, 140), "item": (255, 255, 255)}

# view -> (degrees round the character from its front toward its right, degrees up, perspective?)
VIEWS = {
    "game": (-28.0, 14.0, True),       # front, a little to its left and above: how an opponent sees it
    "game_right": (34.0, 14.0, True),
    "behind": (158.0, 18.0, True),     # over the shoulder: how its player sees it
    "front": (0.0, 3.0, False),
    "side": (90.0, 2.0, False),        # from the character's right, facing screen right
    "left": (-90.0, 2.0, False),
    "back": (180.0, 3.0, False),
    "top": (180.0, 88.0, False),       # forward is up the picture
    "low": (-24.0, -8.0, True),        # a hero shot from near the floor
}

_FACES = (((1, 0, 0), (1, 3, 7, 5)), ((-1, 0, 0), (0, 4, 6, 2)), ((0, 1, 0), (2, 6, 7, 3)),
          ((0, -1, 0), (0, 1, 5, 4)), ((0, 0, 1), (4, 5, 7, 6)), ((0, 0, -1), (0, 2, 3, 1)))


def available() -> bool:
    return np is not None


def font(size):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# ------------------------------------------------------------------ solids
class Solid:
    __slots__ = ("centre", "rot", "size", "colour", "kind")

    def __init__(self, centre, rot, size, colour, kind="part"):
        self.centre, self.rot, self.size, self.colour, self.kind = centre, rot, size, colour, kind

    def corners(self):
        m = np.array(K.mat_from_quat(self.rot))
        half = np.array(self.size) / 2
        signs = np.array([[(1 if i & 1 else -1), (1 if i & 2 else -1), (1 if i & 4 else -1)] for i in range(8)])
        return np.array(self.centre) + (signs * half) @ m.T


def _side_of(joint: str, sides: dict[str, str]) -> str:
    if joint in sides:
        return sides[joint]
    low = joint.lower()
    if "right" in low or low.endswith(("_r", ".r")):
        return "right"
    if "left" in low or low.endswith(("_l", ".l")):
        return "left"
    return "centre"


class Cast:
    """What a rig looks like: its boxes, ready to be posed."""

    def __init__(self, rig, item: Optional[dict] = None, tint=None):
        from ..body_pose import anatomy

        self.rig = rig
        self.floor = float(rig.raw.get("ground_y", 0.0))
        a = anatomy(rig)
        self.sides = {}
        for limb in a.limbs.values():
            for j in (*limb.joints, limb.effector):
                self.sides[j] = "right" if limb.side > 0 else "left"
        self.head = a.head
        self.arms = {("r" if limb.side > 0 else "l"): (limb.effector, tuple(rig.chains[limb.chain].get("effector_offset", (0, -0.3, 0))))
                     for limb in a.limbs.values() if limb.kind == "arm"}
        self.boxes = []
        humanoid = {j for limb in a.limbs.values() for j in (*limb.joints, limb.effector)} | {a.head, a.chest, a.pelvis, *a.spine, *a.neck}
        for joint, part in rig.raw.get("parts", {}).items():
            if joint not in rig.joints or len(part.get("size", [])) != 3:
                continue
            rest = part.get("rest_cframe")
            q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
            size = tuple(part["size"])
            kind = "part"
            side = _side_of(joint, self.sides)
            colour = COLOURS.get(side, COLOURS["centre"])
            if joint == a.head:
                kind, colour = "head", COLOURS["head"]
                if size[0] >= 1.8 * size[1]:  # an R6 head part is 2 x 1 x 1 and its visible mesh is not
                    size = (1.22, 1.16, 1.22)
            elif joint not in humanoid:
                kind, colour = "item", COLOURS["item"]
            if tint and kind != "head":
                colour = tuple(int(c * 0.35 + t * 0.65) for c, t in zip(colour, tint))
            self.boxes.append((joint, K.vsub(tuple(part["center"]), rig.pivot(joint)), q, size, colour, kind))
        self.item = item  # {"hand": "r", "length": 4.2}: a weapon drawn in a hand that the rig has no joint for

    def pose(self, quats, root, slides=None) -> tuple[dict, dict]:
        pos, rot = {}, {}
        rig = self.rig
        lift = (0.0, -self.floor, 0.0)
        for j in rig.order:
            par = rig.parent(j)
            q = quats.get(j, K.IDENTITY)
            if par is None:
                rot[j] = q
                pos[j] = K.vadd(K.vadd(rig.pivot(j), root), lift)
            else:
                rot[j] = K.qmul(rot[par], q)
                step = K.vsub(rig.pivot(j), rig.pivot(par))
                if slides and j in slides:
                    step = K.vadd(step, slides[j])
                pos[j] = K.vadd(pos[par], K.qrot(rot[par], step))
        return pos, rot

    def solids(self, pos, rot) -> list[Solid]:
        out = []
        for joint, offset, q, size, colour, kind in self.boxes:
            out.append(Solid(K.vadd(pos[joint], K.qrot(rot[joint], offset)), K.qmul(rot[joint], q), size, colour, kind))
        if self.item:
            side = self.item.get("hand", "r")
            joint, tail = self.arms[side]
            length = float(self.item.get("length", 4.2))
            grip = K.vadd(pos[joint], K.qrot(rot[joint], K.vadd(tail, (0.0, 0.25, 0.0))))
            out.append(Solid(K.vadd(grip, K.qrot(rot[joint], (0.0, 0.0, -length / 2 + 0.45))), rot[joint],
                             (0.12, 0.26, length), COLOURS["item"], "item"))
        return out

    def item_tip(self, pos, rot) -> Optional[K.Vec3]:
        if not self.item:
            for joint, offset, q, size, _, kind in self.boxes:
                if kind == "item":
                    far = K.vscale(K.vnorm(offset), K.vlen(offset) + max(size) / 2) if K.vlen(offset) > 1e-3 else (0, 0, -max(size) / 2)
                    return K.vadd(pos[joint], K.qrot(rot[joint], far))
            return None
        joint, tail = self.arms[self.item.get("hand", "r")]
        length = float(self.item.get("length", 4.2))
        grip = K.vadd(pos[joint], K.qrot(rot[joint], K.vadd(tail, (0.0, 0.25, 0.0))))
        return K.vadd(grip, K.qrot(rot[joint], (0.0, 0.0, -length + 0.45)))


# ------------------------------------------------------------------ camera
class Camera:
    def __init__(self, view: str = "game", centre=(0.0, 2.6, 0.0), radius: float = 3.6, aspect: float = 1.0):
        around, above, self.perspective = VIEWS[view]
        a, e = math.radians(around), math.radians(above)
        away = np.array([math.sin(a) * math.cos(e), math.sin(e), -math.cos(a) * math.cos(e)])
        self.view = view
        self.look = -away
        up = np.array([0.0, 1.0, 0.0]) if abs(above) < 85 else np.array([0.0, 0.0, -1.0])
        right = np.cross(self.look, up)
        self.right = right / np.linalg.norm(right)
        self.up = np.cross(self.right, self.look)
        self.centre = np.array(centre, float)
        self.radius = radius
        self.fov = math.radians(34.0)
        # radius is the half height the picture shows at the character
        self.distance = radius / math.tan(self.fov / 2)
        self.eye = self.centre + away * self.distance
        self.w = self.h = 1

    def size(self, w, h):
        self.w, self.h = w, h
        self.scale = h / 2 / self.radius
        self.focal = h / 2 / math.tan(self.fov / 2)

    def project(self, pts):
        """pixels x, y and a nearness that is larger closer to the camera and linear across the picture."""
        d = np.asarray(pts, float) - (self.eye if self.perspective else self.centre)
        u, v, z = d @ self.right, d @ self.up, d @ self.look
        if self.perspective:
            z = np.maximum(z, 0.2)
            return self.w / 2 + u * self.focal / z, self.h / 2 - v * self.focal / z, 1.0 / z
        return self.w / 2 + u * self.scale, self.h / 2 - v * self.scale, -z

    def floor(self):
        """World x, z of the floor under every pixel, which pixels see it, and how far across a pixel is there;
        None when the view looks along the floor."""
        px = (np.arange(self.w, dtype=np.float32) + 0.5 - self.w / 2)[None, :]
        py = (self.h / 2 - np.arange(self.h, dtype=np.float32) - 0.5)[:, None]
        r, u, k = (v.astype(np.float32) for v in (self.right, self.up, self.look))
        if self.perspective:
            px, py = px / self.focal, py / self.focal
            dy = k[1] + px * r[1] + py * u[1]
            ok = dy < -1e-3
            t = -np.float32(self.eye[1]) / np.where(ok, dy, -1.0)
            return (np.float32(self.eye[0]) + (k[0] + px * r[0] + py * u[0]) * t, np.float32(self.eye[2]) + (k[2] + px * r[2] + py * u[2]) * t, ok, t / self.focal)
        if abs(k[1]) < 0.12:
            return None
        px, py = px / self.scale, py / self.scale
        c = self.centre.astype(np.float32)
        t = -(c[1] + px * r[1] + py * u[1]) / k[1]
        x = c[0] + px * r[0] + py * u[0] + k[0] * t
        return x, c[2] + px * r[2] + py * u[2] + k[2] * t, np.ones_like(x, bool), np.full_like(x, 1.0 / self.scale)


def _triangle(colour, near, ids, tri, shade, face_id):
    (x0, y0, n0), (x1, y1, n1), (x2, y2, n2) = tri
    h, w = near.shape
    lo_x, hi_x = max(0, int(min(x0, x1, x2))), min(w - 1, int(max(x0, x1, x2)) + 1)
    lo_y, hi_y = max(0, int(min(y0, y1, y2))), min(h - 1, int(max(y0, y1, y2)) + 1)
    if lo_x > hi_x or lo_y > hi_y:
        return
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    if abs(area) < 1e-6:
        return
    xs = np.arange(lo_x, hi_x + 1) + 0.5
    ys = (np.arange(lo_y, hi_y + 1) + 0.5)[:, None]
    a = ((x1 - xs) * (y2 - ys) - (x2 - xs) * (y1 - ys)) / area
    b = ((x2 - xs) * (y0 - ys) - (x0 - xs) * (y2 - ys)) / area
    c = 1.0 - a - b
    inside = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
    if not inside.any():
        return
    n = a * n0 + b * n1 + c * n2
    patch = near[lo_y:hi_y + 1, lo_x:hi_x + 1]
    win = inside & (n > patch)
    if not win.any():
        return
    patch[win] = n[win]
    colour[lo_y:hi_y + 1, lo_x:hi_x + 1][win] = shade
    ids[lo_y:hi_y + 1, lo_x:hi_x + 1][win] = face_id


def _shadow_map(solids: Sequence[Solid], x0, z0, span, n=256):
    from PIL import Image, ImageDraw, ImageFilter

    img = Image.new("L", (n, n), 0)
    for s in solids:
        c = s.corners()
        pts = [((p[0] + 0.12 * p[1] - x0) / span * n, (p[2] + 0.06 * p[1] - z0) / span * n) for p in c]
        hull = _hull(pts)
        if len(hull) > 2:
            dark = int(max(60, 205 - 34 * max(0.0, float(c[:, 1].min()))))
            layer = Image.new("L", (n, n), 0)
            ImageDraw.Draw(layer).polygon(hull, fill=dark)
            img = Image.composite(layer, img, layer.point(lambda v: 255 if v else 0))
    return np.asarray(img.filter(ImageFilter.GaussianBlur(3)), float) / 255.0


def _hull(points):
    pts = sorted(set((round(x, 3), round(y, 3)) for x, y in points))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and (out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0]) <= 0:
                out.pop()
            out.append(p)
        return out

    lower, upper = half(pts), half(reversed(pts))
    return lower[:-1] + upper[:-1]


def render(solids: Sequence[Solid], cam: Camera, w: int, h: int, quality: int = 2, ghosts: Iterable[tuple[Sequence[Solid], float]] = ()):
    """One picture (a Pillow image, w by h)."""
    from PIL import Image

    # the floor is drawn at the picture's own size and scaled up; the figure is drawn larger and scaled down
    cam.size(w, h)
    ground = np.empty((h, w, 3), np.float32)
    ground[...] = np.array(BACK, np.float32) * np.linspace(1.12, 0.88, h, dtype=np.float32)[:, None, None]
    seen = cam.floor()
    if seen is not None:
        fx, fz, ok, pixel = seen
        fade = np.clip(1.25 - np.hypot(fx - np.float32(cam.centre[0]), fz - np.float32(cam.centre[2])) / np.float32(cam.radius * 3.4), 0.0, 1.0)
        pixel = np.maximum(pixel, 1e-4)

        def lines(x, half):
            return np.clip((half + 0.5 * pixel - x) / pixel, 0.0, 1.0) * np.minimum(1.0, 0.22 / pixel)

        grid = np.maximum(lines(np.abs(fx - np.round(fx)), 0.018), lines(np.abs(fz - np.round(fz)), 0.018))
        main = np.maximum(lines(np.abs(fx), 0.03), lines(np.abs(fz), 0.03))
        base = np.array(FLOOR, np.float32) + grid[..., None] * (np.array(GRID, np.float32) - np.array(FLOOR, np.float32))
        base += main[..., None] * (np.array(GRID_MAIN, np.float32) - base)
        span = max(10.0, cam.radius * 4.0)
        x0, z0 = cam.centre[0] - span / 2, cam.centre[2] - span / 2
        shade = _shadow_map(solids, x0, z0, span).astype(np.float32)
        n = shade.shape[0]
        far = np.abs(fx) + np.abs(fz) > 1e6
        ix = np.clip(np.where(far, -1, (fx - x0) / span * n), 0, n - 1).astype(np.int32)
        iz = np.clip(np.where(far, -1, (fz - z0) / span * n), 0, n - 1).astype(np.int32)
        base *= (1.0 - 0.72 * shade[iz, ix])[..., None]
        mix = (fade * ok)[..., None].astype(np.float32)
        ground = ground * (1 - mix) + base * mix
    else:
        y = int(h / 2 + cam.centre[1] * cam.scale)
        if 0 <= y < h:
            ground[y:, :] = np.array(FLOOR, np.float32)
            ground[y:y + 1, :] = np.array(GRID_MAIN, np.float32)
            middle = cam.centre @ cam.right
            first, last = math.floor(middle - w / 2 / cam.scale), math.ceil(middle + w / 2 / cam.scale)
            for k in range(first, last + 1):
                x = int(w / 2 + (k - middle) * cam.scale)
                if 0 <= x < w:
                    ground[y:min(h, y + 5), x:x + 1] = np.array(GRID_MAIN, np.float32)
    colour = np.repeat(np.repeat(ground, quality, axis=0), quality, axis=1) if quality > 1 else ground
    W, H = w * quality, h * quality
    cam.size(W, H)

    def draw(group, into):
        near = np.full((H, W), -np.inf)
        ids = np.full((H, W), -1, np.int32)
        light = -cam.look * 0.55 + cam.up * 0.75 - cam.right * 0.45
        light = light / np.linalg.norm(light)
        for k, s in enumerate(group):
            c = s.corners()
            px, py, n = cam.project(c)
            n = n + k * (2e-6 if cam.perspective else 6e-4)  # parts that share a surface do not flicker between each other
            m = np.array(K.mat_from_quat(s.rot))
            tone = np.array(s.colour, np.float32)
            for f, (normal, idx) in enumerate(_FACES):
                nrm = m @ np.array(normal, float)
                mid = c[list(idx)].mean(axis=0)
                view = (mid - cam.eye) if cam.perspective else cam.look
                if nrm @ view >= 0:
                    continue
                lit = 0.40 + 0.60 * max(0.0, float(nrm @ light))
                if s.kind == "item":
                    lit = 0.65 + 0.35 * lit
                tri = [(px[i], py[i], n[i]) for i in idx]
                _triangle(into, near, ids, tri[:3], tone * lit, k * 8 + f)
                _triangle(into, near, ids, (tri[0], tri[2], tri[3]), tone * lit, k * 8 + f)
            if s.kind == "head":  # eyes and a mouth, so the way it faces can be seen
                for x, y, ew, eh in ((-0.24, 0.12, 0.15, 0.30), (0.24, 0.12, 0.15, 0.30), (0.0, -0.27, 0.42, 0.09)):
                    z = -s.size[2] / 2 - 0.012
                    quad = np.array([[x - ew / 2, y - eh / 2, z], [x + ew / 2, y - eh / 2, z], [x + ew / 2, y + eh / 2, z], [x - ew / 2, y + eh / 2, z]])
                    quad = np.array(s.centre) + quad @ m.T
                    nrm = m @ np.array([0.0, 0.0, -1.0])
                    view = (quad.mean(axis=0) - cam.eye) if cam.perspective else cam.look
                    if nrm @ view >= 0:
                        continue
                    qx, qy, qn = cam.project(quad)
                    qn = qn + k * (2e-6 if cam.perspective else 6e-4)
                    tri = [(qx[i], qy[i], qn[i]) for i in range(4)]
                    dark = np.array((34, 30, 34), np.float32)
                    _triangle(into, near, ids, tri[:3], dark, k * 8 + 7)
                    _triangle(into, near, ids, (tri[0], tri[2], tri[3]), dark, k * 8 + 7)
        # outlines: where the part changes strongly, where only the face changes lightly
        part = ids // 8
        strong = np.zeros((H, W), bool)
        soft = np.zeros((H, W), bool)
        for axis in (0, 1):
            a, b = [slice(None)] * 2, [slice(None)] * 2
            a[axis], b[axis] = slice(0, -1), slice(1, None)
            a, b = tuple(a), tuple(b)
            differs = part[a] != part[b]
            strong[a] |= differs & (ids[a] >= 0)
            strong[b] |= differs & (ids[b] >= 0)
            face = (ids[a] != ids[b]) & ~differs
            soft[a] |= face
        into[strong] *= 0.22
        into[soft & ~strong] *= 0.62
        return ids

    for group, alpha in ghosts:
        layer = colour.copy()
        ids = draw(group, layer)
        colour = np.where((ids >= 0)[..., None], colour * (1 - alpha) + layer * alpha, colour)
    draw(list(solids), colour)
    img = Image.fromarray(np.clip(colour, 0, 255).astype(np.uint8), "RGB")
    return img.resize((w, h), Image.LANCZOS) if quality > 1 else img


def frame_on(points, view, w, h, pad=0.55, least=2.4) -> Camera:
    """A camera on a view that keeps every point in the picture."""
    pts = np.asarray(points, float)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    lo[1] = min(lo[1], 0.0)
    cam = Camera(view, centre=(lo + hi) / 2, radius=1.0)
    d = pts - cam.centre
    floor = np.array([[(lo[0] + hi[0]) / 2, 0.0, (lo[2] + hi[2]) / 2]]) - cam.centre
    d = np.vstack([d, floor])
    u, v = d @ cam.right, d @ cam.up
    cu, cv = (u.max() + u.min()) / 2, (v.max() + v.min()) / 2
    centre = cam.centre + cam.right * cu + cam.up * cv
    radius = max((v.max() - v.min()) / 2 + pad, ((u.max() - u.min()) / 2 + pad) * h / w, least)
    if cam.perspective:
        radius *= 1.08
    return Camera(view, centre=centre, radius=radius)
