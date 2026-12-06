"""Span tags: where checks that assume a grounded, self-driven, real-time body do not apply.

airborne           the game holds the root above the floor (HRP above floor + 3.2)
game_driven_root   game code moves or turns the root
held_by_partner    a pin holds this body to another actor
deliberate_snap    an authored pop or snap (authored only)
slow_motion_hold   the clock plays this moment at story speed <= 0.3
barrage            rapid strikes (a rush): faster than a combo's cadence by design (authored only)

Authored tags live in plan.span_tags; with a scene context the others are derived from it
(scene_context.resolve_context). A tag only changes a check inside its own frames:

| check                          | how it honours the tags                                          |
| ------------------------------ | ---------------------------------------------------------------- |
| foot_sliding, craft skating    | with a context: measured on the game's floor in world space;     |
|                                | without: skipped on airborne, held and game-driven frames        |
| ground_clearance               | with a context: body bounds against the game's floor (world);    |
|                                | without: airborne and held frames skipped                        |
| declared_foot_contacts         | with a context: a lock's world slide is reported; a lock on      |
|                                | airborne or held frames is reported                              |
| craft balance                  | airborne and held frames skipped; the world root decides "still" |
| joint pops, craft spacing      | deliberate_snap frames skipped                                   |
| scene readability (critique)   | slow_motion_hold frames checked through the game's cameras      |
| combat cadence, contact holds  | barrage frames: no combo cadence or 3-frame contact hold asked   |
"""

from __future__ import annotations

import math
from typing import Any, Iterable

TAGS = ("airborne", "game_driven_root", "held_by_partner", "deliberate_snap", "slow_motion_hold", "barrage")
GROUNDLESS = ("airborne", "held_by_partner")  # no floor under the body: ground checks do not apply


def validate_span_tags(entries: Any, beats: set[str]) -> list[str]:
    problems = []
    if not isinstance(entries, list):
        return ["span_tags is a list of {tag, from_beat, to_beat} or {tag, start, end}"]
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or e.get("tag") not in TAGS:
            problems.append(f"span_tags[{i}]: tag must be one of {list(TAGS)}")
            continue
        extra = set(e) - {"tag", "from_beat", "to_beat", "start", "end", "note"}
        if extra:
            problems.append(f"span_tags[{i}]: unknown fields {sorted(extra)}")
        if "from_beat" in e or "to_beat" in e:
            for key in ("from_beat", "to_beat"):
                if e.get(key) not in beats:
                    problems.append(f"span_tags[{i}]: {key} must name a beat")
            if "start" in e or "end" in e:
                problems.append(f"span_tags[{i}]: use beats or seconds, not both")
        else:
            a, b = e.get("start"), e.get("end")
            if (not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (a, b))
                    or b < a or a < 0):
                problems.append(f"span_tags[{i}]: start/end are seconds with end >= start >= 0")
    return problems


def resolve_span_tags(entries: list[dict[str, Any]], beat_meta: dict[str, dict[str, Any]], fps: int,
                      frames: int) -> dict[str, list[list[int]]]:
    """Authored tags as inclusive frame spans. A beat span runs from the first beat's transition
    start to the last beat's hold end, so a snap into a pose is inside its own beat's span."""
    out: dict[str, list[list[int]]] = {}
    for e in entries:
        if "from_beat" in e:
            a = min(beat_meta[e["from_beat"]]["start"], beat_meta[e["to_beat"]]["start"])
            b = max(beat_meta[e["from_beat"]]["end"], beat_meta[e["to_beat"]]["end"])
        else:
            a, b = int(round(e["start"] * fps)), int(round(e["end"] * fps))
        a, b = max(0, a), min(frames - 1, b)
        if a <= b:
            out.setdefault(e["tag"], []).append([a, b])
    return merge(out)


def merge(*tag_maps: dict[str, list[list[int]]]) -> dict[str, list[list[int]]]:
    """Union of tag maps, each tag's spans sorted and joined where they touch."""
    out: dict[str, list[list[int]]] = {}
    for tags in tag_maps:
        for tag, spans in (tags or {}).items():
            out.setdefault(tag, []).extend([list(s) for s in spans])
    for tag, spans in out.items():
        spans.sort()
        merged: list[list[int]] = []
        for a, b in spans:
            if merged and a <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        out[tag] = merged
    return {tag: spans for tag, spans in out.items() if spans}


def frames_with(prog, *names: str) -> set[int]:
    """Frames inside any span of the named tags."""
    tags = getattr(prog, "tags", None) or {}
    return {f for name in names for a, b in tags.get(name, []) for f in range(a, b + 1)}


def any_in(frames: Iterable[int], tagged: set[int]) -> bool:
    return any(f in tagged for f in frames)


def summary(tags: dict[str, list[list[int]]], fps: int) -> dict[str, list[list[float]]]:
    """Tag spans in clip seconds, for results."""
    return {tag: [[round(a / fps, 4), round(b / fps, 4)] for a, b in spans] for tag, spans in tags.items()}
