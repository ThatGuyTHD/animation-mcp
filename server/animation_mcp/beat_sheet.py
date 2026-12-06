"""Beat sheets: a game's timing as data, both ways.

A beat sheet is a clock in its authoring form: named beats in story seconds, clip placements
({start, length}), slow-motion windows ({name, at, rampIn, freeze, hold, scale, rampOut}) and
story_end. A game-context file's `clock` is one. Keys the sheet carries beyond those are kept as
they are; resolved segments, window times and the real duration, when present, must agree with
what the windows resolve to (Clock.build, the game's TimeMap) and are kept as given.

Import: each clip owns the story time from its start until the actor's next clip starts. The sheet
beats a clip owns become markers at clip time (story - start): an existing marker with the beat's
name (ignoring case and separators, or through an alias) moves there, keeping the beat it rides;
otherwise one is added on the nearest key pose. Key poses whose id names a beat and that are more
than a frame off it are reported. A re-import shows what moved since the scene's sheet and offers a
retime: a piecewise-linear warp of the clip's time (old time -> beat time), applied to every time in
the plan (beats, marker offsets, pose layers, object keys, span tags, world plants, gameplay root
keys) so key poses stay key poses. A key pose that sits on a beat keeps riding it (following the
beat when the sheet moved it); one named for a beat moves onto it, unless that would carry it past
or onto a key pose riding a beat (it is left out, with the reason). An offer is tried before it is
made: one the warp cannot apply (it would squeeze key poses onto one frame) says why instead.

Export writes the sheet as JSON and as a Luau module shaped like a game's Beats module.
"""

from __future__ import annotations

import bisect
import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Optional

from .game_context import Clock

AUTHORED = ("beats", "clips", "windows", "story_end")
DERIVED = ("segments", "window_times", "real_duration")
WINDOW_FIELDS = ("name", "at", "rampIn", "freeze", "hold", "scale", "rampOut")
AGREE = 1e-6  # seconds: resolved values a sheet carries must match the windows to this


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def normal(name: str) -> str:
    """A name for matching: lower case, letters and digits only (moonCoil = moon_coil = MoonCoil)."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


# ------------------------------------------------------------------ reading
def load(sheet: Optional[dict[str, Any]] = None, path: str = "") -> dict[str, Any]:
    """The sheet from a dict or a JSON file; a game-context file contributes its `clock`."""
    if (sheet is None) == (not path):
        raise ValueError("give the sheet (a JSON object) or a path to a JSON file")
    if path:
        p = Path(path)
        if not p.is_file():
            raise ValueError(f"beat sheet file not found: {p}")
        try:
            sheet = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"{p.name} is not JSON: {error}") from None
    if not isinstance(sheet, dict):
        raise ValueError("a beat sheet is a JSON object")
    if "beats" not in sheet and isinstance(sheet.get("clock"), dict):
        sheet = sheet["clock"]
    return normalize(sheet)


def normalize(sheet: dict[str, Any]) -> dict[str, Any]:
    """Validate a sheet and resolve its windows; returns a copy with the resolved values (the given
    ones when they agree)."""
    out = copy.deepcopy(sheet)
    beats = out.get("beats")
    if not isinstance(beats, dict) or not beats:
        raise ValueError("beats is {name: story seconds}")
    for name, s in beats.items():
        if not isinstance(name, str) or not name or not _num(s):
            raise ValueError(f"beat {name!r}: a name and finite story seconds")
    clips = out.get("clips", {})
    if not isinstance(clips, dict):
        raise ValueError("clips is {name: {start, length}}")
    for name, c in clips.items():
        if not isinstance(c, dict) or not _num(c.get("start")) or ("length" in c and not (_num(c["length"]) and c["length"] >= 0)):
            raise ValueError(f"clip {name!r}: {{start, length}} in story seconds")
    windows = out.get("windows", [])
    if not isinstance(windows, list):
        raise ValueError("windows is a list of {name, at, rampIn, freeze, hold, scale, rampOut}")
    names = set()
    for w in windows:
        if not isinstance(w, dict) or not isinstance(w.get("name"), str) or not _num(w.get("at")):
            raise ValueError("each window has a name and an `at` in story seconds")
        if w["name"] in names:
            raise ValueError(f"window {w['name']!r} appears twice")
        names.add(w["name"])
        for key in WINDOW_FIELDS[2:]:
            if key in w and not (_num(w[key]) and w[key] >= 0):
                raise ValueError(f"window {w['name']}: {key} is nonnegative seconds (scale a rate)")
    story_end = out.get("story_end", max(beats.values()))
    if not _num(story_end):
        raise ValueError("story_end is story seconds")
    clock = Clock.build(windows, story_end, beats, clips)
    resolved = dict(segments=clock.data["segments"], window_times=clock.data["window_times"],
                    real_duration=clock.data["real_duration"])
    for key in DERIVED:
        if key in out:
            gap = _gap(out[key], resolved[key])
            if gap > AGREE:
                raise ValueError(f"the sheet's {key} disagrees with what its windows resolve to (by {gap:.3g}); "
                                 "drop the resolved fields or fix the windows")
        else:
            out[key] = resolved[key]
    out["story_end"] = story_end
    out.setdefault("clips", clips)
    out.setdefault("windows", windows)
    Clock(out)  # the stored form must load
    return out


def fitted_bases(beat_sheet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per clip, the clock (and clip starts) its key poses sit on when that is not the scene's sheet:
    {clip: {clock, starts}} from a scene's beat_sheet record (`fitted`; a record from before it kept one
    `offers_from` for every clip)."""
    fitted = beat_sheet.get("fitted")
    if fitted:
        bases = fitted["bases"]
        return {name: bases[i] for name, i in fitted["clips"].items()}
    pending = beat_sheet.get("offers_from")
    if pending:
        return {name: dict(clock=pending["clock"], starts=pending["starts"]) for name in pending["starts"]}
    return {}


