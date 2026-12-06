"""Pose by intent: spatial body controls solved into measured joint rotations.

Instead of converting every idea into per-joint Euler angles, an author can say
where the hands and feet go, where the head looks, and how the pelvis and spine
turn, lean and tilt. This module solves those intentions for the measured rig:
rigid R6 limbs, two-segment R15 limbs and custom humanoid chains.

Character axes: +X is the character's right, +Y up, -Z forward (Roblox).
Angles are degrees with natural-language signs:

    turn  + toward the character's right            (yaw)
    lean  + forward / bow   (head: ``nod`` + looks down)
    tilt  + toward the character's right side       (roll)

Positions are studs. ``from`` names the origin and axes of ``at``: ``ground``
(default; the floor under the character's rest position, character axes, fixed
in the world), ``rig`` (raw rig coordinates), or a posed body part: ``pelvis``,
``chest``, ``head``, ``shoulder`` or ``hip`` (that part's posed frame, so the
target follows the body).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Optional

from . import kinematics as K
from .geometry import world_transforms

LIMB_KEYS = ("right_hand", "left_hand", "right_foot", "left_foot")
BODY_KEYS = ("pelvis", "spine", "head", *LIMB_KEYS, "feet")
REFERENCES = ("ground", "rig", "pelvis", "chest", "head", "shoulder", "hip")
FORWARD = (0.0, 0.0, -1.0)

# Elbow/knee pole presets for the right side; X is mirrored for the left side.
# Elbows are expressed in the chest frame, knees in the foot's turned frame.
# "natural" points a hanging elbow back (the rest pose) and a reaching elbow down.
ELBOW_POLES = {
    "natural": (0.12, -0.55, 0.85),
    "down": (0.1, -1.0, 0.1),
    "out": (1.0, -0.3, 0.2),
    "back": (0.1, -0.2, 1.0),
    "up": (0.3, 1.0, 0.1),
    "in": (-1.0, -0.3, 0.2),
    "forward": (0.05, -0.3, -1.0),
}
KNEE_POLES = {
    "forward": (0.0, 0.0, -1.0),
    "out": (1.0, 0.0, -0.8),
    "in": (-0.7, 0.0, -1.0),
    "up": (0.1, 1.0, -0.4),
}
# Per-channel timing on any control: when it arrives (frames after the beat's key, negative =
# before), and the ease and overshoot of its own move into this key. The compiler consumes them;
# the solver never sees them (see compiler.channel_timing).
CHANNEL_FIELDS = {"offset_frames", "offset_keeps", "ease", "overshoot"}
LIMB_FIELDS = {"at", "from", "direction", "reach", "elbow", "knee", "pole", "turn",
               "planted", "free", "flat", "lock", "heel_up", "lift", "assist", "path", "via"} | CHANNEL_FIELDS
PELVIS_FIELDS = {"offset", "turn", "lean", "tilt"} | CHANNEL_FIELDS
SPINE_FIELDS = {"turn", "lean", "tilt"} | CHANNEL_FIELDS
HEAD_FIELDS = {"turn", "nod", "tilt", "look_at", "from", "distribute"} | CHANNEL_FIELDS
HEAD_RANGE = {"turn": 80.0, "nod_down": 60.0, "nod_up": 50.0}
# Solve statuses that need no action: the control did what was asked, or the
# body moved a little so planted feet reach the floor.
SETTLED = ("reached", "placed", "routed", "translated")


# ------------------------------------------------------------------ helpers
def _vec(value, n=3):
    return (isinstance(value, (list, tuple)) and len(value) == n
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                    for v in value))


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def body_rotation(turn=0.0, lean=0.0, tilt=0.0) -> K.Quat:
    """Yaw (turn right), then pitch (lean forward), then roll (tilt right)."""
    yaw = K.q_axis_angle((0, 1, 0), math.radians(-turn))
    pitch = K.q_axis_angle((1, 0, 0), math.radians(-lean))
    roll = K.q_axis_angle((0, 0, 1), math.radians(-tilt))
    return K.qnorm(K.qmul(K.qmul(yaw, pitch), roll))


def validate_body(spec: Any, partial: bool = False) -> list[str]:
    """Rig-independent structural checks for one beat's body controls. ``partial`` is a
    beat's own controls over a library pose, which may add fields to the pose's aims."""
    if spec in (None, {}):
        return []
    if not isinstance(spec, dict):
        return ["body must be an object of body controls"]
    problems = []
    unknown = set(spec) - set(BODY_KEYS)
    if unknown:
        problems.append(f"body: unknown controls {sorted(unknown)}; use {list(BODY_KEYS)}")

    def angles(name, value, fields):
        if not isinstance(value, dict) or set(value) - fields:
            problems.append(f"body.{name} accepts {sorted(fields)}")
            return False
        for k in fields & {"turn", "lean", "tilt", "nod"}:
            if k in value and not _num(value[k]):
                problems.append(f"body.{name}.{k} must be degrees")
        return True

    if "pelvis" in spec and angles("pelvis", spec["pelvis"], PELVIS_FIELDS):
        if "offset" in spec["pelvis"] and not _vec(spec["pelvis"]["offset"]):
            problems.append("body.pelvis.offset must be [x,y,z] studs")
    if "spine" in spec:
        angles("spine", spec["spine"], SPINE_FIELDS)
    if "head" in spec and angles("head", spec["head"], HEAD_FIELDS):
        head = spec["head"]
        if "look_at" in head and not _vec(head["look_at"]):
            problems.append("body.head.look_at must be [x,y,z]")
        if head.get("from", "ground") not in REFERENCES:
            problems.append(f"body.head.from must be one of {REFERENCES}")
        if "distribute" in head and not isinstance(head["distribute"], bool):
            problems.append("body.head.distribute must be true/false (the torso takes what the neck cannot)")
    for key in LIMB_KEYS:
        limb = spec.get(key)
        if limb is None:
            continue
        if not isinstance(limb, dict):
            problems.append(f"body.{key} must be an object")
            continue
        extra = set(limb) - LIMB_FIELDS
        if extra:
            problems.append(f"body.{key}: unknown fields {sorted(extra)}")
        modes = [m for m in ("at", "direction", "planted", "free") if limb.get(m) not in (None, False)]
        if len(modes) > 1:
            problems.append(f"body.{key}: choose one of at, direction, planted or free")
        hand = key.endswith("hand")
        if hand and any(k in limb for k in ("planted", "knee", "turn", "flat", "heel_up", "lift")):
            problems.append(f"body.{key}: planted/knee/turn/flat/heel_up/lift apply to feet")
        if "assist" in limb:
            if not hand:
                problems.append(f"body.{key}.assist applies to hands")
            elif limb["assist"] not in (True, False, "rotate"):
                problems.append(f"body.{key}.assist is true (turn or lean the torso, then move the body) "
                                "or 'rotate' (torso only)")
        if "lift" in limb and (not _num(limb["lift"]) or not 0 <= limb["lift"] <= 2):
            problems.append(f"body.{key}.lift must be 0..2 studs (0 slides the foot to its new spot)")
        if "lift" in limb and "at" not in limb:
            problems.append(f"body.{key}.lift shapes a step to a new at; give the foot an at")
        if ("path" in limb or "via" in limb) and not partial and not any(m in limb for m in ("at", "direction")):
            problems.append(f"body.{key}: path/via shape the way into a placement; give it at or direction")
        if "path" in limb and limb["path"] not in ("direct", "over", "under", "outside", "inside"):
            problems.append(f"body.{key}.path must be direct, over, under, outside or inside")
        if "via" in limb and not _vec(limb["via"]):
            problems.append(f"body.{key}.via must be an [x,y,z] point (character space, from the ground)")
        if "heel_up" in limb and (not _num(limb["heel_up"]) or not 0 <= limb["heel_up"] <= 70):
            problems.append(f"body.{key}.heel_up must be 0..70 degrees (toe stays on the floor)")
        if limb.get("heel_up") and limb.get("flat") is False:
            problems.append(f"body.{key}: heel_up needs a flat-oriented foot; remove flat=false")
        if not hand and "elbow" in limb:
            problems.append(f"body.{key}: use knee for feet")
        if "at" in limb and not _vec(limb["at"]):
            problems.append(f"body.{key}.at must be [x,y,z] studs")
        if "direction" in limb:
            if not _vec(limb["direction"]) or K.vlen(tuple(limb["direction"])) < 1e-9:
                problems.append(f"body.{key}.direction must be a nonzero [x,y,z]")
            reach = limb.get("reach", 1.0)
            if not _num(reach) or not 0.05 <= reach <= 1.0:
                problems.append(f"body.{key}.reach must be 0.05..1 (fraction of full limb length)")
        elif "reach" in limb:
            problems.append(f"body.{key}.reach needs direction")
        if limb.get("from", "ground") not in REFERENCES:
            problems.append(f"body.{key}.from must be one of {REFERENCES}")
        for pole_key, presets in (("elbow", ELBOW_POLES), ("knee", KNEE_POLES)):
            if pole_key in limb and not (isinstance(limb[pole_key], str) and limb[pole_key] in presets)                     and not _vec(limb[pole_key]):
                problems.append(f"body.{key}.{pole_key} must be one of {sorted(presets)} or [x,y,z]")
        if "pole" in limb and not _vec(limb["pole"]):
            problems.append(f"body.{key}.pole must be [x,y,z]")
        if "turn" in limb and not _num(limb["turn"]):
            problems.append(f"body.{key}.turn must be degrees")
        for flag in ("planted", "free", "flat", "lock"):
            if flag in limb and not isinstance(limb[flag], bool):
                problems.append(f"body.{key}.{flag} must be true/false")
    if "feet" in spec and spec["feet"] not in ("planted", "free"):
        problems.append("body.feet must be 'planted' or 'free'")
    from .easing import names as ease_names

    for key in ("pelvis", "spine", "head", *LIMB_KEYS):
        control = spec.get(key)
        if not isinstance(control, dict):
            continue
        offset = control.get("offset_frames", 0)
        if type(offset) is not int or not -240 <= offset <= 240:
            problems.append(f"body.{key}.offset_frames must be a whole number of frames (-240..240): when this "
                            "control arrives relative to the pose (positive later, negative earlier)")
        if "ease" in control and (not isinstance(control["ease"], str)
                                  or control["ease"].lower() not in ease_names()):
            problems.append(f"body.{key}.ease must be one of {ease_names()}")
        if "overshoot" in control and (not _num(control["overshoot"]) or not 0 <= control["overshoot"] <= 2):
            problems.append(f"body.{key}.overshoot must be 0..2 (back_in/back_out strength)")
        if control.get("offset_keeps", "target") not in ("target", "pose"):
            problems.append(f"body.{key}.offset_keeps is 'target' (the control reaches its target late or early, in "
                            "the space its from names) or 'pose' (the same joint pose arrives late or early, riding "
                            "the body)")
    return problems


def channel_timing(control) -> dict:
    """The per-channel timing fields of one body control (offset_frames, ease, overshoot)."""
    return {k: control[k] for k in CHANNEL_FIELDS if isinstance(control, dict) and k in control}


def without_timing(spec: dict) -> dict:
    """Body controls with the per-channel timing fields removed (what the solver reads)."""
    out = {}
    for key, control in spec.items():
        if isinstance(control, dict) and set(control) & CHANNEL_FIELDS:
            control = {k: v for k, v in control.items() if k not in CHANNEL_FIELDS}
        out[key] = control
    return out


# ------------------------------------------------------------------ anatomy
@dataclass(frozen=True)
class Limb:
    key: str
    kind: str  # arm / leg
    side: float  # +1 right, -1 left
    chain: str
    joints: tuple[str, ...]
    effector: str
    rigid: bool


@dataclass
class Anatomy:
    pelvis: str
    chest: str
    spine: tuple[str, ...]
    neck: tuple[str, ...]
    head: Optional[str]
    limbs: dict[str, Limb] = field(default_factory=dict)
    ground_y: float = 0.0


def _ancestors(rig, joint):
    out = []
    j = rig.parent(joint)
    while j:
        out.append(j)
        j = rig.parent(j)
    return out


def anatomy(rig) -> Anatomy:
    """Humanoid roles from declared chains; no fuzzy matching of limb names."""
    limbs = {}
    for key, chain_name in rig.raw.get("effector_chain", {}).items():
        if key not in LIMB_KEYS or chain_name not in rig.chains:
            continue
        chain = rig.chains[chain_name]
        limbs[key] = Limb(key=key, kind="arm" if key.endswith("hand") else "leg",
                          side=1.0 if key.startswith("right") else -1.0, chain=chain_name,
                          joints=tuple(chain["joints"]), effector=chain["effector"],
                          rigid=len(chain["joints"]) == 1)
    pelvis = rig.root_joint
    hips = [limbs[k].joints[0] for k in ("right_foot", "left_foot") if k in limbs]
    if hips:
        # The legs' common parent rotates the hips; a floor-level Root above it does not.
        common = _ancestors(rig, hips[0])
        for other in hips[1:]:
            mine = set(_ancestors(rig, other))
            common = [j for j in common if j in mine]
        pelvis = common[0] if common else pelvis
    chest = pelvis
    arms = [limbs[k].joints[0] for k in ("right_hand", "left_hand") if k in limbs]
    if arms:
        common = _ancestors(rig, arms[0])
        for other in arms[1:]:
            mine = set(_ancestors(rig, other))
            common = [j for j in common if j in mine]
        chest = common[0] if common else pelvis
    spine = []
    if chest != pelvis and pelvis in _ancestors(rig, chest):
        j = chest
        while j and j != pelvis:
            spine.append(j)
            j = rig.parent(j)
        spine.reverse()
    elif chest != pelvis:
        chest = pelvis  # the arms do not hang off the pelvis branch; treat the torso as one part
    limb_joints = {j for limb in limbs.values() for j in (*limb.joints, limb.effector)}
    head = "Head" if "Head" in rig.joints else next(
        (j for j in rig.order if "head" in j.lower() and j not in limb_joints), None)
    neck: list[str] = []
    if head:
        path = [head, *_ancestors(rig, head)]
        if chest in path:
            neck = list(reversed(path[:path.index(chest)]))
        else:
            neck = [head]
    return Anatomy(pelvis=pelvis, chest=chest, spine=tuple(spine), neck=tuple(neck), head=head,
                   limbs=limbs, ground_y=float(rig.raw.get("ground_y", 0.0)))


def _hand_tip(rig, limb: Limb) -> K.Vec3:
    """Rest-space hand point: knuckles of a straight wrist, or a rigid limb's tip."""
    if limb.rigid:
        return K.vadd(rig.pivot(limb.joints[0]), tuple(rig.chains[limb.chain]["effector_offset"]))
    tail = rig.leaf_tail(limb.effector)
    return K.vadd(rig.pivot(limb.effector), tail) if tail else rig.pivot(limb.effector)


