"""Readability checks: what an audience can actually see in a shot.

Every check uses raycast's shapes and intersection routines, the same ones that
make the image. Per-frame values come with flags (findings to address or
acknowledge) and notes (information that never blocks).

Thresholds are frozen in THRESHOLDS; see docs/GAME_CONTEXT_PROGRESS.md for how
they were tuned (synthetic cases and C_Finale r61 through the current catch shot).
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Optional

from . import kinematics as K
from .raycast import Buffers, PinholeCamera, Shape, first_blocker, trace

# Frozen 2026-10-12 after tuning on synthetic cases and C_Finale r61 through Moonshot's current
# catch shot (every camera sample, r 6.833-7.533): hand side 0.33-0.71, surface 0.46-1.0, overlap
# <= 0.19, face cover <= 0.47, caster 77-79 deg from the lens, in frame >= 0.85. The proposed contact
# threshold of 0.5 flagged that accepted catch; 0.25 sits two samples (of 24) below its minimum.
# Re-frozen 2026-10-13 (m1-frozen-2) with the brief's M1 fallback: through the panel-fit stand-in of
# the old shot, r51's caster stands 96-97 deg from the lens, short of the 120 deg back-to-lens note,
# while r61 through the current catch shot stands 77-79 deg; side-on (90 deg) separates them, so a
# 'turned away' note starts there. Nothing else changed.
THRESHOLDS_VERSION = "m1-frozen-2"
THRESHOLDS: dict[str, float] = dict(
    held_speed=0.3,  # story speed at or below this is a held frame (freezes included)
    contact_samples=24,  # camera-facing points per contact side
    contact_visible_min=0.25,  # flag a contact when either side shows less than this share
    overlap_max=0.4,  # flag silhouette overlap above this share of the smaller silhouette...
    overlap_seconds=0.15,  # ...in any held frame, or continuously for this much real time
    face_cover_note=0.5,  # note an actor's head hidden by its own arms above this share
    upright_deg=45.0,  # facing is measured while the torso is within this of upright
    back_to_lens_deg=120.0,  # note an upright subject turned further than this from the lens in held frames
    turned_away_deg=90.0,  # ...and, short of that, one turned past side-on (the M1 fallback check)
    in_frame_min=0.8,  # flag a subject with less of its silhouette than this inside the image
    in_frame_extent=3.0,  # in-frame coverage is measured on an image plane this many times larger
)


# ------------------------------------------------------------------ contact visibility
def _box_faces(shape: Shape, axis: int, sign: int, lo: float, hi: float):
    """Real faces of the slab [lo, hi] (local coordinates along one axis) of a box: the end face
    on the `sign` side and the four side strips. The inner cut face is not a surface."""
    half = list(shape.half)
    faces = []
    # end face
    centre = [0.0, 0.0, 0.0]
    centre[axis] = sign * half[axis]
    others = [k for k in range(3) if k != axis]
    faces.append((tuple(centre), axis, sign, {others[0]: (-half[others[0]], half[others[0]]),
                                              others[1]: (-half[others[1]], half[others[1]])}))
    span = (lo, hi)
    for k in others:
        other = others[1] if k == others[0] else others[0]
        for s in (-1, 1):
            c = [0.0, 0.0, 0.0]
            c[k] = s * half[k]
            c[axis] = (span[0] + span[1]) / 2
            faces.append((tuple(c), k, s, {axis: span, other: (-half[other], half[other])}))
    return faces


def _grid_on_face(shape: Shape, centre, axis, sign, ranges, n=7):
    normal_local = [0.0, 0.0, 0.0]
    normal_local[axis] = float(sign)
    keys = sorted(ranges)
    (ka, (a0, a1)), (kb, (b0, b1)) = (keys[0], ranges[keys[0]]), (keys[1], ranges[keys[1]])
    area = (a1 - a0) * (b1 - b0) / (n * n)
    out = []
    for i in range(n):
        for j in range(n):
            p = list(centre)
            p[ka] = a0 + (a1 - a0) * (i + 0.5) / n
            p[kb] = b0 + (b1 - b0) * (j + 0.5) / n
            out.append((shape.frame.point(tuple(p)), shape.frame.vector(tuple(normal_local)), area))
    return out


def _surface_candidates(shape: Shape, n_around=72, n_height=13):
    """Points, outward normals and patch areas covering a shape's whole surface."""
    if shape.kind == "box":
        out = []
        for axis in range(3):
            others = [k for k in range(3) if k != axis]
            for sign in (-1, 1):
                centre = [0.0, 0.0, 0.0]
                centre[axis] = sign * shape.half[axis]
                ranges = {k: (-shape.half[k], shape.half[k]) for k in others}
                out += _grid_on_face(shape, tuple(centre), axis, sign, ranges, n=9)
        return out
    r, h = shape.half[0], shape.half[1]
    out = []
    side_area = (2 * math.pi * r / n_around) * (2 * h / n_height)
    for i in range(n_around):
        ang = 2 * math.pi * (i + 0.5) / n_around
        nx, nz = math.cos(ang), math.sin(ang)
        for j in range(n_height):
            y = -h + 2 * h * (j + 0.5) / n_height
            out.append((shape.frame.point((r * nx, y, r * nz)), shape.frame.vector((nx, 0.0, nz)), side_area))
    rings = 5
    for sign in (-1, 1):
        for ring in range(rings):
            rr = r * (ring + 0.5) / rings
            count = max(6, int(round(n_around * (ring + 0.5) / rings)))
            area = math.pi * ((r * (ring + 1) / rings) ** 2 - (r * ring / rings) ** 2) / count
            for i in range(count):
                ang = 2 * math.pi * (i + 0.5) / count
                out.append((shape.frame.point((rr * math.cos(ang), sign * h, rr * math.sin(ang))),
                            shape.frame.vector((0.0, float(sign), 0.0)), area))
    return out


