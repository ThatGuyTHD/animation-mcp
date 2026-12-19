"""Roblox export: anim.json (KeyframeSequence data for the Studio companion
plugin), marker sidecar, combat config JSON + generated Luau ModuleScript.

Rotations cross the boundary as quaternions and are reconstructed in Luau via
CFrame.new(px,py,pz, qx,qy,qz,qw) - no euler-order ambiguity anywhere.
Keys are baked per-frame then reduced with a quaternion-error pruner.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any, Optional

from . import kinematics as K
from .library import Library, RigProfile
from .schemas import BakeResult, Plan, Program
from .rigging import to_joint_basis


# ------------------------------------------------------------ key reduction
def _reduce(samples, tolerance, interpolate, distance):
    """Iterative error-bounded reduction; a static long hold needs one scan."""
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Key reduction tolerance must be finite and nonnegative")
    n = len(samples)
    if n <= 2:
        return list(range(n))
    keep, stack = {0, n - 1}, [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        maximum, index = tolerance, None
        for f in range(a + 1, b):
            error = distance(interpolate(samples[a], samples[b], (f - a) / (b - a)), samples[f])
            if error > maximum:
                maximum, index = error, f
        if index is not None:
            keep.add(index)
            stack.extend(((a, index), (index, b)))
    return sorted(keep)


def reduce_quat_keys(qs: list[K.Quat], tol_deg: float = 0.7) -> list[int]:
    return _reduce(qs, tol_deg, K.qslerp, K.q_angle_deg)


def reduce_vec_keys(ps: list[K.Vec3], tol: float = 0.01) -> list[int]:
    return _reduce(ps, tol, K.vlerp, K.vdist)


# ------------------------------------------------------------ anim.json
def build_anim_json(
    bake: BakeResult, prog: Program, plan: Plan, rig: RigProfile, tol_deg: float = 0.7,
    position_tolerance: float = .002,
) -> dict[str, Any]:
    fps = bake.fps
    length = (bake.frames - 1) / fps
    keys: dict[str, list[dict[str, Any]]] = {}
    total_keys = 0
    # Angular reduction alone can move a palm or planted foot considerably
    # through a long hierarchy. Refine against actual measured world points.
    from .export_sampling import refine_spatial_keys
    selected={j:reduce_quat_keys(bake.local_quats[j],tol_deg) for j in bake.joints}
    selected[rig.root_joint]=sorted(set(selected[rig.root_joint])|set(reduce_vec_keys(bake.root_pos,.01)))
    for j,row in bake.local_pos.items():
        selected[j]=sorted(set(selected[j])|set(reduce_vec_keys(row,.01)))
    selected,spatial=refine_spatial_keys(bake,prog,rig,selected,position_tolerance,tol_deg)
    for j in bake.joints:
        qs = [to_joint_basis(q, (0, 0, 0), rig.joints[j])[0] for q in bake.local_quats[j]]
        kept = selected[j]
        jk = []
        for f in kept:
            entry: dict[str, Any] = {"t": round(f / fps, 9), "q": [round(c, 9) for c in qs[f]]}
            if j == rig.root_joint or j in bake.local_pos:
                where = bake.root_pos[f] if j == rig.root_joint else bake.local_pos[j][f]
                entry["p"] = [
                    round(c, 8) for c in to_joint_basis(qs[f], where, rig.joints[j])[1]
                ]
            jk.append(entry)
        keys[j] = jk
        total_keys += len(jk)

    markers = [
        {"t": round(m.frame / fps, 5), "frame": m.frame, "name": m.name, "value": m.value}
        for m in prog.markers
    ]
    names = {m.name for m in prog.markers}
    if "Start" not in names:
        markers.insert(0, {"t": 0.0, "frame": 0, "name": "Start", "value": plan.name})
    if "End" not in names:
        markers.append(
            {"t": round(length, 5), "frame": bake.frames - 1, "name": "End", "value": plan.name}
        )
    from .timeline import build_cue_timeline
    end_marker = build_cue_timeline(prog)["end_marker"]
    markers.append(dict(t=round(length, 5), frame=bake.frames - 1, **end_marker))

    hierarchy = {j: rig.parent(j) for j in bake.joints}
    joints = list(bake.joints)
    parts = (prog.sheet or {}).get("parts") or "all"
    if parts != "all":  # only some of the body: the rest keeps doing whatever else is playing
        from .stage.bridge import joints_of

        kept = joints_of(rig, parts)
        joints = [j for j in joints if j in kept]
        keys = {j: keys[j] for j in joints}
        total_keys = sum(map(len, keys.values()))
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
        "pose_container": rig.raw.get("pose_container", "HumanoidRootPart"),
        "rig_fingerprint": __import__("hashlib")
        .sha256(json.dumps(rig.raw, sort_keys=True).encode())
        .hexdigest(),
        "joints": joints,
        "keys": keys,
        "markers": markers,
        "cue_end_marker": end_marker,
        "stats": {"total_keys": total_keys, "frames_baked": bake.frames, "tolerance_deg": tol_deg,**spatial},
    }


def build_marker_sidecar(prog: Program, plan: Plan, fps: int, frames: int) -> dict[str, Any]:
    length = (frames - 1) / fps
    markers = [
        {"time": round(m.frame / fps, 5), "frame": m.frame, "name": m.name, "value": m.value}
        for m in prog.markers
    ]
    names = {m.name for m in prog.markers}
    if "Start" not in names:
        markers.insert(0, {"time": 0.0, "frame": 0, "name": "Start", "value": plan.name})
    if "End" not in names:
        markers.append(
            {"time": round(length, 5), "frame": frames - 1, "name": "End", "value": plan.name}
        )
    return {
        "format": "animmcp-markers/1",
        "animation": plan.name,
        "fps": fps,
        "length": round(length, 5),
        "markers": markers,
        "hits": prog.hits,
        "hit_pauses": [{"start_frame": a, "end_frame": b} for a, b in prog.pauses],
    }


# ------------------------------------------------------------ combat config
SHAKES = {"light": 0.3, "medium": 0.6, "heavy": 1.0}


def _shake(value) -> dict:
    """A CameraShake marker's value as an intensity: a number, or a named strength (kept as
    preset, with the intensity it stands for). Anything else keeps its text and gets 0.5."""
    text = str(value or "").strip()
    try:
        return {"intensity": float(text)} if text else {"intensity": 0.5}
    except ValueError:
        return {"intensity": SHAKES.get(text.lower(), 0.5), "preset": text}


def build_combat_config(
    prog: Program, plan: Plan, lib: Library, overrides: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    from .timeline import build_cue_timeline
    fps = plan.fps
    length = (prog.frames - 1) / fps
    marker_by_name: dict[str, list[Any]] = {}
    for m in prog.markers:
        marker_by_name.setdefault(m.name, []).append(m)

    hits = []
    for h in prog.hits:
        beat_tags = prog.beat_meta.get(h.get("beat", ""), {}).get("tags", [])
        strike_name = next((t.split(":", 1)[1] for t in beat_tags if t.startswith("strike:")), None)
        sd = (
            lib.strike(strike_name) if strike_name and strike_name in lib.grammar["strikes"] else {}
        )
        hf = int(h["frame"])
        on = max(
            (m.frame for m in marker_by_name.get("HitboxOn", []) if m.frame <= hf), default=hf - 2
        )
        off = min(
            (m.frame for m in marker_by_name.get("HitboxOff", []) if m.frame >= hf), default=hf + 3
        )
        pause = next(((b - a) for a, b in prog.pauses if a <= hf + 2 and b >= hf), 0)
        hits.append(
            {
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
            }
        )

    combo_next = [
        {"time": round(m.frame / fps, 4), "value": m.value}
        for m in marker_by_name.get("ComboNext", [])
    ]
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
            "samples": [
                # Fixed-stride thinning erases short, off-stride hit stops and
                # changes curved travel. Preserve the compiled linear samples.
                {"time": round(f / fps, 8), "offset": [round(c, 8) for c in v]}
                for f, v in prog.gameplay_root
            ],
        },
        "cueTimeline": build_cue_timeline(prog),
        "sfx": {
            m.value: {"at": round(m.frame / fps, 4)}
            for m in marker_by_name.get("SFX", [])
            if m.value
        },
        "vfx": {
            m.value: {"at": round(m.frame / fps, 4)}
            for m in marker_by_name.get("VFX", [])
            if m.value
        },
        "cameraShake": [
            {"time": round(m.frame / fps, 4), **_shake(m.value)}
            for m in marker_by_name.get("CameraShake", [])
        ],
        "markers": sorted({m.name for m in prog.markers} | {"Start", "End"}),
    }
    for k, v in (overrides or {}).items():
        cfg[k] = v
    return cfg


# ------------------------------------------------------------ Luau emission
def _luau_string(value: str) -> str:
    escapes = {'\\': '\\\\', '"': '\\"', '\n': '\\n', '\r': '\\r', '\t': '\\t'}
    # Luau accepts UTF-8 literals and decimal byte escapes. JSON's \uXXXX
    # syntax is not a Luau escape, and raw dictionary keys need quoting too.
    return '"' + ''.join(escapes.get(c, f'\\{ord(c):03d}' if ord(c) < 32 or ord(c) == 127 else c)
                         for c in value) + '"'


def _luau_value(v: Any, indent: int = 0) -> str:
    pad = "\t" * indent
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(round(v, 5) if isinstance(v, float) else v)
    if isinstance(v, str):
        return _luau_string(v)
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
            key = '[' + _luau_string(str(k)) + ']'
            items.append(f"{pad}\t{key} = {_luau_value(val, indent + 1)}")
        return "{\n" + ",\n".join(items) + ",\n" + pad + "}"
    return "nil"


def emit_combat_config_luau(cfg: dict[str, Any]) -> str:
    body = _luau_value(cfg, 0)
    return (
        f"--!strict\n"
        f"-- Generated by animation-mcp for move '{cfg['move']}'. Regenerate via generate_combat_config;\n"
        f"-- hand-edits will be overwritten. Times are seconds from animation start.\n"
        f"local CombatConfig = {body}\n\nreturn CombatConfig\n"
    )


# ------------------------------------------------------------ orchestrated export
def export_all(
    out_root: str,
    bake: BakeResult,
    prog: Program,
    plan: Plan,
    lib: Library,
    rig: RigProfile,
    tol_deg: float = 0.7,
    config_overrides: Optional[dict[str, Any]] = None,
    provenance: Optional[dict[str, Any]] = None,
    position_tolerance: float = .002,
) -> dict[str, str]:
    from .timeline import build_cue_timeline
    errors = plan.validate()
    if errors:
        raise ValueError("; ".join(errors))
    if not __import__("math").isfinite(tol_deg) or tol_deg < 0:
        raise ValueError("tolerance_deg must be finite and nonnegative")
    if not math.isfinite(position_tolerance) or position_tolerance<=0:
        raise ValueError('position_tolerance must be finite and positive')
    move_dir = os.path.join(out_root, plan.name)
    os.makedirs(move_dir, exist_ok=True)
    files: dict[str, str] = {}

    anim = build_anim_json(bake, prog, plan, rig, tol_deg,position_tolerance)
    if provenance:
        anim["provenance"] = provenance
    p = os.path.join(move_dir, f"{plan.name}.anim.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(anim, f)
    files["anim_json"] = p

    sidecar = build_marker_sidecar(prog, plan, bake.fps, bake.frames)
    if provenance:
        sidecar["provenance"] = provenance
    p = os.path.join(move_dir, f"{plan.name}.markers.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(sidecar, f, indent=2)
    files["markers_json"] = p

    p = os.path.join(move_dir, f"{plan.name}.cues.json")
    timeline = build_cue_timeline(prog, provenance)
    with open(p, "w", encoding="utf-8") as stream:
        json.dump(timeline, stream, indent=2)
    files["cues_json"] = p
    from .cue_runtime import write_cue_runtime
    files.update(write_cue_runtime(move_dir, timeline, plan.name))
    if prog.sheet and any(prog.sheet.get(k) for k in ("events", "hooks", "direction")):
        from .stage import score
        files.update(score.write(move_dir, plan.name, score.manifest(rig, prog, bake)))

    cfg = build_combat_config(prog, plan, lib, config_overrides)
    p = os.path.join(move_dir, f"{plan.name}.combat_config.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    files["combat_config_json"] = p

    p = os.path.join(move_dir, "CombatConfig.luau")
    with open(p, "w", encoding="utf-8") as f:
        f.write(emit_combat_config_luau(cfg))
    files["combat_config_luau"] = p

    # 'latest' convenience copy for the Studio plugin's default URL
    latest = os.path.join(out_root, "latest")
    os.makedirs(latest, exist_ok=True)
    for src_key, fname in (
        ("anim_json", "anim.json"),
        ("markers_json", "markers.json"),
        ("cues_json", "cues.json"),
        ("combat_config_json", "combat_config.json"),
        ("combat_config_luau", "CombatConfig.luau"),
    ):
        with open(files[src_key], "r", encoding="utf-8") as f:
            data = f.read()
        with open(os.path.join(latest, fname), "w", encoding="utf-8") as f:
            f.write(data)
    files["latest_dir"] = latest
    return files
