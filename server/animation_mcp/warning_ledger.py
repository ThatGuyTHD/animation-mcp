"""Stable keys for compiler warnings, critique findings and craft notes, and the diff against the
parent revision, so edit, solve and critique results report only what changed.

A key carries no measured numbers and no ordinals: kind (compiler status, gate or principle, plus
the check when one gate runs several), subject (control, joint, limb or parts) and beat id. Names
the author chose (beat ids, marker and constraint ids) appear as written. Frames map to beats
through beat_meta, so a finding that moves by a frame keeps its key; a craft note maps through the
moment it is about (its time: the hit, the peak, the stop), not the start of its search window.
Items that share a key are one item (the worst measure, the highest severity).

Each item keeps its measure and severity, so an unchanged key can still be reported as worsened:
its measure moved the bad way by more than 25%, or its severity rose. Which way is bad depends on
the check (WORSE): a bigger slide is worse, a smaller speed contrast is worse.
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional

SEVERITY_RANK = {"info": 0, "consider": 0, "note": 0, "warn": 1, "warning": 1, "fail": 2}
WORSE_FRACTION = 0.25

# Which way a measure gets worse, by gate or principle (refined by check). 'abs' (the default): a
# larger magnitude is worse. 'lower': a smaller value is worse. None: the measure says nothing about
# better or worse (only a severity rise counts).
WORSE: dict[str, Optional[str]] = {
    "floaty": "lower",  # speed contrast
    "weak_impact": "lower",  # tip speed into the hit, frames the contact holds
    "silhouette": "lower",  # extension outside the torso box
    "too_basic": "lower",  # distinct poses, torso yaw range
    "timing_rhythm:cadence": None,  # outside a range on either side
    "timing_rhythm:metronomic": "lower",  # spread of the hit gaps
    "craft:anticipation": "lower",  # wind-up distance
    "craft:overlap": "lower",  # frames between the groups coming to rest
    "craft:arcs": "lower",  # deviation from a straight line
    "craft:twinning": "lower",  # difference from a mirror image
    "craft:power:arm_only": "lower",  # chest turn into the strike
    "craft:power:chain_order": None,  # the order itself
    "craft:impact:late": "lower",  # speed at Hit over the peak
}


def direction(kind: str, check: str = "") -> Optional[str]:
    if check and f"{kind}:{check}" in WORSE:
        return WORSE[f"{kind}:{check}"]
    return WORSE.get(kind, "abs")


def scalar(measure: Any) -> Optional[float]:
    """A comparable number, or None (a dict of frames, text, a flag)."""
    if isinstance(measure, bool) or not isinstance(measure, (int, float)):
        return None
    return float(measure) if math.isfinite(measure) else None


def worse_by(way: Optional[str], before: Any, now: Any) -> bool:
    """Whether `now` is worse than `before` by more than WORSE_FRACTION of `before`."""
    a, b = scalar(before), scalar(now)
    if way is None or a is None or b is None or a == 0:
        return False
    if way == "lower":
        return a - b > WORSE_FRACTION * abs(a)
    return abs(b) - abs(a) > WORSE_FRACTION * abs(a)


def beat_at(beat_meta: dict[str, dict[str, Any]], frame: Optional[int]) -> str:
    """The beat a frame belongs to: the shortest beat span containing it, else the nearest key."""
    if frame is None or not beat_meta:
        return "-"
    inside = [(m["end"] - m["start"], bid) for bid, m in beat_meta.items() if m["start"] <= frame <= m["end"]]
    if inside:
        return min(inside)[1]
    return min(beat_meta.items(), key=lambda kv: abs(kv[1]["frame"] - frame))[0]


def _measure(text: str) -> Optional[float]:
    m = re.search(r"by (-?[0-9.]+) studs", text)
    return float(m.group(1)) if m else None


def _merge(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One item per key: the highest severity and the worst measure (by the key's direction)."""
    out: dict[str, dict[str, Any]] = {}
    for item in items:
        have = out.get(item["key"])
        if have is None:
            out[item["key"]] = dict(item)
            continue
        have["count"] = have.get("count", 1) + 1
        if SEVERITY_RANK.get(item["severity"], 0) > SEVERITY_RANK.get(have["severity"], 0):
            have["severity"] = item["severity"]
        if worse_by(item.get("worse", "abs"), have.get("measure"), item.get("measure")) or (
                scalar(have.get("measure")) is None and scalar(item.get("measure")) is not None):
            have["measure"], have["text"] = item.get("measure"), item.get("text", have.get("text"))
    return list(out.values())


