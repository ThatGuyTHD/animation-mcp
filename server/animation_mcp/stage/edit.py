"""Changing a clip document: one field, one pose, or a whole variation of it."""

from __future__ import annotations

import copy
import difflib
import math
import random
from typing import Any, Optional

from . import sheet as SH

CLIP_FIELDS = {"style", "loop", "fps", "fx", "bpm", "name", "priority", "item", "travel", "parts", "direction", "events", "hooks"}
CARRIED = ("body", "head", "arms", "r_arm", "l_arm", "legs", "r_leg", "l_leg", "r_foot", "l_foot", "go", "face", "flip", "roll")


class EditError(ValueError):
    pass


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def settle(poses: list, saved: Optional[dict[str, dict[str, Any]]] = None) -> list[dict[str, Any]]:
    """Poses with repeats written out, plain field names, and every pose named. saved: poses kept between
    clips, written out where a pose is like one of them."""
    out = []
    taken: set[str] = set()
    for i, raw in enumerate(SH.expand(poses)):
        p = {SH.SYNONYMS.get(str(k), str(k)): copy.deepcopy(v) for k, v in raw.items()}
        if saved and p.get("like") in saved and p["like"] not in taken:
            p = {**copy.deepcopy(saved[p.pop("like")]), **p}
        p["id"] = str(p.get("id") or f"pose{i + 1}")
        base, n = p["id"], 2
        while p["id"] in taken:
            p["id"] = f"{base}_{n}"
            n += 1
        taken.add(p["id"])
        out.append({"id": p.pop("id"), **p})
    return out


def index(doc, ident: str) -> int:
    ids = [p["id"] for p in doc["poses"]]
    if ident in ids:
        return ids.index(ident)
    near = difflib.get_close_matches(ident, [*ids, *CLIP_FIELDS], n=3, cutoff=0.4)
    raise EditError(f"no pose '{ident}'{' (closest: ' + ', '.join(near) + ')' if near else ''}; the poses are {', '.join(ids)}")


def inherited(doc, i: int, field: str) -> Any:
    """What a pose has for a field: its own, or what an earlier pose left it with."""
    sides = {"r_arm": "arms", "l_arm": "arms", "r_leg": "legs", "l_leg": "legs", "r_foot": "legs", "l_foot": "legs"}
    for k in range(i, -1, -1):
        p = doc["poses"][k]
        if field in p:
            return copy.deepcopy(p[field])
        if field in sides and sides[field] in p:
            whole = p[sides[field]]
            if field.endswith("arm"):
                return copy.deepcopy(whole) if isinstance(whole, str) or isinstance(whole, list) and all(isinstance(x, str) for x in whole) else None
            return None
    return None


def _layers(value) -> list:
    if value is None:
        return []
    if isinstance(value, list) and not SH._vec(value) and not SH._vec(value, 2):
        return list(value)
    return [value]


def _merge(value, key: str, new) -> Any:
    """A word, object or list of them with one number set over it."""
    layers = _layers(value)
    if layers and isinstance(layers[-1], dict):
        layers[-1] = {**layers[-1], key: new}
        if not key.startswith("+"):
            layers[-1].pop("+" + key, None)
    else:
        layers.append({key: new})
    return layers[0] if len(layers) == 1 else layers


