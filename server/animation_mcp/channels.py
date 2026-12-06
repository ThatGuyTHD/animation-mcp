"""Per-channel control: keys per body control, channel offsets and eases, stepped spans, the dope sheet.

A channel is one body control (pelvis, spine, head, a hand, a foot) or one explicitly keyed joint. With
``keying: "channels"`` (on the plan or a beat) a beat keys only the controls it names: the others keep moving
through it on their own curves. A control's ``offset_frames`` moves its key off the beat's frame (the hips lead,
the hand arrives late); its ``ease`` and ``overshoot`` shape its own move into the key. ``steps`` spans show
held drawings (anime timing). The compiler places the keys (compiler.compile_plan) and the fallback engine
applies the steps to the final per-frame pose (engine_fallback.bake); the Blender engine keys those samples.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from . import kinematics as K

CONTROLS = ("pelvis", "spine", "head", "right_hand", "left_hand", "right_foot", "left_foot")
TORSO = ("pelvis", "spine")
REFUSABLE = ("body_refit", "stance_pivot", "stance_spread", "stance_refit", "limb_route", "polish")
# Listed but not refusable yet: auto_step (feet step on arcs; lift 0 slides instead), rigid_rise, assist.
REPORTED = ("auto_step", "rigid_rise", "assist")


def refused_set(plan) -> frozenset:
    """Plan.automation as the solver reads it: refused kinds and ids; literal refuses every refusable kind."""
    spec = plan.automation or {}
    out = set(spec.get("refuse", []))
    if spec.get("literal"):
        out |= set(REFUSABLE)
    return frozenset(out)


def adjustments(plan, prog) -> list[dict[str, Any]]:
    """Every automatic change the solver made to the authored poses, as addressable items:
    {id, kind, control, beat, frames, amount, note, refused}."""
    refuse = refused_set(plan)
    out = []
    for entry in prog.body:
        beat = entry["beat"]
        for c in entry["controls"]:
            kind = c.get("kind")
            if kind is None:
                if c.get("control") == "feet" and c.get("pivot"):
                    kind = "stance_pivot"
                elif c.get("control") == "feet" and "stance" in c:
                    kind = "stance_spread" if "asked height" in c.get("note", "") else "stance_refit"
                elif c.get("control") == "pelvis" and c.get("status") in ("adjusted", "placed") and "offset" in c:
                    kind = "body_refit"
                elif c.get("assist"):
                    kind = "assist"
                elif c.get("status") == "routed" or c.get("path"):
                    kind = "limb_route"
            if kind is None:
                continue
            control = c.get("control")
            ident = f"{kind}:{control}@{beat}"
            amount = c.get("would", c.get("pivot", c.get("stance")))
            if kind == "body_refit" and amount is None and "offset" in c and "requested" in c:
                amount = round(math.dist(c["offset"], c["requested"]), 3)
            elif isinstance(amount, list) and "requested" in c:
                amount = round(math.dist(amount, c["requested"]), 3)
            out.append(dict(id=ident, kind=kind, control=control, beat=beat, frame=entry["frame"],
                            amount=amount, note=c.get("note", ""),
                            refused=c.get("status") == "refused" or kind in refuse or ident in refuse,
                            refusable=kind in REFUSABLE))
    for s in prog.steps:
        out.append(dict(id=f"auto_step:{s['control']}@{s.get('to_beat', '')}", kind="auto_step", control=s["control"],
                        beat=s.get("to_beat"), frames=s["frames"], amount=s.get("distance"),
                        note=s.get("note", "automatic step between plants"), refused=False, refusable=False))
    if prog.polish or "polish" in refuse:
        out.append(dict(id="polish", kind="polish", control="all", beat=None, amount=prog.polish.get("overlap"),
                        note="secondary motion springs after the keys", refused="polish" in refuse, refusable=True))
    return out


def keying_of(plan, beat) -> str:
    return beat.keying or plan.keying or "pose"


def driven_joints(rig, a, control: str) -> set[str]:
    """The joints a body control writes."""
    if control == "pelvis":
        return {a.pelvis}
    if control == "spine":
        return set(a.spine) or {a.pelvis}  # one-part torso (R6): the spine is the Torso too
    if control == "head":
        return set(a.neck or ((a.head,) if a.head else ()))
    limb = a.limbs.get(control)
    if limb is None:
        return set()
    return {j for j in (*limb.joints, limb.effector) if j in rig.joints}


def primary_joint(rig, a, control: str) -> Optional[str]:
    """The joint whose keys stand for a control's keys (neighbour checks, the dope sheet)."""
    if control in TORSO:
        return (a.spine[0] if control == "spine" and a.spine else a.pelvis)
    if control == "head":
        return (a.neck or (a.head,))[0] if (a.neck or a.head) else None
    limb = a.limbs.get(control)
    return limb.joints[0] if limb else None