def _block_axis(rig, limb: Limb) -> Optional[K.Vec3]:
    """Rest direction of a rigid limb's part along its long side, toward its tip; None
    without a measured part."""
    part = rig.raw.get("parts", {}).get(limb.joints[0])
    if not part:
        return None
    rest = part.get("rest_cframe")
    rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    k = max(range(3), key=lambda i: part["size"][i])
    axis = K.qrot(rest_q, tuple(float(i == k) for i in range(3)))
    offset = tuple(rig.chains[limb.chain]["effector_offset"])
    return axis if K.vdot(axis, offset) >= 0 else K.vscale(axis, -1.0)


# How far (sine of the angle) an arm line may come to the shoulder's own sideways axis before
# its block starts to roll over the top as in a sideways raise; see block_rotation.
SIDE_CONE = 0.85


def block_rotation(rig, limb: Limb, line: K.Vec3, chest_rot: K.Quat = K.IDENTITY,
                   along_block: bool = True) -> Optional[K.Quat]:
    """World rotation of a straight (rigid) limb laid along ``line``: its block's long axis
    (``direction``), or the line from its pivot to its tip (``at``, so the hand lands on the
    target). An R6 shoulder pivot sits on the arm block's inner face, ~18 degrees off the block's
    axis: pointing the tip line "straight ahead" angles the block into the chest, and how the block
    is turned about the line decides which side of the shoulder it hangs on. Here it hangs on the
    outer side, as at rest (forward, back, down and overhead alike), so it clears the torso and the
    head; near the shoulder's own sideways axis it rolls over the top as a sideways raise does. Any
    such rule must flip somewhere; this one flips about 40 degrees above a sideways raise (and when
    the arm points into the chest). None without a measured part."""
    axis = _block_axis(rig, limb)
    if axis is None:
        return None
    part = rig.raw["parts"][limb.joints[0]]
    centre = K.vsub(tuple(part["center"]), rig.pivot(limb.joints[0]))
    lateral = K.vsub(centre, K.vscale(axis, K.vdot(centre, axis)))  # from the axis toward the pivot's side, at rest
    if K.vlen(lateral) < 1e-6:
        return K.q_from_to(axis, line) if along_block else None
    out = K.qrot(chest_rot, (limb.side, 0.0, 0.0))
    up = K.qrot(chest_rot, (0.0, 1.0, 0.0))
    flat_out = K.vsub(out, K.vscale(line, K.vdot(out, line)))
    flat_up = K.vsub(up, K.vscale(line, K.vdot(up, line)))
    hint = K.vadd(flat_out, K.vscale(flat_up, 4.0 * max(0.0, SIDE_CONE - K.vlen(flat_out))))
    primary = axis if along_block else K.vnorm(tuple(rig.chains[limb.chain]["effector_offset"]))
    return K.quat_from_dir_and_hint(primary, line, K.vnorm(lateral), hint)


def _sole(rig, limb: Limb) -> K.Vec3:
    """Rest-space offset from the ankle (or rigid hip) pivot to the sole contact."""
    if limb.rigid:
        return tuple(rig.chains[limb.chain]["effector_offset"])
    if limb.effector not in rig.raw.get("parts", {}):
        # No measured foot part: use the floor point under the ankle at rest.
        height = rig.pivot(limb.effector)[1] - float(rig.raw.get("ground_y", 0.0))
        return (0.0, -height, 0.0) if height > 0 else (0.0, 0.0, 0.0)
    from .foot_contacts import sole_geometry
    offset, _ = sole_geometry(rig, rig.chains[limb.chain])
    return offset


def _foot_pivot(limb: Limb) -> str:
    return limb.joints[0] if limb.rigid else limb.effector


def _limb_vectors(rig, limb: Limb):
    """Rest vectors root->hinge and hinge->end of a bendable limb, and its hinge
    axis. The end is the hand point for arms and the ankle pivot for legs."""
    root, mid = rig.pivot(limb.joints[0]), rig.pivot(limb.joints[1])
    end = _hand_tip(rig, limb) if limb.kind == "arm" else rig.pivot(limb.effector)
    upper, lower = K.vsub(mid, root), K.vsub(end, mid)
    return upper, lower, _flexion_axis(K.vnorm(lower), limb.kind)


def _max_reach(rig, limb: Limb) -> float:
    """Longest root-to-end distance the hinge allows. Offset pivots (R15) make
    this shorter than the sum of the segment lengths."""
    upper, lower, hinge = _limb_vectors(rig, limb)
    terms = _hinge_terms(upper, lower, hinge)
    flex_max = FLEX_LIMIT[limb.kind]
    peak = min(flex_max, max(0.0, _wrap(math.atan2(terms[3], terms[2]))))
    return max(_hinge_reach(terms, phi) for phi in (0.0, flex_max, peak))


def _sole_reach(rig, limb: Limb, direction, contact) -> float:
    """How far from the hip a flat foot's contact point reaches along
    ``direction``: the ankle stays within the leg's reach and the contact hangs
    ``contact`` (world vector) from it."""
    radius = _max_reach(rig, limb)
    along = K.vdot(K.vnorm(direction), contact)
    return along + math.sqrt(max(0.0, along * along - K.vdot(contact, contact) + radius * radius))


def hinges(rig) -> dict[str, tuple[K.Vec3, float]]:
    """Elbow and knee joints of bendable limbs: the flexion axis of the joint's
    local rotation and its flexion limit in radians."""
    return {limb.joints[1]: (_limb_vectors(rig, limb)[2], FLEX_LIMIT[limb.kind])
            for limb in anatomy(rig).limbs.values() if not limb.rigid}


def flexion(q: K.Quat, axis: K.Vec3) -> float:
    """Signed bend of a hinge joint's local rotation about its axis (radians;
    negative bends backward past straight)."""
    return _wrap(2.0 * math.atan2(K.vdot(q[:3], axis), q[3]))


def limb_length(rig, limb: Limb) -> float:
    """Full straight reach from the limb root: to the hand point for arms, and
    straight down to the sole of a flat foot for legs."""
    if limb.rigid:
        return K.vlen(tuple(rig.chains[limb.chain]["effector_offset"]))
    if limb.kind == "arm":
        return _max_reach(rig, limb)
    return _sole_reach(rig, limb, (0.0, -1.0, 0.0), _sole(rig, limb))


def _part_center_offset(rig, joint) -> K.Vec3:
    part = rig.raw.get("parts", {}).get(joint)
    if part:
        return K.vsub(tuple(part["center"]), rig.pivot(joint))
    tail = rig.leaf_tail(joint)
    return K.vscale(tail, 0.5) if tail else (0.0, 0.0, 0.0)


def _midpoint(points, fallback):
    return K.vscale(K.vadd(points[0], points[1]), 0.5) if len(points) >= 2 else fallback


def _landmarks(rig, a: Anatomy, pos, rot):
    """Posed reference points and frames shared by every control."""
    hips = [pos[l.joints[0]] for l in a.limbs.values() if l.kind == "leg"]
    shoulders = [pos[l.joints[0]] for l in a.limbs.values() if l.kind == "arm"]
    marks = {
        "pelvis": (_midpoint(hips, pos[a.pelvis]), rot[a.pelvis]),
        "chest": (_midpoint(shoulders, pos[a.chest]), rot[a.chest]),
    }
    if a.head:
        marks["head"] = (K.vadd(pos[a.head], K.qrot(rot[a.head], _part_center_offset(rig, a.head))),
                         rot[a.head])
    return marks


def body_reference(rig) -> dict[str, Any]:
    """Rest landmarks measured from the floor origin, for choosing targets."""
    a = anatomy(rig)
    pos, rot = world_transforms(rig, {}, (0.0, 0.0, 0.0))
    marks = _landmarks(rig, a, pos, rot)
    origin = (0.0, a.ground_y, 0.0)

    def rel(p):
        return [round(v, 3) for v in K.vsub(p, origin)]

    out: dict[str, Any] = {"origin": "floor under the character (from='ground')",
                           "axes": "+X right, +Y up, -Z forward; studs",
                           "floor_y_in_rig": round(a.ground_y, 4)}
    for name in ("pelvis", "chest", "head"):
        if name in marks:
            out[name] = rel(marks[name][0])
    for key, limb in sorted(a.limbs.items()):
        side = "right" if limb.side > 0 else "left"
        if limb.kind == "arm":
            out[f"{side}_shoulder"] = rel(pos[limb.joints[0]])
            out[f"{side}_hand_rest"] = rel(_hand_tip(rig, limb))
            out["arm_length"] = round(limb_length(rig, limb), 3)
        else:
            out[f"{side}_hip"] = rel(pos[limb.joints[0]])
            out[f"{side}_foot_rest"] = rel(K.vadd(rig.pivot(_foot_pivot(limb)), _sole(rig, limb)))
            out["leg_length"] = round(limb_length(rig, limb), 3)
    out["rigid_limbs"] = any(l.rigid for l in a.limbs.values())
    return out


# r15_blocky's authored anchor table and the rest landmarks it was placed against:
# floor, pelvis, chest and head heights, shoulder half-width and arm reach. A name
# instead of a point is the measured rest wrist of that arm.
_ANCHOR_BASIS = dict(heights=(0.0, 1.85, 3.85, 4.72), shoulder=1.05, reach=1.95)
_ANCHOR_TABLE: dict[str, Any] = {
    "enemy_head": (0.0, 4.3, -2.3), "enemy_chest": (0.0, 3.1, -2.3), "enemy_gut": (0.0, 2.3, -2.3),
    "enemy_legs": (0.0, 1.0, -2.3), "punch_through_chest": (0.0, 3.0, -2.75),
    "uppercut_exit": (0.15, 4.95, -1.6), "chest_front": (0.0, 3.2, -1.6), "gut_front": (0.0, 2.4, -1.55),
    "high_apex": (0.0, 4.95, -0.9), "overhead_right": (1.0, 4.8, 0.55), "overhead_left": (-1.0, 4.8, 0.55),
    "low_sweep_front": (0.0, 0.55, -1.8), "ground_front": (0.0, 0.15, -1.6),
    "guard_chin_right": (0.45, 3.55, -0.7), "guard_chin_left": (-0.45, 3.55, -0.7),
    "hip_rest_right": "right_hand", "hip_rest_left": "left_hand",
    "kick_head_height": (0.1, 4.1, -2.0), "kick_gut_height": (0.1, 2.4, -2.1),
}


def _remap_height(y: float, src, dst) -> float:
    """Piecewise-linear landmark map; the end segments extrapolate."""
    i = next((k for k in range(len(src) - 2) if y <= src[k + 1]), len(src) - 2)
    return dst[i] + (y - src[i]) / (src[i + 1] - src[i]) * (dst[i + 1] - dst[i])


