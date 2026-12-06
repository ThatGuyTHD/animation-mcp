"""One ray caster for shot images and readability checks.

Actors are solid volumes: oriented boxes at measured part sizes, and the R6 head
as a vertical cylinder (the classic head mesh is ~1.25 studs across). The image
pass and every check intersect the same shapes with the same routines, so a hand
sunk 0.15 studs into a head looks and measures the same.

Pure Python: each shape only tests the pixels inside its projected screen bounds.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

from . import kinematics as K
from .game_context import CF

HEAD_RADIUS = 0.62
HEAD_HALF_HEIGHT = 0.625
_EPS = 1e-6


@dataclass
class Shape:
    """A convex solid in world space. kind 'box' uses half extents (hx, hy, hz); 'cylinder'
    is (radius, half height, radius) around its local Y axis."""

    kind: str
    actor: str
    part: str
    frame: CF
    half: K.Vec3
    index: int = 0

    @property
    def label(self) -> str:
        return f"{self.actor} {self.part}"

    def corners(self) -> list[K.Vec3]:
        hx, hy, hz = self.half
        return [self.frame.point((sx * hx, sy * hy, sz * hz)) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]

    def contains(self, p: K.Vec3, margin: float = 0.0) -> bool:
        x, y, z = self.frame.point_to_object(p)
        hx, hy, hz = self.half
        if self.kind == "box":
            return abs(x) <= hx + margin and abs(y) <= hy + margin and abs(z) <= hz + margin
        return abs(y) <= hy + margin and x * x + z * z <= (hx + margin) ** 2

    def interval(self, o: K.Vec3, d: K.Vec3) -> Optional[tuple[float, float, int]]:
        """Parametric interval [t0, t1] where o + t d is inside the solid, and the entry face code
        (box: +-(axis+1); cylinder: 4 side, +-5 caps), or None."""
        ol = self.frame.point_to_object(o)
        dl = self.frame.vector_to_object(d)
        if self.kind == "box":
            return _box_interval(ol, dl, self.half)
        return _cylinder_interval(ol, dl, self.half[0], self.half[1])

    def normal(self, p: K.Vec3, face: int) -> K.Vec3:
        """World normal at a surface point given the entry face code."""
        if self.kind == "box" or abs(face) == 5:
            axis = abs(face) - 1 if self.kind == "box" else 1
            local = [0.0, 0.0, 0.0]
            local[axis] = 1.0 if face > 0 else -1.0
            return self.frame.vector(tuple(local))  # type: ignore[arg-type]
        x, _, z = self.frame.point_to_object(p)
        return self.frame.vector(K.vnorm((x, 0.0, z)))

    def blocks(self, p: K.Vec3, q: K.Vec3) -> bool:
        """Whether the open segment p->q passes through the solid."""
        hit = self.interval(p, K.vsub(q, p))
        return hit is not None and hit[0] < 1 - _EPS and hit[1] > _EPS


def _box_interval(o, d, half):
    t0, t1, face = -math.inf, math.inf, 0
    for k in range(3):
        h = half[k]
        if abs(d[k]) < 1e-12:
            if abs(o[k]) > h:
                return None
            continue
        inv = 1.0 / d[k]
        a, b = (-h - o[k]) * inv, (h - o[k]) * inv
        sign = -1
        if a > b:
            a, b, sign = b, a, 1
        if a > t0:
            t0, face = a, sign * (k + 1)
        if b < t1:
            t1 = b
        if t0 > t1:
            return None
    return t0, t1, face


def _cylinder_interval(o, d, radius, half_height):
    # caps (slab in y)
    if abs(d[1]) < 1e-12:
        if abs(o[1]) > half_height:
            return None
        y0, y1, yface = -math.inf, math.inf, 0
    else:
        inv = 1.0 / d[1]
        y0, y1 = (-half_height - o[1]) * inv, (half_height - o[1]) * inv
        yface = -5
        if y0 > y1:
            y0, y1, yface = y1, y0, 5
    # side (infinite cylinder in xz)
    a = d[0] * d[0] + d[2] * d[2]
    c = o[0] * o[0] + o[2] * o[2] - radius * radius
    if a < 1e-12:
        if c > 0:
            return None
        s0, s1 = -math.inf, math.inf
    else:
        b = o[0] * d[0] + o[2] * d[2]
        disc = b * b - a * c
        if disc < 0:
            return None
        root = math.sqrt(disc)
        s0, s1 = (-b - root) / a, (-b + root) / a
    t0, face = (y0, yface) if y0 > s0 else (s0, 4)
    t1 = min(y1, s1)
    if t0 > t1:
        return None
    return t0, t1, face


# ------------------------------------------------------------------ actors as shapes
def actor_shapes(poses: dict, head_as_cylinder: bool = True) -> list[Shape]:
    """Solid volumes for every posed actor (ActorPose objects from scene.ScenePoser)."""
    shapes: list[Shape] = []
    for actor, pose in poses.items():
        parts = pose.rig.raw.get("parts", {})
        for part, info in parts.items():
            frame = pose.part_frame(part)
            if part == "Head" and head_as_cylinder and pose.rig.raw.get("rig_type") == "R6":
                shapes.append(Shape("cylinder", actor, part, frame, (HEAD_RADIUS, HEAD_HALF_HEIGHT, HEAD_RADIUS)))
            else:
                size = info["size"]
                shapes.append(Shape("box", actor, part, frame, (size[0] / 2, size[1] / 2, size[2] / 2)))
    for i, shape in enumerate(shapes):
        shape.index = i
    return shapes


# ------------------------------------------------------------------ camera
class PinholeCamera:
    """Perspective camera with Roblox's vertical field of view and look vector -Z.

    extent widens the image plane symmetrically (2 = twice as wide and tall) without moving
    the camera, used to measure how much of a silhouette falls outside the frame."""

    def __init__(self, frame: CF, fov_deg: float, width: int, height: int, extent: float = 1.0):
        if not (1 <= fov_deg < 179):
            raise ValueError("field of view must be between 1 and 179 degrees")
        self.frame, self.fov, self.width, self.height = frame, float(fov_deg), int(width), int(height)
        self.tan_y = math.tan(math.radians(self.fov) / 2) * extent
        self.tan_x = self.tan_y * width / height
        self.position = frame.p
        self.look, self.right, self.up = frame.look, frame.right, frame.up

    def ray(self, px: float, py: float) -> K.Vec3:
        """Unnormalised direction through pixel coordinates (pixel centres at +0.5)."""
        sx = (2 * px / self.width - 1) * self.tan_x
        sy = (1 - 2 * py / self.height) * self.tan_y
        return K.vadd(self.look, K.vadd(K.vscale(self.right, sx), K.vscale(self.up, sy)))

    def project(self, p: K.Vec3) -> Optional[tuple[float, float, float]]:
        d = K.vsub(p, self.position)
        z = K.vdot(d, self.look)
        if z <= 1e-4:
            return None
        sx = K.vdot(d, self.right) / z / self.tan_x
        sy = K.vdot(d, self.up) / z / self.tan_y
        return (sx + 1) * self.width / 2, (1 - sy) * self.height / 2, z

    def screen_bounds(self, points: Iterable[K.Vec3]) -> Optional[tuple[int, int, int, int]]:
        """Pixel rectangle [x0, x1) x [y0, y1) covering the points' projection, or None when it is
        entirely off screen. A convex solid wholly behind the lens is never seen; one that straddles
        the lens plane may cover any pixel."""
        xs, ys = [], []
        behind = 0
        points = list(points)
        for p in points:
            pr = self.project(p)
            if pr is None:
                behind += 1
                continue
            xs.append(pr[0])
            ys.append(pr[1])
        if behind == len(points):
            return None
        if behind:
            return 0, self.width, 0, self.height
        x0, x1 = max(0, int(math.floor(min(xs)))), min(self.width, int(math.ceil(max(xs))) + 1)
        y0, y1 = max(0, int(math.floor(min(ys)))), min(self.height, int(math.ceil(max(ys))) + 1)
        if x0 >= x1 or y0 >= y1:
            return None
        return x0, x1, y0, y1


# ------------------------------------------------------------------ the image pass
@dataclass
class Buffers:
    """Per-pixel results of one pass: nearest shape and depth, the entry face, and per-actor
    coverage at any depth (a silhouette includes what other bodies hide)."""

    width: int
    height: int
    shape: list[int]
    depth: list[float]
    face: list[int]
    coverage: dict[str, bytearray]
    head_coverage: dict[str, bytearray]


def trace(shapes: list[Shape], camera: PinholeCamera) -> Buffers:
    w, h = camera.width, camera.height
    n = w * h
    shape_buf = [-1] * n
    depth = [math.inf] * n
    face_buf = [0] * n
    coverage = {s.actor: bytearray(n) for s in shapes}
    heads = {s.actor: bytearray(n) for s in shapes if s.part == "Head"}
    ax = 2 * camera.tan_x / w
    ay = 2 * camera.tan_y / h
    base = K.vadd(camera.look, K.vadd(K.vscale(camera.right, -camera.tan_x), K.vscale(camera.up, camera.tan_y)))
    for shape in shapes:
        bounds = camera.screen_bounds(shape.corners())
        if bounds is None:
            continue
        x0, x1, y0, y1 = bounds
        ox, oy, oz = shape.frame.point_to_object(camera.position)
        b0 = shape.frame.vector_to_object(base)
        bx = shape.frame.vector_to_object(K.vscale(camera.right, ax))
        by = shape.frame.vector_to_object(K.vscale(camera.up, -ay))
        cover = coverage[shape.actor]
        head = heads.get(shape.actor) if shape.part == "Head" else None
        index = shape.index
        if shape.kind == "box":
            _trace_box(shape.half, ox, oy, oz, b0, bx, by, x0, x1, y0, y1, w, index, shape_buf, depth, face_buf,
                       cover, head)
        else:
            _trace_cylinder(shape.half[0], shape.half[1], ox, oy, oz, b0, bx, by, x0, x1, y0, y1, w, index,
                            shape_buf, depth, face_buf, cover, head)
    return Buffers(w, h, shape_buf, depth, face_buf, coverage, heads)


def _trace_box(half, ox, oy, oz, b0, bx, by, x0, x1, y0, y1, w, index, shape_buf, depth, face_buf, cover, head):
    hx, hy, hz = half
    inf = math.inf
    for py in range(y0, y1):
        fy = py + 0.5
        rx, ry, rz = b0[0] + fy * by[0], b0[1] + fy * by[1], b0[2] + fy * by[2]
        row = py * w
        for px in range(x0, x1):
            fx = px + 0.5
            dx, dy, dz = rx + fx * bx[0], ry + fx * bx[1], rz + fx * bx[2]
            t0, t1, face = -inf, inf, 0
            if dx > 1e-12 or dx < -1e-12:
                a, b = (-hx - ox) / dx, (hx - ox) / dx
                if a < b:
                    t0, t1, face = a, b, -1
                else:
                    t0, t1, face = b, a, 1
            elif ox > hx or ox < -hx:
                continue
            if dy > 1e-12 or dy < -1e-12:
                a, b = (-hy - oy) / dy, (hy - oy) / dy
                sign = -2
                if a > b:
                    a, b, sign = b, a, 2
                if a > t0:
                    t0, face = a, sign
                if b < t1:
                    t1 = b
                if t0 > t1:
                    continue
            elif oy > hy or oy < -hy:
                continue
            if dz > 1e-12 or dz < -1e-12:
                a, b = (-hz - oz) / dz, (hz - oz) / dz
                sign = -3
                if a > b:
                    a, b, sign = b, a, 3
                if a > t0:
                    t0, face = a, sign
                if b < t1:
                    t1 = b
                if t0 > t1:
                    continue
            elif oz > hz or oz < -hz:
                continue
            if t1 <= 0:
                continue
            i = row + px
            cover[i] = 1
            if head is not None:
                head[i] = 1
            if t0 > 0 and t0 < depth[i]:
                depth[i] = t0
                shape_buf[i] = index
                face_buf[i] = face


def _trace_cylinder(radius, half_height, ox, oy, oz, b0, bx, by, x0, x1, y0, y1, w, index, shape_buf, depth,
                    face_buf, cover, head):
    r2 = radius * radius
    c = ox * ox + oz * oz - r2
    for py in range(y0, y1):
        fy = py + 0.5
        rx, ry, rz = b0[0] + fy * by[0], b0[1] + fy * by[1], b0[2] + fy * by[2]
        row = py * w
        for px in range(x0, x1):
            fx = px + 0.5
            dx, dy, dz = rx + fx * bx[0], ry + fx * bx[1], rz + fx * bx[2]
            a = dx * dx + dz * dz
            if a < 1e-12:
                # looking straight along the axis
                if c > 0:
                    continue
                s0, s1 = -math.inf, math.inf
            else:
                b = ox * dx + oz * dz
                disc = b * b - a * c
                if disc < 0:
                    continue
                root = math.sqrt(disc)
                s0, s1 = (-b - root) / a, (-b + root) / a
            if dy > 1e-12 or dy < -1e-12:
                y0t, y1t = (-half_height - oy) / dy, (half_height - oy) / dy
                yface = -5
                if y0t > y1t:
                    y0t, y1t, yface = y1t, y0t, 5
            elif -half_height <= oy <= half_height:
                y0t, y1t, yface = -math.inf, math.inf, 0
            else:
                continue
            if y0t > s0:
                t0, face = y0t, yface
            else:
                t0, face = s0, 4
            t1 = y1t if y1t < s1 else s1
            if t0 > t1 or t1 <= 0:
                continue
            i = row + px
            cover[i] = 1
            if head is not None:
                head[i] = 1
            if t0 > 0 and t0 < depth[i]:
                depth[i] = t0
                shape_buf[i] = index
                face_buf[i] = face


def first_blocker(shapes: list[Shape], p: K.Vec3, q: K.Vec3, exclude: Iterable[int] = ()) -> Optional[Shape]:
    """The shape nearest p that the open segment p->q passes through (excluding some), or None."""
    skip = set(exclude)
    d = K.vsub(q, p)
    best, best_t = None, math.inf
    for shape in shapes:
        if shape.index in skip:
            continue
        hit = shape.interval(p, d)
        if hit is None:
            continue
        t0, t1, _ = hit
        if t0 < 1 - _EPS and t1 > _EPS:
            t = max(t0, 0.0)
            if t < best_t:
                best, best_t = shape, t
    return best
