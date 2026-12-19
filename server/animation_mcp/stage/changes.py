"""What an edit did: which parts of the body moved, when and how far, and what it did to the timing. So whoever
made it can see that it did what was meant, and nothing else."""

from __future__ import annotations

from bisect import bisect_right

from .. import kinematics as K

SEEN = 0.06      # studs; less is not seen
SEEN_TURN = 2.0  # degrees


def anchors(was, now) -> list[tuple[int, int]]:
    """Moments two versions of a clip share: (frame now, frame before), in order."""
    before = {p.id: p for p in was.poses}
    out = [(0, 0)]
    for p in now.poses:
        q = before.get(p.id)
        if q is None:
            continue
        for a, b in ((p.arrive, q.arrive), (p.leave, q.leave)):
            if a > out[-1][0] and b > out[-1][1]:
                out.append((a, b))
    end = (now.frames - 1, was.frames - 1)
    if end[0] > out[-1][0] and end[1] > out[-1][1]:
        out.append(end)
    return out


def partner(marks: list[tuple[int, int]], f: int) -> int:
    """The frame before the edit that was this frame."""
    k = bisect_right([a for a, _ in marks], f) - 1
    if k >= len(marks) - 1:
        return marks[-1][1]
    (a0, b0), (a1, b1) = marks[k], marks[k + 1]
    return round(b0 + (b1 - b0) * (f - a0) / (a1 - a0))


def _timing(was, now) -> list[str]:
    out = []
    old, new = {p.id: p.arrive for p in was.poses}, {p.id: p.arrive for p in now.poses}
    gone, fresh = [i for i in old if i not in new], [i for i in new if i not in old]
    if fresh:
        out.append("new: " + ", ".join(f"'{i}' at f{new[i]}" for i in fresh[:5]))
    if gone:
        out.append("gone: " + ", ".join(f"'{i}'" for i in gone[:5]))
    moved = [(i, new[i] - old[i]) for i in new if i in old and new[i] != old[i]]
    if moved:
        steps = {d for _, d in moved}
        ids = [i for i in new if i in old]
        tail = ids[ids.index(moved[0][0]):]
        if len(steps) == 1 and len(tail) == len(moved) and len(moved) > 1:
            d = moved[0][1]
            out.append(f"everything from '{moved[0][0]}' on is {abs(d)} frames {'later' if d > 0 else 'earlier'}")
        else:
            out.append(", ".join(f"'{i}' now at f{new[i]} (was f{old[i]})" for i, _ in moved[:4]) + (f" and {len(moved) - 4} more" if len(moved) > 4 else ""))
    d = now.frames - was.frames
    if d:
        out.append(f"{abs(d)} frames {'longer' if d > 0 else 'shorter'}")
    return out


def _moved(was, now) -> list[tuple[float, str]]:
    """(how much, in words) for each part of the body that is not where it was."""
    (s0, p0), (s1, p1) = was, now
    marks = anchors(s0, s1)
    pairs = [(f, partner(marks, f)) for f in range(s1.frames)]
    out = []

    def part(name, measure, least, unit):
        rows = [(measure(f, g), f) for f, g in pairs]
        seen = [f for d, f in rows if d > least]
        if seen:
            most, at = max(rows)
            span = f"f{seen[0]}" if seen[0] == seen[-1] else f"f{seen[0]}-{seen[-1]}"
            amount = f"{most:.1f} {unit}" if unit == "studs" else f"{most:.0f} {unit}"
            out.append((most / least, f"{name} {span} (up to {amount}, at f{at})"))

    def turned(f, g):
        a, b = p1.body[f], p0.body[g]
        return max(abs(a[k] - b[k]) for k in ("turn", "lean", "tilt"))

    part("the body's turn and lean", turned, SEEN_TURN, "degrees")
    part("where the body is", lambda f, g: K.vdist(p1.root[f], p0.root[g]), SEEN, "studs")
    for side, word in (("r", "right"), ("l", "left")):
        part(f"the {word} hand", lambda f, g, side=side: K.vdist(p1.hands[f][side], p0.hands[g][side]), SEEN, "studs")
    for side, word in (("r", "right"), ("l", "left")):
        part(f"the {word} foot", lambda f, g, side=side: K.vdist(p1.feet[f][side], p0.feet[g][side]), SEEN, "studs")
    return out


def report(was, now) -> str:
    """was, now: (Sheet, Performance) of the clip before an edit and after it."""
    timing = _timing(was[0], now[0])
    moved = _moved(was, now)
    lines = []
    if timing:
        lines.append("; ".join(timing))
    if len(moved) >= 5:
        top = max(moved)[1]
        lines.append(f"the whole body moves differently, most of all {top}")
    elif moved:
        lines.append(", ".join(text for _, text in moved) + "; the rest is as it was")
    elif timing:
        lines.append("no pose changed")
    if not lines:
        turned = any(a.quats != b.quats for a, b in ((was[1], now[1]),))
        return "changed: " + ("only which way the head, hands or weapon turn" if turned else "nothing you could see")
    return "changed: " + ". ".join(line[0].upper() + line[1:] if k else line for k, line in enumerate(lines)) + "."