def derived_anchors(rig) -> dict[str, list[float]]:
    """Semantic strike and guard targets measured from this rig's rest landmarks.

    The reference table relates r15_blocky's authored anchors to its landmarks:
    heights map piecewise-linearly through floor, pelvis, chest and head, lateral
    offsets scale with shoulder width, forward distances with arm reach, and the hip
    rests are the measured rest wrists. Returns {} instead of guessing when the rig
    lacks two arms, two legs and a head above the chest above the pelvis."""
    a = anatomy(rig)
    if not a.head or not all(key in a.limbs for key in LIMB_KEYS):
        return {}
    pos, rot = world_transforms(rig, {}, (0.0, 0.0, 0.0))
    marks = _landmarks(rig, a, pos, rot)
    heights = (a.ground_y, marks["pelvis"][0][1], marks["chest"][0][1], marks["head"][0][1])
    arms = (a.limbs["right_hand"], a.limbs["left_hand"])
    shoulder = sum(abs(pos[limb.joints[0]][0] - marks["chest"][0][0]) for limb in arms) / 2
    reach = sum(limb_length(rig, limb) for limb in arms) / 2
    if min(b - lo for lo, b in zip(heights, heights[1:])) <= 1e-6 or min(shoulder, reach) <= 1e-6:
        return {}
    sx, sz = shoulder / _ANCHOR_BASIS["shoulder"], reach / _ANCHOR_BASIS["reach"]
    cx, cz = marks["pelvis"][0][0], marks["pelvis"][0][2]
    out = {}
    for name, spec in _ANCHOR_TABLE.items():
        if isinstance(spec, str):
            limb = a.limbs[spec]  # IK drives the wrist pivot, or a rigid limb's tip
            point = _hand_tip(rig, limb) if limb.rigid else rig.pivot(limb.effector)
        else:
            point = (cx + spec[0] * sx, _remap_height(spec[1], _ANCHOR_BASIS["heights"], heights),
                     cz + spec[2] * sz)
        out[name] = [round(v, 4) + 0.0 for v in point]
    return out


# ------------------------------------------------------------------ solver
FLEX_LIMIT = {"arm": math.radians(150.0), "leg": math.radians(155.0)}


def _wrap(angle):
    return (angle + math.pi) % (2 * math.pi) - math.pi


def _hinge_terms(upper, lower, hinge):
    """Coefficients of the root-to-end distance as a function of the hinge angle."""
    b_par = K.vscale(hinge, K.vdot(hinge, lower))
    b_perp = K.vsub(lower, b_par)
    return (K.vdot(upper, upper) + K.vdot(lower, lower), K.vdot(upper, b_par),
            K.vdot(upper, b_perp), K.vdot(upper, K.vcross(hinge, b_perp)))


def _hinge_reach(terms, phi):
    base, c0, c1, c2 = terms
    return math.sqrt(max(0.0, base + 2.0 * (c0 + c1 * math.cos(phi) + c2 * math.sin(phi))))


def _hinge_limb(origin, target, upper, lower, hinge, pole, flex_max):
    """Analytic IK for a ball joint followed by a hinge, using measured offsets.

    ``upper`` is the rest vector from the limb root to the hinge pivot and
    ``lower`` the rest vector from the hinge to the limb's end point. The hinge
    only rotates about its rest axis, so offset pivots (Roblox R15 shoulders)
    never twist the forearm. ``pole`` is where the bent elbow/knee should point.
    Returns (upper world rotation, hinge local rotation, flex radians, status, error).
    """
    d = K.vsub(target, origin)
    want = K.vlen(d)
    terms = _hinge_terms(upper, lower, hinge)
    base, c0, c1, c2 = terms

    def reach(phi):
        return _hinge_reach(terms, phi)

    amplitude, phase = math.hypot(c1, c2), math.atan2(c2, c1)
    candidates = [0.0, flex_max]
    if amplitude > 1e-9:
        c = (want * want - base - 2.0 * c0) / (2.0 * amplitude)
        if -1.0 <= c <= 1.0:
            spread = math.acos(c)
            candidates += [_wrap(phase + spread), _wrap(phase - spread)]
        candidates += [min(flex_max, max(0.0, _wrap(phase))), min(flex_max, max(0.0, _wrap(phase + math.pi)))]
    valid = [p for p in candidates if -1e-9 <= p <= flex_max + 1e-9]
    phi = min(valid, key=lambda p: (round(abs(reach(p) - want), 6), p))
    achieved = reach(phi)
    error = abs(achieved - want)
    status = "reached" if error < 1e-3 else ("out_of_reach" if want > achieved else "too_close")
    end = K.vadd(upper, K.qrot(K.q_axis_angle(hinge, phi), lower))
    direction = K.vnorm(d) if want > 1e-9 else K.vnorm(end)
    swing = K.q_from_to(end, direction)

    def swivel(swung_hinge):
        p_perp = K.vsub(pole, K.vscale(direction, K.vdot(pole, direction)))
        h_perp = K.vsub(swung_hinge, K.vscale(direction, K.vdot(swung_hinge, direction)))
        if K.vlen(p_perp) < 1e-6 or K.vlen(h_perp) < 1e-6:
            return 0.0
        # A bent hinge points along direction x hinge; aim that at the pole.
        wanted = K.vnorm(K.vcross(p_perp, direction))
        h_perp = K.vnorm(h_perp)
        return math.atan2(K.vdot(K.vcross(h_perp, wanted), direction), K.vdot(h_perp, wanted))

    psi = swivel(K.qrot(swing, hinge))
    world = K.qnorm(K.qmul(K.q_axis_angle(direction, psi), swing))
    return world, K.q_axis_angle(hinge, phi), phi, status, error


def _flexion_axis(rest_dir, kind):
    """Rest hinge axis: elbows flex the forearm forward, knees flex the shin back."""
    toward = FORWARD if kind == "arm" else (0.0, 0.0, 1.0)
    axis = K.vcross(rest_dir, toward)
    if K.vlen(axis) < 1e-6:
        axis = (1.0, 0.0, 0.0) if kind == "arm" else (-1.0, 0.0, 0.0)
    return K.vnorm(axis)


def _pole(limb: Limb, limb_spec: dict, presets: dict, default: str) -> K.Vec3:
    raw = limb_spec.get("pole", limb_spec.get("elbow" if limb.kind == "arm" else "knee", default))
    if isinstance(raw, str):
        x, y, z = presets[raw]
        return K.vnorm((x * limb.side, y, z))
    return K.vnorm(tuple(raw))


@dataclass
class BodySolve:
    quats: dict[str, K.Quat]
    root_offset: Optional[K.Vec3]
    state: dict[str, Any]
    report: list[dict[str, Any]]
    planted: dict[str, dict[str, Any]]