def _distance_to_box(shape: Shape, p: K.Vec3, axis: int, lo: float, hi: float) -> float:
    """Distance from p to the part of a box between local axis coordinates lo..hi."""
    local = shape.frame.point_to_object(p)
    d2 = 0.0
    for k in range(3):
        a, b = (-shape.half[k], shape.half[k]) if k != axis else (lo, hi)
        v = local[k]
        if v < a:
            d2 += (a - v) ** 2
        elif v > b:
            d2 += (v - b) ** 2
    return math.sqrt(d2)


def _limb_end(shape: Shape, tip_world: K.Vec3, length: float):
    """(axis, sign, lo, hi): the slab of a limb box within `length` of the end its tip is on."""
    tip = shape.frame.point_to_object(tip_world)
    axis = max(range(3), key=lambda k: abs(tip[k]))
    sign = 1 if tip[axis] >= 0 else -1
    h = shape.half[axis]
    length = min(length, 2 * h)
    lo, hi = sorted((sign * (h - length), sign * h))
    return axis, sign, lo, hi


def _pick(candidates, camera_pos: K.Vec3, count: int):
    """Systematic sample of camera-facing candidates, weighted by projected solid angle,
    so the share of visible samples approximates the share of visible screen area."""
    weighted = []
    for p, n, area in candidates:
        to_cam = K.vsub(camera_pos, p)
        dist = K.vlen(to_cam)
        if dist < 1e-6:
            continue
        cos = K.vdot(n, to_cam) / dist
        if cos > 1e-3:
            weighted.append((p, area * cos / (dist * dist)))
    total = sum(w for _, w in weighted)
    if not weighted or total <= 0:
        return []
    picks, acc, k = [], 0.0, 0
    targets = [(i + 0.5) * total / count for i in range(count)]
    for p, w in weighted:
        acc += w
        while k < count and targets[k] <= acc:
            picks.append(p)
            k += 1
    while k < count:
        picks.append(weighted[-1][0])
        k += 1
    return picks


