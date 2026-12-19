"""What a director would say about a take: the timing as lines, what lands, what does not read, and the
edit that would fix it. Few notes, worst first; a deliberate choice may break any of them."""

from __future__ import annotations

import math
from typing import Any, Optional

from .. import kinematics as K
from .model import SIDES
from .sheet import COVERS, part_name, part_names


def _track(perf, limb: str):
    side = limb[0]
    rows = perf.hands if limb.endswith("hand") else perf.feet
    return [r[side] for r in rows]


def _speed(track, f, fps, back=3):
    return max((K.vdist(track[k], track[k - 1]) * fps for k in range(max(1, f - back), min(len(track), f + 1))), default=0.0)


def _shape(perf, f):
    """The figure on a frame, measured from its own spot, for comparing silhouettes."""
    b = perf.body[f]
    spot = (b["x"], b["y"], -b["z"])
    pts = [perf.hands[f][s] for s in SIDES] + [perf.feet[f][s] for s in SIDES] + [perf.root[f]]
    return [K.vsub(p, spot) for p in pts]


def contrast(perf, a, b) -> tuple[float, float]:
    """How different the figure is on two frames: how far its hands, feet and body moved, on average and at most."""
    far = [K.vdist(p, q) for p, q in zip(_shape(perf, a), _shape(perf, b))]
    return sum(far) / len(far), max(far)


def chart(sheet, perf) -> list[str]:
    """The timing chart as it plays."""
    out = []
    prev = None
    for pose in sheet.poses:
        bits = []
        if prev is not None:
            bits.append(f"{pose.move} {pose.arrive - prev.leave}" if pose.move != "cut" else "cut")
        if pose.stop:
            bits.append(f"frozen {pose.stop}")
        if pose.hold:
            bits.append(f"hold {pose.hold}")
        if pose.keys is not None:
            bits.append(f"a breakdown for {', '.join(part_names(pose.keys))}")
        own: dict[str, str] = {}
        for g, part in pose.timing.items():
            own[part_name(g)] = " ".join(x for x in (f"{part.late:+g}" if part.late else "", f"in {part.into}" if part.into else "", part.move, part.ease) if x) or "on time"
        bits += [f"{name} {how}" for name, how in own.items()]
        line = f"  f{pose.arrive:<4}{pose.id:<12} {', '.join(bits)}"
        for limb in pose.hit:
            if limb in ("r_hand", "l_hand", "r_foot", "l_foot"):
                v = _speed(_track(perf, limb), pose.arrive, sheet.fps)
                line += f"  HIT {limb} at {v:.0f} studs/s"
                if limb.endswith("hand"):
                    line += f", reach {perf.reach[pose.arrive][limb[0]]:.2f}"
            else:
                line += f"  HIT {limb}"
        out.append(line.rstrip())
        prev = pose
    if sheet.loop:
        out.append(f"  f{sheet.frames - 1:<4}{sheet.poses[0].id:<12} {sheet.poses[0].move} {sheet.close} back to the start")
    return out


def _limb_notes(sheet, perf, puppet):
    """Flag local limb changes even when the hand or foot path looks fine."""
    from . import fx

    if puppet.rigid:
        return
    skip = {p.arrive for p in sheet.poses if p.move == "cut" or p.ease == "constant"}
    for step in fx.place(sheet)[0]:
        skip.update(range(step.start, step.end + 2))
    worst = {}
    for (kind, side), limb in puppet.limbs.items():
        group = f"{side}_{kind}"
        if sheet.parts != "all" and (kind == "leg" or sheet.parts not in ("upper", "arms", group)):
            continue
        ignored = skip | {p.arrive for p in sheet.poses if group in p.timing and
                          (p.timing[group].move == "cut" or p.timing[group].ease == "constant")}
        for f in range(1, sheet.frames):
            if f in ignored:
                continue
            for joint in (*limb.joints, limb.effector):
                angle = K.q_angle_deg(perf.quats[f - 1][joint], perf.quats[f][joint])
                if angle > max(45.0, min(105.0, 65.0 * 60 / sheet.fps)):
                    worst[kind] = max(worst.get(kind, (0,)), (angle, f, joint, group))
    for angle, f, joint, group in sorted(worst.values(), reverse=True):
        yield (f"Check {joint} at f{f - 1}–{f} ({f / sheet.fps:.2f} s). It turns {angle:.0f} degrees in one frame. "
               f"Add a {group} breakdown along the arc or give the move more frames.")


