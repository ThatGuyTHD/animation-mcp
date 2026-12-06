"""Measured, topology-validated rigs in character space (+Y up, -Z forward)."""

from __future__ import annotations

import copy
import math
import re
from . import kinematics as K


def validate_rig(raw: dict) -> dict:
    raw = copy.deepcopy(raw)
    # HttpService serializes empty Luau tables as JSON arrays. Normalize only
    # schema fields that are declared maps; nonempty arrays remain invalid.
    for key in ("chains", "effector_chain", "anchors", "parts", "limits_deg"):
        if raw.get(key) == []:
            raw[key] = {}
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", raw.get("name", "")):
        raise ValueError("rig name must be a safe identifier")
    joints = raw.get("joints", {})
    if not joints or len(joints) > 4096:
        raise ValueError("rig needs 1..4096 uniquely named joints")
    if raw.get("unsupported"):
        raise ValueError(f"Rig has unsupported or ambiguous joints: {raw['unsupported']}")
    roots = [j for j, info in joints.items() if info.get("parent") is None]
    if len(roots) != 1 or raw.get("root_joint") != roots[0]:
        raise ValueError(
            "rig must have one declared root_joint; use a common root for independent branches"
        )
    for j, info in joints.items():
        if not j or info.get("parent") is not None and info["parent"] not in joints:
            raise ValueError(f"joint {j}: missing parent")
        p = info.get("pivot", [])
        if len(p) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in p):
            raise ValueError(f"joint {j}: pivot must be three finite values")
        visited = {j}
        parent = info.get("parent")
        while parent is not None:
            if parent in visited:
                raise ValueError(f"joint hierarchy contains a cycle at {parent}")
            visited.add(parent)
            parent = joints[parent].get("parent")
        q = info.get("basis_quaternion", [0, 0, 0, 1])
        if (not isinstance(q, (list, tuple)) or len(q) != 4
                or not all(type(v) in (int, float) and math.isfinite(v) for v in q)
                or math.hypot(*q) < 1e-6):
            raise ValueError(f"joint {j}: invalid rest basis quaternion")
        # Re-normalizing an already unit basis can alternate its least-significant
        # bits on every restore, changing source hashes after an otherwise failed
        # edit. Preserve near-unit values exactly; scale before normalization to
        # avoid squaring overflow for finite, non-unit input.
        if abs(math.hypot(*q) - 1) <= 1e-12:
            info["basis_quaternion"] = list(q)
        else:
            scale = max(abs(v) for v in q)
            scaled = [v / scale for v in q]
            length = math.hypot(*scaled)
            info["basis_quaternion"] = [v / length for v in scaled]
    for name, chain in raw.setdefault("chains", {}).items():
        js = chain.get("joints", [])
        eff = chain.get("effector")
        if len(js) not in (1, 2) or any(j not in joints for j in js + [eff]):
            raise ValueError(f"chain {name}: needs one rigid joint or two joints and an effector")
        if len(js) == 1:
            offset = chain.get("effector_offset", joints[js[0]].get("leaf_tail", []))
            if eff != js[0] or len(offset) != 3 or not all(math.isfinite(v) for v in offset):
                raise ValueError(f"chain {name}: rigid chain needs its own joint and a finite tip offset")
            lengths = [K.vlen(offset)]
            chain["effector_offset"] = list(offset)
            chain["solver"] = "rigid"
        elif joints[js[1]].get("parent") != js[0] or joints[eff].get("parent") != js[1]:
            raise ValueError(f"chain {name}: joints must form a contiguous hierarchy")
        else:
            lengths = [
                K.vdist(joints[a]["pivot"], joints[b]["pivot"])
                for a, b in ((js[0], js[1]), (js[1], eff))
            ]
        if min(lengths) < 1e-6:
            raise ValueError(f"chain {name}: zero-length segment")
        chain["lengths"] = lengths
        chain.setdefault("pole", [0, 0, -1])
        if len(chain["pole"]) != 3 or not all(math.isfinite(v) for v in chain["pole"]):
            raise ValueError(f"chain {name}: invalid pole")
    for eff, chain in raw.setdefault("effector_chain", {}).items():
        if chain not in raw["chains"]:
            raise ValueError(f"effector {eff}: chain {chain} does not exist")
    raw.setdefault("anchors", {})
    raw.setdefault("parts", {})
    raw.setdefault("units", "studs")
    raw.setdefault("pose_container", "HumanoidRootPart")
    if "ground_y" in raw:
        if type(raw["ground_y"]) not in (int, float) or not math.isfinite(raw["ground_y"]):
            raise ValueError("ground_y must be a finite height in character coordinates")
    elif raw.get("schema") == "animmcp-rig/2":
        # A Studio model pivot is usually near its hips, not at its feet. Zero
        # would raise a measured character by its rest standing height whenever
        # a study fits its soles to the floor. Use measured rest foot bounds as
        # an explicit default reference; this is not a raycast of the scene.
        feet = [raw["chains"].get(side, {}).get("effector") for side in ("leg_l", "leg_r")]
        if all(j in raw["parts"] for j in feet):
            bottoms = []
            for j in feet:
                part = raw["parts"][j]
                size, center, rest = part.get("size", []), part.get("center", []), part.get("rest_cframe")
                if (len(size) != 3 or len(center) != 3
                        or any(type(v) not in (int, float) or not math.isfinite(v) for v in [*size, *center])
                        or min(size) <= 0 or rest is not None and (len(rest) != 12
                        or any(type(v) not in (int, float) or not math.isfinite(v) for v in rest))):
                    raise ValueError(f"part {j}: invalid measured foot bounds")
                up = rest[6:9] if rest is not None else (0, 1, 0)
                bottoms.append(center[1] - sum(abs(up[i])*size[i]/2 for i in range(3)))
            raw["ground_y"] = min(bottoms)
            raw["ground_reference"] = dict(kind="rest_foot_bounds", joints=feet,
                space="character", scene_surface_measured=False)
    for name, landmark in raw.get("landmarks", {}).items():
        offset = landmark.get("offset", [0, 0, 0])
        if name in joints or landmark.get("joint") not in joints or len(offset) != 3 or not all(math.isfinite(v) for v in offset):
            raise ValueError(f"landmark {name}: invalid joint, duplicate name or offset")
    return raw


def to_joint_basis(quaternion, translation, joint: dict):
    """A canonical deformation A becomes B^-1 A B in the captured joint basis.

    B is the joint attachment's rest rotation in character space. This uses
    the measured parent attachment, rather than assuming axis-aligned C0/C1.
    """
    basis = joint.get("basis_quaternion", K.IDENTITY)
    inv = K.qconj(basis)
    return K.qnorm(K.qmul(K.qmul(inv, quaternion), basis)), K.qrot(inv, translation)