def pack_bases(per_clip: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """per_clip ({clip: {clock, starts}}) with each distinct clock and starts stored once."""
    bases: list[dict[str, Any]] = []
    clips: dict[str, int] = {}
    for name, base in sorted(per_clip.items()):
        i = next((k for k, b in enumerate(bases) if b == base), None)
        if i is None:
            bases.append(base)
            i = len(bases) - 1
        clips[name] = i
    return dict(bases=bases, clips=clips) if clips else {}


def digest(sheet: dict[str, Any]) -> str:
    """Identity of a (normalized) sheet's content: its beats, clips, windows and story end."""
    content = {k: sheet.get(k) for k in ("beats", "clips", "windows", "story_end")}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _gap(a: Any, b: Any) -> float:
    """Largest numeric difference between two equally shaped JSON values (inf if shapes differ)."""
    if _num(a) and _num(b):
        return abs(float(a) - float(b))
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            return math.inf
        return max((_gap(a[k], b[k]) for k in a), default=0.0)
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return math.inf
        return max((_gap(x, y) for x, y in zip(a, b)), default=0.0)
    return 0.0 if a == b else math.inf


# ------------------------------------------------------------------ comparing two sheets
def diff(old: Optional[dict[str, Any]], new: dict[str, Any]) -> dict[str, Any]:
    """What moved between two sheets: beats, clips, windows and story_end."""
    old = old or {}
    ob, nb = old.get("beats", {}), new["beats"]
    beats = dict(added={k: nb[k] for k in nb if k not in ob}, removed={k: ob[k] for k in ob if k not in nb},
                 moved={k: [ob[k], nb[k]] for k in nb if k in ob and abs(nb[k] - ob[k]) > 1e-9})
    oc, nc = old.get("clips", {}), new.get("clips", {})
    clips = dict(added=sorted(set(nc) - set(oc)), removed=sorted(set(oc) - set(nc)),
                 changed={k: {f: [oc[k].get(f), nc[k].get(f)] for f in ("start", "length")
                              if abs((oc[k].get(f) or 0) - (nc[k].get(f) or 0)) > 1e-9}
                          for k in nc if k in oc})
    clips["changed"] = {k: v for k, v in clips["changed"].items() if v}
    ow = {w["name"]: w for w in old.get("windows", [])}
    nw = {w["name"]: w for w in new.get("windows", [])}
    windows = dict(added=sorted(set(nw) - set(ow)), removed=sorted(set(ow) - set(nw)),
                   changed={k: {f: [ow[k].get(f), nw[k].get(f)] for f in WINDOW_FIELDS[1:]
                                if ow[k].get(f) != nw[k].get(f)} for k in nw if k in ow})
    windows["changed"] = {k: v for k, v in windows["changed"].items() if v}
    out = dict(beats=beats, clips=clips, windows=windows)
    if old and abs(float(old.get("story_end", 0)) - float(new["story_end"])) > 1e-9:
        out["story_end"] = [old.get("story_end"), new["story_end"]]
    out["same"] = not any([*beats.values(), clips["added"], clips["removed"], clips["changed"], windows["added"],
                           windows["removed"], windows["changed"], out.get("story_end")])
    return out


# ------------------------------------------------------------------ matching sheet beats in a clip
def candidates(beat: str, aliases: dict[str, Any]) -> set[str]:
    """The names that match a sheet beat: its own and its aliases' (alias keys match the beat
    ignoring case and separators, as names do)."""
    key = normal(beat)
    names = [n for k, v in aliases.items() if normal(k) == key for n in ([v] if isinstance(v, str) else v)]
    return {key, *(normal(n) for n in names)}


def validate_aliases(aliases: Any) -> dict[str, list[str]]:
    if aliases is None:
        return {}
    if not isinstance(aliases, dict) or not all(
            isinstance(k, str) and (isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v)))
            for k, v in aliases.items()):
        raise ValueError('aliases is {sheet beat: name or [names]}, e.g. {"catch": ["Caught"]}')
    return {k: [v] if isinstance(v, str) else list(v) for k, v in aliases.items()}


