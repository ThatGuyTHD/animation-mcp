"""Secondary motion: physically based overlap, drag, follow-through and breathing.

Authored poses describe the primary action. Real bodies also carry inertia: when
the torso whips around the head and arms lag, then overshoot and settle; when the
body lunges, loose limbs swing back. ``polish`` simulates that with one damped
spring per passive joint, driven only by its parent's rotation and its pivot's
acceleration. A joint's own authored motion is never delayed, and a body at rest
keeps its authored pose exactly. The result is deterministic and editable through
``Plan.polish``; it is applied after FK sampling and before contacts, so planted
feet and grips are still solved on top of it.

With a scene context (scene_context.py) the springs feel the game's root: the
HumanoidRootPart transform game code drives is folded into the root joint for the
simulation (so a whirl, a dash or a held body's swing drags the limbs), then
unfolded, so only joint rotations change. Legs join the simulation only where
nothing stands on them: frames tagged airborne or held_by_partner.
"""

from __future__ import annotations

import math
from typing import Any

from . import kinematics as K
from .curves import exp_rotation, log_rotation

REGIONS = ("spine", "head", "arms", "forearms", "hands", "legs", "other")
# Natural frequency (Hz) and damping ratio per region before user scaling.
# Body parts are muscle-controlled and fairly stiff; "other" covers loose
# appendages on custom rigs (tails, ears, capes) and is deliberately softer.
SPRINGS = {
    "spine": (4.5, 0.7),
    "head": (5.0, 0.65),
    "arms": (3.2, 0.55),
    "forearms": (4.0, 0.5),
    "hands": (5.5, 0.45),
    # Legs swing only where nothing stands on them: airborne or held by a partner (scene context).
    "legs": (3.0, 0.5),
    "other": (2.5, 0.4),
}
# The head stabilizes gaze, so it carries less lag than the arms.
DEFAULT_WEIGHTS = {"spine": 0.4, "head": 0.35, "arms": 0.8, "forearms": 0.8, "hands": 1.0, "legs": 0.8, "other": 1.0}
FIELDS = {"overlap", "stiffness", "damping", "regions", "breathing", "protect_hits", "protect_markers", "max_angle",
          "root_dynamics"}
DEFAULT_PROTECTED = ("Hit",)
LEG_SPANS = ("airborne", "held_by_partner")  # program tags where legs join the simulation
TRANSLATIONAL_GAIN = 0.25  # muscles hold limbs; a free pendulum would swing much more
BREATH_SECONDS = 3.6


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_polish(spec: Any) -> list[str]:
    if spec in (None, {}):
        return []
    if not isinstance(spec, dict):
        return ["polish must be an object"]
    problems = []
    extra = set(spec) - FIELDS
    if extra:
        problems.append(f"polish: unknown fields {sorted(extra)}; use {sorted(FIELDS)}")
    for key, lo, hi in (("overlap", 0, 1.5), ("stiffness", 0.25, 4), ("damping", 0.2, 3),
                        ("breathing", 0, 1), ("max_angle", 2, 45)):
        if key in spec and (not _num(spec[key]) or not lo <= spec[key] <= hi):
            problems.append(f"polish.{key} must be {lo}..{hi}")
    regions = spec.get("regions", {})
    if not isinstance(regions, dict) or set(regions) - set(REGIONS) or any(
            not _num(v) or not 0 <= v <= 2 for v in regions.values()):
        problems.append(f"polish.regions maps {list(REGIONS)} to weights 0..2")
    if "protect_hits" in spec and not isinstance(spec["protect_hits"], bool):
        problems.append("polish.protect_hits must be true/false")
    names = spec.get("protect_markers", list(DEFAULT_PROTECTED))
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names) or len(names) > 32:
        problems.append("polish.protect_markers is a list of marker names (default ['Hit'])")
    if "root_dynamics" in spec and not isinstance(spec["root_dynamics"], bool):
        problems.append("polish.root_dynamics must be true/false")
    return problems


