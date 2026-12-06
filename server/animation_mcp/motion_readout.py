"""Dense text views of a solved clip, for a reader that pays for every character.

Why this exists (4,295 tool calls from 83 sessions, counted 2026-11-22): the replies, not the
tools, were the cost of using the server. sample_motion answered with an object per joint and
sixteen-digit floats (about 9,700 characters a call, 24 frames at most, so a clip was read in
several calls back to back); critique_motion repeated its whole report shape for one finding.
Here a frame is one row and a finding is one line.
"""

from __future__ import annotations

import math

from . import kinematics as K

LIMBS = ("right_hand", "left_hand", "right_foot", "left_foot")
SHORT = {"right_hand": "r_hand", "left_hand": "l_hand", "right_foot": "r_foot", "left_foot": "l_foot"}
ON_FLOOR = 0.08   # studs: a foot's lowest corner this close to the floor stands on it
ROWS = 40         # rows a default trace shows


def turn_lean_tilt(q) -> tuple[float, float, float]:
    """A rotation as the author's turn (+ toward the character's right), lean (+ forward) and tilt
    (+ toward the right side), in degrees: the angles body controls are keyed in."""
    zx, zy, zz = K.qrot(q, (0.0, 0.0, 1.0))
    pitch = math.asin(max(-1.0, min(1.0, -zy)))
    yaw = math.atan2(zx, zz)
    roll = math.atan2(K.qrot(q, (1.0, 0.0, 0.0))[1], K.qrot(q, (0.0, 1.0, 0.0))[1])
    return -math.degrees(yaw), -math.degrees(pitch), -math.degrees(roll)


def pick_frames(prog, bake, frames=None, window=None, every=0, limit=ROWS) -> list[int]:
    """The frames a trace shows: the ones asked for, or the window (the whole clip) thinned to about
    ``limit`` rows, always with the key poses, the Hit frames and both ends."""
    last = bake.frames - 1
    if frames:
        if any(type(f) is not int or f < 0 or f > last for f in frames):
            raise ValueError(f"frames must be integers from 0 to {last}")
        return sorted(set(frames))
    lo, hi = 0, last
    if window is not None:
        if len(window) != 2 or any(type(f) is not int for f in window) or window[0] > window[1]:
            raise ValueError("window is [first_frame, last_frame]")
        lo, hi = max(0, window[0]), min(last, window[1])
    if every and every < 0:
        raise ValueError("every must be 1 or more frames")
    step = every or max(1, math.ceil((hi - lo + 1) / limit))
    keep = set(range(lo, hi + 1, step)) | {lo, hi}
    keys = [f for f in prog.beat_frames.values() if lo <= f <= hi]
    if len(keys) <= limit:  # a clip keyed on every frame (adopted motion) has no key poses to add
        keep |= set(keys)
    keep |= {m.frame for m in prog.markers if m.name == "Hit" and lo <= m.frame <= hi}
    return sorted(keep)


def _labels(prog) -> dict[int, str]:
    labels: dict[int, list[str]] = {}
    if len(prog.beat_frames) <= 60 or not all(b.startswith("f") and b[1:].isdigit() for b in prog.beat_frames):
        for beat, frame in prog.beat_frames.items():
            labels.setdefault(frame, []).append(beat)
    for m in prog.markers:
        labels.setdefault(m.frame, []).append("*" + m.name + (f" {m.value}" if m.value not in (None, "") else ""))
    return {f: " ".join(names) for f, names in labels.items()}


def _num(v, digits=2) -> str:
    text = f"{v:.{digits}f}"
    return text[1:] if text.startswith("-") and float(text) == 0 else text  # never "-0.00"


def _vec(p) -> str:
    return " ".join(_num(v).rjust(5) for v in p)


def _angles(q) -> str:
    return " ".join(_num(v, 0).rjust(4) for v in turn_lean_tilt(q))


