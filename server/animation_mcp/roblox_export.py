"""Roblox export: anim.json (KeyframeSequence data for the Studio companion
plugin), marker sidecar, combat config JSON + generated Luau ModuleScript.

Rotations cross the boundary as quaternions and are reconstructed in Luau via
CFrame.new(px,py,pz, qx,qy,qz,qw) - no euler-order ambiguity anywhere.
Keys are baked per-frame then reduced with a quaternion-error pruner.
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

from . import kinematics as K
from .library import Library, RigProfile
from .schemas import BakeResult, Plan, Program, plan_category


# ------------------------------------------------------------ key reduction
def reduce_quat_keys(qs: list[K.Quat], tol_deg: float = 0.7) -> list[int]:
    n = len(qs)
    if n <= 2:
        return list(range(n))
    keep = [0]
    k = 0
    i = 2
    while i < n:
        ok = True
        for f in range(k + 1, i):
            t = (f - k) / (i - k)
            interp = K.qslerp(qs[k], qs[i], t)
            if K.q_angle_deg(interp, qs[f]) > tol_deg:
                ok = False
                break
        if ok:
            i += 1
        else:
            keep.append(i - 1)
            k = i - 1
            i = k + 2
    if keep[-1] != n - 1:
        keep.append(n - 1)
    return keep


def reduce_vec_keys(ps: list[K.Vec3], tol: float = 0.01) -> list[int]:
    n = len(ps)
    if n <= 2:
        return list(range(n))
    keep = [0]
    k = 0
    i = 2
    while i < n:
        ok = True
        for f in range(k + 1, i):
            t = (f - k) / (i - k)
            if K.vdist(K.vlerp(ps[k], ps[i], t), ps[f]) > tol:
                ok = False
                break
        if ok:
            i += 1
        else:
            keep.append(i - 1)
            k = i - 1
            i = k + 2
    if keep[-1] != n - 1:
        keep.append(n - 1)
    return keep


# ------------------------------------------------------------ anim.json
def build_anim_json(bake: BakeResult, prog: Program, plan: Plan, rig: RigProfile,
                    tol_deg: float = 0.7) -> dict[str, Any]:
    fps = bake.fps
    length = (bake.frames - 1) / fps
    keys: dict[str, list[dict[str, Any]]] = {}
    total_keys = 0
    for j in bake.joints:
        qs = bake.local_quats[j]
        kept = reduce_quat_keys(qs, tol_deg)
        if j == rig.root_joint:
            kept = sorted(set(kept) | set(reduce_vec_keys(bake.root_pos, 0.01)))
        jk = []
        for f in kept:
            entry: dict[str, Any] = {"t": round(f / fps, 5), "q": [round(c, 6) for c in qs[f]]}
            if j == rig.root_joint:
                entry["p"] = [round(c, 5) for c in bake.root_pos[f]]
            jk.append(entry)
        keys[j] = jk
        total_keys += len(jk)

    markers = [{"t": round(m.frame / fps, 5), "frame": m.frame, "name": m.name, "value": m.value}
               for m in prog.markers]
    names = {m.name for m in prog.markers}
    if "Start" not in names:
        markers.insert(0, {"t": 0.0, "frame": 0, "name": "Start", "value": plan.name})
    if "End" not in names:
        markers.append({"t": round(length, 5), "frame": bake.frames - 1, "name": "End", "value": plan.name})

    hierarchy = {j: rig.parent(j) for j in bake.joints}
    return {
        "format": "animmcp-keyframes/1",
        "name": plan.name,
        "rig": rig.name,
        "fps": fps,
        "length": round(length, 5),
        "loop": plan.loop,
        "priority": plan.priority,
        "engine": bake.engine,
        "hierarchy": hierarchy,
        "joints": bake.joints,
        "keys": keys,
        "markers": markers,
        "stats": {"total_keys": total_keys, "frames_baked": bake.frames, "tolerance_deg": tol_deg},
    }


def build_marker_sidecar(prog: Program, plan: Plan, fps: int, frames: int) -> dict[str, Any]:
    length = (frames - 1) / fps
    markers = [{"time": round(m.frame / fps, 5), "frame": m.frame, "name": m.name, "value": m.value}
               for m in prog.markers]
    names = {m.name for m in prog.markers}
    if "Start" not in names:
        markers.insert(0, {"time": 0.0, "frame": 0, "name": "Start", "value": plan.name})
    if "End" not in names:
        markers.append({"time": round(length, 5), "frame": frames - 1, "name": "End", "value": plan.name})
    return {
        "format": "animmcp-markers/1",
        "animation": plan.name,
        "fps": fps,
        "length": round(length, 5),
        "markers": markers,
        "hits": prog.hits,
        "hit_pauses": [{"start_frame": a, "end_frame": b} for a, b in prog.pauses],
    }


def _thin_root_samples(samples: list) -> list:
    """Every 3rd gameplay root sample, sorted by frame, ALWAYS including the
    final one - dropping it would cut the dash short of its full distance."""
    if not samples:
        return []
    ordered = sorted(samples, key=lambda s: s[0])
    thin = ordered[::3]
    if thin[-1][0] != ordered[-1][0]:
        thin.append(ordered[-1])
    return thin


# ------------------------------------------------------------ combat config
def build_combat_config(prog: Program, plan: Plan, lib: Library,
                        overrides: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    fps = plan.fps
    length = (prog.frames - 1) / fps
    marker_by_name: dict[str, list[Any]] = {}
    for m in prog.markers:
        marker_by_name.setdefault(m.name, []).append(m)

    hits = []
    for h in prog.hits:
        beat_tags = prog.beat_meta.get(h.get("beat", ""), {}).get("tags", [])
        strike_name = next((t.split(":", 1)[1] for t in beat_tags if t.startswith("strike:")), None)
        sd = lib.strike(strike_name) if strike_name and strike_name in lib.grammar["strikes"] else {}
        hf = int(h["frame"])
        on = max((m.frame for m in marker_by_name.get("HitboxOn", []) if m.frame <= hf), default=hf - 2)
        off = min((m.frame for m in marker_by_name.get("HitboxOff", []) if m.frame >= hf), default=hf + 3)
        pause = next(((b - a) for a, b in prog.pauses if a <= hf + 2 and b >= hf), 0)
        hits.append({
            "index": int(h["index"]) if str(h["index"]).isdigit() else h["index"],
            "strike": strike_name or "custom",
            "time": round(hf / fps, 4),
            "damageMult": sd.get("damage", 1.0),
            "hitbox": {
                "shape": "box",
                "size": [4, 5, 4.5] if "kick" in (strike_name or "") else [4, 4.5, 4],
                "offsetCFrame": [0, 0, -2.5],
                "activeFrom": round(on / fps, 4),
                "activeTo": round(off / fps, 4),
            },
            "knockback": list(sd.get("knockback", [0, 2, -8])),
            "hitPauseFrames": pause,
            "effector": h["effector"],
        })

    combo_next = [{"time": round(m.frame / fps, 4), "value": m.value}
                  for m in marker_by_name.get("ComboNext", [])]
    last_contact_t = max((hh["time"] for hh in hits), default=length * 0.7)
    endlag = round(max(0.0, length - last_contact_t), 4)

    cfg = {
        "format": "animmcp-combat-config/1",
        "move": plan.name,
        "animationAssetId": "",
        "animationFile": f"{plan.name}.anim.json",
        "priority": plan.priority,
        "duration": round(length, 4),
        "fps": fps,
        "baseDamage": 5,
        "walkSpeedMult": 0.55,
        "endlag": endlag,
        "cooldown": round(length + 0.1, 4),
        "hits": hits,
        "comboWindows": combo_next,
        "cancel": {
            "open": combo_next[0]["time"] if combo_next else round(last_contact_t + 0.05, 4),
            "close": round(length - 0.05, 4),
            "into": ["dash", "block"],
        },
        "rootMotion": {
            "mode": ("gameplay" if prog.gameplay_root else "none"),
            "samples": [{"time": round(f / fps, 4), "offset": [round(c, 4) for c in v]}
                        for f, v in _thin_root_samples(prog.gameplay_root)],
        },
        "sfx": {m.value: {"at": round(m.frame / fps, 4)} for m in marker_by_name.get("SFX", []) if m.value},
        "vfx": {m.value: {"at": round(m.frame / fps, 4)} for m in marker_by_name.get("VFX", []) if m.value},
        "cameraShake": [{"time": round(m.frame / fps, 4), "intensity": float(m.value or 0.5)}
                        for m in marker_by_name.get("CameraShake", [])],
        "markers": sorted({m.name for m in prog.markers} | {"Start", "End"}),
    }
    for k, v in (overrides or {}).items():
        cfg[k] = v
    return cfg


# ------------------------------------------------------------ action config
def build_action_config(prog: Program, plan: Plan, lib: Library,
                        overrides: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """General (non-combat) gameplay config: everything a game needs to play
    the animation and sync events - loop/priority/category, marker timeline,
    footsteps, sfx/vfx/camera cues, root-motion samples. Combat moves get
    build_combat_config instead (hit windows, damage, cancel windows)."""
    fps = plan.fps
    length = (prog.frames - 1) / fps
    marker_by_name: dict[str, list[Any]] = {}
    for m in prog.markers:
        marker_by_name.setdefault(m.name, []).append(m)

    cfg = {
        "format": "animmcp-action-config/1",
        "move": plan.name,
        "category": plan_category(plan),
        "animationAssetId": "",
        "animationFile": f"{plan.name}.anim.json",
        "priority": plan.priority,
        "loop": plan.loop,
        "duration": round(length, 4),
        "fps": fps,
        "events": [{"time": round(m.frame / fps, 4), "name": m.name, "value": m.value}
                   for m in prog.markers],
        "footsteps": sorted(({"time": round(m.frame / fps, 4), "foot": m.name}
                             for m in (marker_by_name.get("FootL", [])
                                       + marker_by_name.get("FootR", []))),
                            key=lambda e: e["time"]),
        "rootMotion": {
            "mode": ("gameplay" if prog.gameplay_root else "none"),
            "samples": [{"time": round(f / fps, 4), "offset": [round(c, 4) for c in v]}
                        for f, v in _thin_root_samples(prog.gameplay_root)],
        },
        "sfx": {m.value: {"at": round(m.frame / fps, 4)} for m in marker_by_name.get("SFX", []) if m.value},
        "vfx": {m.value: {"at": round(m.frame / fps, 4)} for m in marker_by_name.get("VFX", []) if m.value},
        "cameraShake": [{"time": round(m.frame / fps, 4), "intensity": float(m.value or 0.5)}
                        for m in marker_by_name.get("CameraShake", [])],
        "markers": sorted({m.name for m in prog.markers} | {"Start", "End"}),
    }
    for k, v in (overrides or {}).items():
        cfg[k] = v
    return cfg


# ------------------------------------------------------------ Luau emission
def _luau_value(v: Any, indent: int = 0) -> str:
    pad = "\t" * indent
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(round(v, 5) if isinstance(v, float) else v)
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, list):
        if not v:
            return "{}"
        if all(isinstance(x, (int, float)) for x in v) and len(v) == 3:
            return f"Vector3.new({v[0]}, {v[1]}, {v[2]})"
        items = ",\n".join(pad + "\t" + _luau_value(x, indent + 1) for x in v)
        return "{\n" + items + ",\n" + pad + "}"
    if isinstance(v, dict):
        if not v:
            return "{}"
        items = []
        for k, val in v.items():
            key = k if k.isidentifier() else f'["{k}"]'
            items.append(f"{pad}\t{key} = {_luau_value(val, indent + 1)}")
        return "{\n" + ",\n".join(items) + ",\n" + pad + "}"
    return "nil"


def emit_config_luau(cfg: dict[str, Any], var_name: str = "CombatConfig") -> str:
    body = _luau_value(cfg, 0)
    return (f"--!strict\n"
            f"-- Generated by animation-mcp for move '{cfg['move']}'. Regenerate via export;\n"
            f"-- hand-edits will be overwritten. Times are seconds from animation start.\n"
            f"local {var_name} = {body}\n\nreturn {var_name}\n")


def emit_combat_config_luau(cfg: dict[str, Any]) -> str:
    return emit_config_luau(cfg, "CombatConfig")


# ------------------------------------------------------------ orchestrated export
def export_all(out_root: str, bake: BakeResult, prog: Program, plan: Plan,
               lib: Library, rig: RigProfile, tol_deg: float = 0.7,
               config_overrides: Optional[dict[str, Any]] = None) -> dict[str, str]:
    move_dir = os.path.join(out_root, plan.name)
    os.makedirs(move_dir, exist_ok=True)
    files: dict[str, str] = {}

    anim = build_anim_json(bake, prog, plan, rig, tol_deg)
    p = os.path.join(move_dir, f"{plan.name}.anim.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(anim, f)
    files["anim_json"] = p

    sidecar = build_marker_sidecar(prog, plan, bake.fps, bake.frames)
    p = os.path.join(move_dir, f"{plan.name}.markers.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(sidecar, f, indent=2)
    files["markers_json"] = p

    # combat moves get the full combat config; everything else gets the
    # general action config (markers/footsteps/root motion, no hit windows)
    if prog.hits:
        cfg = build_combat_config(prog, plan, lib, config_overrides)
        cfg_json_name, luau_name, luau_var = f"{plan.name}.combat_config.json", "CombatConfig.luau", "CombatConfig"
        cfg_keys = ("combat_config_json", "combat_config_luau")
        latest_cfg_names = ("combat_config.json", "CombatConfig.luau")
    else:
        cfg = build_action_config(prog, plan, lib, config_overrides)
        cfg_json_name, luau_name, luau_var = f"{plan.name}.action_config.json", "ActionConfig.luau", "ActionConfig"
        cfg_keys = ("action_config_json", "action_config_luau")
        latest_cfg_names = ("action_config.json", "ActionConfig.luau")

    p = os.path.join(move_dir, cfg_json_name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    files[cfg_keys[0]] = p

    p = os.path.join(move_dir, luau_name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(emit_config_luau(cfg, luau_var))
    files[cfg_keys[1]] = p

    # if this move previously exported as the other kind (hits added/removed
    # between iterations), remove the stale config so the folder never carries
    # two contradicting configs for one move
    stale_move_names = ((f"{plan.name}.action_config.json", "ActionConfig.luau") if prog.hits
                        else (f"{plan.name}.combat_config.json", "CombatConfig.luau"))
    for fname in stale_move_names:
        sp = os.path.join(move_dir, fname)
        if os.path.isfile(sp):
            os.remove(sp)

    # 'latest' convenience copy for the Studio plugin's default URL
    latest = os.path.join(out_root, "latest")
    os.makedirs(latest, exist_ok=True)
    for src_key, fname in (("anim_json", "anim.json"), ("markers_json", "markers.json"),
                           (cfg_keys[0], latest_cfg_names[0]),
                           (cfg_keys[1], latest_cfg_names[1])):
        with open(files[src_key], "r", encoding="utf-8") as f:
            data = f.read()
        with open(os.path.join(latest, fname), "w", encoding="utf-8") as f:
            f.write(data)
    # remove the OTHER config kind left by a previous move's export - the
    # plugin tries combat_config.json first and must not fetch a stale one
    stale_names = (("action_config.json", "ActionConfig.luau") if prog.hits
                   else ("combat_config.json", "CombatConfig.luau"))
    for fname in stale_names:
        sp = os.path.join(latest, fname)
        if os.path.isfile(sp):
            os.remove(sp)
    files["latest_dir"] = latest
    return files