def solve_body(rig, spec: dict, base: dict[str, K.Quat], root_offset: K.Vec3,
               state: Optional[dict] = None, beat_id: str = "",
               explicit: Optional[set] = None, pinned: Optional[set] = None,
               only: Optional[set] = None, refuse: frozenset = frozenset()) -> BodySolve:
    """Resolve one beat's body controls on top of ``base`` local rotations.

    ``state`` carries what persists between body beats: foot placements (a
    placed foot stays planted until moved or released with ``free: true``), the
    pelvis and spine rotations, and the author's requested body position.
    ``explicit`` names joints keyed explicitly at this beat; they are kept.
    ``only`` (a channel key, channels.py) names the controls this key sets: an
    unnamed planted foot is re-solved only when the torso is keyed (it would
    otherwise leave its spot), never re-planted on its own.
    ``refuse`` (Plan.automation, channels.py) names automatic adjustments the author turned
    down, by kind or as "kind:control@beat": they are reported with what they would have done
    instead of being applied.
    """
    problems = validate_body(spec)
    if problems:
        raise ValueError(f"beat '{beat_id}': " + "; ".join(problems))

    def refused(kind, control):
        return kind in refuse or f"{kind}:{control}@{beat_id}" in refuse
    a = anatomy(rig)
    explicit = set(explicit or ())
    for key in LIMB_KEYS:
        if key in spec and key not in a.limbs:
            raise ValueError(f"beat '{beat_id}': this rig has no {key} chain; available: {sorted(a.limbs)}")
    if "head" in spec and not a.head:
        raise ValueError(f"beat '{beat_id}': this rig has no head joint for body.head")
    previous_state = state or {}
    state = {"feet": dict(previous_state.get("feet", {}))}
    for key in ("requested_root", "pelvis_q", "spine_q"):
        if key in previous_state:
            state[key] = previous_state[key]
    pose = {j: base.get(j, K.IDENTITY) for j in rig.order}
    out: dict[str, K.Quat] = {}
    report: list[dict[str, Any]] = []
    incoming = root = tuple(root_offset)
    new_root = None
    floor = (0.0, a.ground_y, 0.0)

    def setq(joint, q):
        pose[joint] = out[joint] = K.qnorm(q)

    def fk():
        return world_transforms(rig, pose, root)

    # -- pelvis and spine (the spine is relative to the pelvis). Both persist:
    # an unmentioned one keeps its previous value, never compounding.
    pelvis = spec.get("pelvis") or {}
    spine = spec.get("spine") or {}
    if "offset" in pelvis:
        new_root = root = tuple(float(v) for v in pelvis["offset"])
    held_pelvis = tuple(state.get("pelvis_q", pose[a.pelvis]))
    held_spine = tuple(state.get("spine_q", K.IDENTITY))
    if not a.spine and K.q_angle_deg(K.qmul(held_pelvis, held_spine), pose[a.pelvis]) > 0.01:
        held_pelvis, held_spine = pose[a.pelvis], K.IDENTITY  # the torso was keyed explicitly since
    turned = any(k in pelvis for k in ("turn", "lean", "tilt"))
    q_pelvis = (body_rotation(pelvis.get("turn", 0), pelvis.get("lean", 0), pelvis.get("tilt", 0))
                if turned else held_pelvis)
    q_spine = (body_rotation(spine.get("turn", 0), spine.get("lean", 0), spine.get("tilt", 0))
               if spine else held_spine)
    if a.spine:
        if turned:
            setq(a.pelvis, q_pelvis)
        if spine:
            share = K.q_scale(q_spine, 1.0 / len(a.spine))
            for j in a.spine:
                setq(j, share)
    elif turned or spine:  # one-part torso (R6): the chest is the pelvis
        setq(a.pelvis, K.qmul(q_pelvis, q_spine))
        if spine:
            report.append(dict(control="spine", status="translated",
                               r6="R6 has one torso part: the spine's turn, lean and tilt are added to the "
                                  "pelvis's on the Torso; the legs keep only the pelvis turn, so planted feet "
                                  "stay put"))
    state["pelvis_q"], state["spine_q"] = q_pelvis, q_spine

    def reference(name, limb: Optional[Limb], pos, rot):
        if name == "ground":
            return floor, K.IDENTITY
        if name == "rig":
            return (0.0, 0.0, 0.0), K.IDENTITY
        if name in ("shoulder", "hip"):
            side = "right" if limb is None or limb.side > 0 else "left"
            other = a.limbs.get(f"{side}_{'hand' if name == 'shoulder' else 'foot'}")
            if not other:
                raise ValueError(f"beat '{beat_id}': no {side} {name} on this rig")
            return pos[other.joints[0]], rot[rig.parent(other.joints[0]) or a.pelvis]
        marks = _landmarks(rig, a, pos, rot)
        if name not in marks:
            raise ValueError(f"beat '{beat_id}': rig has no {name} for from='{name}'")
        if name == "pelvis" and not a.spine and limb is not None and limb.kind == "leg":
            # One-part torso (R6): the spine turn is the upper body's, so the legs keep
            # the hips' own frame and a torso turn does not swing the feet.
            origin, frame = marks[name]
            return origin, K.qmul(frame, K.qconj(q_spine))
        return marks[name]

    # -- feet: resolve where each placed foot goes (placements persist)
    feet_mode = spec.get("feet")
    planted: dict[str, dict[str, Any]] = {}
    targets = []
    aims: dict[str, K.Vec3] = {}  # direction-placed feet: offset from the hip
    for key in ("right_foot", "left_foot"):
        if key not in a.limbs:
            continue
        limb = a.limbs[key]
        leg_spec = spec.get(key)
        if leg_spec is None and only is not None and key not in only and not only & {"pelvis", "spine", "feet"}:
            continue  # a channel key that leaves this foot and the torso alone
        if leg_spec is None:
            if feet_mode == "planted" or (feet_mode != "free" and key in state["feet"]):
                leg_spec = {"planted": True}
            else:
                if feet_mode == "free":
                    state["feet"].pop(key, None)
                continue
        if leg_spec.get("free"):
            state["feet"].pop(key, None)
            continue
        pos, rot = fk()
        previous = state["feet"].get(key)
        if (limb.rigid and "direction" in leg_spec and previous is not None
                and previous.get("direction") == _direction_key(leg_spec)):
            # R6: the same leg direction as the pose before keeps the foot where it
            # stands, so a torso turn or a lower body works against the planted foot.
            leg_spec = {**{k: v for k, v in leg_spec.items() if k not in ("direction", "from", "reach")},
                        "planted": True}
        heel = float(leg_spec.get("heel_up", 0.0))
        if leg_spec.get("planted"):
            if previous is None:
                rest = K.vadd(rig.pivot(_foot_pivot(limb)), _sole(rig, limb))
                previous = dict(point=(rest[0], a.ground_y, rest[2]), turn=0.0, heel_up=0.0)
            sole = tuple(previous["point"])
            turn = float(leg_spec.get("turn", previous.get("turn", 0.0)))
            heel = float(leg_spec.get("heel_up", previous.get("heel_up", 0.0)))
            old_turn, old_heel = previous.get("turn", 0.0), previous.get("heel_up", 0.0)
            if (heel != old_heel or turn != old_turn) and not limb.rigid:
                # Pivoting or rolling on the ball of the foot keeps the toe edge fixed.
                sole = _pivot_on_toe(rig, limb, sole, old_turn, old_heel, turn, heel)
        elif "at" in leg_spec:
            origin, frame = reference(leg_spec.get("from", "ground"), limb, pos, rot)
            sole = K.vadd(origin, K.qrot(frame, tuple(leg_spec["at"])))
            turn = float(leg_spec.get("turn", previous.get("turn", 0.0) if previous else 0.0))
            if heel > 0 and not limb.rigid:
                # `at` is always the flat footprint's centre; a lifted heel pivots on its toe edge.
                sole = _pivot_on_toe(rig, limb, sole, turn, 0.0, turn, heel)
        elif "direction" in leg_spec:
            _, frame = reference(leg_spec.get("from", "pelvis"), limb, pos, rot)
            direction = K.vnorm(K.qrot(frame, tuple(leg_spec["direction"])))
            turn = float(leg_spec.get("turn", 0.0))
            contact = toe_offset(rig, limb) if heel > 0 else _sole(rig, limb)
            if limb.rigid:
                length = limb_length(rig, limb)
            elif leg_spec.get("flat", True):
                length = _sole_reach(rig, limb, direction, K.qrot(_foot_rotation(turn, heel), contact))
            else:  # a pointed foot continues the straight leg
                upper, lower, _ = _limb_vectors(rig, limb)
                length = K.vlen(K.vadd(K.vadd(upper, lower), contact))
            sole = K.vadd(pos[limb.joints[0]], K.vscale(direction, length * float(leg_spec.get("reach", 1.0))))
            aims[key] = K.vsub(sole, pos[limb.joints[0]])  # follows the hip if the body moves
        else:
            continue
        targets.append((key, limb, leg_spec, sole, turn, heel))

    # -- rigid legs cannot bend: planted rigid feet place the body. Done before
    # the head and arms so their aims see the final body position.
    lifts = {}
    rigid_floor = [(key, limb, sole, turn) for key, limb, _, sole, turn, _ in targets
                   if limb.rigid and sole[1] <= a.ground_y + 1e-6]
    pivot_yaw = [0.0]  # how far an automatic pivot turned the stance at this beat
    stance_yaw = [_yaw(q_pelvis)]  # the hips' heading when the stance was put down
    stance_home: dict[str, dict] = {}  # where each carried straight-leg foot was put down, and the hips' turn then
    both_carried = False
    if rigid_floor:
        # Start from the author's body placement, not a previous rigid-leg
        # adjustment, so corrections do not accumulate from beat to beat.
        requested = root if "offset" in pelvis else tuple(state.get("requested_root", root))
        root, lifts = _rigid_support_height(rig, a, rigid_floor, pose, requested)
        if refused("body_refit", "pelvis") and K.vdist(root, requested) > 1e-6:
            report.append(dict(control="pelvis", status="refused", kind="body_refit",
                               would=[round(v, 3) for v in root], requested=[round(v, 3) for v in requested],
                               note=f"refused body_refit: the body stays where it was asked; it would have moved "
                                    f"{K.vdist(root, requested):.2f} studs so the straight legs reach the floor "
                                    "(planted feet may now hover or sink)"))
            root, lifts = tuple(requested), {}
        carried = {key for key, _, leg_spec, *_ in targets if leg_spec.get("planted")}
        # Feet an explicit foot lock pins (lock_feet) are the author's: never refit or pivot them.
        both_carried = len(rigid_floor) == 2 and {key for key, *_ in rigid_floor} <= carried - set(pinned or ())
        yaw_now = _yaw(q_pelvis)
        if both_carried:
            # The hips are the torso: past a small turn both feet cannot stay where they
            # stand without the body lurching sideways, so the stance pivots with the turn,
            # always from where it was put down (turning back pivots it back).
            homes = {key: (state["feet"].get(key) or {}).get("home") or dict(point=tuple(sole), yaw=yaw_now, turn=turn)
                     for key, _, sole, turn in rigid_floor}
            displaced = any(K.vdist(tuple(homes[key]["point"]), sole) > 1e-3 for key, _, sole, _ in rigid_floor)
            stance_yaw[0] = sum(h["yaw"] for h in homes.values()) / 2
            lifted_now = [(key, limb, (sole[0], a.ground_y + lifts.get(key, 0.0), sole[2]), turn)
                          for key, limb, sole, turn in rigid_floor]
            if (displaced or math.hypot(root[0] - requested[0], root[2] - requested[2]) > PIVOT_SHIFT
                    or not _rigid_reaches(rig, lifted_now, pose, root)
                    or _legs_cross(rig, a, rigid_floor, pose, root, lifts) > LEG_CROSS):
                home_floor = [(key, limb, tuple(homes[key]["point"]), homes[key].get("turn", turn))
                              for key, limb, _, turn in rigid_floor]
                home_yaw = sum(h["yaw"] for h in homes.values()) / 2
                at_home = _rigid_support_height(rig, a, home_floor, pose, requested)
                pivoted = None
                home_lifted = [(key, limb, (p[0], a.ground_y + at_home[1].get(key, 0.0), p[2]), t)
                               for key, limb, p, t in home_floor]
                if (math.hypot(at_home[0][0] - requested[0], at_home[0][2] - requested[2]) > PIVOT_SHIFT
                        or not _rigid_reaches(rig, home_lifted, pose, at_home[0])
                        or _legs_cross(rig, a, home_floor, pose, *at_home) > LEG_CROSS):
                    pivoted = _rigid_pivot(rig, a, home_floor, pose, requested, yaw_now - home_yaw)
                if pivoted is None:
                    pivoted = ({key: tuple(homes[key]["point"]) for key in homes},
                               {key: turn for key, _, _, turn in home_floor}, *at_home, 0.0)
                if refused("stance_pivot", "feet") and abs(pivoted[4]) >= 1.0:
                    report.append(dict(control="feet", status="refused", kind="stance_pivot",
                                       would=round(pivoted[4], 1),
                                       note=f"refused stance_pivot: the feet stay on their spots; the stance would "
                                            f"have pivoted {pivoted[4]:.0f} degrees with the torso's turn (the "
                                            "straight legs may cross or the body shift)"))
                    pivoted = ({key: tuple(sole) for key, _, sole, _ in rigid_floor},
                               {key: turn for key, _, _, turn in rigid_floor}, root, lifts, 0.0)
                spots, turns, root, lifts, angle = pivoted
                rigid_floor = [(key, limb, spots[key], turns[key]) for key, limb, _, _ in rigid_floor]
                targets = [(key, limb, leg_spec, spots.get(key, sole), turns.get(key, turn), heel)
                           for key, limb, leg_spec, sole, turn, heel in targets]
                pivot_yaw[0] = angle
                if abs(angle) >= 1.0:
                    report.append(dict(control="feet", status="placed", pivot=round(angle, 1),
                                       note=f"R6: the hips are the torso, so the stance pivots {angle:.0f} degrees "
                                            f"with the {yaw_now - home_yaw:.0f} degree turn (straight legs keep both "
                                            "feet planted only through small turns)",
                                       r6="big torso turns pivot the stance (the hips are the torso)"))
                elif displaced:
                    report.append(dict(control="feet", status="placed", pivot=0.0,
                                       note="R6: the turn is back, so the stance pivots back to where it stood"))
            for key in homes:
                stance_home[key] = homes[key]
        # A settle is not a lunge. Where feet placed at the beat before held the body up off the
        # height it asked for, carried feet asked for that height again (a hold restating the pose)
        # keep that resolution: the legs hold the body up again rather than spreading the stance
        # under a still pose.
        held_up = previous_state.get("held_up")
        repeated = both_carried and held_up is not None and abs(held_up - requested[1]) <= STANCE_FIT
        asked = "offset" in pelvis and abs(root[1] - requested[1]) > STANCE_FIT and not repeated
        lifted = [(key, limb, (sole[0], a.ground_y + lifts.get(key, 0.0), sole[2]), turn)
                  for key, limb, sole, turn in rigid_floor]
        give = None
        if (len(rigid_floor) == 2 and not asked and not set(pinned or ()) & {k for k, *_ in rigid_floor}
                and not _rigid_reaches(rig, lifted, pose, root)):
            # A small tilt puts the hips at slightly different heights: the feet keep their spots,
            # the body settles between the two heights and each foot gives a hair (one rests a
            # touch high, the other a touch low) rather than both sliding into a new stance.
            # The tilt also slides the hips sideways (one leg nearer its spot than the other): the
            # body may slide a little along the hips' line to even the legs out.
            side = K.qrot(q_pelvis, (1.0, 0.0, 0.0))
            side = K.vnorm((side[0], 0.0, side[2])) if math.hypot(side[0], side[2]) > 1e-3 else (1.0, 0.0, 0.0)
            give = _rigid_give(rig, a, rigid_floor, pose,
                               [K.vadd(base, K.vscale(side, 0.05 * i)) for base in (root, requested) for i in range(-6, 7)])
            if give is not None:
                root, lifts, heights = give
                targets = [(key, limb, leg_spec, (sole[0], a.ground_y + lifts[key], sole[2]) if key in heights
                            else sole, turn, heel) for key, limb, leg_spec, sole, turn, heel in targets]
                high = max(heights, key=heights.get)
                report.append(dict(control="feet", status="adjusted" if heights[high] > 0.1 else "placed",
                                   hover=round(heights[high], 3),
                                   note=f"R6: the tilted hips stand at different heights, so the planted feet keep "
                                        f"their spots and the {high.split('_')[0]} foot hovers {heights[high]:.2f} "
                                        "studs (straight legs cannot both reach); tilt less, or lift that foot on "
                                        "purpose",
                                   r6="a tilted torso puts the hips at different heights: the high foot hovers"))
        if both_carried and give is None and (asked or not _rigid_reaches(rig, lifted, pose, root)):
            # Straight legs cannot bend: going lower spreads the stance front to back
            # (lead foot forward, back foot behind), rising draws the feet back in.
            fitted = _rigid_stance(rig, a, rigid_floor, pose, requested, q_pelvis, height_asked=asked,
                                   turned=pivot_yaw[0])
            twist = yaw_now - stance_yaw[0] - pivot_yaw[0]  # the hips turned against the stance
            if asked and fitted and abs(twist) > 15 and fitted[1][1] - requested[1] > 0.05:
                # Going low with the hips turned across the stance, straight legs split along the
                # target line tip across their blocks (a corner digs in before the body drops):
                # the split may turn part of the way with the hips, the least that gets as low.
                # Only where the body would stop short of the height (closer counts as reached; a
                # turned split moves both feet with the torso's turn), and never rising: then the
                # feet just draw in along the line they stand on.
                for share in (0.25, 0.5, 0.75, 1.0):
                    other = _rigid_stance(rig, a, rigid_floor, pose, requested, q_pelvis, height_asked=asked,
                                          turned=pivot_yaw[0] + share * twist, twisted=True)
                    if other and abs(other[1][1] - requested[1]) < abs(fitted[1][1] - requested[1]) - 0.02:
                        fitted = other
            kind = "stance_spread" if asked else "stance_refit"
            if fitted and refused(kind, "feet"):
                before = {key: sole for key, _, sole, _ in rigid_floor}
                slid = max(math.hypot(fitted[0][k][0] - before[k][0], fitted[0][k][2] - before[k][2]) for k in fitted[0])
                report.append(dict(control="feet", status="refused", kind=kind, would=round(slid, 3),
                                   note=f"refused {kind}: the feet stay where they stand; the stance would have "
                                        f"spread front to back (feet sliding up to {slid:.2f} studs) "
                                        + ("to reach the asked height" if asked else "to keep both feet on the floor")))
                fitted = None
            if fitted:
                before = {key: sole for key, _, sole, _ in rigid_floor}
                spots, root, lifts, lead, capped = fitted
                slid = max(math.hypot(spots[k][0] - before[k][0], spots[k][2] - before[k][2]) for k in spots)
                for key in spots:  # a new stance is a new home for later pivots
                    stance_home[key] = dict(point=tuple(spots[key]), yaw=yaw_now,
                                            turn=next(t for k, _, _, t in rigid_floor if k == key))
                rigid_floor = [(key, limb, spots[key], turn) for key, limb, _, turn in rigid_floor]
                targets = [(key, limb, leg_spec, spots.get(key, sole), turn, heel)
                           for key, limb, leg_spec, sole, turn, heel in targets]
                width = K.vdist(spots["right_foot"], spots["left_foot"])
                note = (f"R6: straight legs cannot bend, so the stance spreads front to back ({lead} foot forward, "
                        f"feet {width:.2f} studs apart) for the asked height" if asked else
                        f"R6: the hips moved off the planted feet, so the stance shifts front to back ({lead} foot "
                        f"forward, feet {width:.2f} studs apart) to keep both feet on the floor")
                if capped and abs(root[1] - requested[1]) > 0.05:
                    note += (f"; {capped} - the body stops {abs(root[1] - requested[1]):.2f} studs from it "
                             "(lean, a wider arm line or the camera sell the rest)")
                unasked = not asked and slid > 0.3  # planted feet moved for a pose that did not ask for it
                if unasked:
                    note += (f"; the planted feet slide up to {slid:.2f} studs for it (a pelvis tilt puts the hips at "
                             "different heights, which straight legs can only answer by moving): tilt less, or place "
                             "the feet for this pose")
                report.append(dict(control="feet", status="adjusted" if unasked else "placed", stance=round(width, 2),
                                   note=note, r6="lower body shown as a front-to-back split (straight legs cannot bend)"))
        crossed = _legs_cross(rig, a, rigid_floor, pose, root, lifts)
        if crossed > LEG_CROSS:
            report.append(dict(control="feet", status="adjusted", crossed=round(crossed, 2),
                               note=f"R6: the straight legs press {crossed:.2f} studs into each other (the hips are the "
                                    "torso, so a big turn over feet held close swings the legs across); place the feet "
                                    "further apart along the turn, turn the torso less, or free a foot to step",
                               r6="the hips are the torso: a big turn over a narrow stance crosses the legs"))
        moved = K.vdist(root, requested)
        if moved > 0.05:
            # Sideways moves keep straight legs on their spots (a lean carries the hips);
            # only a body that cannot reach the asked height needs attention.
            off = abs(root[1] - requested[1])
            report.append(dict(control="pelvis", status="adjusted" if off >= (STANCE_FIT if "offset" in pelvis else 0.25)
                               or moved > RIGID_BODY_SHIFT + 0.1 else "placed",
                               offset=[round(v, 3) for v in root], requested=[round(v, 3) for v in requested],
                               note=f"rigid legs: the body moved {moved:.2f} studs so the planted feet reach "
                                    "the floor"))
        if (repeated or {k for k, *_ in rigid_floor} - carried) and root[1] - requested[1] > STANCE_FIT:
            state["held_up"] = requested[1]  # the feet placed here (or held since) keep the body up off it
        if "requested_root" not in state:
            state["requested_root"] = requested

    # -- bendable legs: a planted foot is a contact. When the requested body
    # height leaves it beyond the straight leg, lower the body just enough
    # (moving the feet would make them slide).
    bendable = [(limb, sole, turn, heel) for _, limb, leg_spec, sole, turn, heel in targets
                if not limb.rigid and sole[1] <= a.ground_y + 1e-6 and leg_spec.get("flat", True)]
    if bendable:
        requested = root if "offset" in pelvis else tuple(state.get("requested_root", root))
        hips, _ = world_transforms(rig, pose, requested)
        drop = max(_drop_to_reach(rig, limb, hips[limb.joints[0]], sole, turn, heel)
                   for limb, sole, turn, heel in bendable)
        root = (requested[0], requested[1] - drop, requested[2])
        if drop > 0.01:
            large = drop >= 0.05
            report.append(dict(control="pelvis", status="adjusted" if large else "placed",
                               offset=[round(v, 3) for v in root], requested=[round(v, 3) for v in requested],
                               note=f"lowered {drop:.2f} studs so the planted feet reach the floor"
                                    + ("; lower pelvis.offset, bring the feet closer or free a foot"
                                       if large else "")))
        state.setdefault("requested_root", requested)
    if "offset" in pelvis:
        state["requested_root"] = tuple(float(v) for v in pelvis["offset"])
    if new_root is not None or K.vdist(root, incoming) > 1e-9:
        new_root = root

    # -- head (relative to the chest; look_at is a point)
    head = spec.get("head")
    if head and a.head:
        pos, rot = fk()
        neck = a.neck or (a.head,)
        parent = rig.parent(neck[0]) or a.pelvis
        tilt = float(head.get("tilt", 0))
        if "look_at" in head:
            origin, frame = reference(head.get("from", "ground"), None, pos, rot)
            target = K.vadd(origin, K.qrot(frame, tuple(head["look_at"])))
            eye = K.vadd(pos[a.head], K.qrot(rot[parent], _part_center_offset(rig, a.head)))
            local = K.qrot(K.qconj(rot[parent]), K.vsub(target, eye))
            if K.vlen(local) < 1e-6:
                raise ValueError(f"beat '{beat_id}': head.look_at coincides with the head")
            horizontal = math.hypot(local[0], local[2])
            # Straight up or down has no heading; keep the head facing forward.
            turn = 0.0 if horizontal < 1e-6 * K.vlen(local) else -math.degrees(math.atan2(-local[0], -local[2]))
            nod = -math.degrees(math.atan2(local[1], horizontal))
        else:
            turn, nod = float(head.get("turn", 0)), float(head.get("nod", 0))
        applied_turn = max(-HEAD_RANGE["turn"], min(HEAD_RANGE["turn"], turn))
        applied_nod = max(-HEAD_RANGE["nod_up"], min(HEAD_RANGE["nod_down"], nod))
        shared = None
        if head.get("distribute") and (abs(applied_turn - turn) > 1e-6 or abs(applied_nod - nod) > 1e-6):
            # The head turns to its limits and the torso takes the rest (opt-in).
            from .assists import LOOK_LIMITS, rotate_stage, torso_stages

            stages = [j for j in torso_stages(a)[0] if j not in explicit]
            given_turn = given_lean = 0.0
            for _ in range(6):
                excess_turn, excess_nod = turn - applied_turn, nod - applied_nod
                if abs(excess_turn) < 0.01 and abs(excess_nod) < 0.01 or not stages:
                    break
                add_turn = max(-LOOK_LIMITS["turn"] - given_turn, min(LOOK_LIMITS["turn"] - given_turn, excess_turn))
                add_lean = max(-LOOK_LIMITS["lean_back"] - given_lean,
                               min(LOOK_LIMITS["lean_forward"] - given_lean, excess_nod))
                if abs(add_turn) < 1e-6 and abs(add_lean) < 1e-6:
                    break
                turned = rotate_stage(rig, pose, stages, add_turn, add_lean)
                for j in stages:
                    setq(j, turned[j])
                given_turn += add_turn
                given_lean += add_lean
                if "look_at" not in head:
                    turn, nod = turn - add_turn, nod - add_lean
                else:  # the gaze from the turned body
                    pos, rot = fk()
                    eye = K.vadd(pos[a.head], K.qrot(rot[parent], _part_center_offset(rig, a.head)))
                    local = K.qrot(K.qconj(rot[parent]), K.vsub(target, eye))
                    horizontal = math.hypot(local[0], local[2])
                    turn = 0.0 if horizontal < 1e-6 * K.vlen(local) else -math.degrees(math.atan2(-local[0], -local[2]))
                    nod = -math.degrees(math.atan2(local[1], horizontal))
                applied_turn = max(-HEAD_RANGE["turn"], min(HEAD_RANGE["turn"], turn))
                applied_nod = max(-HEAD_RANGE["nod_up"], min(HEAD_RANGE["nod_down"], nod))
            shared = dict(joints=stages, turn=round(given_turn, 2), lean=round(given_lean, 2))
        entry = dict(control="head", status="reached", turn=round(applied_turn, 1), nod=round(applied_nod, 1))
        if shared:
            entry["torso_added"] = shared
        if abs(applied_turn - turn) > 1e-6 or abs(applied_nod - nod) > 1e-6:
            entry.update(status="limited", requested=dict(turn=round(turn, 1), nod=round(nod, 1)),
                         note="beyond a natural neck range; turn the spine or pelvis toward it too")
        report.append(entry)
        q_head = K.qmul(K.qmul(K.q_axis_angle((0, 1, 0), math.radians(-applied_turn)),
                               K.q_axis_angle((1, 0, 0), math.radians(-applied_nod))),
                        K.q_axis_angle((0, 0, 1), math.radians(-tilt)))
        share = K.q_scale(q_head, 1.0 / len(neck))
        for j in neck:
            setq(j, share)

    # -- arms
    for key in ("right_hand", "left_hand"):
        limb_spec = spec.get(key)
        if not limb_spec or limb_spec.get("free") or key not in a.limbs:
            continue
        limb = a.limbs[key]
        pos, rot = fk()
        shoulder = pos[limb.joints[0]]
        block = None
        if "direction" in limb_spec:
            _, frame = reference(limb_spec.get("from", "chest"), limb, pos, rot)
            direction = K.vnorm(K.qrot(frame, tuple(limb_spec["direction"])))
            if limb.rigid:  # a straight arm is its block: the block points where asked
                block = block_rotation(rig, limb, direction, rot[a.chest])
                if block is not None:
                    direction = K.vnorm(K.qrot(block, tuple(rig.chains[limb.chain]["effector_offset"])))
            target = K.vadd(shoulder, K.vscale(direction, limb_length(rig, limb) * float(limb_spec.get("reach", 1.0))))
        elif "at" in limb_spec:
            origin, frame = reference(limb_spec.get("from", "ground"), limb, pos, rot)
            target = K.vadd(origin, K.qrot(frame, tuple(limb_spec["at"])))
        else:
            continue
        assisted = None
        if limb_spec.get("assist"):
            # Opt-in: turn or lean the torso within limits before moving the body (R6: the Torso;
            # R15: the spine, then the pelvis), so the hand reaches without stretching. Straight legs
            # planted on the floor carry the body: it goes only where they can hold it.
            from .assists import solve_reach

            support = allows = None
            if rigid_floor:
                spread = both_carried and not set(pinned or ()) & {k for k, *_ in rigid_floor}
                support = partial(_held_body, rig, a, list(rigid_floor), spread=spread, q_pelvis=q_pelvis,
                                  turned=pivot_yaw[0])
                if len(rigid_floor) == 2:  # the hips are the torso: a turn over planted feet scissors the legs
                    standing, at = list(rigid_floor), root

                    def crossing_of(p):  # measured where the legs then hold the body, standing on their spots
                        held, lifted = _rigid_support_height(rig, a, standing, p, at)
                        return _legs_cross(rig, a, standing, p, held, lifted)

                    crossing = max(LEG_CROSS, crossing_of(pose)) + 1e-3
                    allows = lambda p: crossing_of(p) <= crossing  # noqa: E731
            turned, moved, assisted = solve_reach(rig, a, limb, pose, root, target,
                                                  translate=limb_spec["assist"] is True, skip=frozenset(explicit),
                                                  support=support, allows=allows)
            if assisted is not None:
                held = assisted.pop("_held", None)
                for j in rig.order:
                    if turned[j] != pose[j]:
                        setq(j, turned[j])
                if K.vdist(moved, root) > 1e-12:
                    root = new_root = tuple(moved)
                if held is not None:
                    lifts = dict(held["lifts"])
                    if held["spots"]:
                        spots = held["spots"]
                        rigid_floor = [(k, lb, spots[k], t) for k, lb, _, t in rigid_floor]
                        targets = [(k, lb, ls, spots.get(k, s), t, h) for k, lb, ls, s, t, h in targets]
                        for k, _, spot, t in rigid_floor:  # a new stance is a new home for later pivots
                            stance_home[k] = dict(point=tuple(spot), yaw=_yaw(q_pelvis), turn=t)
                        width = K.vdist(spots["right_foot"], spots["left_foot"])
                        report.append(dict(control="feet", status="placed", stance=round(width, 2),
                                           note=f"R6: straight legs cannot bend, so the stance spreads front to back "
                                                f"({held['lead']} foot forward, feet {width:.2f} studs apart) to bring "
                                                f"the {key.split('_')[0]} hand to its target"
                                                + (f"; {held['capped']}" if held["capped"] else ""),
                                           r6="lower body shown as a front-to-back split (straight legs cannot bend)"))
                pos, rot = fk()
                shoulder = pos[limb.joints[0]]
        if "at" in limb_spec and limb.rigid and K.vdist(target, shoulder) > 1e-9:
            # The hand line points at the target; the block hangs off the outer side of it.
            block = block_rotation(rig, limb, K.vnorm(K.vsub(target, shoulder)), rot[a.chest], along_block=False)
        elif assisted is not None:
            block = None  # aimed before the torso turned: point the hand line at the target instead
        result = _solve_arm(rig, limb, limb_spec, pose, out, rot, shoulder, target,
                            keep_wrist=limb.effector in explicit, world=block)
        if assisted is not None:
            result["assist"] = assisted
            if limb_spec["assist"] is True and result["error"] >= ASSIST_REACHED:
                result.update(status="unreachable", note=_unreachable_note(assisted, result["error"], rigid_floor))
            elif limb_spec["assist"] is True and result["status"] == "aimed":
                result.update(status="reached", note="")  # the legs' stance fit lands within a few hundredths
        if limb.rigid and ("elbow" in limb_spec or "pole" in limb_spec):
            result["r6"] = ("R6 arms are one straight part, so elbow/pole are ignored; the arm points at "
                            "the target. Sell a bend with the arm's angle and the torso turn instead")
        report.append(result)

    # -- legs
    for key, limb, leg_spec, wanted, turn, heel in targets:
        pos, rot = fk()
        if key in aims and wanted[1] > a.ground_y + 1e-6:
            wanted = K.vadd(pos[limb.joints[0]], aims[key])  # a raised leg aimed from where the hip is now
        sole = (wanted[0], a.ground_y + lifts[key], wanted[2]) if key in lifts else wanted
        result = _solve_leg(rig, a, limb, leg_spec, pose, out, pos, rot, sole, turn, heel,
                            floor=a.ground_y + lifts.get(key, 0.0))
        if key in lifts:
            result["sole"] = (result["sole"][0], result["sole"][1] - lifts[key], result["sole"][2])
        stored = result
        if (not limb.rigid and leg_spec.get("flat", True) and wanted[1] <= a.ground_y + 1e-6
                and result["sole"][1] <= a.ground_y + 0.02):
            stored, result = result, _clear_shin(rig, a, limb, leg_spec, pose, out, pos, rot, sole, turn,
                                                 heel, result) or result
        if limb.rigid:
            ignored = [k for k in ("knee", "pole", "heel_up", "flat") if k in leg_spec]
            if ignored:
                result["r6"] = (f"R6 legs are one straight part: {', '.join(ignored)} ignored. Get low by "
                                "spreading the feet front to back (lower pelvis.offset with planted feet)")
        report.append({k: v for k, v in result.items() if not k.startswith("_")})
        if result["sole"][1] <= a.ground_y + 0.02:
            # Remember where the foot actually landed so later beats keep it there,
            # always on the floor (a foot pushed under it by a too-deep crouch is
            # reported at this beat and does not sink later beats). An automatic
            # heel lift belongs to this pose only; the placement keeps the authored heel.
            point = (stored["sole"][0], a.ground_y, stored["sole"][2])
            placement = dict(point=point, turn=turn, heel_up=0.0 if limb.rigid else heel)
            if limb.rigid:
                # Where the foot was put down and the hips' turn then: automatic pivots
                # are measured from it, so they never accumulate.
                placement["home"] = stance_home.get(key) or dict(point=point, yaw=_yaw(state.get("pelvis_q", K.IDENTITY)),
                                                                 turn=turn)
            aimed = _direction_key(spec.get(key)) if isinstance(spec.get(key), dict) else None
            if aimed or (leg_spec.get("planted") and (previous_state.get("feet", {}).get(key) or {}).get("direction")):
                placement["direction"] = aimed or previous_state["feet"][key]["direction"]
            state["feet"][key] = placement
            # The toe edge stays put while the heel lifts or drops, so plants
            # are compared and pinned there.
            toe = point if limb.rigid else (result["toe"][0], max(a.ground_y, result["toe"][1]), result["toe"][2])
            actual = dict(point=(result["sole"][0], a.ground_y, result["sole"][2]),
                          heel_up=heel + result.get("heel_lifted", 0.0)) if "heel_lifted" in result else {}
            planted[key] = dict(placement, **actual, toe=toe, lock=leg_spec.get("lock", True), rigid=limb.rigid)
        elif wanted[1] <= a.ground_y + 1e-6:
            # Asked for the floor but out of reach (reported above): keep the
            # placement so the next body beat plants the foot there again.
            state["feet"][key] = dict(point=(wanted[0], a.ground_y, wanted[2]), turn=turn,
                                      heel_up=0.0 if limb.rigid else heel)
        else:
            state["feet"].pop(key, None)

    return BodySolve(quats=out, root_offset=new_root, state=state, report=report, planted=planted)


