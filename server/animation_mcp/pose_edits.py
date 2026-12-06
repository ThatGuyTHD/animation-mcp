"""Batch, relative and field-level edits of key poses (edit_poses).

One change applies to many beats as one compile and one revision. A path names one field:
'pelvis.turn', 'right_hand.at', 'joints.Head', 'root_offset', 'ease', 'hold', 'time'.
  set     writes the field;
  add     adds a delta to the field's effective value and writes the absolute result;
  remove  deletes the field (a control left empty is removed).

Effective values follow the solve (body_pose.solve_body and the compiler):
  - pelvis turn/lean/tilt, spine turn/lean/tilt and head turn/nod/tilt are each ONE rotation. A beat
    naming any field of it sets the whole rotation (the fields it leaves out are 0); a beat naming
    none holds the rotation of the latest earlier beat that named one. A head aimed with look_at has
    the angles the solve aimed it at.
  - pelvis.offset is a position of its own; hand and foot controls carry as whole controls (a beat
    without one holds that limb's previous pose).
  - joints.X is the beat's own Euler key, else its quaternion key (as Euler), else the latest
    earlier beat's.
So a set or add on a beat that holds a rotation first copies the held fields in (a pelvis given only
a turn would otherwise drop its held lean and tilt to 0), and an add on a beat that names the
rotation adds to 0 for a field it leaves out. Setting a limb's mode (at, direction, planted, free)
switches it: the other mode's fields go.
"""

from __future__ import annotations

import copy
import math
from typing import Any, Callable, Optional

from . import kinematics as K

BODY_CONTROLS = ("pelvis", "spine", "head", "right_hand", "left_hand", "right_foot", "left_foot")
JOINT_TABLES = ("joints", "joint_quaternions")
ROTATIONS = {"pelvis": ("turn", "lean", "tilt"), "spine": ("turn", "lean", "tilt"), "head": ("turn", "nod", "tilt")}
LIMB_MODES = ("at", "direction", "planted", "free")
BEAT_FIELDS = {"time": "t", "ease": "ease", "hold": "hold", "root_offset": "root_offset", "keying": "keying"}
TIMING_FIELDS = ("offset_frames", "ease", "overshoot")  # per-channel timing on any control

HeadAngles = Callable[[str], Optional[tuple[float, float]]]


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _vec(v, n) -> bool:
    return isinstance(v, (list, tuple)) and len(v) == n and all(_num(x) for x in v)


def parse_path(path: Any) -> tuple[str, str]:
    if not isinstance(path, str) or not path:
        raise ValueError("a path names one field, like 'pelvis.turn'")
    if path in BEAT_FIELDS:
        return path, ""
    head, _, field = path.partition(".")
    if not field or "." in field:
        raise ValueError(f"path {path!r}: use control.field (e.g. pelvis.turn, right_hand.at, joints.Head) "
                         f"or one of {sorted(BEAT_FIELDS)}")
    if head not in BODY_CONTROLS + JOINT_TABLES:
        raise ValueError(f"path {path!r}: unknown control {head!r}; controls {list(BODY_CONTROLS + JOINT_TABLES)}")
    return head, field


def select_beats(plan, beats: Optional[list[str]] = None, from_beat: Optional[str] = None,
                 to_beat: Optional[str] = None) -> list[str]:
    ids = [b.id for b in plan.beats]
    if beats is not None and (from_beat or to_beat):
        raise ValueError("choose beats or from_beat/to_beat, not both")
    if beats is not None:
        if not isinstance(beats, list) or not beats or not all(isinstance(b, str) for b in beats):
            raise ValueError("beats is a non-empty list of beat ids")
        missing = [b for b in beats if b not in ids]
        if missing:
            raise ValueError(f"no beats {missing}; beats {ids}")
        if len(set(beats)) != len(beats):
            raise ValueError("beats lists a beat twice")
        return list(beats)
    if not from_beat or not to_beat:
        raise ValueError("choose beats=[...] or a range from_beat..to_beat")
    for b in (from_beat, to_beat):
        if b not in ids:
            raise ValueError(f"no beat {b!r}; beats {ids}")
    i, j = ids.index(from_beat), ids.index(to_beat)
    if j < i:
        raise ValueError(f"{to_beat!r} comes before {from_beat!r}")
    return ids[i:j + 1]


def names_rotation(spec: Any, control: str) -> bool:
    """Whether a control dict sets its rotation (so the solve does not hold the previous one)."""
    if not isinstance(spec, dict) or not spec:
        return False
    if control == "pelvis":
        return any(k in spec for k in ROTATIONS["pelvis"])
    return True  # spine and head: any field makes the beat set the whole rotation


