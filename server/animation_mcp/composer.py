"""compose_move: expand a choreography request (template + strike list) into a
full semantic Plan using the motion grammar. This is where 'fast anime 4-hit
M1 combo' becomes beats, IK directives, foot locks, markers and hit pauses.

The composer also lints the choreography against grammar rules (alternating
sides, energy escalation) and returns warnings the AI can act on.
"""
from __future__ import annotations

from typing import Any, Optional

from .library import Library
from .schemas import (Beat, FootLock, FragmentRef, HitPause, IKDirective,
                      MarkerSpec, Plan, RootMotionSeg, StyleSpec)


def _strike_side(name: str) -> Optional[str]:
    if name.endswith("_l"):
        return "l"
    if name.endswith("_r"):
        return "r"
    return None


def compose_move(lib: Library, name: str, template: str, strikes: list[str],
                 style: Optional[str] = None, timing_profile: str = "snappy_m1",
                 fps: int = 60, loop: bool = False,
                 target_duration: Optional[float] = None,
                 rig: str = "r15_blocky") -> tuple[Plan, list[str]]:
    tmpl = lib.template(template)
    if tmpl.get("kind") == "cycle":
        return _compose_cycle(lib, name, template, tmpl, strikes, style,
                              timing_profile, fps, target_duration, rig)

    style = style or "anime_shonen"
    warnings: list[str] = []
    auto = tmpl.get("auto", {})
    style_params = lib.style(style)

    plan = Plan(name=name, fps=fps, rig=rig, loop=loop,
                timing_profile=timing_profile, style=StyleSpec(base=style))

    strike_data = [lib.strike(s) for s in strikes]
    if not strike_data:
        raise ValueError("compose_move needs at least one strike")

    # ---- grammar lint
    sides = [_strike_side(s) for s in strikes]
    for i in range(1, len(sides)):
        if sides[i] and sides[i] == sides[i - 1]:
            warnings.append(f"grammar:alternate_sides - '{strikes[i-1]}' then '{strikes[i]}' "
                            f"uses the same side twice; intentional doubling only.")
    energies = [sd.get("energy", 1) for sd in strike_data]
    for i in range(1, len(energies)):
        if energies[i] < energies[i - 1]:
            warnings.append(f"grammar:escalate_energy - '{strikes[i]}' (energy {energies[i]}) "
                            f"de-escalates after '{strikes[i-1]}' (energy {energies[i-1]}).")
    levels = {sd.get("anchor") for sd in strike_data}
    if len(strikes) >= 3 and len(levels) == 1:
        warnings.append("grammar:vary_levels - every hit targets the same anchor height; "
                        "mix head/chest/gut targets for a less robotic combo.")

    # ---- lead-in
    first_tags = strike_data[0].get("tags", [])
    idle_pose = "sword_idle_r" if any(t in ("sword",) for t in first_tags) else "idle_combat"
    if auto.get("idle_lead_in", True):
        plan.beats.append(Beat(id="ready", role="idle", pose=idle_pose, dur=0.10,
                               note="lead-in from stance"))

    lead_beat_ids: list[str] = []
    for li, lead in enumerate(tmpl.get("lead", [])):
        bid = f"lead{li+1}"
        plan.beats.append(Beat(id=bid, role=lead.get("role", "windup"), pose=lead.get("pose"),
                               tags=list(lead.get("tags", [])), note="template lead beat"))
        lead_beat_ids.append(bid)

    # ---- per-hit beats
    n = len(strikes)
    for i, (sname, sd) in enumerate(zip(strikes, strike_data)):
        h = i + 1
        is_finisher = (i == n - 1)
        eff = sd["effector"]
        tags = [f"hit:{h}", f"effector:{eff}", f"strike:{sname}"] + (["finisher"] if is_finisher else [])

        w_id, s_id, c_id = f"h{h}_windup", f"h{h}_strike", f"h{h}_contact"
        plan.beats.append(Beat(id=w_id, role="windup", pose=sd["windup_pose"], tags=list(tags),
                               note=f"{sname} load" + (" (finisher: bigger telegraph)" if is_finisher else "")))
        plan.beats.append(Beat(id=s_id, role="strike", pose=sd["extend_pose"], tags=list(tags),
                               note=f"{sname} fires"))
        plan.beats.append(Beat(id=c_id, role="contact", pose=sd["extend_pose"], hold=0.02,
                               tags=list(tags), note=f"{sname} impact hold"))

        if auto.get("ik_on_strike", True):
            arc = sd.get("arc", {})
            plan.ik.append(IKDirective(effector=eff, from_beat=w_id, to_beat=s_id,
                                       anchor=sd["anchor"],
                                       shape=arc.get("shape", "straight"),
                                       bow=float(arc.get("bow", 0.0))))

        for mk in auto.get("markers_per_hit", []):
            beat_id = {"windup": w_id, "strike": s_id, "contact": c_id}[mk["at"]]
            value = mk.get("value", "")
            if mk.get("value_from") == "sfx":
                value = sd.get("sfx", "whoosh")
            elif mk.get("value_from") == "hit_index":
                value = str(h)
            plan.markers.append(MarkerSpec(at_beat=beat_id, name=mk["name"], value=value,
                                           offset=float(mk.get("offset", 0.0))))
        if is_finisher:
            for mk in auto.get("finisher_markers", []):
                beat_id = {"windup": w_id, "strike": s_id, "contact": c_id}[mk["at"]]
                plan.markers.append(MarkerSpec(at_beat=beat_id, name=mk["name"],
                                               value=mk.get("value", ""), offset=float(mk.get("offset", 0.0))))
            if sd.get("trail"):
                plan.markers.append(MarkerSpec(at_beat=w_id, name="TrailOn", value="blade"))
                plan.markers.append(MarkerSpec(at_beat=c_id, name="TrailOff", value="blade", offset=0.05))
            if auto.get("hit_pause_on_finisher", True):
                extra = int(sd.get("extra_hit_pause", 0))
                base_pause = int(style_params.get("hit_pause_default", 3))
                plan.hit_pauses.append(HitPause(at_beat=s_id, frames=base_pause + extra, decay=0.6))
        elif sd.get("trail"):
            plan.markers.append(MarkerSpec(at_beat=w_id, name="TrailOn", value="blade"))
            plan.markers.append(MarkerSpec(at_beat=c_id, name="TrailOff", value="blade", offset=0.03))

        # combo cancel window after each non-final contact
        if not is_finisher:
            plan.markers.append(MarkerSpec(at_beat=c_id, name="ComboNext", value=f"hit{h+1}", offset=0.0))

    # ---- tail
    last_contact = f"h{n}_contact"
    tail_ids: list[str] = []
    for tb in tmpl.get("tail", ["recover", "settle"]):
        if isinstance(tb, dict):
            bid = tb.get("id", tb["role"])
            plan.beats.append(Beat(id=bid, role=tb["role"], pose=tb.get("pose"), note="template tail"))
        else:
            bid = tb
            pose = {"recover": "recover_guard", "settle": idle_pose}.get(tb, idle_pose)
            plan.beats.append(Beat(id=bid, role=tb, pose=pose, tags=(["finisher"] if tb == "recover" else []),
                                   note="return to stance"))
        tail_ids.append(bid)

    # ---- spans: foot locks + root motion
    first_id, last_id = plan.beats[0].id, plan.beats[-1].id
    if auto.get("foot_lock_full", True):
        plan.foot_locks.append(FootLock(foot="left", from_beat=first_id, to_beat=last_id))
        plan.foot_locks.append(FootLock(foot="right", from_beat=first_id, to_beat=last_id))

    rm = auto.get("root_motion")
    if rm:
        if rm.get("over") == "lead" and lead_beat_ids:
            f_b, t_b = (plan.beats[0].id if not plan.beats[0].tags else lead_beat_ids[0]), lead_beat_ids[-1]
            f_b = "ready" if any(b.id == "ready" for b in plan.beats) else lead_beat_ids[0]
        else:
            f_b, t_b = first_id, last_id
        plan.root_motion.append(RootMotionSeg(kind=rm.get("kind", "dash"), from_beat=f_b, to_beat=t_b,
                                              vector=tuple(rm.get("vector", (0, 0, -6))),
                                              mode=rm.get("mode", "gameplay")))
        if rm.get("mode") == "gameplay":
            plan.markers.append(MarkerSpec(at_beat=f_b, name="DashStart",
                                           value=str(abs(rm.get("vector", [0, 0, -6])[2]))))
            plan.markers.append(MarkerSpec(at_beat=t_b, name="DashEnd", value=""))

    # ---- template extra markers (names already added by an auto branch win)
    for em in auto.get("extra_markers", []):
        idx = int(em.get("at_beat_index", 0))
        if not (0 <= idx < len(plan.beats)):
            warnings.append(f"template extra_marker '{em.get('name')}' at_beat_index {idx} "
                            f"out of range; skipped")
            continue
        if any(m.name == em["name"] for m in plan.markers):
            continue
        plan.markers.append(MarkerSpec(at_beat=plan.beats[idx].id, name=em["name"],
                                       value=str(em.get("value", "")),
                                       offset=float(em.get("offset", 0.0))))

    # ---- guard discipline overlay across recovery
    if "recover" in tail_ids and not any(t in ("sword",) for t in first_tags):
        from .schemas import Overlay
        plan.overlays.append(Overlay(fragment="guard_arms_tight", from_beat="recover",
                                     to_beat=tail_ids[-1], weight=0.7))

    # ---- optional global time scaling toward a target duration
    if target_duration:
        from .compiler import resolve_beat_times
        prof = lib.timing_profile(timing_profile)
        style_params = lib.style(style)
        times, _ = resolve_beat_times(plan, prof, style_params)
        natural = max(t[2] for t in times.values())
        if natural > 0.05:
            plan.time_scale = max(0.4, min(2.5, target_duration / natural))
            if abs(plan.time_scale - 1.0) > 0.45:
                warnings.append(f"target_duration {target_duration}s is far from the profile's natural "
                                f"{natural:.2f}s; time_scale={plan.time_scale:.2f} may distort feel. "
                                f"Consider a different timing profile.")

    problems = plan.validate()
    if problems:
        raise ValueError("composed plan failed validation (composer bug): " + "; ".join(problems))
    return plan, warnings