def compile_items(prog) -> list[dict[str, Any]]:
    """Keyed compiler warnings, plus the body solve's R6 support moves of 0.05-0.25 studs
    (reported as 'placed', so they are not warnings, but they move the body)."""
    items = []
    for text in prog.warnings:
        m = re.match(r"beat '([^']+)' (\w+): (\w+)", text)
        if m:
            beat, control, status = m.groups()
            items.append(dict(key=f"compile:{status}:{control}@{beat}", severity="warn", measure=_measure(text), text=text))
            continue
        m = re.match(r"beat '([^']+)': (\w+)", text)
        if m:
            items.append(dict(key=f"compile:{m.group(2)}@{m.group(1)}", severity="warn", measure=None, text=text))
            continue
        m = re.match(r"ik on '([^']+)'", text)
        if m:
            items.append(dict(key=f"compile:ik_skipped:{m.group(1)}", severity="warn", measure=None, text=text))
            continue
        if text.startswith("loop=true"):
            items.append(dict(key="compile:loop_seam", severity="warn", measure=None, text=text))
            continue
        items.append(dict(key="compile:" + re.sub(r"-?[0-9][0-9.]*", "#", text)[:80], severity="warn", measure=None,
                          text=text))
    for report in prog.body:
        for entry in report.get("controls", []):
            if entry.get("control") == "pelvis" and entry.get("status") == "placed" and "offset" in entry:
                moved = sum((a - b) ** 2 for a, b in zip(entry["offset"], entry.get("requested", entry["offset"]))) ** 0.5
                if 0.05 <= moved < 0.25:
                    items.append(dict(key=f"support_move:pelvis@{report['beat']}", severity="info",
                                      measure=round(moved, 4), text=entry.get("note", "")))
    return _merge(items)


def _subject(message: str) -> str:
    """The subject named at the start of a message ('id: ...', "'Joint' exceeds ...")."""
    m = re.match(r"([A-Za-z_][\w.-]*): ", message)
    if m:
        return m.group(1)
    m = re.match(r"'?([A-Za-z][A-Za-z_ ]*?(?:Arm|Leg|Head|Torso|Hand|Foot|Tip)?)'?\s+"
                 r"(has|exceeds|loses|slides|angular|jumps|stops|passes|is|holds|goes|hits|travels|moves|keeps)",
                 message)
    return re.sub(r"\s+", "_", m.group(1).strip()) if m else "-"


def _frame(entry: dict[str, Any], fps: float) -> Optional[int]:
    if isinstance(entry.get("time"), (int, float)) and not isinstance(entry.get("time"), bool):
        return int(round(entry["time"] * fps))
    return int(round(entry["frames"][0])) if entry.get("frames") else None


def finding_item(fd: dict[str, Any], prog) -> dict[str, Any]:
    """The keyed item for one mechanical finding."""
    subject = fd.get("subject") or fd.get("key") or _subject(fd.get("message", ""))
    check = fd.get("check", "")
    kind = fd["gate"] + (f":{check}" if check else "")
    frame = int(round(fd["frames"][0])) if fd.get("frames") else None
    return dict(key=f"{kind}:{subject}@{beat_at(prog.beat_meta, frame)}", severity=fd["severity"],
                measure=fd.get("metric"), worse=direction(fd["gate"], check), text=fd["message"], kind="finding")