def contact_visibility(contact: dict[str, Any], poses: dict, shapes: list[Shape], camera: PinholeCamera,
                       samples: Optional[int] = None) -> dict[str, Any]:
    """How much of a declared contact the camera sees.

    hand side: camera-facing surface of the limb's last end_length studs (the part sunk
    into the other body is hidden by it, so a 0.15-stud sink tops out near 70%).
    surface side: camera-facing surface of the other part within `within` studs of that
    limb end, outside the limb. A sample shows when it lies inside the frame and its ray to the lens passes no
    other shape; blockers are named ("out of frame" for samples the image does not include)."""
    count = int(samples or THRESHOLDS["contact_samples"])
    limb_spec, surf_spec = contact["limb"], contact["surface"]
    limb = next(s for s in shapes if s.actor == limb_spec["actor"] and s.part == limb_spec["part"])
    surface = next(s for s in shapes if s.actor == surf_spec["actor"] and s.part == surf_spec["part"])
    pose = poses.get(limb_spec["actor"])
    tip_mark = pose.rig.landmarks().get(limb_spec["part"] + "Tip") if pose is not None else None
    # The limb's tip landmark decides which end is the hand; without one, its local -Y end.
    tip = pose.point(tip_mark["joint"], tip_mark["offset"]) if tip_mark else limb.frame.point((0, -limb.half[1], 0))
    axis, sign, lo, hi = _limb_end(limb, tip, limb_spec["end_length"])
    hand_candidates = []
    for centre, ax, sg, ranges in _box_faces(limb, axis, sign, lo, hi):
        hand_candidates += _grid_on_face(limb, centre, ax, sg, ranges)
    surface_candidates = [(p, n, a) for p, n, a in _surface_candidates(surface)
                          if not limb.contains(p) and _distance_to_box(limb, p, axis, lo, hi) <= surf_spec["within"]]
    result: dict[str, Any] = dict(id=contact["id"], hand_point=list(tip))
    blockers: Counter = Counter()
    camera_pos = camera.position
    for side, candidates, own in (("hand", hand_candidates, limb), ("surface", surface_candidates, surface)):
        points = _pick(candidates, camera_pos, count)
        if not points:
            result[side] = 0.0
            result[side + "_samples"] = 0
            result[side + "_note"] = "faces away from the camera"
            continue
        seen = 0
        drawn = []
        for p in points:
            pr = camera.project(p)
            if pr is None or not (0 <= pr[0] < camera.width and 0 <= pr[1] < camera.height):
                blockers[(side, "out of frame")] += 1
                drawn.append((p, False))
                continue
            blocker = first_blocker(shapes, p, camera_pos, exclude=(own.index,))
            if blocker is None:
                seen += 1
            else:
                blockers[(side, blocker.label)] += 1
            drawn.append((p, blocker is None))
        result[side] = seen / len(points)
        result[side + "_samples"] = len(points)
        result["_points_" + side] = drawn
    result["blockers"] = [dict(side=side, shape=label, samples=n) for (side, label), n in blockers.most_common()]
    return result


# ------------------------------------------------------------------ masks
def silhouette_overlap(buffers: Buffers, a: str, b: str) -> dict[str, Any]:
    """Pixels covered by both actors (at any depth) over the smaller actor's silhouette."""
    ca, cb = buffers.coverage.get(a), buffers.coverage.get(b)
    if ca is None or cb is None:
        return dict(value=0.0, pixels=0)
    na, nb = sum(ca), sum(cb)
    both = sum(1 for x, y in zip(ca, cb) if x and y)
    smaller = min(na, nb)
    return dict(value=both / smaller if smaller else 0.0, pixels=both, silhouettes={a: na, b: nb})


def face_cover(buffers: Buffers, shapes: list[Shape], actor: str) -> Optional[dict[str, Any]]:
    """Share of an actor's head silhouette whose nearest surface is that actor's own arm."""
    head = buffers.head_coverage.get(actor)
    if head is None:
        return None
    arms = {s.index for s in shapes if s.actor == actor and s.part in ("Right Arm", "Left Arm")}
    total = covered = 0
    for i, flag in enumerate(head):
        if flag:
            total += 1
            if buffers.shape[i] in arms:
                covered += 1
    if total == 0:
        return dict(value=None, pixels=0)
    return dict(value=covered / total, pixels=total)