# ------------------------------------------------------------------ cycles
def _flip_side(name: str) -> str:
    from .library import _mirror_key
    mk = _mirror_key(name)
    if not mk:
        raise ValueError(f"cycle template pose '{name}' has no _l/_r side to mirror")
    return mk


def _compose_cycle(lib: Library, name: str, template_name: str, tmpl: dict[str, Any],
                   strikes: list[str], style: Optional[str], timing_profile: str,
                   fps: int, target_duration: Optional[float],
                   rig: str) -> tuple[Plan, list[str]]:
    """Expand a kind=cycle template (walk_cycle, run_cycle, idle_cycle) into a
    looping in-place plan: the template's pose keys (optionally auto-mirrored
    for the second half), a seam-closing repeat of key 1, footstep markers,
    Movement/Idle priority, and deliberately NO foot locks (the Humanoid drives
    travel; treadmill feet are correct for in-place locomotion)."""
    warnings: list[str] = []
    if strikes:
        warnings.append(f"template '{template_name}' is a cycle; the strikes list is ignored.")

    style = style or tmpl.get("default_style", "grounded_realistic")
    lib.style(style)  # validate early with a helpful error
    plan = Plan(name=name, fps=fps, rig=rig, loop=bool(tmpl.get("loop", True)),
                priority=tmpl.get("priority", "Movement"),
                timing_profile=timing_profile, style=StyleSpec(base=style))

    half = list(tmpl["poses"])
    half_holds = list(tmpl.get("holds", [0.0] * len(half)))
    poses, holds = list(half), list(half_holds)
    if tmpl.get("mirror_second_half", False):
        poses += [_flip_side(p) for p in half]
        holds += half_holds
    for p in poses:
        lib.pose(p)  # resolves mirrors; raises with suggestions if missing

    base = float(tmpl.get("beat_dur", 0.12))
    ease = tmpl.get("ease", "sine_in_out")
    natural = base * (len(poses) + 1) + sum(holds)
    scale = 1.0
    if target_duration:
        scale = max(0.4, min(2.5, target_duration / natural))
        if abs(scale - 1.0) > 0.45:
            warnings.append(f"target_duration {target_duration}s is far from the template's "
                            f"natural {natural:.2f}s; tempo scale {scale:.2f} may distort the "
                            f"gait. In game, prefer track:AdjustSpeed for speed sync.")

    for i, (pose, hold) in enumerate(zip(poses, holds)):
        plan.beats.append(Beat(id=f"k{i+1}_{pose}", role="custom", pose=pose,
                               dur=round(base * scale, 4), hold=round(hold * scale, 4),
                               ease=ease, note=f"cycle key {i+1}/{len(poses)}"))
    plan.beats.append(Beat(id="loop_close", role="custom", pose=poses[0],
                           dur=round(base * scale, 4), ease=ease,
                           note="repeats key 1 so the loop seam closes"))

    for m in tmpl.get("markers", []):
        target = next((b for b in plan.beats[:-1] if b.pose == m.get("at_pose")), None)
        if target is None:
            warnings.append(f"cycle marker '{m.get('name')}' at_pose '{m.get('at_pose')}' "
                            f"matches no key; skipped.")
            continue
        plan.markers.append(MarkerSpec(at_beat=target.id, name=m["name"],
                                       value=str(m.get("value", ""))))

    problems = plan.validate()
    if problems:
        raise ValueError("composed cycle failed validation (composer bug): " + "; ".join(problems))
    return plan, warnings