MAX_LUNGE = 50.0  # degrees from vertical: an automatic R6 stance stops at a deep lunge, short of the splits
MAX_STANCE = 3.6  # studs between the feet an automatic R6 stance may reach
STANCE_FIT = 0.12  # studs: an asked body height further than this from where straight legs stand refits the stance
RIGID_REACHED = 0.06  # studs: a straight leg's foot this close to its spot counts as on it
RIGID_BODY_SHIFT = 0.4  # studs sideways the body may move so straight legs reach their spots exactly
LEG_CROSS = 0.05  # studs two straight legs may press into each other before the stance pivots
PIVOT_SHIFT = 0.3  # studs the body may slide sideways to keep straight legs planted before the stance pivots
ASSIST_REACHED = 0.05  # studs: a reach assist this close counts as reached (straight legs place the body in steps)


def _yaw(q) -> float:
    """Heading of a rotation in degrees, + toward the character's right."""
    forward = K.qrot(q, FORWARD)
    return math.degrees(math.atan2(forward[0], -forward[2]))


def _legs_cross(rig, a: Anatomy, rigid_floor, pose, root, lifts) -> float:
    """How deep two straight legs standing on their spots pass into each other (studs; at
    most 0 when apart). A torso turned far over planted feet scissors R6 legs through one
    another, since the hips are the torso."""
    from .craft import _box_depth

    if len(rigid_floor) != 2:
        return 0.0
    pos, _ = world_transforms(rig, pose, root)
    boxes = []
    for key, limb, sole, turn in rigid_floor:
        joint = limb.joints[0]
        hip, offset = pos[joint], _sole(rig, limb)
        floor = a.ground_y + lifts.get(key, 0.0)
        target, _ = _rigid_target(hip, (sole[0], floor, sole[2]), K.vlen(offset), floor, limb.side)
        boxes.append(_leg_block(rig, joint, hip, _rigid_leg_world(offset, hip, target, turn)))
    if None in boxes:
        return 0.0
    return _box_depth(boxes[0], boxes[1])