def in_frame(shapes: list[Shape], camera: PinholeCamera) -> dict[str, dict[str, Any]]:
    """Share of each actor's silhouette inside the image, measured on a larger image plane."""
    extent = THRESHOLDS["in_frame_extent"]
    cw, ch = max(16, int(camera.width * extent / 4)), max(9, int(camera.height * extent / 4))
    wide = PinholeCamera(camera.frame, camera.fov, cw, ch, extent=extent)
    buffers = trace(shapes, wide)
    x0, x1 = int(round(cw * (1 - 1 / extent) / 2)), int(round(cw * (1 + 1 / extent) / 2))
    y0, y1 = int(round(ch * (1 - 1 / extent) / 2)), int(round(ch * (1 + 1 / extent) / 2))
    out = {}
    for actor, mask in buffers.coverage.items():
        total = inside = edge = 0
        for i, flag in enumerate(mask):
            if not flag:
                continue
            total += 1
            x, y = i % cw, i // cw
            if x0 <= x < x1 and y0 <= y < y1:
                inside += 1
            if x in (0, cw - 1) or y in (0, ch - 1):
                edge += 1
        out[actor] = dict(value=(inside / total) if total else 0.0, pixels=total, inside=inside,
                          **({"beyond_measured_extent": True} if edge else {}))
    for actor in {s.actor for s in shapes} - set(out):
        out[actor] = dict(value=0.0, pixels=0, inside=0)
    return out


# ------------------------------------------------------------------ facing
def _horizontal(v: K.Vec3) -> Optional[K.Vec3]:
    h = (v[0], 0.0, v[2])
    return K.vnorm(h) if K.vlen(h) > 1e-6 else None


def _angle_deg(a: K.Vec3, b: K.Vec3) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(a, b)))))


def facing(poses: dict, camera_pos: K.Vec3) -> dict[str, dict[str, Any]]:
    """Which way each upright torso faces, in the ground plane: degrees from the lens (0 =
    facing it, 180 = back to it) and from the partner's head centre."""
    out = {}
    names = list(poses)
    for actor, pose in poses.items():
        torso = pose.part_frame("Torso") if "Torso" in pose.rig.raw.get("parts", {}) else None
        if torso is None:
            continue
        tilt = _angle_deg(K.vnorm(torso.up), (0.0, 1.0, 0.0))
        row: dict[str, Any] = dict(upright=tilt <= THRESHOLDS["upright_deg"], torso_tilt_deg=tilt)
        forward = _horizontal(torso.look)
        if row["upright"] and forward is not None:
            to_lens = _horizontal(K.vsub(camera_pos, torso.p))
            if to_lens is not None:
                row["lens_deg"] = _angle_deg(forward, to_lens)
            for other in names:
                if other == actor:
                    continue
                head = poses[other].point("Head", (0.0, 0.5, 0.0)) if "Head" in poses[other].rig.joints else poses[other].root.p
                to_partner = _horizontal(K.vsub(head, torso.p))
                if to_partner is not None:
                    row["partner_deg"] = _angle_deg(forward, to_partner)
                    row["partner"] = other
                    break
        out[actor] = row
    return out