def note_item(note: dict[str, Any], prog) -> dict[str, Any]:
    """The keyed item for one craft note."""
    subject = note.get("subject") or ("+".join(note["parts"]) if note.get("parts")
                                      else _subject(note.get("observation", "")))
    check = note.get("check", "")
    kind = f"craft:{note['principle']}" + (f":{check}" if check else "")
    return dict(key=f"{kind}:{subject}@{beat_at(prog.beat_meta, _frame(note, prog.fps))}",
                severity=note.get("severity", "consider"), measure=note.get("metric"),
                worse=direction(f"craft:{note['principle']}", check), text=note.get("observation", ""), kind="craft")


def note_items(note: dict[str, Any], prog) -> list[dict[str, Any]]:
    """A craft note's keyed items: one per moment it merges (`spans`, each keyed by the beat it starts
    in; the one holding the worst moment carries the measure), so a new, worse moment elsewhere does
    not re-key, and so 'resolve', the moments already there; else the one item keyed by its moment."""
    item = note_item(note, prog)
    spans = note.get("spans") or []
    if len(spans) < 2:
        return [item]
    worst = _frame(note, prog.fps)
    head, _, _ = item["key"].rpartition("@")
    items = []
    for s, e in spans:
        holds_worst = worst is not None and s <= worst <= e
        items.append(dict(item, key=f"{head}@{beat_at(prog.beat_meta, int(s))}",
                          measure=item["measure"] if holds_worst else None))
    return items


def finding_items(report: dict[str, Any], prog) -> list[dict[str, Any]]:
    """Keyed mechanical findings and every craft note of a critique report (all of them, not only
    the ones a capped report shows)."""
    craft = report.get("craft") or {}
    notes = craft.get("all_notes", craft.get("notes", []))
    return _merge([finding_item(fd, prog) for fd in report.get("findings", [])]
                  + [item for n in notes for item in note_items(n, prog)])


def diff(current: list[dict[str, Any]], baseline: list[dict[str, Any]]) -> dict[str, Any]:
    """new: keys absent from the baseline; worsened: same key, measure worse by more than 25% (in
    its check's direction) or severity risen; resolved: baseline keys now absent; moved: the same
    warning (kind and subject) gone from one beat and arrived at another, {key, from, before, now,
    worse}, counted in neither new nor resolved; unchanged: the rest (count and keys)."""
    before = {i["key"]: i for i in baseline}
    now = {i["key"]: i for i in current}
    new = [i for k, i in now.items() if k not in before]
    resolved = [k for k in before if k not in now]
    moved = []
    for item in list(new):
        head = item["key"].rpartition("@")[0]
        gone = next((k for k in resolved if k.rpartition("@")[0] == head), None)
        if gone is None:
            continue
        b = before[gone]
        worse = SEVERITY_RANK.get(item["severity"], 0) > SEVERITY_RANK.get(b["severity"], 0) or \
            worse_by(item.get("worse", "abs"), b.get("measure"), item.get("measure"))
        moved.append(dict(key=item["key"], **{"from": gone}, before=b.get("measure"), now=item.get("measure"),
                          worse=bool(worse)))
        new.remove(item)
        resolved.remove(gone)
    worsened, unchanged = [], []
    for k, i in now.items():
        if k not in before:
            continue
        b = before[k]
        rose = SEVERITY_RANK.get(i["severity"], 0) > SEVERITY_RANK.get(b["severity"], 0)
        grew = worse_by(i.get("worse", "abs"), b.get("measure"), i.get("measure"))
        if rose or grew:
            row = dict(key=k, before=b.get("measure"), now=i.get("measure"))
            if rose:
                row.update(severity_before=b["severity"], severity=i["severity"])
            worsened.append(row)
        else:
            unchanged.append(k)
    return dict(new=new, worsened=worsened, resolved=resolved, moved=moved, unchanged=unchanged)