# ------------------------------------------------------------------ validation
def validate_steps(steps, beat_ids, fps) -> list[str]:
    problems = []
    if not isinstance(steps, list):
        return ["steps must be a list of {from_beat, to_beat, drawings_per_second}"]
    for s in steps:
        if not isinstance(s, dict) or set(s) - {"from_beat", "to_beat", "drawings_per_second", "channels"}:
            problems.append("each step span is {from_beat, to_beat, drawings_per_second (default 12), channels?}")
            continue
        for ref in ("from_beat", "to_beat"):
            if s.get(ref) not in beat_ids:
                problems.append(f"steps: {ref} '{s.get(ref)}' is not a beat")
        dps = s.get("drawings_per_second", 12)
        if not isinstance(dps, (int, float)) or isinstance(dps, bool) or not math.isfinite(dps) or not 0 < dps <= fps:
            problems.append(f"steps: drawings_per_second must be above 0 and at most the clip's fps ({fps}); "
                            "12 = on 2s at 24 fps, 8 = on 3s")
        channels = s.get("channels")
        if channels is not None and (not isinstance(channels, list)
                                     or any(c not in CONTROLS for c in channels)):
            problems.append(f"steps: channels must name body controls {list(CONTROLS)}")
        if (s.get("from_beat") in beat_ids and s.get("to_beat") in beat_ids
                and list(beat_ids).index(s["to_beat"]) < list(beat_ids).index(s["from_beat"])):
            problems.append("steps: to_beat comes before from_beat")
    return problems


def validate_automation(spec) -> list[str]:
    if not spec:
        return []
    if not isinstance(spec, dict) or set(spec) - {"refuse", "literal"}:
        return ["automation is {refuse: [kind or adjustment id], literal: true/false}"]
    problems = []
    if "literal" in spec and not isinstance(spec["literal"], bool):
        problems.append("automation.literal must be true or false")
    refuse = spec.get("refuse", [])
    if not isinstance(refuse, list) or any(not isinstance(r, str) for r in refuse):
        problems.append("automation.refuse lists adjustment kinds or ids")
    else:
        for r in refuse:
            if ":" not in r and r not in REFUSABLE:
                problems.append(f"automation.refuse: unknown kind '{r}'; kinds: {list(REFUSABLE)} "
                                "(or an adjustment id such as 'stance_pivot:feet@cross')")
    return problems


# ------------------------------------------------------------------ control-space values (R6 torso split)
def control_angles(control) -> Optional[tuple[float, float, float]]:
    if not isinstance(control, dict) or not set(control) & {"turn", "lean", "tilt"}:
        return None
    return tuple(float(control.get(k, 0.0)) for k in ("turn", "lean", "tilt"))