# ------------------------------------------------------------------ one frame
def frame_checks(poses: dict, shapes: list[Shape], camera: PinholeCamera, buffers: Buffers,
                 contacts: list[dict[str, Any]], held: bool) -> dict[str, Any]:
    """All checks for one frame, with the flags and notes their thresholds raise."""
    th = THRESHOLDS
    flags: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    out: dict[str, Any] = dict(held=held)
    contact_rows = []
    for contact in contacts:
        row = contact_visibility(contact, poses, shapes, camera)
        contact_rows.append(row)
        hidden = [side for side in ("hand", "surface") if row[side] < th["contact_visible_min"]]
        if hidden:
            causes = list(dict.fromkeys(b["shape"] for b in row["blockers"] if b["side"] in hidden))
            by = [c for c in causes if c != "out of frame"][:2]
            reasons = ([f"blocked by {', '.join(by)}"] if by else []) + (
                ["partly out of frame"] if "out of frame" in causes else [])
            reasons += [row[f"{side}_note"] for side in hidden if row.get(f"{side}_note")]
            flags.append(dict(check="contact", key=f"contact:{contact['id']}", contact=contact["id"], sides=hidden,
                              message=f"{contact['id']} hidden: " + ", ".join(
                                  f"{side} {row[side]:.0%} visible" for side in hidden)
                              + "".join(f"; {r}" for r in reasons)))
    out["contacts"] = contact_rows
    actors = list(poses)
    if len(actors) >= 2:
        ov = silhouette_overlap(buffers, actors[0], actors[1])
        ov["pair"] = actors[:2]
        out["overlap"] = ov
        if held and ov["value"] > th["overlap_max"]:
            flags.append(dict(check="overlap", key="overlap", message=(
                f"silhouettes overlap {ov['value']:.0%} of the smaller one in a held frame")))
    out["face_cover"] = {}
    for actor in actors:
        fc = face_cover(buffers, shapes, actor)
        if fc is None:
            continue
        out["face_cover"][actor] = fc
        if fc["value"] is not None and fc["value"] > th["face_cover_note"]:
            notes.append(dict(check="face_cover", key=f"face_cover:{actor}",
                              message=f"{actor}'s own arms cover {fc['value']:.0%} of its head"))
    out["facing"] = facing(poses, camera.position)
    out["in_frame"] = in_frame(shapes, camera)
    for actor, row in out["facing"].items():
        if not (out["in_frame"].get(actor) or {}).get("inside"):
            continue  # a body the shot does not show faces nowhere in it
        if held and row.get("upright") and row.get("lens_deg", 0) > th["back_to_lens_deg"]:
            notes.append(dict(check="facing", key=f"back_to_lens:{actor}",
                              message=f"{actor} has its back to the lens ({row['lens_deg']:.0f} deg) in a held frame"))
        elif held and row.get("upright") and row.get("lens_deg", 0) > th["turned_away_deg"]:
            notes.append(dict(check="facing", key=f"turned_away:{actor}",
                              message=f"{actor} is turned away from the lens, past side-on ({row['lens_deg']:.0f} deg), "
                                      "in a held frame"))
    # Subjects: both bodies of a contact the shot is about, and anyone partly in view. A body
    # wholly out of view and in no active contact is simply not in this shot.
    subjects = {side["actor"] for c in contacts for side in (c["limb"], c["surface"])}
    subjects |= {actor for actor, row in out["in_frame"].items() if row.get("inside")}
    for actor, row in out["in_frame"].items():
        row["subject"] = actor in subjects
        if actor in subjects and row["value"] < th["in_frame_min"]:
            share = math.floor(row["value"] * 100) / 100
            flags.append(dict(check="in_frame", key=f"in_frame:{actor}",
                              message=(f"{actor} is out of frame" if row["value"] == 0 else
                                       f"only {share:.0%} of {actor}'s silhouette is in frame")))
    out["flags"], out["notes"] = flags, notes
    return out


def in_span(exp: dict[str, Any], r: float, s: float, clock) -> bool:
    """Whether real time r (story s) lies in an expectation's span (no span: everywhere)."""
    span = exp.get("span") or {}
    if "story" in span and not (span["story"][0] - 1e-9 <= s <= span["story"][1] + 1e-9):
        return False
    if "real" in span and not (span["real"][0] - 1e-9 <= r <= span["real"][1] + 1e-9):
        return False
    if "window" in span:
        w = clock.window(span["window"])
        if not (w["rStart"] - 1e-9 <= r <= w["rEnd"] + 1e-9):
            return False
    return True


def _covers(exp: dict[str, Any], flag: dict[str, Any]) -> bool:
    """Whether an expectation's check is the one a (non-contact) default flag raises."""
    if exp["check"] == "in_frame":
        return flag.get("key") == f"in_frame:{exp.get('actor')}"
    if exp["check"] == "overlap":
        return flag.get("key") == "overlap"
    return False


def _acknowledged_by(flag: dict[str, Any], checks: dict[str, Any], r: float, s: float,
                     expectations: list[dict[str, Any]], clock) -> Optional[str]:
    """The expectation(s) declaring a default flag expected, or None. Each has acknowledge=true, checks
    what raised the flag, and holds its value in range inside its span. A contact flag needs each hidden
    side declared: contact_hand speaks for the hand side only, contact_surface for the surface side."""
    def holds(exp, contact=None):
        if not exp.get("acknowledge") or not in_span(exp, r, s, clock):
            return False
        value = check_value(checks, dict(exp, contact=exp.get("contact") or contact))
        return value is not None and exp["range"][0] <= value <= exp["range"][1]

    if flag.get("check") == "contact":
        by = []
        for side in flag.get("sides", ("hand", "surface")):
            exp = next((e for e in expectations if e["check"] == f"contact_{side}"
                        and e.get("contact") in (None, flag.get("contact")) and holds(e, flag.get("contact"))), None)
            if exp is None:
                return None
            by.append(exp["id"])
        return ", ".join(dict.fromkeys(by))
    return next((exp["id"] for exp in expectations if _covers(exp, flag) and holds(exp)), None)