def review(sheet, perf, puppet, rig, bake, travel: str = "clip") -> list[str]:
    """Notes, worst first. travel "game": the game moves the character, so where the clip ends is meant."""
    from . import draw as D

    fps, poses, last = sheet.fps, sheet.poses, sheet.frames - 1
    acted = sheet.style["name"] not in ("natural", "exact", "floaty", "robot")  # quiet styles may be quiet
    notes: list[tuple[float, str]] = []

    def say(weight, text):
        notes.append((weight, text))

    # -- what lands
    for pose in poses:
        for limb in pose.hit:
            if limb not in ("r_hand", "l_hand", "r_foot", "l_foot"):
                continue
            v = _speed(_track(perf, limb), pose.arrive, fps)
            if v < 28 and pose.move not in ("slow", "drift", "float"):
                say(8, f"'{pose.id}': the {limb} lands at only {v:.0f} studs/s (a good hit is 60+). Draw it further back in the pose before, "
                       f"or get there in fewer frames (in: {max(2, min(5, pose.into - 2))}).")
            elif limb.endswith("hand") and perf.reach[pose.arrive][limb[0]] < 0.9:
                say(5, f"'{pose.id}': the arm is bent back (reach {perf.reach[pose.arrive][limb[0]]:.2f}) as it lands; reach 1.2-1.35 reads as a hit.")
    for text in perf.said:
        say(9, text)
    for text in _limb_notes(sheet, perf, puppet):
        say(10, text)
    if sheet.unheard:
        ids = ", ".join(f"'{i}'" for i in sheet.unheard[:4])
        say(9, f"it moves only {COVERS[sheet.parts]}, so what {ids} {'say' if len(sheet.unheard) > 1 else 'says'} about the rest is left out (parts: \"all\" puts it back).")
    # -- silhouettes
    whole = [p for p in poses if p.keys is None]  # a breakdown is on the way to a pose, not one of its own
    for a, b in zip(whole, whole[1:]):
        c, most = contrast(perf, a.leave if a.leave < b.arrive else a.arrive, b.arrive)
        if c < 0.26 and most < 0.6 and b.move not in ("drift",) and 3 <= b.arrive - a.leave < 40 and (acted or b.hit):
            say(6 if b.hit else 4, f"'{a.id}' to '{b.id}' hardly changes the figure. Push '{b.id}' (more turn, lean or reach; another stance) or drop it.")
    # -- balance and contact
    for pose in poses:
        f = min(last, pose.arrive)
        for side in SIDES:
            short = perf.short[f][side]
            if short > 0.34:
                say(4, f"'{pose.id}': the {'right' if side == 'r' else 'left'} foot is dragged {short:.1f} studs in to reach. "
                       "Bring that foot closer, or lower and turn the body less.")
        if perf.body[f]["capped"] > 0.2:
            say(5, f"'{pose.id}': body up is held {perf.body[f]['capped']:.1f} lower than asked; planted feet cannot reach higher. Leave the floor with go: [right, up, forward].")
    # -- through the floor, through itself
    if D.available():
        cast = D.Cast(rig)
        low: dict[str, tuple[float, int]] = {}
        inside: dict[str, list[int]] = {}
        legs = {puppet.limb["leg", s] for s in SIDES} if puppet.rigid else set()
        for f in range(0, sheet.frames, 2):
            pos, rot = cast.pose(perf.quats[f], perf.root[f], perf.slides[f])
            for joint, offset, q, size, _, kind in cast.boxes:
                centre = K.vadd(pos[joint], K.qrot(rot[joint], offset))
                m = K.mat_from_quat(K.qmul(rot[joint], q))
                y = centre[1] - sum(abs(m[1][i]) * size[i] / 2 for i in range(3))
                if y < low.get(joint, (0.0, 0))[0]:
                    low[joint] = (y, f)
            if puppet.rigid:
                chest, cq = pos[puppet.torso], K.qconj(rot[puppet.torso])
                for side in SIDES:
                    v = K.qrot(cq, K.vsub(perf.hands[f][side], chest))
                    if abs(v[0]) < 0.8 and abs(v[1]) < 0.85 and abs(v[2]) < 0.32:
                        inside.setdefault(side, []).append(f)
        for joint, (y, f) in low.items():
            if y < (-0.62 if joint in legs else -0.42):
                say(6, f"the {joint} goes {-y:.1f} studs through the floor around f{f}; raise the body (less drop) or that limb.")
        for side, frames in inside.items():
            if len(frames) >= 4:
                say(5, f"the {'right' if side == 'r' else 'left'} fist is inside the chest around f{frames[0]}-{frames[-1]}; aim it further out or ahead.")
    # -- the end
    end, start = perf.body[last], perf.body[0]
    gone = math.hypot(end["x"] - start["x"], end["z"] - start["z"])
    turned = (end["face"] - start["face"] + 180) % 360 - 180
    if travel == "game":
        gone = turned = 0.0
    if not sheet.loop and (gone > 0.35 or abs(turned) > 12 or abs(end["y"] - start["y"]) > 0.2):
        where = []
        if gone > 0.35:
            where.append(f"{gone:.1f} studs from where it began")
        if abs(turned) > 12:
            where.append(f"turned {turned:.0f} degrees")
        if abs(end["y"] - start["y"]) > 0.2:
            where.append(f"{end['y'] - start['y']:.1f} studs off the floor")
        say(7, f"it ends {' and '.join(where)}, so in a game it snaps back when the clip stops. Let the game carry the character "
               "(edit: {\"set\": {\"travel\": \"game\"}}), or bring go and face home before the end.")
    returns_home = gone < 0.05 and abs(turned) < 1 and contrast(perf, 0, last)[1] < 0.08
    if not sheet.loop and not returns_home and poses[-1].hold < 4 and len(poses) > 1:
        say(3, f"it stops the frame it reaches '{poses[-1].id}'; hold 8-14 lets it settle.")
    # -- rhythm
    intos = [b.arrive - a.leave for a, b in zip(whole, whole[1:]) if b.move != "cut"]
    if len(intos) >= 4 and max(intos) < 1.7 * max(1, min(intos)):
        say(6, f"every move takes {min(intos)}-{max(intos)} frames, an even beat. Make some snap (2-5) and some build (20-40).")
    in_flight = any(p.state.root[1] > 0.5 and p.move in ("drift", "flight") for p in poses)
    if len(poses) >= 4 and not in_flight and not sheet.loop and not any(p.hold >= 5 or p.stop for p in poses[:-1]):
        say(5, "nothing is held, so no pose gets read. Hold the one that matters 6-12 frames.")
    tracks = [_track(perf, limb) for limb in ("r_hand", "l_hand", "r_foot", "l_foot")] + [perf.root]
    still = 0
    for f in range(1, sheet.frames):
        moving = max(K.vdist(t[f], t[f - 1]) for t in tracks) * fps
        still = still + 1 if moving < 0.25 else 0
        if still == 40:
            say(3, f"nothing moves at all from about f{f - 39}; give the hold an effect (breathe, sway, shake) or shorten it.")
    # -- parts nobody is using
    if len(poses) >= 4:
        for side, word in (("r", "right"), ("l", "left")):
            spread = max(K.vdist(K.vsub(perf.hands[p.arrive][side], perf.root[p.arrive]), K.vsub(perf.hands[0][side], perf.root[0])) for p in poses)
            if spread < 0.45 and not sheet.loop and acted:
                say(4, f"the {word} arm does nothing all clip; it can wind against the action, reach, or fling out on the hit.")
        feet = max(max(K.vdist(perf.feet[p.arrive][s], perf.feet[0][s]) for s in SIDES) for p in poses)
        turn = max(abs(perf.body[p.arrive]["turn"] - perf.body[0]["turn"]) for p in poses)
        if feet < 0.3 and turn > 30 and sheet.parts == "all":
            say(5, "the feet never move while the body throws itself about: step, lunge or lift a knee into it.")
    notes.sort(key=lambda n: -n[0])
    return [text for _, text in notes]