def trace(rig, prog, bake, plan, frames=None, window=None, every=0, joints=None) -> str:
    """One row per frame: where the body, hands, feet and head are, in the units and signs poses are
    authored in, plus how fast the fastest hand or foot moved since the row above. Rows that show
    the same pose as the row above are folded into it (a hold reads as one row with a frame range)."""
    from .craft import _Motion

    m = _Motion(bake, prog, plan, rig)
    a = m.anatomy
    shown = pick_frames(prog, bake, frames, window, every)
    extra = list(joints or [])
    unknown = [j for j in extra if j not in bake.world_pos]
    if unknown:
        raise ValueError(f"unknown joint or landmark {unknown}; this clip has {sorted(bake.world_pos)}")
    limbs = [k for k in LIMBS if k in m.trails]
    root = rig.root_joint
    chest = a.chest if a.chest and a.chest != root and a.chest in bake.local_quats else None
    head = a.head if a.head and a.head in bake.local_quats else None
    floor = m.ground

    def body(f):
        cells = [_vec(bake.root_pos[f]), _angles(m.world_rot[f][root])]
        if chest:
            cells.append(_angles(m.world_rot[f][chest]))
        for key in limbs:
            p = bake.world_pos[m.trails[key]][f]
            limb = a.limbs.get(key)
            if limb is not None and limb.kind == "leg":
                contact = m.contact.get(key)
                low = (contact[f][1] if contact else p[1]) - floor
                cells.append(_vec((p[0], low, p[2])) + ("_" if low < ON_FLOOR else "^"))
            else:
                cells.append(_vec((p[0], p[1] - floor, p[2])))
        if head:
            turn, nod, _ = turn_lean_tilt(bake.local_quats[head][f])
            cells.append(_num(turn, 0).rjust(4) + " " + _num(nod, 0).rjust(4))
        for j in extra:
            p = bake.world_pos[j][f]
            cells.append(_vec((p[0], p[1] - floor, p[2])))
        return cells

    heads = ["body x y z", "turn lean tilt"] + (["chest t/l/t"] if chest else []) \
        + [SHORT[k] + (" x low z" if a.limbs[k].kind == "leg" else " x y z") for k in limbs] \
        + (["head turn nod"] if head else []) + extra
    labels = _labels(prog)
    rows, before = [], None
    for f in shown:
        cells = body(f)
        since = range((before if before is not None else f - 1) + 1, f + 1)
        peak = max(((m.speed[k][g], k) for k in limbs for g in since if 0 <= g < m.F), default=(0.0, ""))
        speed = f"{peak[0]:.0f} {SHORT[peak[1]]}" if peak[0] >= 0.5 else "0"
        label = labels.get(f, "")
        if rows and rows[-1]["cells"] == cells and not label and peak[0] < 0.5:
            rows[-1]["to"] = f  # the same pose again: a hold
        else:
            rows.append(dict(f=f, to=f, label=label, cells=cells, speed=speed))
        before = f
    widths = [max(len(h), *(len(r["cells"][i]) for r in rows)) for i, h in enumerate(heads)]
    wide = max([4] + [len(r["label"]) for r in rows])
    span = max([5] + [len(str(r["f"])) + (len(str(r["to"])) + 1 if r["to"] != r["f"] else 0) for r in rows])
    seconds = (bake.frames - 1) / bake.fps
    out = [f"{plan.name}  {bake.frames} frames at {bake.fps} fps ({seconds:.2f} s)  {plan.rig}  rows {len(rows)}",
           "studs from the floor under the rest position; +X the character's right, +Y up, -Z forward; "
           "turn + right, lean + forward, tilt + right (degrees)",
           " | ".join(["frame".ljust(span), "t".ljust(4), "pose".ljust(wide)] + [h.ljust(w) for h, w in zip(heads, widths)]
                      + ["speed"])]
    for r in rows:
        frame = str(r["f"]) if r["to"] == r["f"] else f"{r['f']}-{r['to']}"
        out.append(" | ".join([frame.ljust(span), f"{r['f'] / bake.fps:.2f}", r["label"].ljust(wide)]
                              + [c.ljust(w) for c, w in zip(r["cells"], widths)] + [r["speed"]]))
    notes = ["body: how far the body stands from its rest position (pelvis.offset as solved)",
             "speed: the fastest hand or foot since the row above, studs/s (0 = nothing moved: a hold)"]
    if any(a.limbs[k].kind == "leg" for k in limbs):
        notes.append("feet: x z of the sole's centre, low = its lowest corner above the floor, _ standing, ^ in the air")
    if len(shown) < bake.frames:
        notes.append(f"{bake.frames - len(shown)} frames between rows are not shown: window=[a, b], every=1 or "
                     "frames=[...] shows them")
    return "\n".join(out + notes)