def classify_joints(rig) -> dict[str, str]:
    """Map passive joints to polish regions; legs, the root and IK-solved feet are excluded."""
    from .body_pose import anatomy

    a = anatomy(rig)
    regions: dict[str, str] = {}
    legs = set()
    for limb in a.limbs.values():
        if limb.kind == "leg":
            legs.update((*limb.joints, limb.effector))
            continue
        regions[limb.joints[0]] = "arms"
        if not limb.rigid:
            regions[limb.joints[1]] = "forearms"
            regions[limb.effector] = "hands"
    for j in a.spine:
        regions[j] = "spine"
    for j in a.neck:
        regions[j] = "head"
    for chain_name, chain in rig.chains.items():
        if chain_name.startswith("leg"):
            legs.update((*chain["joints"], chain["effector"]))
    # The pelvis and anything above it (a floor-level Root) carry the body.
    body = {a.pelvis, rig.root_joint, *_ancestors_of(rig, a.pelvis)}
    for j in rig.order:
        if j in body or j in legs or j in regions:
            continue
        regions[j] = "other"
    for j in body:
        regions.pop(j, None)
    return regions


def leg_joints(rig) -> list[str]:
    """Leg joints (hip to foot): simulated only in airborne or held spans."""
    from .body_pose import anatomy

    out = []
    for limb in anatomy(rig).limbs.values():
        if limb.kind == "leg":
            out.extend(j for j in (*limb.joints, limb.effector) if j not in out)
    return out


def _ancestors_of(rig, joint):
    out, j = [], rig.parent(joint)
    while j:
        out.append(j)
        j = rig.parent(j)
    return out


def _subtree_center(rig, joint) -> K.Vec3:
    """Rest-space centre of mass of a joint's subtree, relative to its pivot."""
    parts = rig.raw.get("parts", {})
    stack, total, weight = [joint], (0.0, 0.0, 0.0), 0.0
    while stack:
        j = stack.pop()
        part = parts.get(j)
        if part:
            mass = max(1e-6, part["size"][0] * part["size"][1] * part["size"][2])
            center = tuple(part["center"])
        else:
            tail = rig.leaf_tail(j)
            mass = 0.2
            center = K.vadd(rig.pivot(j), K.vscale(tail, 0.5)) if tail else rig.pivot(j)
        total = K.vadd(total, K.vscale(center, mass))
        weight += mass
        stack.extend(rig.children.get(j, []))
    return K.vsub(K.vscale(total, 1.0 / weight), rig.pivot(joint))


def _soft_clamp(v: K.Vec3, limit: float) -> K.Vec3:
    n = K.vlen(v)
    if n < 1e-12 or n <= 0.5 * limit:
        return v
    scaled = 0.5 * limit + 0.5 * limit * math.tanh((n - 0.5 * limit) / (0.5 * limit))
    return K.vscale(v, scaled / n)


def _hinge_clamp(hinge, authored: K.Quat, v: K.Vec3) -> K.Vec3:
    """An elbow only bends about its hinge: keep the offset on that axis and the
    total flexion between straight and the limit (an authored pose that is
    already past straight is never pushed further)."""
    from .body_pose import flexion

    axis, flex_max = hinge
    phi = flexion(authored, axis)
    s = K.vdot(v, axis)
    return K.vscale(axis, max(min(0.0, -phi), min(max(0.0, flex_max - phi), s)))


def _hit_windows(prog, fps, names=DEFAULT_PROTECTED):
    """Frames around protected markers (Hit by default) where the spine and arms keep their
    authored path, so strikes and other marked moments land where they were posed."""
    names = set(names)
    windows = []
    for marker in prog.markers:
        if marker.name in names:
            windows.append(marker.frame)
    lead, tail = max(3, round(0.07 * fps)), max(2, round(0.04 * fps))
    ramp = max(2, round(0.08 * fps))

    def factor(frame):
        best = 1.0
        for hit in windows:
            if hit - lead <= frame <= hit + tail:
                return 0.0
            if hit - lead - ramp < frame < hit - lead:
                best = min(best, (hit - lead - frame) / ramp)
            elif hit + tail < frame < hit + tail + ramp:
                best = min(best, (frame - hit - tail) / ramp)
        return best

    return factor if windows else (lambda frame: 1.0)