def summary(sheet, perf) -> str:
    seconds = (sheet.frames - 1) / sheet.fps
    top = max(b["y"] for b in perf.body)
    extra = f", {top:.1f} studs up" if top > 0.3 else ""
    far = max(math.hypot(b["x"], b["z"]) for b in perf.body)
    if far > 0.3:
        extra += f", travels {far:.1f}"
    only = f", only {COVERS[sheet.parts]}" if sheet.parts != "all" else ""
    return f"{sheet.name}: {sheet.frames} frames, {seconds:.2f} s{extra}{', loops' if sheet.loop else ''}, style {sheet.style['name']}{only}"


def text(sheet, perf, puppet, rig, bake, limit: int = 6, repeats: Optional[list[str]] = None, travel: str = "clip") -> str:
    lines = [summary(sheet, perf), *chart(sheet, perf)]
    found = review(sheet, perf, puppet, rig, bake, travel)
    for r in repeats or []:
        found.insert(min(1, len(found)), r)
    if found:
        lines.append("notes:")
        lines += [f"  - {n}" for n in found[:limit]]
        if len(found) > limit:
            lines.append(f"  ({len(found) - limit} smaller notes not shown)")
    else:
        lines.append("notes: nothing mechanical. Judge it by the picture.")
    return "\n".join(lines)