def owned_beats(sheet: dict[str, Any], start: float, until: Optional[float], length: float,
                fps: float) -> tuple[list[tuple[str, float, float]], list[tuple[str, float]]]:
    """Sheet beats a clip owns, as (name, story, clip time), and those it owns while holding its
    last frame (past its end), as (name, story)."""
    inside, held = [], []
    for name, s in sorted(sheet["beats"].items(), key=lambda kv: (kv[1], kv[0])):
        if s < start - 1e-9 or (until is not None and s >= until - 1e-9):
            continue
        t = s - start
        if t <= length + 0.5 / fps:
            inside.append((name, s, min(t, length)))
        else:
            held.append((name, s))
    return inside, held


def plan_sheet_markers(plan, beat_times: dict[str, float], fps: float, owned: list[tuple[str, float, float]],
                       aliases: dict[str, list[str]]) -> dict[str, Any]:
    """Marker operations and key-pose findings for one clip. beat_times: each key pose's reached time
    (clip seconds)."""
    order = sorted(beat_times.items(), key=lambda kv: (kv[1], kv[0]))
    frame = 1.0 / fps
    ops, unchanged, off, matched = [], [], [], []
    taken: set[int] = set()
    for name, story, target in owned:
        want = candidates(name, aliases)
        found = [i for i, m in enumerate(plan.markers) if normal(m.name) in want and i not in taken]
        if found:
            i = found[0]
            taken.add(i)
            m = plan.markers[i]
            now = beat_times[m.at_beat] + m.offset
            # placed when its frame, as the compiler rounds it (its beat's frame plus its offset in whole
            # frames), is the frame a marker moved onto the beat would compile to
            if int(round(m.offset * fps)) != int(round((target - beat_times[m.at_beat]) * fps)):
                ops.append(dict(op="move", index=i, name=m.name, at_beat=m.at_beat,
                                offset=round(target - beat_times[m.at_beat], 6), time=round(target, 6),
                                was=round(now, 6), beat=name))
            else:
                unchanged.append(m.name)
            if len(found) > 1:  # the first follows the sheet; the others are reported
                off.append(dict(beat=name, note=f"{len(found)} markers match {name!r}; the first ({m.name} at "
                                                f"{m.at_beat}) follows the sheet"))
        else:
            nearest = min(order, key=lambda kv: (abs(kv[1] - target), kv[1]))[0] if order else None
            if nearest is None:
                continue
            ops.append(dict(op="add", name=name, at_beat=nearest, offset=round(target - beat_times[nearest], 6),
                            time=round(target, 6), beat=name))
        for bid, t in order:
            if normal(bid) in want:
                matched.append(dict(beat=bid, sheet_beat=name, at=round(t, 6), sheet=round(target, 6),
                                    frames_off=round((t - target) * fps, 2)))
    for row in matched:
        if abs(row["at"] - row["sheet"]) > frame + 1e-6:
            off.append(dict(key_pose=row["beat"], beat=row["sheet_beat"], at=row["at"], sheet=row["sheet"],
                            frames_off=row["frames_off"]))
    return dict(ops=ops, unchanged=unchanged, off=off, matched=matched)