def put(doc, path: str, value) -> None:
    """Set 'pose.field', 'pose.field.part' or a clip field; None takes it away."""
    head, _, rest = path.partition(".")
    ids = [p["id"] for p in doc["poses"]]
    if head not in ids and head in CLIP_FIELDS:
        if not rest:
            if value is None:
                doc.pop(head, None)
            else:
                doc[head] = value
            return
        if head == "direction":
            doc.setdefault("direction", {})[rest] = value
            return
        if head == "style":
            style = doc.get("style", "anime")
            style = dict(style) if isinstance(style, dict) else {"base": style}
            style[rest] = value
            doc["style"] = style
            return
        raise EditError(f"'{path}': {head} has no parts to set")
    i = index(doc, head)
    if not rest:
        if not isinstance(value, dict):
            raise EditError(f"'{head}' is a pose: set one of its fields ('{head}.hold'), or give a whole pose object")
        fresh = {SH.SYNONYMS.get(str(k), str(k)): v for k, v in value.items()}
        doc["poses"][i] = {"id": head, **{k: v for k, v in fresh.items() if k != "id"}}
        return
    field, _, part = rest.partition(".")
    field = SH.SYNONYMS.get(field, field)
    if field not in SH.POSE_FIELDS:
        near = difflib.get_close_matches(field, sorted(SH.POSE_FIELDS), n=3)
        raise EditError(f"'{path}': a pose has no '{field}'{' (closest: ' + ', '.join(near) + ')' if near else ''}")
    pose = doc["poses"][i]
    if field == "id":
        if not isinstance(value, str) or value in ids:
            raise EditError(f"'{path}': a new name, not one already used")
        pose["id"] = value
        return
    if not part:
        if value is None:
            pose.pop(field, None)
        else:
            pose[field] = value
            if field == "arms":
                pose.pop("r_arm", None)
                pose.pop("l_arm", None)
        return
    if field == "timing":
        name, key, table = _part(pose, part, path)
        if not key:
            if value is None:
                table.pop(name, None)
            else:
                table[name] = value
        else:
            now = table.get(name)
            now = dict(now) if isinstance(now, dict) else {} if now is None else {"late": now}
            if value is None:
                now.pop(key, None)
            else:
                now[key] = value
            table[name] = now
            if not now:
                table.pop(name)
        if table:
            pose["timing"] = table
        else:
            pose.pop("timing", None)
        return
    if field == "go":
        now = SH._go(inherited(doc, i, "go") or [0, 0, 0], path)
        k = {"right": 0, "up": 1, "forward": 2, "left": 0, "down": 1, "back": 2}.get(part)
        if k is None or not _num(value):
            raise EditError(f"'{path}': go has right, up and forward, in studs")
        now = [v or 0.0 for v in now]
        now[k] = -value if part in ("left", "down", "back") else value
        pose["go"] = now
        return
    if field in ("body", "head", "r_arm", "l_arm", "arms", "legs", "r_leg", "l_leg", "r_foot", "l_foot"):
        base = inherited(doc, i, field)
        if value is None:
            layers = [{k: v for k, v in x.items() if k not in (part, "+" + part)} if isinstance(x, dict) else x for x in _layers(base)]
            layers = [x for x in layers if x != {}]
            if layers:
                pose[field] = layers[0] if len(layers) == 1 else layers
            else:
                pose.pop(field, None)
            return
        if base is None and field in ("r_arm", "l_arm"):
            raise EditError(f"'{path}': say where the arm goes first ('{head}.{field}': a word or {{\"aim\": ...}})")
        pose[field] = _merge(base, part, value)
        return
    raise EditError(f"'{path}': {field} has no parts; set '{head}.{field}'")


def _part(pose, part: str, path: str) -> tuple[str, str, dict[str, Any]]:
    """(the part of the body, which of its times, the pose's timing) of 'timing.l_arm.late'."""
    name, _, key = part.partition(".")
    try:
        SH.part_groups(name, f"'{path}'")
    except SH.SheetError as error:
        raise EditError(str(error)) from None
    if key not in ("", "late", "in", "move", "ease"):
        raise EditError(f"'{path}': a part's timing is late, in, move or ease")
    table = dict(pose["timing"]) if isinstance(pose.get("timing"), dict) else {}
    plain = SH.PART_NAMES.get(name, name)
    return next((k for k in table if SH.PART_NAMES.get(k, k) == plain), name), key, table