def _leg_block(rig, joint, hip, world):
    """A straight leg's lower half as an oriented box (centre, axes, half sizes). The upper halves
    of R6 legs hang side by side from the hips and touch by construction (they graze whenever the
    legs split); the shins and feet are what cross. Full size: side by side at rest the shins just
    touch (0), and shins merging by a tenth of a stud already show."""
    part = rig.raw.get("parts", {}).get(joint)
    if not part:
        return None
    rest = part.get("rest_cframe")
    rest_q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    half = [v / 2 for v in part["size"]]
    offset = K.vsub(tuple(part["center"]), rig.pivot(joint))
    k = max(range(3), key=lambda i: half[i])  # the long axis, toward the foot
    axis = K.qrot(rest_q, tuple(float(i == k) for i in range(3)))
    offset = K.vadd(offset, K.vscale(axis, math.copysign(part["size"][k] / 4, K.vdot(offset, axis))))
    half[k] /= 2
    mat = K.mat_from_quat(K.qmul(world, rest_q))
    centre = K.vadd(hip, K.qrot(world, offset))
    return centre, [(mat[0][i], mat[1][i], mat[2][i]) for i in range(3)], half


GIVE_SINK = 0.04  # studs the low foot may rest into the floor under a small tilt (the rest of the difference hovers)
TILT_HOVER = 0.2  # studs the high foot may hover under a small tilt before the stance is refit instead


def _rigid_give(rig, a: Anatomy, rigid_floor, pose, roots):
    """Two straight legs that keep their spots under hips at different heights: the body place
    (the best of ``roots``) and the height where the low foot rests at most GIVE_SINK into the
    floor and the high one hovers the rest, the floor heights each foot's sole then rests at,
    and how far each foot's lowest corner is off the floor (+ high, - low). None when the high
    foot would hover more than TILT_HOVER."""
    best = None
    for root in roots:
        pos, _ = world_transforms(rig, pose, root)
        rests, off = {}, {}
        for key, limb, sole, turn in rigid_floor:
            hip = pos[limb.joints[0]]
            offset = _sole(rig, limb)
            length = K.vlen(offset)
            d = math.hypot(hip[0] - sole[0], hip[2] - sole[2])
            if d >= length:
                break
            rests[key] = hip[1] - math.sqrt(length * length - d * d)  # the sole over its spot
            world = _rigid_leg_world(offset, hip, (sole[0], rests[key], sole[2]), turn)
            off[key] = _lowest_corner(rig, limb.joints[0], hip, world) - a.ground_y
        if len(off) != 2:
            continue
        low, high = min(off.values()), max(off.values())
        settle = -low - min(GIVE_SINK, (high - low) / 2)  # the low foot down a hair, the high one hovering
        miss = high + settle
        if best is None or miss < best[0]:
            best = (miss, (root[0], root[1] + settle, root[2]),
                    {key: rests[key] + settle - a.ground_y for key in rests}, {key: v + settle for key, v in off.items()})
    if best is None or best[0] > TILT_HOVER:
        return None
    return best[1:]


def _rigid_reaches(rig, rigid_floor, pose, root) -> bool:
    """Whether every straight leg stands exactly on its floor spot from the body at ``root``:
    a straight leg cannot shorten or stretch, so a spot nearer or farther than its length
    (the floor spot raised by the corner lift) would slide the foot."""
    pos, _ = world_transforms(rig, pose, root)
    for _, limb, sole, _ in rigid_floor:
        hip = pos[limb.joints[0]]
        length = K.vlen(_sole(rig, limb))
        height = hip[1] - sole[1]
        if height > length + 1e-3:
            return False  # the leg hangs above its spot
        # Where the straight leg's tip can meet the spot's height, against where the spot is:
        # near vertical, a small length error is a large sideways slide.
        radius = math.sqrt(max(0.0, length * length - height * height))
        if abs(radius - math.hypot(hip[0] - sole[0], hip[2] - sole[2])) > RIGID_REACHED:
            return False
    return True


def _rigid_pivot(rig, a: Anatomy, rigid_floor, pose, requested, turned):
    """Turn two planted straight-leg feet about their midpoint (each foot twisting with
    them) by the smallest part of ``turned`` degrees that lets the body stay where the
    author put it. Returns (spots, turns, root, lifts, degrees) or None."""
    if abs(turned) < 1.0:
        return None
    keys = [key for key, *_ in rigid_floor]
    spots0 = {key: sole for key, _, sole, _ in rigid_floor}
    turns0 = {key: turn for key, _, _, turn in rigid_floor}
    centre = K.vscale(K.vadd(spots0[keys[0]], spots0[keys[1]]), 0.5)

    def attempt(fraction):
        angle = turned * fraction
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        spots, turns = {}, {}
        for key in keys:
            dx, dz = spots0[key][0] - centre[0], spots0[key][2] - centre[2]
            spots[key] = (centre[0] + dx * c - dz * s, a.ground_y, centre[2] + dx * s + dz * c)
            turns[key] = turns0[key] - angle  # the straight leg yaws with its foot (a rigid leg's twist turns the other way)
        floor = [(key, limb, spots[key], turns[key]) for key, limb, _, _ in rigid_floor]
        root, lifts = _rigid_support_height(rig, a, floor, pose, requested)
        reach = _rigid_reaches(rig, [(k, limb, (p[0], a.ground_y + lifts[k], p[2]), t) for k, limb, p, t in floor],
                               pose, root)
        crossed = _legs_cross(rig, a, floor, pose, root, lifts)
        shift = math.hypot(root[0] - requested[0], root[2] - requested[2])
        return spots, turns, root, lifts, angle, shift, reach, crossed

    # The smallest pivot that keeps the body in place, both feet in reach and the legs apart;
    # failing that, the best compromise (a lean also moves the hips, and pivoting cannot take
    # that back).
    tries = [attempt(i / 20) for i in range(21)]
    good = [t for t in tries if t[5] <= PIVOT_SHIFT and t[6] and t[7] <= LEG_CROSS]
    best = good[0] if good else min(tries, key=lambda t: t[5] + (0.0 if t[6] else 1.0)
                                                         + 2.0 * max(0.0, t[7] - LEG_CROSS) + 0.001 * abs(t[4]))
    if abs(best[4]) < 1.0:
        return None
    return best[:5]