def apply_marker_ops(plan, ops: list[dict[str, Any]]) -> None:
    from .schemas import MarkerSpec

    for op in ops:
        if op["op"] == "move":
            plan.markers[op["index"]].offset = op["offset"]
        else:
            plan.markers.append(MarkerSpec(at_beat=op["at_beat"], name=op["name"], value="", offset=op["offset"]))


# ------------------------------------------------------------------ retiming a clip onto its beats
def beat_riders(beat_times: dict[str, float], fps: float, owned_before: list[tuple[str, float, float]],
                owned: list[tuple[str, float, float]], named: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Key poses that are not named for a beat but sit on one (within half a frame): through a
    retime each keeps riding its beat. One on a beat of the scene's previous sheet follows that beat
    to its time on the new sheet; one on a beat of the new sheet stays. Returns the riders
    ({key_pose, beats, at, to}, clip seconds) and notes on key poses whose beats moved apart."""
    half = 0.5 / fps + 1e-9
    now = {name: t for name, _, t in owned}
    riders, notes = [], []
    for bid, t in sorted(beat_times.items(), key=lambda kv: (kv[1], kv[0])):
        if bid in named:
            continue
        before = [name for name, _, tb in owned_before if abs(tb - t) <= half and name in now]
        targets = sorted({round(now[name], 6) for name in before})
        if len(targets) > 1:
            notes.append(f"{bid} sat on {', '.join(before)}, which the sheet now puts at different times; "
                         "it follows none of them")
        elif targets:
            riders.append(dict(key_pose=bid, beats=before, at=round(t, 6), to=targets[0]))
        else:
            on = [name for name, tn in now.items() if abs(tn - t) <= half]
            if on:
                riders.append(dict(key_pose=bid, beats=on, at=round(t, 6), to=round(t, 6)))
    return riders, notes


def retime_offer(matched: list[dict[str, Any]], length_old: float, length_new: Optional[float], fps: float,
                 riders: Optional[list[dict[str, Any]]] = None) -> Optional[dict[str, Any]]:
    """A warp of the clip's time (old time -> beat time, plus the ends), or None when nothing needs
    to move. Key poses already on their beat (riders, and named ones within a frame of theirs)
    anchor first, so they stay on it or follow it; then each named key pose more than a frame off
    its beat moves onto it, unless that would carry it past or onto an anchor (left_out says which)."""
    frame = 1.0 / fps
    end_new = length_old if length_new is None else float(length_new)
    first = [(r["at"], r["to"], r["key_pose"], "/".join(r["beats"]), abs(r["to"] - r["at"]) > 0.5 * frame + 1e-9)
             for r in riders or []]
    later = []
    for m in matched:
        moving = abs(m["at"] - m["sheet"]) > frame + 1e-6
        (later if moving else first).append((m["at"], m["sheet"], m["beat"], m["sheet_beat"], moving))
    if not any(row[4] for row in first + later) and abs(end_new - length_old) <= 0.5 * frame:
        return None
    anchors = [(0.0, 0.0, "the clip's first frame"), (length_old, end_new, "the clip's last frame")]
    moves, left_out, seen = [], [], set()
    for x, y, key_pose, beat, moving in sorted(first, key=lambda r: r[0]) + sorted(later, key=lambda r: r[0]):
        if key_pose in seen:
            continue
        seen.add(key_pose)
        blocked = next((("onto " if abs(ay - y) < 1e-9 else "past ") + label for ax, ay, label in anchors
                        if abs(ax - x) < 1e-9 or abs(ay - y) < 1e-9 or (ax < x) != (ay < y)), None)
        if blocked is None:
            anchors.append((x, y, f"{key_pose}, which rides {beat}"))
            anchors.sort()
            if moving:
                moves.append(dict(key_pose=key_pose, beat=beat, at=x, to=y, frames=round((x - y) * fps, 2)))
        elif moving:
            left_out.append(dict(key_pose=key_pose, beat=beat, at=x, to=y,
                                 why=f"moving it onto {beat} would carry it {blocked}"))
    out = dict(moves=moves, anchors=[[round(x, 6), round(y, 6)] for x, y, _ in anchors],
               length=[round(length_old, 6), round(end_new, 6)])
    if left_out:
        out["left_out"] = left_out
    return out


def _warp(anchors: list[list[float]]):
    xs = [float(a[0]) for a in anchors]
    ys = [float(a[1]) for a in anchors]

    def phi(x: float) -> float:
        if x <= xs[0]:
            return ys[0] + (x - xs[0])
        if x >= xs[-1]:
            return ys[-1] + (x - xs[-1])
        i = bisect.bisect_right(xs, x) - 1
        u = (x - xs[i]) / (xs[i + 1] - xs[i])
        return ys[i] + u * (ys[i + 1] - ys[i])
    return phi


def warp_plan(plan, lib, anchors: list[list[float]]):
    """A copy of `plan` with every time moved through the warp. Key poses stay key poses: each beat's
    start, reach and end move (timing becomes explicit), markers keep their beat, and pose layer,
    object, span tag, world plant and gameplay root keys move with the clip."""
    from .compiler import compile_plan, resolve_beat_times

    prog = compile_plan(plan, lib)
    if prog.pauses or plan.baked_hit_pauses:
        raise ValueError("this clip has hit pauses, which stretch its timeline; retime it with retime_animation "
                         "(it resamples the whole performance) instead")
    style = lib.style(plan.style.base, plan.style.overrides)
    times, _ = resolve_beat_times(plan, lib.timing_profile(plan.timing_profile), style)
    phi = _warp(anchors)
    out = copy.deepcopy(plan)
    extra = float(style.get("contact_hold_extra", 0.0))
    for b in out.beats:
        s, k, e = times[b.id]
        s2, k2, e2 = phi(s), phi(k), phi(e)
        b.t, b.dur = round(s2, 6), round(max(0.0, k2 - s2), 6)
        b.hold = round(max(0.0, e2 - k2 - (extra if b.role == "contact" else 0.0)), 6)
    for m in out.markers:
        k = times[m.at_beat][1]
        m.offset = round(phi(k + m.offset) - phi(k), 6)  # placed on the warped frames below
    for layer in out.pose_layers:
        for key in layer.get("keys", []):
            t0 = key["time"]
            key["time"] = round(max(0.0, phi(t0)), 6)
            if key.get("hold"):
                key["hold"] = round(max(0.0, phi(t0 + key["hold"]) - phi(t0)), 6)
        for key in layer.get("weight_keys", []):
            key["time"] = round(max(0.0, phi(key["time"])), 6)
    for obj in out.objects.values():
        for field in ("keys", "position_offsets"):
            for key in obj.get(field, []) or []:
                key["time"] = round(max(0.0, phi(key["time"])), 6)
    for entries in (out.span_tags, out.world_plants):
        for e in entries:
            if "start" in e:
                e["start"], e["end"] = round(max(0.0, phi(e["start"])), 6), round(max(0.0, phi(e["end"])), 6)
    for key in out.gameplay_root_keys:
        key["time"] = round(max(0.0, phi(key["time"])), 6)
    out.metadata = dict(out.metadata, beat_sheet_retime=dict(anchors=anchors))
    try:
        after = compile_plan(out, lib)
        # a marker on its beat stays on it; any other lands on the frame the warp sends its source frame
        # to, an offset of whole frames from its warped beat (the compiler rounds the offset, and rounding
        # the warped beat and the warped offset separately can land a frame off)
        landed = False
        for m, src in zip(out.markers, plan.markers):
            if src.offset == 0:
                continue
            frame = max(0, min(prog.frames - 1, prog.beat_frames[src.at_beat] + int(round(src.offset * prog.fps))))
            want = int(round(phi(frame / prog.fps) * prog.fps))
            offset = round((want - after.beat_frames[m.at_beat]) / prog.fps, 6)
            if int(round(offset * prog.fps)) != int(round(m.offset * prog.fps)):
                landed = True
            m.offset = offset
        if landed:
            after = compile_plan(out, lib)
    except ValueError as error:
        raise ValueError(f"the retime cannot be applied to this clip: {error}") from None
    before_frames = [prog.beat_frames[b.id] for b in plan.beats]
    after_frames = [after.beat_frames[b.id] for b in plan.beats]
    for (b1, f1, g1), (b2, f2, g2) in zip(zip(plan.beats, before_frames, after_frames),
                                           list(zip(plan.beats, before_frames, after_frames))[1:]):
        if f2 > f1 and g2 <= g1:
            raise ValueError(f"the retime squeezes key poses '{b1.id}' and '{b2.id}' onto one frame; retime this "
                             "clip with retime_animation instead")
    return out, after


def edit_plan(plan, lib, owned: list[tuple[str, float, float]], aliases: dict[str, list[str]],
              anchors: Optional[list[list[float]]] = None):
    """A copy of `plan` with the sheet applied: retimed through `anchors` (when given), then its
    markers placed on the beats it owns. Returns (plan, its compiled program, the marker findings);
    raises ValueError when the edit cannot be applied."""
    from .compiler import compile_plan

    if anchors:
        plan, prog = warp_plan(plan, lib, anchors)
    else:
        plan = copy.deepcopy(plan)
        prog = compile_plan(plan, lib)
    beat_times = {bid: f / prog.fps for bid, f in prog.beat_frames.items()}
    found = plan_sheet_markers(plan, beat_times, prog.fps, owned, aliases)
    apply_marker_ops(plan, found["ops"])
    return plan, compile_plan(plan, lib), found


def off_after(prog, found: dict[str, Any], riders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Key poses off their beat after an edit: named ones more than a frame off (as the import
    reports them), and riders that left the beat they sat on."""
    off = [row for row in found["off"] if "key_pose" in row]
    for r in riders:
        f = prog.beat_frames.get(r["key_pose"])
        if f is not None and abs(f - r["to"] * prog.fps) > 0.5 + 1e-6:
            off.append(dict(key_pose=r["key_pose"], beat="/".join(r["beats"]), at=round(f / prog.fps, 6), sheet=r["to"],
                            frames_off=round(f - r["to"] * prog.fps, 2)))
    return off


# ------------------------------------------------------------------ export
def _luau_number(v: float) -> str:
    if float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    return repr(float(v))


def _luau_key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) else f'["{k}"]'