def angle_track(plan, bodies, beat_frames, control: str):
    """(frame, (turn, lean, tilt), ease) keys of pelvis or spine as the author wrote them: a beat naming
    it keys its angles; a pose-keyed beat that does not name it holds the value it had."""
    from .easing import get as _ease  # noqa: F401  (validated names)

    keys, current = [], (0.0, 0.0, 0.0)
    for b in plan.beats:
        own = control_angles((bodies.get(b.id) or {}).get(control))
        if own is not None:
            current = own
            keys.append((beat_frames[b.id], current, (b.body.get(control) or {}).get("ease") or b.ease or "linear"))
        elif keying_of(plan, b) == "pose" and b.id in bodies:
            keys.append((beat_frames[b.id], current, b.ease or "linear"))
    return keys


def angles_at(track, frame) -> tuple[float, float, float]:
    from . import easing as E

    if not track:
        return (0.0, 0.0, 0.0)
    if frame <= track[0][0]:
        return track[0][1]
    for (f0, a0, _), (f1, a1, ease) in zip(track, track[1:]):
        if f0 <= frame <= f1:
            if f1 == f0:
                return a1
            u = E.get("linear" if ease == "spline" else ease)((frame - f0) / (f1 - f0))
            return tuple(x + (y - x) * u for x, y in zip(a0, a1))
    return track[-1][1]


# ------------------------------------------------------------------ stepped spans
def resolve_steps(plan, beat_meta, fps, frames) -> list[dict[str, Any]]:
    """Each span in frames, with its drawing length and the frames that start a drawing: one every
    fps/dps frames from the span's start, plus every beat frame inside it (a key pose is always a drawing)."""
    out = []
    order = [b.id for b in plan.beats]
    for s in plan.steps:
        start, end = beat_meta[s["from_beat"]]["frame"], beat_meta[s["to_beat"]]["frame"]
        if end <= start:
            continue
        step = fps / float(s.get("drawings_per_second", 12))
        # Every pose inside the span is a drawing on its own frame; between poses the drawings are spaced
        # evenly, as close to fps/dps frames as whole frames allow (no drawing shrinks around a key).
        i0, i1 = order.index(s["from_beat"]), order.index(s["to_beat"])
        anchors = sorted({start, end} | {beat_meta[bid]["frame"] for bid in order[i0:i1 + 1]
                                         if start < beat_meta[bid]["frame"] < end})
        starts = set()
        for a0, a1 in zip(anchors, anchors[1:]):
            count = max(1, int(round((a1 - a0) / step)))
            starts |= {a0 + int(round(i * (a1 - a0) / count)) for i in range(count)}
        out.append(dict(start=start, end=end, frames_per_drawing=round(step, 3), drawings=sorted(starts),
                         channels=s.get("channels"), from_beat=s["from_beat"], to_beat=s["to_beat"],
                         drawings_per_second=float(s.get("drawings_per_second", 12))))
    return out


def stepped_joints(rig, a, span) -> Optional[set[str]]:
    """The joints a span steps: all (None) or the named controls' joints and their children."""
    if not span.get("channels"):
        return None
    joints = set()
    for c in span["channels"]:
        joints |= driven_joints(rig, a, c)
    return joints


def apply_steps(rig, spans, locals_f, root_off) -> list[dict[str, Any]]:
    """Hold each drawing: every frame of a span takes the local rotations (and root, when every channel
    steps) of the drawing it belongs to. The span's last frame is the next key pose and is left alone."""
    from .body_pose import anatomy

    if not spans:
        return []
    a = anatomy(rig)
    report = []
    for span in spans:
        only = stepped_joints(rig, a, span)
        drawings = span["drawings"]
        held = 0
        for fr in range(span["start"], span["end"]):
            if fr >= len(locals_f):
                break
            src = max(d for d in drawings if d <= fr)
            if src == fr:
                continue
            for j, q in locals_f[src].items():
                if only is None or j in only:
                    locals_f[fr][j] = q
            if only is None:
                root_off[fr] = root_off[src]
            held += 1
        report.append(dict(frames=[span["start"], span["end"]], drawings=len(drawings), held_frames=held,
                           drawings_per_second=span["drawings_per_second"]))
    return report