def _rigid_stance(rig, a: Anatomy, rigid_floor, pose, requested, q_pelvis, height_asked=True, turned=0.0,
                  twisted=False):
    """Floor spots that let two straight legs hold the body: the feet keep their
    sideways places and move along the character's forward, the lead foot ahead
    and the other behind, centred under the hips. With a height asked, the stance
    spreads for a lower body (the legs rest on their blocks' lowest corners) and
    draws in for a higher one; otherwise it changes as little as lets both legs
    reach. ``twisted`` marks a split line turned toward the hips, off the stance's own line.
    Returns (spots, root, corner lifts, lead side, capped reason or "") or None."""
    pos, _ = world_transforms(rig, pose, requested)
    keys = [key for key, *_ in rigid_floor]
    spots_now = {key: sole for key, _, sole, _ in rigid_floor}
    centre = K.vscale(K.vadd(spots_now[keys[0]], spots_now[keys[1]]), 0.5)
    # Along the character's forward (toward the target), each foot keeping its sideways
    # place: a lunge, never a sideways splay. The torso's twist is not the stance, but a stance
    # that pivoted with it (``turned`` degrees) spreads along its own new line.
    c, s = math.cos(math.radians(turned)), math.sin(math.radians(turned))
    forward = (FORWARD[0] * c - FORWARD[2] * s, 0.0, FORWARD[0] * s + FORWARD[2] * c)
    ahead = {key: K.vdot(K.vsub(spots_now[key], centre), forward) for key in keys}
    # Centred under the hips (a lean or tilt carries them), where the feet stand at rest.
    hips = [pos[limb.joints[0]] for _, limb, _, _ in rigid_floor]
    rest = [K.vsub(K.vadd(rig.pivot(limb.joints[0]), _sole(rig, limb)), rig.pivot(limb.joints[0]))
            for _, limb, _, _ in rigid_floor]
    base = K.vscale(K.vadd(K.vadd(hips[0], rest[0]), K.vadd(hips[1], rest[1])), 0.5)
    base = (base[0], a.ground_y, base[2])
    # Where each foot hangs from its own hip, along the forward line. A torso turned toward
    # the side puts one hip ahead of the other: each foot then stays on its own hip's side
    # (the foot under the front hip leads), so the legs spread from their hips and never
    # close into an X under the body.
    hang = {key: K.vdot(K.vsub(K.vadd(hip, r), base), forward) for key, hip, r in zip(keys, hips, rest)}
    spread = abs(hang[keys[0]] - hang[keys[1]]) > 0.4
    if abs(ahead[keys[0]] - ahead[keys[1]]) > 0.1:
        lead = max(keys, key=lambda k: ahead[k])  # the foot already ahead stays ahead
    elif spread:  # square under a torso turned toward the side: the foot under the front hip leads
        lead = max(keys, key=lambda k: hang[k])
    else:  # square stance: the side the hips turn away from leads (left with no turn)
        lead = "right_foot" if _yaw(q_pelvis) < -5 else "left_foot"
    # With the lead foot under the front hip, each foot spreads from its own hip (never closing
    # into an X under the body); against the hips (a punch turning the torso over its stance)
    # the feet keep their sides and any stance whose shins would cross is passed over.
    least = max(0.0, hang[lead] - 0.1) if spread and hang[lead] >= max(hang.values()) else 0.0
    right = (-forward[2], 0.0, forward[0])
    sides = {key: K.vdot(K.vsub(spots_now[key], base), right) for key in keys}
    line = K.vsub(spots_now[lead], spots_now[[k for k in keys if k != lead][0]])
    if twisted and math.hypot(line[0], line[2]) > 0.5 and             abs(K.vdot(K.vnorm((line[0], 0.0, line[2])), right)) > math.sin(math.radians(20)):
        # Going low along a line turned toward the hips, off the one the feet stand on: measured
        # against it the old split would read as a wide sideways spread, so each foot keeps the
        # side it hangs on from its hip.
        sides = {key: K.vdot(K.vsub(K.vadd(hip, r), base), right) for key, hip, r in zip(keys, hips, rest)}
    length = min(K.vlen(_sole(rig, limb)) for _, limb, _, _ in rigid_floor)
    current = abs(ahead[keys[0]] - ahead[keys[1]]) / 2

    def attempt(along):
        spots = {}
        for key in keys:
            spot = K.vadd(K.vadd(base, K.vscale(right, sides[key])),
                          K.vscale(forward, along if key == lead else -along))
            spots[key] = (spot[0], a.ground_y, spot[2])
        floor = [(key, limb, spots[key], turn) for key, limb, _, turn in rigid_floor]
        root, lifts = _rigid_support_height(rig, a, floor, pose, requested)
        ok = _rigid_reaches(rig, [(k, limb, (s[0], a.ground_y + lifts[k], s[2]), t) for k, limb, s, t in floor],
                            pose, root) and _legs_cross(rig, a, floor, pose, root, lifts) <= LEG_CROSS
        return spots, root, lifts, root[1] - requested[1], along, ok

    # A deep lunge at most, and never wider than MAX_STANCE between the feet (counting the
    # sideways spread they already have): past that it reads as the splits.
    lateral = abs(sides[keys[0]] - sides[keys[1]])
    lunge = length * math.sin(math.radians(MAX_LUNGE))
    stance = math.sqrt(max(0.0, MAX_STANCE * MAX_STANCE - lateral * lateral)) / 2
    widest = max(least, min(lunge, stance))
    tries = [attempt(least + (widest - least) * i / 24) for i in range(25)]
    usable = [t for t in tries if t[5]]
    if not usable:
        return None
    side = lead.split("_")[0]
    if not height_asked:  # only to make the feet reachable: the smallest change of stance
        best = min(usable, key=lambda t: abs(t[4] - current))
        return best[0], best[1], best[2], side, ""
    # The asked height, with the narrowest stance that reaches it.
    best = min(usable, key=lambda t: (round(abs(t[3]), 2), t[4]))
    i = tries.index(best)
    for _ in range(12):  # refine between grid points
        if abs(best[3]) <= 0.01:
            break
        lo = least + (widest - least) * max(0, i - 1) / 24
        hi = least + (widest - least) * min(24, i + 1) / 24
        for along in (lo + (hi - lo) * k / 6 for k in range(7)):
            t = attempt(along)
            if t[5] and abs(t[3]) < abs(best[3]) - 1e-4:
                best = t
        break
    capped = ""
    if best[3] > 0.01:
        capped = (f"a {MAX_LUNGE:.0f} degree lunge is as low as straight legs go" if lunge <= stance else
                  f"feet {MAX_STANCE:g} studs apart is as wide as the stance goes (wider reads as the splits)")
    elif best[3] < -0.01:
        capped = "the legs are straight under the hips"
    return best[0], best[1], best[2], side, capped


def _held_body(rig, a: Anatomy, rigid_floor, pose, wanted, spread=False, q_pelvis=K.IDENTITY, turned=0.0):
    """Where straight legs standing on their floor spots hold the body nearest ``wanted`` (where a
    reach assist would put it): on the spots they stand on (a straight leg cannot shorten, so the body
    only sways along what both legs reach), or, with ``spread`` (feet carried from an earlier pose,
    not placed or pinned at this one), on a stance spread or drawn in front to back as for an asked
    height, when that brings the body nearer. Returns (root, held): the corner lifts, the new spots
    (None when the feet keep theirs), the lead side and the stance's limit when one stopped it."""
    root, lifts = _rigid_support_height(rig, a, rigid_floor, pose, wanted)
    held = dict(spots=None, lifts=lifts, lead="", capped="")
    if spread and len(rigid_floor) == 2 and K.vdist(root, wanted) > 0.05:
        fitted = _rigid_stance(rig, a, rigid_floor, pose, wanted, q_pelvis, height_asked=True, turned=turned)
        if fitted and K.vdist(fitted[1], wanted) < K.vdist(root, wanted) - 0.05:
            spots, root, lifts, lead, capped = fitted
            held = dict(spots=spots, lifts=lifts, lead=lead, capped=capped)
    return root, held


def _unreachable_note(assisted, error, rigid_floor) -> str:
    """Why a reach assist left the hand short, from what stopped it."""
    reasons = []
    if "pitch_limited" in assisted:
        reasons.append(f"the torso leans {assisted['pitch_limited']:.0f} degrees from upright, as far as an assist "
                       "bends it")
    if assisted.get("legs_limited"):
        reasons.append("turning the torso further would cross the planted straight legs (the hips are the torso)")
    if "root_wanted" in assisted:
        gap = K.vdist(tuple(assisted["root_wanted"]), tuple(assisted.get("root", (0.0, 0.0, 0.0))))
        reasons.append(f"the straight legs on the floor hold the body {gap:.2f} studs from where the reach needs it "
                       "(they cannot bend; carried feet may spread front to back, placed or locked feet keep "
                       "their spots)")
    elif rigid_floor and not reasons:
        reasons.append("the straight legs on the floor hold the body where it stands")
    because = "; ".join(reasons) or "the torso turn and lean limits stop it"
    return (f"out of reach by {error:.2f} studs: {because}. The arm points at the target. Bring the target closer "
            "or higher, lower pelvis.offset over carried feet for a lunge, or step toward it")


def _direction_key(leg_spec):
    """What a direction-placed foot asked for, to recognise the same request again."""
    if not isinstance(leg_spec, dict) or "direction" not in leg_spec:
        return None
    return (tuple(float(v) for v in leg_spec["direction"]), leg_spec.get("from", "pelvis"),
            float(leg_spec.get("reach", 1.0)))


def _rigid_target(hip, wanted, length, floor, side):
    """Where a rigid leg of fixed length can touch a floor-level placement."""
    if wanted[1] > floor + 1e-6:
        return tuple(wanted), ""
    # A rigid leg cannot bend: keep the sole on the floor at its fixed length,
    # as close as possible to the requested placement.
    height = hip[1] - floor
    if height >= length:
        return (hip[0], hip[1] - length, hip[2]), "hip is higher than the rigid leg; the foot cannot reach the floor"
    radius = math.sqrt(max(0.0, length * length - height * height))
    dx, dz = wanted[0] - hip[0], wanted[2] - hip[2]
    h = math.hypot(dx, dz)
    if h < 1e-6:
        dx, dz, h = side, 0.0, 1.0
    note = "rigid leg kept on the floor at its fixed length; the foot moved to fit" if abs(h - radius) > 1e-3 else ""
    return (hip[0] + dx / h * radius, floor, hip[2] + dz / h * radius), note


def _rigid_leg_world(offset, hip, target, turn):
    direction = K.vsub(target, hip)
    world = K.q_from_to(offset, direction)
    if abs(turn) > 1e-9:
        world = K.qmul(K.q_axis_angle(direction, math.radians(-turn)), world)
    return world


def _lowest_corner(rig, joint, pivot, world):
    part = rig.raw.get("parts", {}).get(joint)
    if not part:
        return None
    rest = part.get("rest_cframe")
    q = K.qmul(world, K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY)
    center = K.vadd(pivot, K.qrot(world, K.vsub(tuple(part["center"]), rig.pivot(joint))))
    sx, sy, sz = part["size"]
    return min(K.vadd(center, K.qrot(q, (dx * sx / 2, dy * sy / 2, dz * sz / 2)))[1]
               for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1))


def _closest_on_spheres(origin, spheres):
    """Point nearest ``origin`` lying on every sphere (centre, radius); at most two.
    Returns None when the spheres do not meet."""
    if len(spheres) == 1:
        (c, r), = spheres
        d = K.vsub(origin, c)
        n = K.vlen(d)
        return K.vadd(c, K.vscale(d, r / n)) if n > 1e-9 else K.vadd(c, (0.0, r, 0.0))
    (c1, r1), (c2, r2) = spheres[:2]
    axis = K.vsub(c2, c1)
    d = K.vlen(axis)
    if d < 1e-9 or d > r1 + r2 or d < abs(r1 - r2):
        return None
    n = K.vscale(axis, 1.0 / d)
    along = (d * d + r1 * r1 - r2 * r2) / (2 * d)
    radius = math.sqrt(max(0.0, r1 * r1 - along * along))
    center = K.vadd(c1, K.vscale(n, along))
    planar = K.vsub(K.vsub(origin, center), K.vscale(n, K.vdot(K.vsub(origin, center), n)))
    if K.vlen(planar) < 1e-9:
        planar = K.vsub((0.0, 1.0, 0.0), K.vscale(n, n[1]))
    return K.vadd(center, K.vscale(K.vnorm(planar), radius))