def _luau_value(v: Any, indent: str = "\t") -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if _num(v):
        return _luau_number(v)
    if isinstance(v, str):
        return json.dumps(v)
    if v is None:
        return "nil"
    if isinstance(v, list):
        if not v:
            return "{}"
        inner = indent + "\t"
        return "{\n" + "".join(f"{inner}{_luau_value(x, inner)},\n" for x in v) + indent + "}"
    if isinstance(v, dict):
        if not v:
            return "{}"
        inner = indent + "\t"
        return "{\n" + "".join(f"{inner}{_luau_key(k)} = {_luau_value(x, inner)},\n" for k, x in v.items()) + indent + "}"
    raise ValueError(f"cannot write {type(v).__name__} to Luau")


def to_luau(sheet: dict[str, Any], header: str = "") -> str:
    """The sheet as a Luau module shaped like a game's Beats module: the beats as fields, then
    Beats.clips and Beats.windows (a window anchored on a beat's exact time names that beat), the
    resolved timing, and any other keys the sheet carried."""
    beats = sheet["beats"]
    clash = sorted(set(beats) & ({"clips", "windows", "storyEnd", *DERIVED} | set(sheet) - set(AUTHORED)))
    if clash:
        raise ValueError(f"beats {clash} share a name with the module's own fields; rename them to export Luau")
    lines = ["--!strict"]
    for row in (header or "").splitlines():
        lines.append(f"-- {row}" if row else "--")
    lines += ["-- Story time (s) is what bodies and clips live in; windows stretch it over real time (r).",
              "",
              "export type Window = {", "\tname: string,", "\tat: number,", "\trampIn: number?,", "\tfreeze: number?,",
              "\thold: number?,", "\tscale: number?,", "\trampOut: number?,", "}", "",
              "local Beats = {"]
    for name, s in sorted(beats.items(), key=lambda kv: (kv[1], kv[0])):
        lines.append(f"\t{_luau_key(name)} = {_luau_number(s)},")
    lines += ["}", "", "-- Clip placement on the story clock: clip time = s - start.", "Beats.clips = {"]
    for name, c in sorted(sheet.get("clips", {}).items(), key=lambda kv: (kv[1]["start"], kv[0])):
        lines.append(f"\t{_luau_key(name)} = {_luau_value(c, chr(9))},")
    lines += ["}", "", "Beats.windows = {"]
    for w in sheet.get("windows", []):
        same = [b for b, s in beats.items() if s == w["at"]]
        anchor = w["name"] if w["name"] in same else same[0] if len(same) == 1 else None
        at = f"Beats.{anchor}" if anchor and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", anchor) else _luau_number(w["at"])
        rest = "".join(f", {k} = {_luau_number(w[k])}" for k in WINDOW_FIELDS[2:] if k in w)
        extra = "".join(f", {_luau_key(k)} = {_luau_value(v, chr(9))}" for k, v in w.items() if k not in WINDOW_FIELDS)
        note = f" -- = {' = '.join('Beats.' + b for b in sorted(same))}" if len(same) > 1 and not anchor else ""
        lines.append(f"\t{{ name = {json.dumps(w['name'])}, at = {at}{rest}{extra} }},{note}")
    lines += ["} :: { Window }", "", f"Beats.storyEnd = {_luau_number(sheet['story_end'])}"]
    for key in ("real_duration", "segments", "window_times"):
        lines.append(f"Beats.{key} = {_luau_value(sheet[key], '')}")
    for key, value in sheet.items():
        if key in AUTHORED + DERIVED:
            continue
        target = f"Beats.{key}" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) else f"Beats[{json.dumps(key)}]"
        lines.append(f"{target} = {_luau_value(value, '')}")
    lines += ["", "return Beats", ""]
    return "\n".join(lines)