class Context:
    """What effective values need beyond the plan: the angles the solve aimed look_at heads at, and
    the joints each rotation drives (an explicit key on one of them ends a held rotation)."""

    def __init__(self, head_angles: Optional[HeadAngles] = None,
                 rotation_joints: Optional[dict[str, set[str]]] = None):
        self.head_angles = head_angles
        self.rotation_joints = rotation_joints or {}


def rotation_at(plan, index: int, control: str, ctx: Context) -> tuple[dict[str, float], Optional[str]]:
    """The rotation beat `index` has: {field: degrees} for every field of the control, and the beat
    it comes from (None: the rest pose). Raises when it cannot be written as those fields."""
    joints = ctx.rotation_joints.get(control, set())
    for j in range(index, -1, -1):
        b = plan.beats[j]
        spec = (b.body or {}).get(control)
        if names_rotation(spec, control):
            values = {f: float(spec.get(f, 0.0)) for f in ROTATIONS[control]}
            if control == "head" and "look_at" in spec:
                aimed = ctx.head_angles(b.id) if ctx.head_angles else None
                if aimed is None:
                    raise ValueError(f"beat {plan.beats[index].id!r}: the head aims with look_at at beat {b.id!r} "
                                     "and its aimed angles are unknown")
                values["turn"], values["nod"] = float(aimed[0]), float(aimed[1])
            return values, b.id
        if joints & (set(b.joints) | set(b.joint_quaternions)) or b.pose is not None:
            raise ValueError(f"beat {plan.beats[index].id!r}: its {control} rotation comes from an explicit key or "
                             f"library pose at beat {b.id!r}; name all of {control}'s fields here instead")
    return {f: 0.0 for f in ROTATIONS[control]}, None


def carried_control(plan, index: int, control: str) -> Optional[dict[str, Any]]:
    """The hand or foot control a beat without one holds (the latest earlier beat's; a released limb
    holds none)."""
    for b in reversed(plan.beats[:index]):
        spec = (b.body or {}).get(control)
        if isinstance(spec, dict) and spec:
            return None if spec.get("free") else spec
    return None


def joint_euler(plan, index: int, joint: str) -> Optional[list[float]]:
    """A joint's explicit key as XYZ Euler degrees at a beat, else the latest earlier beat's."""
    for b in reversed(plan.beats[: index + 1]):
        if joint in b.joints:
            return [float(v) for v in b.joints[joint]]
        if joint in b.joint_quaternions:
            return [round(v, 9) for v in K.euler_deg_from_q(K.qnorm(tuple(b.joint_quaternions[joint])))]
    return None


def _added(path: str, base: Any, delta: Any) -> Any:
    if _num(base) and _num(delta):
        return round(base + delta, 9)
    if isinstance(base, (list, tuple)) and _vec(base, len(base)) and _vec(delta, len(base)):
        return [round(a + b, 9) for a, b in zip(base, delta)]
    raise ValueError(f"{path}: add needs a number or a vector matching {base!r} (got {delta!r})")