# ----------------------------------------------------------------------------- the review, as lines
def _frames(frames) -> str:
    frames = [f for f in (frames or []) if isinstance(f, (int, float))]
    if not frames:
        return ""
    lo, hi = int(min(frames)), int(max(frames))
    return f" f{lo}" if lo == hi else f" f{lo}-{hi}"


def _call(fix) -> str:
    if not fix:
        return ""
    args = ", ".join(f"{k}={v!r}" for k, v in (fix.get("args") or {}).items() if k != "source_hash")
    return f"  [fix: {fix['id']}({args})]"


def finding_line(fd) -> str:
    subject = f" {fd['subject']}" if fd.get("subject") else ""
    return f"{fd['severity'].upper()} {fd['gate']}{_frames(fd.get('frames'))}{subject}: {fd['message']}{_call(fd.get('fix'))}"


def note_line(n, why=False) -> str:
    subject = f" {n['subject']}" if n.get("subject") else ""
    kind = n.get("principle", "craft") + ("/" + n["check"] if n.get("check") else "")
    text = n.get("observation") or n.get("message") or ""
    if why and n.get("why"):
        text += f" ({n['why']})"
    if n.get("edit"):
        text += f" -> {n['edit']}"
    return f"craft {kind}{_frames(n.get('frames'))}{subject}: {text}{_call(n.get('fix'))}"


def digest(shown: dict, name: str, revision: int, hits=None, full=False) -> list[str]:
    """critique_motion's reply as lines: the status, each finding and craft note that is new or
    worse on one line with its frames and its fix, and counts for what did not change.
    ``shown`` is the report critique_motion would return; ``full`` adds what already works and
    why each craft note matters (the first review of a clip, or verbose)."""
    stats = shown.get("stats") or {}
    changes = shown.get("changes") or {}
    head = (f"{name} r{revision}: {stats.get('frames', '?')} frames, {stats.get('seconds', '?')} s; "
            f"mechanical {shown.get('mechanical_status')} ({shown.get('fails', 0)} fail, {shown.get('warns', 0)} warn)")
    if changes.get("baseline_revision") is not None:
        head += (f"; since r{changes['baseline_revision']}: {changes.get('new', 0)} new, "
                 f"{len(changes.get('worsened') or [])} worse, {len(changes.get('resolved') or [])} resolved, "
                 f"{changes.get('unchanged', 0)} unchanged")
    out = [head]
    if hits:
        guessed = any(h.get("inferred") for h in hits)
        out.append("hits: " + ", ".join(f"f{h['frame']} {h.get('effector') or 'no limb'}{'?' if h.get('inferred') else ''}"
                                        for h in hits)
                   + (" (? = the solve's guess at the striking limb; a pose's effector names it)" if guessed else ""))
    out += [finding_line(fd) for fd in shown.get("findings") or []]
    craft = shown.get("craft") or {}
    out += [note_line(n, why=full) for n in craft.get("notes") or []]
    if craft.get("more"):
        out.append(f"craft: {craft['more']} more changed notes (critique_motion(verbose=true) lists them)")
    for item in changes.get("worsened") or []:
        was, now = (f"{v:.3g}" if isinstance(v, float) else v for v in (item.get("was"), item.get("now")))
        out.append(f"worse: {item.get('key')} {was} -> {now}")
    if changes.get("resolved"):
        out.append("resolved: " + ", ".join(str(r.get("key", r)) if isinstance(r, dict) else str(r)
                                           for r in changes["resolved"]))
    same = len(shown.get("findings_unchanged") or []), len(craft.get("unchanged") or [])
    if any(same):
        out.append(f"unchanged: {same[0]} findings, {same[1]} craft notes (critique_motion(verbose=true) lists them)")
    if full and craft.get("working"):
        out.append("working: " + "; ".join(craft["working"]))
    if craft.get("skipped"):
        out.append("craft skipped: " + "; ".join(str(s) for s in craft["skipped"]))
    for line in shown.get("legs") or []:
        out.append("legs " + line.strip())
    facts = [f"{label} {stats[key]:.3g}" for key, label in (("peak_tip_speed", "peak hand/foot speed"),
                                                           ("speed_contrast", "speed contrast"),
                                                           ("minimum_part_clearance", "closest parts"),
                                                           ("root_travel", "root travel"))
             if isinstance(stats.get(key), (int, float))]
    if facts:
        out.append("numbers: " + ", ".join(facts))
    return out