def nudge(doc, path: str, amount) -> None:
    """Add to a number."""
    if not _num(amount):
        raise EditError(f"add '{path}': a number to add, not {amount!r}")
    head, _, rest = path.partition(".")
    field, _, part = rest.partition(".")
    field = SH.SYNONYMS.get(field, field)
    i = index(doc, head)
    pose = doc["poses"][i]
    if field in ("body", "head") and part:
        if field == "body":
            layers = _layers(inherited(doc, i, "body"))
            if layers and isinstance(layers[-1], dict):
                last = dict(layers[-1])
                key = part if part in last else "+" + part
                last[key] = last.get(key, 0) + amount
                layers[-1] = last
            else:
                layers.append({"+" + part: amount})
            pose["body"] = layers[0] if len(layers) == 1 else layers
            return
        now = SH.read_head(inherited(doc, i, "head") or "front", path)
        put(doc, path, (now.get(part) or 0.0) + amount)
        return
    if field in ("r_arm", "l_arm") and part == "reach":
        now = SH.read_arm(inherited(doc, i, field) or "loose", field[0], path)
        from .. import kinematics as K

        if now.kind != "aim":
            raise EditError(f"add '{path}': that hand is placed at a point; set '{head}.{field}.at'")
        put(doc, path, round(K.vlen(now.v) + amount, 3))
        return
    if field == "go" and part:
        now = [v or 0.0 for v in SH._go(inherited(doc, i, "go") or [0, 0, 0], path)]
        k = {"right": 0, "up": 1, "forward": 2}.get(part)
        if k is None:
            raise EditError(f"add '{path}': go has right, up and forward")
        now[k] += amount
        pose["go"] = now
        return
    if field == "timing" and part:
        name, key, table = _part(pose, part, path)
        if key not in ("", "late", "in"):
            raise EditError(f"add '{path}': a part's late and in are numbers")
        now = table.get(name)
        now = now if isinstance(now, dict) else {"late": now or 0}
        usual = pose.get("in", SH.MOVES.get(str(pose.get("move", "ease")), SH.MOVES["ease"])["frames"]) if key == "in" else 0
        value = now.get(key or "late", usual)
        if not _num(value):
            raise EditError(f"add '{path}': it is {value!r}; set it instead")
        put(doc, f"{head}.timing.{name}.{key or 'late'}", value + amount)
        return
    if field == "legs" and part == "drop":
        _, drop = SH.read_legs(inherited(doc, i, "legs") or "stand", path)
        put(doc, path, round(drop + amount, 3))
        return
    if not part and field in ("in", "hold", "stop", "face", "flip", "roll", "jump", "lead"):
        usual = {"in": SH.MOVES.get(str(pose.get("move", "ease")), SH.MOVES["ease"])["frames"]}.get(field, 0)
        now = inherited(doc, i, field) if field in ("face", "flip", "roll") else pose.get(field, usual)
        if isinstance(now, str):
            now = SH.frames(now, int(doc.get("fps", 60)), doc.get("bpm"), path)
        value = (now or 0) + amount
        pose[field] = max(0, round(value)) if field in ("in", "hold", "stop") else value
        return
    raise EditError(f"add works on numbers: a pose's in, hold, stop, face, flip, roll, jump, body.*, head.*, go.*, timing.*, r_arm.reach; not '{path}'")


def ending(doc: dict[str, Any]) -> dict[str, Any]:
    """The pose a clip ends in, with everything the poses before it left it holding."""
    i = len(doc["poses"]) - 1
    out: dict[str, Any] = {}
    for field in ("like", "body", "head", "arms", "r_arm", "l_arm", "legs", "r_leg", "l_leg", "r_foot", "l_foot"):
        for k in range(i, -1, -1):
            p = doc["poses"][k]
            if field in p:
                later = doc["poses"][k + 1: i + 1]
                whole = {"r_arm": "arms", "l_arm": "arms", "r_leg": "legs", "l_leg": "legs", "r_foot": "legs", "l_foot": "legs"}.get(field)
                if whole and any(whole in q for q in later):
                    break
                out[field] = copy.deepcopy(p[field])
                break
    like = out.pop("like", None)
    if like is not None:
        twin = next((q for q in doc["poses"] if q["id"] == like), None)
        if twin is not None:
            sub = dict(doc, poses=doc["poses"][: doc["poses"].index(twin) + 1])
            out = {**ending(sub), **{k: v for k, v in doc["poses"][i].items() if k in out}}
    return out