# ------------------------------------------------------------------ dope sheet
def _summary(control, value) -> str:
    if not isinstance(value, dict):
        return str(value)
    parts = []
    for k in ("turn", "lean", "tilt", "nod"):
        if k in value:
            parts.append(f"{k} {value[k]:g}")
    for k in ("offset", "at", "direction", "look_at", "via"):
        if k in value:
            parts.append(f"{k} [{', '.join(f'{v:g}' for v in value[k])}]")
    for k in ("from", "path", "planted", "free", "lift", "assist"):
        if k in value:
            parts.append(f"{k} {value[k]}")
    return ", ".join(parts) or "(held value)"


def dope_sheet(plan, prog, rig, controls=None, window=None) -> str:
    """Text dope sheet: per channel, its keys by frame with beat, value, ease, offset and source."""
    from .body_pose import anatomy

    a = anatomy(rig)
    first, last = (0, prog.frames - 1) if not window else (int(window[0]), int(window[1]))
    rows = prog.channel_keys or []
    wanted = list(controls or (*CONTROLS, *sorted({r["control"] for r in rows if r["control"].startswith("joint:")})))
    lines = [f"DOPE SHEET  {plan.name}  {prog.fps} fps  frames {first}-{last}  keying={plan.keying}"]
    hits = [f"f{h['frame']} Hit {h.get('index', '')} ({h['effector']})" for h in prog.hits
            if first <= h["frame"] <= last]
    if hits:
        lines.append("hits: " + "; ".join(hits))
    pauses = [f"f{p0}-f{p1}" for p0, p1 in prog.pauses if p1 >= first and p0 <= last]
    if pauses:
        lines.append("hit pauses (every channel frozen): " + ", ".join(pauses))
    if getattr(prog, "stepped", None):
        lines.append("stepped spans: " + ", ".join(
            f"f{s['start']}-f{s['end']} at {s['drawings_per_second']:g}/s ({s['frames_per_drawing']:g} f per drawing)"
            + (f" {s['channels']}" if s.get("channels") else "") for s in prog.stepped))
    for control in wanted:
        keys = [r for r in rows if r["control"] == control and first <= r["frame"] <= last]
        if not keys:
            continue
        lines.append(f"{control}:")
        for r in keys:
            extra = []
            if r.get("offset_frames"):
                extra.append(f"offset {r['offset_frames']:+d}")
            if r.get("hold"):
                extra.append(f"hold to f{r['hold']}")
            lines.append(f"  f{r['frame']:<4d} {r['beat']:<16s} {r['source']:<9s} ease {r['ease']:<12s} "
                         f"{_summary(control, r.get('value'))}" + (f"  [{'; '.join(extra)}]" if extra else ""))
    pinned = sorted({(k.joint, k.frame) for k in prog.fk_keys if k.tangent is not None and first <= k.frame <= last})
    if pinned:
        lines.append("pinned slopes (keep_neighbours / retimed spans): " +
                     ", ".join(f"{j} f{fr}" for j, fr in pinned))
    autos = [s for s in prog.steps if first <= s["frames"][0] <= last]
    if autos:
        lines.append("auto_steps (solver): " + "; ".join(
            f"{s['control']} f{s['frames'][0]}-f{s['frames'][1]}" for s in autos))
    routes = [r for r in prog.routes if first <= r["end"] <= last]
    if routes:
        lines.append("limb_routes (solver): " + "; ".join(f"{r['control']} into {r['beat']} {r['path']}"
                                                          for r in routes))
    if prog.polish:
        lines.append(f"polish (springs on every passive joint, after the keys): "
                     + ", ".join(f"{k} {v}" for k, v in prog.polish.items() if k in ("overlap", "breathing")))
    return "\n".join(lines)