def _override_gates(prog, frames: int) -> dict[str, list[float]]:
    """Per joint and frame, how much polish shows under override pose layers that ask for quiet
    (quiet_polish, as fix_seam's do): 1 minus the strongest such layer keying the joint there. At full
    weight it is the pose, with nothing added on top. Other layers leave polish as it always was."""
    from .curves import Curve

    gates: dict[str, list[float]] = {}
    for layer in getattr(prog, "pose_layers", None) or []:
        if layer.get("mode") != "override" or not layer.get("quiet_polish"):
            continue
        joints = {k["joint"] for k in layer.get("fk_keys", []) if k.get("quat") is not None}
        if not joints:
            continue
        envelope = Curve(layer.get("weight_keys", []), default=(1.0, 0.0, 0.0))
        weight = float(layer.get("weight", 1.0))
        shows = [1.0 - min(1.0, max(0.0, weight * envelope.sample(f)[0])) for f in range(frames)]
        for j in joints:
            gate = gates.setdefault(j, [1.0] * frames)
            for f in range(frames):
                gate[f] = min(gate[f], shows[f])
    return gates


def apply_polish(rig, prog, locals_f: list[dict[str, K.Quat]], root_off: list[K.Vec3],
                 world_root=None) -> dict[str, Any]:
    """Modify sampled local rotations in place. Returns a short report.
    world_root: the game's HumanoidRootPart per frame (CFrames), when a scene context drives it."""
    spec = prog.polish or {}
    overlap = float(spec.get("overlap", 0.0))
    breathing = float(spec.get("breathing", 0.0))
    F = len(locals_f)
    if F == 0 or (overlap <= 0 and breathing <= 0):
        return {}
    fps = prog.fps
    regions = classify_joints(rig)
    weights = dict(DEFAULT_WEIGHTS, **(spec.get("regions") or {}))
    report: dict[str, Any] = {"regions": {}}
    tags = getattr(prog, "tags", None) or {}
    leg_gate = _span_gate([span for tag in LEG_SPANS for span in tags.get(tag, [])], F, fps)
    if leg_gate is not None:
        for j in leg_joints(rig):
            regions[j] = "legs"
    # Root-driven dynamics: with the game's root track, simulate in game world space by folding
    # the HumanoidRootPart into the root joint; the result is unfolded back to joint rotations.
    folded = None
    if world_root and spec.get("root_dynamics", True) and len(world_root) == F and overlap > 0:
        folded = _fold_world_root(rig, prog, locals_f, root_off, world_root)
        report["root_dynamics"] = "game root"

    gates = _override_gates(prog, F)
    if breathing > 0:
        duration = (F - 1) / fps
        if prog.loop and duration < 2.0:
            # A seamless loop needs a whole breath per cycle; under 2 s that is panting.
            report["breathing"] = "skipped: loop shorter than 2 s"
        else:
            _apply_breathing(rig, prog, locals_f, regions, breathing, gates)
            report["breathing"] = breathing
    if overlap <= 0:
        return report

    stiffness = float(spec.get("stiffness", 1.0))
    damping = float(spec.get("damping", 1.0))
    limit = math.radians(float(spec.get("max_angle", 12.0)))
    protect = (_hit_windows(prog, fps, spec.get("protect_markers", DEFAULT_PROTECTED))
               if spec.get("protect_hits", True) else (lambda f: 1.0))
    # Everything between the pelvis and a striking fist lands where it was posed.
    arm_regions = {"spine", "arms", "forearms", "hands"}
    simulated = {j: r for j, r in regions.items() if weights.get(r, 0) > 0}
    if not simulated:
        if folded is not None:
            _unfold_world_root(rig, locals_f, root_off, folded)
        return report
    params = {}
    for j, region in simulated.items():
        freq, zeta = SPRINGS[region]
        omega = 2 * math.pi * freq * stiffness
        params[j] = (omega * omega, 2 * zeta * damping * omega, overlap * weights[region], region)
    centers = {j: _subtree_center(rig, j) for j in simulated}
    from .body_pose import hinges

    hinge = {j: h for j, h in hinges(rig).items() if j in simulated}
    paused = {f for a, b in prog.pauses for f in range(a, b + 1)}

    authored = [dict(frame) for frame in locals_f]
    # IK-solved keys can differ by tiny amounts at the seam; that still is a closed cycle.
    closed = prog.loop and F > 2 and all(
        K.q_angle_deg(authored[0][j], authored[-1][j]) < 0.05 for j in rig.order)
    period = F - 1 if closed else F
    dt = 1.0 / fps
    substeps = max(2, math.ceil(8 * 30 / fps))
    h = dt / substeps
    theta = {j: (0.0, 0.0, 0.0) for j in simulated}
    omega_v = {j: (0.0, 0.0, 0.0) for j in simulated}
    prev_parent: dict[str, K.Quat] = {}
    history: dict[str, list[K.Vec3]] = {j: [] for j in simulated}
    peak = {j: 0.0 for j in simulated}
    visible_at: dict[str, list[K.Vec3]] = {j: [(0.0, 0.0, 0.0)] * F for j in simulated}

    def step(f, record):
        """Advance every spring through frame f; optionally record its visible offset."""
        world_rot: dict[str, K.Quat] = {}
        world_pos: dict[str, K.Vec3] = {}
        for j in rig.order:
            par = rig.parent(j)
            anim = authored[f][j]
            if par is None:
                world_rot[j] = anim
                world_pos[j] = K.vadd(rig.pivot(j), root_off[f])
                continue
            world_pos[j] = K.vadd(world_pos[par], K.qrot(world_rot[par], K.vsub(rig.pivot(j), rig.pivot(par))))
            parent_rot = world_rot[par]
            if j not in simulated:
                world_rot[j] = K.qnorm(K.qmul(parent_rot, anim))
                continue
            k, c, gain, region = params[j]
            hist = history[j]
            if f in paused:
                prev_parent[j] = parent_rot
            else:
                if j in prev_parent:
                    # The parent frame rotated; an inertial child stays put in world space.
                    theta[j] = K.vadd(theta[j], log_rotation(K.qmul(K.qconj(parent_rot), prev_parent[j])))
                prev_parent[j] = parent_rot
                if len(hist) >= 2:
                    accel = K.vscale(K.vadd(K.vsub(world_pos[j], K.vscale(hist[-1], 2.0)), hist[-2]), fps * fps)
                    lever = K.qrot(K.qmul(parent_rot, anim), centers[j])
                    reach = K.vdot(lever, lever)
                    if reach > 1e-6:
                        alpha = K.vscale(K.vcross(lever, K.vscale(accel, -1.0)), TRANSLATIONAL_GAIN / reach)
                        omega_v[j] = K.vadd(omega_v[j], K.vscale(K.qrot(K.qconj(parent_rot), alpha), dt))
                for _ in range(substeps):
                    omega_v[j] = K.vadd(omega_v[j], K.vscale(K.vadd(K.vscale(theta[j], -k), K.vscale(omega_v[j], -c)), h))
                    theta[j] = K.vadd(theta[j], K.vscale(omega_v[j], h))
                if j in hinge:
                    # One degree of freedom: the axes are independent, so dropping
                    # the off-axis part equals simulating the hinge alone.
                    axis = hinge[j][0]
                    theta[j] = K.vscale(axis, K.vdot(theta[j], axis))
                    omega_v[j] = K.vscale(axis, K.vdot(omega_v[j], axis))
            hist.append(world_pos[j])
            if len(hist) > 2:
                hist.pop(0)
            # fades (protected markers, airborne legs, quiet override layers) scale the clamped offset,
            # so a fade starting under a capped swing eases in rather than jumping to the cap
            fade = protect(f) if region in arm_regions else 1.0
            if region == "legs":
                fade *= leg_gate(f)
            if j in gates:
                fade *= gates[j][f]
            visible = K.vscale(_soft_clamp(K.vscale(theta[j], gain), limit), fade)
            if j in hinge:
                visible = _hinge_clamp(hinge[j], anim, visible)
            if record:
                visible_at[j][f] = visible
            world_rot[j] = K.qnorm(K.qmul(parent_rot, K.qmul(exp_rotation(visible), anim)))

    def snapshot():
        return [x for j in simulated for x in (*theta[j], *omega_v[j])]

    if prog.loop:
        # Warm up until the springs settle into a periodic cycle (bounded work).
        budget = max(3, min(40, 40000 // max(1, period * len(simulated))))
        before = snapshot()
        for _ in range(budget):
            for f in range(period):
                step(f, False)
            after = snapshot()
            if max((abs(x - y) for x, y in zip(after, before)), default=0.0) < 1e-5:
                break
            before = after
    for f in range(period):
        step(f, True)
    if prog.loop:
        # Spread any residual seam difference over the cycle instead of a jump.
        saved = {j: visible_at[j][0] for j in simulated}
        step(0, True)
        for j in simulated:
            residual = K.vsub(visible_at[j][0], saved[j])
            visible_at[j][0] = saved[j]
            for f in range(period):
                visible_at[j][f] = K.vadd(visible_at[j][f], K.vscale(residual, f / period))
    if closed:
        for j in simulated:
            visible_at[j][F - 1] = visible_at[j][0]
    output = [dict(frame) for frame in authored]
    for f in range(F):
        for j in simulated:
            v = visible_at[j][f]
            if j in hinge:  # the loop seam spread can push past the hinge range
                v = _hinge_clamp(hinge[j], authored[f][j], v)
            output[f][j] = K.qnorm(K.qmul(exp_rotation(v), authored[f][j]))
            peak[j] = max(peak[j], math.degrees(K.vlen(v)))
    for f in range(F):
        locals_f[f].update({j: output[f][j] for j in simulated})
    if folded is not None:
        _unfold_world_root(rig, locals_f, root_off, folded)
    for j, region in simulated.items():
        row = report["regions"].setdefault(region, {"joints": 0, "peak_offset_deg": 0.0})
        row["joints"] += 1
        row["peak_offset_deg"] = round(max(row["peak_offset_deg"], peak[j]), 2)
    report["overlap"] = overlap
    return report


def _span_gate(spans, frames, fps):
    """Per-frame 0..1 weight: 0 outside the spans, easing in and out over ~0.08 s INSIDE them (a
    foot that lands at a span's end is still on the floor the frame after), or None."""
    if not spans:
        return None
    ramp = max(1, round(0.08 * fps))
    gate = [0.0] * frames
    for start, end in spans:
        for f in range(max(0, start), min(frames, end + 1)):
            u = min(1.0, (min(f - start, end - f) + 1) / (ramp + 1))
            gate[f] = max(gate[f], u * u * (3 - 2 * u))
    return lambda f: gate[f] if 0 <= f < frames else 0.0


def _fold_world_root(rig, prog, locals_f, root_off, world_root):
    """Fold the game's HumanoidRootPart transform into the root joint (rotation and pivot position),
    so the springs feel the world's turning and acceleration. Returns what to restore."""
    root = rig.root_joint
    hrp_offset = tuple((prog.context or {}).get("hrp_offset") or rig.pivot(root))
    saved = []
    for f, hrp in enumerate(world_root):
        saved.append((locals_f[f][root], root_off[f]))
        pivot_world = hrp.point(K.vsub(K.vadd(rig.pivot(root), root_off[f]), hrp_offset))
        locals_f[f][root] = K.qnorm(K.qmul(hrp.quat(), locals_f[f][root]))
        root_off[f] = K.vsub(pivot_world, rig.pivot(root))
    return saved


def _unfold_world_root(rig, locals_f, root_off, saved):
    root = rig.root_joint
    for f, (q, offset) in enumerate(saved):
        locals_f[f][root] = q
        root_off[f] = offset


def _apply_breathing(rig, prog, locals_f, regions, amount, gates=None):
    from .body_pose import anatomy

    gates = gates or {}

    def turned(j, f, axis, angle):
        angle *= gates[j][f] if j in gates else 1.0
        return K.qnorm(K.qmul(K.q_axis_angle(axis, angle), locals_f[f][j]))

    F = len(locals_f)
    duration = max(1e-6, (F - 1) / prog.fps)
    period = duration / max(1, round(duration / BREATH_SECONDS)) if prog.loop else BREATH_SECONDS
    limbs = anatomy(rig).limbs
    sides = {limbs[k].joints[0]: limbs[k].side for k in ("right_hand", "left_hand") if k in limbs}
    spine = [j for j, r in regions.items() if r == "spine"]
    head = [j for j, r in regions.items() if r == "head"]
    for f in range(F):
        s = math.sin(2 * math.pi * (f / prog.fps) / period)
        chest = math.radians(2.4 * amount * s)
        for j in spine:
            locals_f[f][j] = turned(j, f, (1, 0, 0), chest / len(spine))
        for j in head:
            locals_f[f][j] = turned(j, f, (1, 0, 0), -0.7 * chest / len(head))
        for j, side in sides.items():
            locals_f[f][j] = turned(j, f, (0, 0, 1), math.radians(1.2 * amount * s) * side)