def _rigid_support_height(rig, a: Anatomy, rigid_floor, pose, root, max_shift=None):
    """Smallest body translation that keeps rigid legs (fixed length) on their
    planted spots, with each leg part's lowest corner resting on the floor.
    Rigid legs cannot bend, so the body shifts instead of the feet sliding. If
    the spots are too far apart or too close for the legs, the lowest height
    that lets every foot touch is used and the far foot slides (reported)."""
    lifts = {key: 0.0 for key, _, _, _ in rigid_floor}
    root = requested = tuple(root)
    max_shift = RIGID_BODY_SHIFT if max_shift is None else max_shift
    for _ in range(24):
        pos, _ = world_transforms(rig, pose, root)
        spheres = []
        for key, limb, sole, _ in rigid_floor:
            hip_from_root = K.vsub(pos[limb.joints[0]], root)
            spot = (sole[0], a.ground_y + lifts[key], sole[2])
            spheres.append((K.vsub(spot, hip_from_root), K.vlen(_sole(rig, limb))))
        solved = _closest_on_spheres(requested, spheres)
        if solved is not None and math.hypot(solved[0] - requested[0], solved[2] - requested[2]) > max_shift:
            # Both legs straight on their spots only with the body far from where it was
            # asked (a tilted torso puts one hip lower): keep the body, fit the feet.
            solved = None
        if solved is None or solved[1] < requested[1] - 2.0:
            needs, legs = [], []
            for key, limb, sole, _ in rigid_floor:
                hip = pos[limb.joints[0]]
                length = K.vlen(_sole(rig, limb))
                horiz = math.hypot(hip[0] - sole[0], hip[2] - sole[2])
                if horiz < length:
                    needs.append(a.ground_y + lifts[key] + math.sqrt(length * length - horiz * horiz) - hip[1])
                    legs.append((hip[1] - a.ground_y - lifts[key], length, horiz))
            if not needs:
                break
            drop = min(needs)
            if len(needs) == 2 and abs(needs[0] - needs[1]) > 1e-3:
                # The hips stand at different heights (a tilted torso): no height lets both
                # straight legs reach exactly, so share the miss between the two feet.
                def miss(dy):
                    return max(abs(math.sqrt(max(0.0, L * L - (h + dy) ** 2)) - d) + max(0.0, h + dy - L)
                               for h, L, d in legs)
                lo, hi = min(needs), max(needs)
                for _ in range(40):
                    m1, m2 = lo + (hi - lo) / 3, hi - (hi - lo) / 3
                    if miss(m1) <= miss(m2):
                        hi = m2
                    else:
                        lo = m1
                drop = (lo + hi) / 2
            solved = (root[0], root[1] + drop, root[2])
        moved = K.vdist(solved, root)
        root = tuple(solved)
        pos, _ = world_transforms(rig, pose, root)
        changed = moved > 1e-5
        for key, limb, sole, turn in rigid_floor:
            hip = pos[limb.joints[0]]
            offset = _sole(rig, limb)
            floor = a.ground_y + lifts[key]
            target, _ = _rigid_target(hip, (sole[0], floor, sole[2]), K.vlen(offset), floor, limb.side)
            low = _lowest_corner(rig, limb.joints[0], hip, _rigid_leg_world(offset, hip, target, turn))
            if low is not None and abs(low - a.ground_y) > 1e-4:
                # Damped: the corner correction re-tilts the leg, which moves the corner.
                lifts[key] = max(0.0, lifts[key] + 0.6 * (a.ground_y - low))
                changed = True
        if not changed:
            break
    else:
        # Not settled (two corners trading places): place the body for the last corner lifts
        # so the feet land exactly, leaving the corners a hair off the floor rather than a slide.
        pos, _ = world_transforms(rig, pose, root)
        spheres = [(K.vsub((sole[0], a.ground_y + lifts[key], sole[2]), K.vsub(pos[limb.joints[0]], root)),
                    K.vlen(_sole(rig, limb))) for key, limb, sole, _ in rigid_floor]
        solved = _closest_on_spheres(requested, spheres)
        if solved is not None and math.hypot(solved[0] - requested[0], solved[2] - requested[2]) <= max_shift:
            root = tuple(solved)
    return root, lifts

def toe_offset(rig, limb: Limb) -> K.Vec3:
    """Rest-space toe contact used when the heel lifts: the front edge of the sole,
    so a rigid foot part pivots on its edge instead of sinking its tip."""
    sole = _sole(rig, limb)
    part = rig.raw.get("parts", {}).get(_foot_pivot(limb))
    if limb.rigid or not part:
        return sole
    rest = part.get("rest_cframe")
    q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    return K.vadd(sole, K.qrot(q, (0.0, 0.0, -0.5 * part["size"][2])))


def _drop_to_reach(rig, limb: Limb, hip, sole, turn, heel) -> float:
    """How far the body must lower so a bendable leg reaches a floor contact.
    Zero when it already reaches, or when the spot is too far sideways for
    lowering to help (the leg then reports out_of_reach)."""
    contact = toe_offset(rig, limb) if heel > 0 else _sole(rig, limb)
    d = K.vsub(K.vsub(sole, K.qrot(_foot_rotation(turn, heel), contact)), hip)
    radius = _max_reach(rig, limb)
    across = math.hypot(d[0], d[2])
    if across >= radius:
        return 0.0
    # Stop just inside the solver's 1e-3 "reached" tolerance.
    return max(0.0, -d[1] - math.sqrt(radius * radius - across * across) - 5e-4)


def _foot_rotation(turn, heel):
    return K.qmul(K.q_axis_angle((0, 1, 0), math.radians(-turn)), K.q_axis_angle((1, 0, 0), math.radians(-heel)))


def _pivot_on_toe(rig, limb, point, old_turn, old_heel, new_turn, new_heel):
    """New contact point for a planted foot that turns and/or rolls about its toe edge."""
    def contact(heel):
        return toe_offset(rig, limb) if heel > 0 else _sole(rig, limb)
    toe = K.vadd(point, K.qrot(_foot_rotation(old_turn, 0.0), K.vsub(toe_offset(rig, limb), contact(old_heel))))
    new = K.vsub(toe, K.qrot(_foot_rotation(new_turn, 0.0), K.vsub(toe_offset(rig, limb), contact(new_heel))))
    return (new[0], point[1], new[2])



def _solve_arm(rig, limb: Limb, limb_spec, pose, out, rot, shoulder, target, keep_wrist=False, world=None):
    """``world``: a rigid arm's world rotation chosen by its direction (block_rotation); otherwise
    a rigid arm points its hand line at the target by the shortest arc."""
    parent = rig.parent(limb.joints[0])
    parent_rot = rot[parent] if parent else K.IDENTITY
    pole = K.qrot(parent_rot, _pole(limb, limb_spec, ELBOW_POLES, "natural"))
    if limb.rigid:
        joint = limb.joints[0]
        offset = tuple(rig.chains[limb.chain]["effector_offset"])
        if world is None:
            world = K.q_from_to(offset, K.vsub(target, shoulder))
        pose[joint] = out[joint] = K.qnorm(K.qmul(K.qconj(parent_rot), world))
        error = K.vdist(K.vadd(shoulder, K.qrot(world, offset)), target)
        aimed = error >= 1e-3
        entry = dict(control=limb.key, status="aimed" if aimed else "reached", error=round(error, 4),
                     note="rigid arm points at the target; its length is fixed" if aimed else "")
        reach, length = K.vdist(target, shoulder), K.vlen(offset)
        if aimed and reach < length - 0.05:
            # A target inside the arm's length is a bent-arm pose R6 cannot make.
            entry["note"] = (f"R6 cannot bend the arm to put the hand {reach:.2f} studs from the shoulder (the arm "
                             f"is {length:.2f}); it points at the target and the hand lands past it. Fake the bend "
                             "with the arm's angle: down and back beside the hip for a chambered fist "
                             "(pose r6_hip_chamber_r), forward and down for a guard (r6_guard), "
                             "or use direction instead of at")
            entry["r6"] = "bent arm shown as a straight arm aimed at the target"
        return entry
    upper_j, lower_j = limb.joints
    upper, lower, hinge = _limb_vectors(rig, limb)
    world, hinge_q, phi, status, error = _hinge_limb(shoulder, target, upper, lower, hinge, pole, FLEX_LIMIT["arm"])
    pose[upper_j] = out[upper_j] = K.qnorm(K.qmul(K.qconj(parent_rot), world))
    pose[lower_j] = out[lower_j] = hinge_q
    if not keep_wrist:
        pose[limb.effector] = out[limb.effector] = K.IDENTITY  # straight wrist (the target assumes it)
    return dict(control=limb.key, status=status, error=round(error, 4), elbow_bend_deg=round(math.degrees(phi), 1),
                note={"out_of_reach": "beyond full extension; the arm points straight at the target",
                      "too_close": "inside the folded arm; the elbow is fully bent"}.get(status, ""))


def _solve_leg(rig, a: Anatomy, limb: Limb, leg_spec, pose, out, pos, rot, sole, turn, heel=0.0,
               floor=None):
    parent = rig.parent(limb.joints[0])
    parent_rot = rot[parent] if parent else K.IDENTITY
    hip = pos[limb.joints[0]]
    q_turn = K.q_axis_angle((0, 1, 0), math.radians(-turn))
    if limb.rigid:
        joint = limb.joints[0]
        offset = _sole(rig, limb)
        length = K.vlen(offset)
        floor = a.ground_y if floor is None else floor
        wanted = tuple(sole)
        target, note = _rigid_target(hip, wanted, length, floor, limb.side)
        world = _rigid_leg_world(offset, hip, target, turn)
        pose[joint] = out[joint] = K.qnorm(K.qmul(K.qconj(parent_rot), world))
        achieved = K.vadd(hip, K.qrot(world, offset))
        moved = K.vdist(achieved, wanted)
        # A few hundredths of a stud is the corner-contact solve settling, not a slide.
        return dict(control=limb.key, status="reached" if moved < RIGID_REACHED else "adjusted",
                    error=round(moved, 4), sole=tuple(round(v, 5) for v in achieved), note=note)
    upper_j, lower_j, foot = limb.joints[0], limb.joints[1], limb.effector
    sole_offset = toe_offset(rig, limb) if heel > 0 else _sole(rig, limb)
    pole = K.qrot(q_turn, _pole(limb, leg_spec, KNEE_POLES, "forward"))
    upper, lower, hinge = _limb_vectors(rig, limb)
    flat = leg_spec.get("flat", True)
    foot_world = _foot_rotation(turn, heel)
    for _ in range(1 if flat else 8):  # a pointed foot follows the shin; refine its sole
        ankle_target = K.vsub(sole, K.qrot(foot_world, sole_offset))
        world, hinge_q, phi, status, _ = _hinge_limb(hip, ankle_target, upper, lower, hinge, pole, FLEX_LIMIT["leg"])
        shin = K.qmul(world, hinge_q)
        if not flat:
            foot_world = shin
    pose[upper_j] = out[upper_j] = K.qnorm(K.qmul(K.qconj(parent_rot), world))
    pose[lower_j] = out[lower_j] = hinge_q
    pose[foot] = out[foot] = K.qnorm(K.qmul(K.qconj(shin), foot_world))
    knee = K.vadd(hip, K.qrot(world, upper))
    ankle = K.vadd(knee, K.qrot(shin, lower))
    achieved = K.vadd(ankle, K.qrot(foot_world, sole_offset))
    toe = K.vadd(ankle, K.qrot(foot_world, toe_offset(rig, limb)))
    return dict(control=limb.key, status=status, error=round(K.vdist(achieved, sole), 4),
                sole=tuple(round(v, 5) for v in achieved), toe=tuple(round(v, 5) for v in toe),
                knee_bend_deg=round(math.degrees(phi), 1),
                note={"out_of_reach": "beyond the straight leg; lower the pelvis or bring the foot closer",
                      "too_close": "inside the folded leg; raise the pelvis"}.get(status, ""),
                _shin_low=_lowest_corner(rig, lower_j, knee, shin))


# Studs a blocky shin box may graze the floor (part boxes bound the mesh, and
# ground review warns from 0.06) before the heel lifts, and the most it lifts.
SHIN_CLEARANCE = 0.04
MAX_AUTO_HEEL = 40.0


def _clear_shin(rig, a: Anatomy, limb: Limb, leg_spec, pose, out, pos, rot, sole, turn, heel, result):
    """A blocky shin over a planted flat foot can dip through the floor in deep
    crouches and long trailing strides. Lift the heel just enough, pivoting on
    the toe edge like heel_up, instead. Returns the new solve result or None."""
    low = result.get("_shin_low")
    if low is None or low >= a.ground_y - SHIN_CLEARANCE or heel >= MAX_AUTO_HEEL:
        return None

    def attempt(lifted):
        target = _pivot_on_toe(rig, limb, sole, turn, heel, turn, lifted)
        return _solve_leg(rig, a, limb, leg_spec, pose, out, pos, rot, target, turn, lifted)

    lo, hi, best = heel, None, None
    for trial in range(int(heel) + 5, int(MAX_AUTO_HEEL) + 1, 5):
        best = attempt(float(trial))
        if best["_shin_low"] >= a.ground_y - SHIN_CLEARANCE:
            hi = float(trial)
            break
        lo = float(trial)
    if hi is None:
        # Lifting does not clear it (e.g. a leg stretched sideways): keep the
        # authored foot; ground review reports the graze.
        attempt(heel)
        return None
    for _ in range(4):  # the smallest lift that clears, to about a degree
        mid = (lo + hi) / 2
        if attempt(mid)["_shin_low"] >= a.ground_y - SHIN_CLEARANCE:
            hi = mid
        else:
            lo = mid
    best = attempt(hi)
    best["heel_lifted"] = round(hi - heel, 1)
    best["note"] = f"heel lifted {hi - heel:.0f} degrees so the shin clears the floor"
    return best