def apply_edits(plan, beat_ids: list[str], set_fields: Optional[dict[str, Any]] = None,
                add: Optional[dict[str, Any]] = None, remove: Optional[list[str]] = None,
                ctx: Optional[Context] = None) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Apply set/add/remove to the named beats of `plan` in place.
    Returns ({beat: {path: new value (None when removed)}}, notes on what a removal left held)."""
    set_fields, add, remove = dict(set_fields or {}), dict(add or {}), remove or []
    if not isinstance(remove, list):
        raise ValueError("remove is a list of paths")
    if not (set_fields or add or remove):
        raise ValueError("give at least one change: set {path: value}, add {path: delta} or remove [path]")
    for group in (set_fields, add):
        if not isinstance(group, dict):
            raise ValueError("set and add map paths to values, e.g. {'pelvis.turn': 14}")
    paths = list(set_fields) + list(add) + list(remove)
    if len(set(paths)) != len(paths):
        raise ValueError("a path appears in more than one of set, add and remove")
    for path in paths:
        parse_path(path)

    ctx = ctx or Context()
    # Effective values come from the plan as it was before this call, so a delta is added once to
    # each beat's own value (an edited earlier beat must not feed a later one).
    before = copy.deepcopy(plan)
    index = {b.id: i for i, b in enumerate(plan.beats)}
    applied: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    for beat_id in beat_ids:
        i = index[beat_id]
        edit = _BeatEdit(before, i, plan.beats[i], ctx)
        for op, items in (("set", set_fields.items()), ("add", add.items()), ("remove", [(p, None) for p in remove])):
            for path, value in items:
                applied.setdefault(beat_id, {})[path] = edit.apply(op, path, value)
        notes += edit.finish()
    return applied, notes


class _BeatEdit:
    """The edits of one beat. `before` is the unedited plan that effective values are read from."""

    def __init__(self, before, i: int, beat, ctx: Context):
        self.before, self.i, self.beat, self.ctx = before, i, beat, ctx
        self.own = before.beats[i].body or {}
        self.body = {k: dict(v) if isinstance(v, dict) else v for k, v in (beat.body or {}).items()}
        self.touched: set[str] = set()
        self.switched: Optional[tuple[float, float]] = None  # a look_at head now keyed by turn and nod

    def apply(self, op: str, path: str, value: Any) -> Any:
        head, field = parse_path(path)
        if head in BEAT_FIELDS:
            return self._beat_field(op, head, value, path)
        if head in JOINT_TABLES:
            return self._joint(op, head, field, value, path)
        self.touched.add(head)
        if op == "remove":
            spec = dict(self.body.get(head) or {})
            spec.pop(field, None)
            if head == "head" and field == "look_at" and "turn" not in spec and "nod" not in spec:
                spec.pop("from", None)  # 'from' only placed the look_at point
            self._store(head, spec)
            return None
        if head in ROTATIONS:
            return self._rotation(op, head, field, value, path)
        return self._limb(op, head, field, value, path)

    # ---------------------------------------------------------------- beat fields
    def _beat_field(self, op, head, value, path):
        attr = BEAT_FIELDS[head]
        if op == "remove":
            if head != "root_offset":
                raise ValueError(f"{head} cannot be removed; set it instead")
            setattr(self.beat, attr, None)
            return None
        if op == "add":
            current = getattr(self.before.beats[self.i], attr)
            if current is None and head == "root_offset":
                current = next((b.root_offset for b in reversed(self.before.beats[:self.i]) if b.root_offset is not None),
                               None)
            if current is None:
                raise ValueError(f"beat {self.beat.id!r} has no {head} to add to")
            value = _added(path, current, value)
        setattr(self.beat, attr, value)
        return value

    # ---------------------------------------------------------------- explicit joints
    def _joint(self, op, head, field, value, path):
        table = getattr(self.beat, head)
        other = self.beat.joints if head == "joint_quaternions" else self.beat.joint_quaternions
        if op == "remove":
            table.pop(field, None)
            return None
        if op == "add":
            if head == "joint_quaternions":
                raise ValueError("add is not defined for quaternions; add to joints.X (Euler degrees) or set them")
            base = joint_euler(self.before, self.i, field)
            if base is None:
                raise ValueError(f"beat {self.beat.id!r}: joints.{field} has no explicit key here or earlier to add "
                                 "to; set it")
            value = _added(path, base, value)
        table[field] = value
        other.pop(field, None)  # a joint is explicit as Euler or quaternion, not both
        return value

    # ---------------------------------------------------------------- pelvis, spine, head rotations
    def _rotation(self, op, control, field, value, path):
        spec = dict(self.body.get(control) or {})
        own = self.own.get(control)
        aims = control == "head" and isinstance(own, dict) and "look_at" in own
        if control == "head" and field == "look_at":
            if op == "add":
                base = spec.get("look_at")
                if base is None:
                    raise ValueError(f"beat {self.beat.id!r}: head.look_at has no value to add to")
                value = _added(path, base, value)
            spec["look_at"] = value
            for f in ("turn", "nod"):
                spec.pop(f, None)  # look_at decides the head's direction; turn and nod would be dead
            self._store(control, spec)
            return value
        if field in TIMING_FIELDS:
            # When this channel arrives and how (channels.py): on a beat that only holds the rotation,
            # the held angles are written in first, so the key keeps its value and only its timing moves.
            if not names_rotation(own, control) and not aims and not names_rotation(spec, control):
                values, _ = rotation_at(self.before, self.i, control, self.ctx)
                for f, v in values.items():
                    spec.setdefault(f, round(v, 6))
            if op == "add":
                value = _added(path, spec.get(field, 0), value)
            spec[field] = value
            self._store(control, spec)
            return value
        if field not in ROTATIONS[control]:  # pelvis.offset, head.from and other plain fields
            if op == "add":
                base = spec.get(field)
                if base is None and control == "pelvis" and field == "offset":
                    base = _held_offset(self.before, self.i)
                if base is None:
                    raise ValueError(f"beat {self.beat.id!r}: {path} has no value to add to")
                value = _added(path, base, value)
            spec[field] = value
            self._store(control, spec)
            return value
        switching = aims and field in ("turn", "nod") and "look_at" in spec
        if not names_rotation(own, control) or switching:
            # The beat holds this rotation, or aims the head with look_at (which decides turn and
            # nod): write the effective fields first, so only the named field changes.
            values, _ = rotation_at(self.before, self.i, control, self.ctx)
            for f, v in values.items():
                if f not in spec or (switching and f in ("turn", "nod")):
                    spec[f] = round(v, 6)
            if switching:
                spec.pop("look_at", None)
                spec.pop("from", None)
                self.switched = (values["turn"], values["nod"])
        base = float(spec.get(field, 0.0))  # a named rotation's missing field is 0
        spec[field] = _added(path, base, value) if op == "add" else value
        self._store(control, spec)
        return spec[field]

    # ---------------------------------------------------------------- hands and feet
    def _limb(self, op, control, field, value, path):
        spec = dict(self.body.get(control) or {})
        own = self.own.get(control)
        if not (isinstance(own, dict) and own):
            carried = carried_control(self.before, self.i, control)
            if carried:
                if control.endswith("_foot") and carried.get("planted") and field == "at" and op == "add":
                    raise ValueError(f"beat {self.beat.id!r}: {control} is planted from an earlier beat; set "
                                     f"{control}.at to move it")
                if control.endswith("_foot") and field == "at" and carried.get("from", "ground") != "ground":
                    raise ValueError(f"beat {self.beat.id!r}: {control} holds a placement made relative to "
                                     f"{carried['from']!r}; set {control}.at here")
                spec = {**carried, **spec}
        if op == "add":
            base = spec.get(field)
            if base is None:
                raise ValueError(f"beat {self.beat.id!r}: {path} has no value to add to")
            value = _added(path, base, value)
        if field in LIMB_MODES and value not in (None, False):
            switched = [m for m in LIMB_MODES if m != field and spec.get(m) not in (None, False)]
            for m in switched:
                spec.pop(m, None)
            if switched:
                if field != "direction":
                    spec.pop("reach", None)
                spec.pop("from", None)  # 'from' belonged to the old mode's reference
        spec[field] = value
        self._store(control, spec)
        return value

    def _store(self, control, spec):
        if spec:
            self.body[control] = spec
        else:
            self.body.pop(control, None)

    def finish(self) -> list[str]:
        """Write the body back and say what a removal made the beat hold instead."""
        self.beat.body = dict(self.body)
        notes = []
        own_head, head = self.own.get("head") or {}, self.body.get("head") or {}
        if self.switched:
            notes.append(f"{self.beat.id}: head is now keyed by turn and nod instead of look_at "
                         f"(it was aimed at turn {self.switched[0]:g}, nod {self.switched[1]:g})")
        elif "look_at" in own_head and "look_at" not in head and head and "turn" not in head and "nod" not in head:
            notes.append(f"{self.beat.id}: head.look_at removed; the head now faces straight ahead (turn 0, nod 0)")
        for control in sorted(self.touched & set(ROTATIONS)):
            if names_rotation(self.own.get(control), control) and not names_rotation(self.body.get(control), control):
                if not self.i:
                    notes.append(f"{self.beat.id}: {control} rotation is now the rest pose")
                    continue
                try:
                    values, source = rotation_at(self.before, self.i - 1, control, self.ctx)
                except ValueError as error:
                    notes.append(f"{self.beat.id}: {control} rotation is now held from earlier beats ({error})")
                    continue
                held = ", ".join(f"{f} {v:g}" for f, v in values.items())
                notes.append(f"{self.beat.id}: {control} rotation is now held from "
                             + (f"beat {source!r} ({held})" if source else "the rest pose")
                             + f"; set the {control} fields to 0 to zero it instead")
        return notes


def _held_offset(plan, index: int) -> Optional[list[float]]:
    """The body position a beat without pelvis.offset starts from: the latest earlier pelvis.offset
    or root_offset key (support adjustments aside)."""
    for b in reversed(plan.beats[:index]):
        offset = ((b.body or {}).get("pelvis") or {}).get("offset")
        if offset is not None:
            return list(offset)
        if b.root_offset is not None:
            return list(b.root_offset)
    return None