def acknowledge(checks: dict[str, Any], r: float, s: float, expectations: Optional[list[dict[str, Any]]],
                clock) -> None:
    """Default flags an expectation with acknowledge=true declares expected (its check, inside its span,
    the value within its range) move to the notes, naming it."""
    if not expectations or not checks.get("flags"):
        return
    kept = []
    for flag in checks["flags"]:
        by = _acknowledged_by(flag, checks, r, s, expectations, clock)
        if by is None:
            kept.append(flag)
        else:
            checks.setdefault("notes", []).append(dict(flag, message=f"{flag['message']} (expected: {by})",
                                                       acknowledged=by))
    checks["flags"] = kept


def expectation_findings(expectations: list[dict[str, Any]], frames: list[dict[str, Any]], clock) -> list[dict[str, Any]]:
    """Spans of consecutive frames whose check values fall outside a declared expectation range."""
    findings = []
    for exp in expectations:
        run: list[dict[str, Any]] = []
        for frame in frames:
            if not in_span(exp, frame["r"], frame["s"], clock):
                continue
            value = check_value(frame["checks"], exp)
            if value is None:
                continue
            lo, hi = exp["range"]
            if lo <= value <= hi:
                continue
            last = findings[-1] if findings and findings[-1]["expectation"] == exp["id"] else None
            if last is not None and last["_index"] == frame.get("index", -2) - 1:
                last.update(r1=frame["r"], s1=frame["s"], _index=frame.get("index"), frames=last["frames"] + 1)
                last["worst"] = value if abs(value - (lo + hi) / 2) > abs(last["worst"] - (lo + hi) / 2) else last["worst"]
            else:
                findings.append(dict(check="expectation", key=f"expect:{exp['id']}", expectation=exp["id"],
                                     r0=frame["r"], r1=frame["r"], s0=frame["s"], s1=frame["s"], frames=1,
                                     worst=value, _index=frame.get("index"),
                                     message=f"{exp['check']}{' of ' + exp['actor'] if exp.get('actor') else ''} "
                                             f"outside {lo:g}..{hi:g}"))
    for f in findings:
        f.pop("_index", None)
        f["message"] += f" (worst {f['worst']:.3g})"
    return findings


def check_value(checks: dict[str, Any], exp: dict[str, Any]) -> Optional[float]:
    name, actor = exp["check"], exp.get("actor")
    if name in ("contact_hand", "contact_surface"):
        side = "hand" if name == "contact_hand" else "surface"
        rows = [c for c in checks.get("contacts", []) if exp.get("contact") in (None, c["id"])]
        return min((c[side] for c in rows), default=None)
    if name == "overlap":
        return (checks.get("overlap") or {}).get("value")
    if name == "face_cover":
        return ((checks.get("face_cover") or {}).get(actor) or {}).get("value")
    if name in ("facing_lens", "facing_partner"):
        return ((checks.get("facing") or {}).get(actor) or {}).get("lens_deg" if name == "facing_lens" else "partner_deg")
    if name == "in_frame":
        return ((checks.get("in_frame") or {}).get(actor) or {}).get("value")
    return None


def flagged_spans(frames: list[dict[str, Any]], kind: str = "flags") -> list[dict[str, Any]]:
    """Consecutive frames raising the same finding key, as real/story spans."""
    spans: dict[str, list[dict[str, Any]]] = {}
    for frame in frames:
        for item in frame["checks"].get(kind, []):
            rows = spans.setdefault(item["key"], [])
            if rows and rows[-1]["last_index"] == frame["index"] - 1:
                rows[-1].update(r1=frame["r"], s1=frame["s"], last_index=frame["index"], frames=rows[-1]["frames"] + 1)
            else:
                rows.append(dict(key=item["key"], check=item["check"], r0=frame["r"], r1=frame["r"], s0=frame["s"],
                                 s1=frame["s"], frames=1, last_index=frame["index"], message=item["message"]))
    out = []
    for rows in spans.values():
        for row in rows:
            row.pop("last_index")
            out.append(row)
    return sorted(out, key=lambda r: (r["r0"], r["key"]))
