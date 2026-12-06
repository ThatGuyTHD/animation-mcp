"""repair_animation: mechanical fixes keyed by the fix ids that critique
findings suggest. Each fix mutates the PLAN (level 1/2) - never baked data -
so the next solve regenerates clean geometry.
"""
from __future__ import annotations

from typing import Any, Optional

from .schemas import Beat, FootLock, FragmentRef, NotFound, Plan

KNOWN_FIXES = ("pin_feet", "retime_strikes", "add_contact_hold", "increase_extension",
               "retime_beat", "clamp_reach", "smooth_root", "align_hit_markers", "close_loop",
               "clear_self_collision")


def apply_fix(plan: Plan, fix_id: str, args: Optional[dict[str, Any]] = None,
              critique_result: Optional[dict[str, Any]] = None) -> str:
    args = args or {}

    if fix_id == "pin_feet":
        if plan.foot_locks:
            plan.foot_locks.clear()
        first, last = plan.beats[0].id, plan.beats[-1].id
        plan.foot_locks.append(FootLock(foot="left", from_beat=first, to_beat=last))
        plan.foot_locks.append(FootLock(foot="right", from_beat=first, to_beat=last))
        return f"feet pinned across '{first}'..'{last}'"

    if fix_id == "retime_strikes":
        n = 0
        for b in plan.beats:
            if b.role == "strike" and (b.dur is None or b.dur > 0.075):
                b.dur = 0.065
                b.ease = b.ease or "snap"
                n += 1
        return f"tightened {n} strike beats to 65ms with snap easing"

    if fix_id == "add_contact_hold":
        hit = str(args.get("hit", ""))
        n = 0
        for b in plan.beats:
            if b.role == "contact" and (not hit or f"hit:{hit}" in b.tags):
                b.hold += 0.05
                n += 1
        return f"extended hold on {n} contact beats by 50ms"

    if fix_id == "increase_extension":
        ov = plan.style.overrides
        ov["exaggeration"] = min(1.0, float(ov.get("exaggeration", 0.55)) + 0.15)
        hit = str(args.get("hit", ""))
        moved = 0
        for d in plan.ik:
            if not hit or any(f"hit:{hit}" in b.tags and b.id == d.to_beat for b in plan.beats):
                d.offset = (d.offset[0], d.offset[1], d.offset[2] - 0.15)
                moved += 1
        return (f"exaggeration -> {ov['exaggeration']:.2f}; pushed {moved} IK targets "
                f"0.15 studs further through the target")

    if fix_id == "retime_beat":
        bid = args.get("beat_id") or args.get("hint")
        dur = args.get("dur")
        if not bid:
            return "retime_beat needs beat_id"
        b = plan.beat(bid)
        b.dur = float(dur) if dur is not None else max(0.10, (b.dur or 0.12) * 1.4)
        return f"beat '{bid}' dur -> {b.dur:.3f}s"

    if fix_id == "clamp_reach":
        n = 0
        for d in plan.ik:
            d.offset = (d.offset[0], d.offset[1], d.offset[2] + 0.2)
            n += 1
        return f"pulled {n} IK targets 0.2 studs back toward the body (reach singularity)"

    if fix_id == "smooth_root":
        plan.smooth_root = True
        return "root translation low-pass enabled"

    if fix_id == "align_hit_markers":
        if not critique_result:
            return "align_hit_markers needs a prior critique_motion result"
        moved = []
        for fd in critique_result.get("findings", []):
            if fd["gate"] == "marker_alignment" and fd.get("metric") is not None:
                # markers follow beats, so don't touch marker offsets -
                # retime the strike beats below so peak reach lands on the marker
                moved.append(fd["metric"])
        if moved:
            for b in plan.beats:
                if b.role == "strike" and (b.dur is None or b.dur > 0.05):
                    b.dur = (b.dur or 0.07) * 0.9
            return (f"strike beats tightened 10% to pull peak reach onto Hit markers "
                    f"(observed offsets: {moved})")
        return "no marker_alignment findings to fix"

    if fix_id == "close_loop":
        first = plan.beats[0]
        if plan.beats[-1].pose == first.pose:
            return "loop already closed"
        plan.beats.append(Beat(id="loop_close", role="settle", pose=first.pose,
                               fragments=[FragmentRef(**{"name": f.name, "weight": f.weight})
                                          for f in first.fragments],
                               note="auto-added to close the loop"))
        return "appended 'loop_close' beat matching the first pose"

    if fix_id == "clear_self_collision":
        # From a self_collision craft note: an additive pose layer turning the limb about its pivot
        # over the colliding frames (eased in and out), so it clears the other part.
        layer = args.get("layer")
        if not isinstance(layer, dict) or not layer.get("id") or not layer.get("keys"):
            return "clear_self_collision needs the layer from a self_collision note (critique_motion craft notes)"
        plan.pose_layers = [row for row in plan.pose_layers if not (isinstance(row, dict) and row.get("id") == layer["id"])]
        plan.pose_layers.append(dict(layer))
        return (f"pose layer '{layer['id']}': {args.get('joint')} turned {args.get('angle_deg')} deg about its pivot "
                f"over f{args.get('frames', ['?'])[0]}-f{args.get('frames', ['?', '?'])[-1]} to clear {args.get('other')}")

    raise NotFound(f"unknown fix '{fix_id}'. Known: {KNOWN_FIXES}")