def insert(doc, pose: dict[str, Any]) -> str:
    p = {SH.SYNONYMS.get(str(k), str(k)): v for k, v in dict(pose).items()}
    after, before = p.pop("after", None), p.pop("before", None)
    ids = {q["id"] for q in doc["poses"]}
    ident = str(p.get("id") or "")
    if not ident or ident in ids:
        base, n = ident or "pose", 2
        ident = base if base not in ids and base != "pose" else f"{base}{n}"
        while ident in ids:
            n += 1
            ident = f"{base}{n}"
    p = {"id": ident, **{k: v for k, v in p.items() if k != "id"}}
    at = len(doc["poses"])
    if after is not None:
        at = index(doc, str(after)) + 1
    elif before is not None:
        at = index(doc, str(before))
    doc["poses"].insert(at, p)
    return ident


def faster(doc, speed: float, ids: Optional[list[str]] = None) -> None:
    if not _num(speed) or not 0.1 <= speed <= 10:
        raise EditError("speed is how many times as fast: 1.25 is a quarter faster, 0.8 slower")
    for i in [index(doc, x) for x in ids] if ids else range(len(doc["poses"])):
        p = doc["poses"][i]
        usual = SH.MOVES.get(str(p.get("move", "ease")), SH.MOVES["ease"])["frames"]
        for key, default in (("in", usual if i or doc.get("loop") else 0), ("hold", 0), ("stop", None)):
            v = p.get(key, default)
            if isinstance(v, str):
                v = SH.frames(v, int(doc.get("fps", 60)), doc.get("bpm"), key)
            if v:
                p[key] = max(1, round(v / speed))
        SH.quicken(p, min(1.0, 1 / speed))


def mirror(doc) -> None:
    doc["poses"] = [SH.mirror_pose(p) for p in doc["poses"]]
    direction = doc.get("direction") or {}
    hooks = doc.get("hooks") or {}

    def swap(joint):
        for a, b in (("Left", "Right"), ("Right", "Left"), ("l_", "r_"), ("r_", "l_")):
            if joint.startswith(a):
                return b + joint[len(a):]
        return joint

    def reflect(obj, field, signs):
        if field in obj:
            obj[field] = [v * sign for v, sign in zip(obj[field], signs)]

    def transform(item):
        reflect(item, "offset", (-1, 1, 1))
        reflect(item, "rotate", (1, -1, -1))

    for lock in direction.get("locks", []):
        lock["side"] = {"r": "l", "l": "r", "both": "both"}[lock["side"]]
    for force in direction.get("forces", []):
        reflect(force, "impulse", (-1, 1, 1))
        reflect(force, "torque", (-1, 1, -1))
    for track in direction.get("tracks", []):
        track["joint"] = swap(track["joint"])
        for key in track["keys"]:
            transform(key)
    for hook in hooks.values():
        hook["joint"] = swap(hook["joint"])
        transform(hook)
    for event in doc.get("events", []):
        if "hook" in event and event["hook"] not in hooks:
            event["hook"] = swap(event["hook"])


# ---------------------------------------------------------------- variations
def _scale_body(doc, k: float) -> None:
    for p in doc["poses"]:
        v = p.get("body")
        if isinstance(v, str):
            p["body"] = " ".join(f"{w}*{a * k:.2f}" for w, a in _words(v))
        elif isinstance(v, list):
            out = []
            for x in v:
                if isinstance(x, str):
                    out.append(" ".join(f"{w}*{a * k:.2f}" for w, a in _words(x)))
                elif isinstance(x, dict):
                    out.append({a: (b * k if _num(b) and a not in ("up",) else b) for a, b in x.items()})
                else:
                    out.append(x)
            p["body"] = out
        elif isinstance(v, dict):
            p["body"] = {a: (b * k if _num(b) and a not in ("up",) else b) for a, b in v.items()}


def _words(text):
    from .words import _tokens

    return _tokens(text)