def table(sheet, perf, every: int = 0, window: Optional[tuple[int, int]] = None, limit: int = 40) -> str:
    """The clip as numbers, a row a frame, in the terms poses are written in."""
    lo, hi = window or (0, sheet.frames - 1)
    lo, hi = max(0, lo), min(sheet.frames - 1, hi)
    step = every or max(1, math.ceil((hi - lo + 1) / limit))
    rows = sorted(set(range(lo, hi + 1, step)) | {p.arrive for p in sheet.poses if lo <= p.arrive <= hi})
    names = {p.arrive: p.id for p in sheet.poses}
    out = ["frame pose         go right/up/fwd     body r/up/f        turn lean tilt | r hand r/u/f        l hand r/u/f       | r foot r/u/f       l foot r/u/f"]

    def v(p):
        return f"{p[0]:5.2f} {p[1]:5.2f} {-p[2]:5.2f}"

    for f in rows:
        b = perf.body[f]
        out.append(f"{f:<5} {names.get(f, ''):<12} {b['x']:5.2f} {b['y']:5.2f} {b['z']:5.2f}   {b['right']:5.2f} {b['up']:5.2f} {b['forward']:5.2f}  "
                   f"{b['turn']:5.0f} {b['lean']:4.0f} {b['tilt']:4.0f} | {v(perf.hands[f]['r'])}   {v(perf.hands[f]['l'])} | {v(perf.feet[f]['r'])}   {v(perf.feet[f]['l'])}")
    out.append("studs: right, up from the floor, forward, from where the character started; degrees: turn + right, lean + forward, tilt + right")
    return "\n".join(out)


def as_dict(sheet) -> dict[str, Any]:
    return {p.id: dict(reached=p.arrive, left=p.leave, frozen=p.stop) for p in sheet.poses}