def _retime(doc, build: float, hit: float, hold: float) -> None:
    for i, p in enumerate(doc["poses"]):
        way = SH.MOVES.get(str(p.get("move", "ease")), SH.MOVES["ease"])
        sharp = str(p.get("move", "ease")) in ("strike", "snap", "slam", "whip", "pop")
        if i:
            v = p.get("in", way["frames"])
            if _num(v):
                p["in"] = max(1 if sharp else 3, round(v * (hit if sharp else build)))
                SH.quicken(p, min(1.0, hit if sharp else build))
        v = p.get("hold", 0)
        if _num(v) and v:
            p["hold"] = max(0, round(v * hold))


VARIATIONS = ("sharper", "heavier", "bigger", "smoother", "colder", "mirrored", "other opening", "other ending", "stepped", "wilder")


def variation(doc: dict[str, Any], name: str, seed: int = 0) -> dict[str, Any]:
    """One named variation of a clip."""
    from . import ideas

    d = copy.deepcopy(doc)
    rng = random.Random(f"{name}{seed}")
    style = d.get("style", "anime")
    over = dict(style) if isinstance(style, dict) else {"base": style}
    if name == "sharper":
        _retime(d, 0.7, 0.6, 1.35)
        over["over"] = 1.3
    elif name == "heavier":
        _retime(d, 1.45, 1.4, 1.2)
        over["base"] = "heavy"
    elif name == "bigger":
        _scale_body(d, 1.35)
        over["over"] = 1.4
        over["smear"] = 1.2
    elif name == "smoother":
        for p in d["poses"]:
            if p.get("move") in ("pop", "snap") and not p.get("hit"):
                p["move"] = "ease"
                p.pop("in", None)
        _retime(d, 1.2, 1.2, 0.6)
        over["base"] = "natural"
    elif name == "colder":  # less of everything, and long stillness
        _scale_body(d, 0.6)
        _retime(d, 1.0, 0.5, 1.9)
        over.update(breathe=0.2, over=0.5)
    elif name == "mirrored":
        mirror(d)
    elif name in ("other opening", "other ending"):
        table = ideas.OPENINGS if name == "other opening" else ideas.ENDINGS
        pick = rng.choice([k for k in table if k != "hand on hilt"])
        if name == "other opening":
            first = copy.deepcopy(table[pick][1])
            d["poses"][0] = {"id": d["poses"][0]["id"], **first}
            if first.get("face") == 180 and len(d["poses"]) > 1:
                d["poses"][1].setdefault("face", 360)
            if first.get("go") and len(d["poses"]) > 1 and "go" not in d["poses"][1]:
                d["poses"][1].setdefault("jump", 0)
        else:
            last = d["poses"].pop()
            for k, p in enumerate(copy.deepcopy(table[pick][1])):
                p["id"] = last["id"] if k == 0 else f"{last['id']}{k + 1}"
                p.setdefault("in", last.get("in", 24))
                if "go" in last:
                    p.setdefault("go", last["go"])
                if "face" in last:
                    p.setdefault("face", last["face"])
                d["poses"].append(p)
        name = f"{name}: {pick}"
    elif name == "stepped":
        over["drawings"] = 12
    elif name == "wilder":
        for p in d["poses"]:
            SH_vary = SH._vary(p, rng, 0.9)
            p.update(SH_vary)
        _scale_body(d, 1.2)
    else:
        raise EditError(f"no variation '{name}'; there are {', '.join(VARIATIONS)}")
    d["style"] = over if len(over) > 1 else over.get("base", "anime")
    d["_label"] = name
    return d


def compact(doc: dict[str, Any]) -> str:
    """The chart as it would be written: a pose a line."""
    import json

    head = {k: v for k, v in doc.items() if k not in ("poses", "_label") and v not in (None, [], "", False)}
    rows = [json.dumps(p, separators=(", ", ": ")) for p in doc["poses"]]
    return json.dumps(head, separators=(", ", ": ")) + "\nposes: [\n " + ",\n ".join(rows) + "]"
