"""The other half of a fight: what a hit does to whoever takes it.

Given an attack, this writes the victim's clip: frozen on the same frames, thrown the way each blow was
travelling, folded or snapped by where it landed, and left however the attack leaves them. It is a pose chart
like any other, to be changed like any other.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from .. import kinematics as K
from .sheet import LIMBS

ENDS = ("auto", "down", "launch", "stagger", "slide", "kneel", "stand")


class ReactError(ValueError):
    pass


def blows(sheet, perf) -> list[dict[str, Any]]:
    """Every hit of an attack: when, where and which way, in the attacker's own [right, up, forward]."""
    out = []
    for pose in sheet.poses:
        if not pose.hit:
            continue
        f = pose.arrive
        limb = next((h for h in pose.hit if h in LIMBS), "r_hand")
        rows = perf.hands if limb.endswith("hand") else perf.feet
        track = [r[limb[0]] for r in rows]
        a = max(0, f - 2)
        v = K.vscale(K.vsub(track[f], track[a]), sheet.fps / max(1, f - a))
        p = track[f]
        out.append(dict(id=pose.id, frame=f, stop=pose.stop, limb=limb, at=(p[0], p[1], -p[2]), way=(v[0], v[1], -v[2]), speed=K.vlen(v)))
    return out


def _struck(blow: dict[str, Any], heavy: float, k: int) -> dict[str, Any]:
    """The pose a blow knocks someone into. Their right is the attacker's left."""
    r, u, f = blow["way"]
    size = max(1e-6, math.sqrt(r * r + u * u + f * f))
    side, rise = -r / size, u / size       # toward the victim's right, and up
    height = blow["at"][1]
    s = "r" if side >= 0 else "l"
    o = "l" if s == "r" else "r"
    if rise > 0.62:  # under the chin
        return dict(body=["arch", {"turn": round(24 * side), "lean": round(-30 - 8 * heavy)}], head="back", arms="fling", legs="tiptoe", up=0.25 + 0.5 * heavy)
    if rise < -0.62:  # driven down
        return dict(body=["bow", {"drop": 0.5, "lean": round(44 + 14 * heavy)}], head="bowed", arms="limp", legs="crouch wide", up=0.0)
    if height < 1.5:  # the legs taken away
        return dict(body=[f"tilt_{o}*1.6", {"lean": 14}], head="down", arms="fling", legs=f"cross_{s}", up=0.1)
    if height < 2.9:  # the body
        return dict(body=["fold", {"turn": round(16 * side), "lean": round(40 + 12 * heavy)}], head="up*0.6", arms=["gut", "limp"][k % 2] if heavy < 0.6 else "reach low*0.6",
                    legs="back_r*0.6", up=0.12 + 0.3 * heavy)
    if abs(side) > 0.45:  # across the face
        return dict(body=[f"snap_back*{0.35 + 0.3 * heavy:.2f}", {"turn": round(62 * side), "tilt": round(16 * side)}], head={"turn": round(46 * side), "nod": 8, "tilt": round(12 * side)},
                    arms="fling", legs=f"back_{o}", up=0.0)
    return dict(body=[f"snap_back*{0.8 + 0.4 * heavy:.2f}", {"turn": round((22 if k % 2 else -22) + 20 * side)}], head="back", arms="fling", legs="back_r" if k % 2 else "back_l", up=0.05 + 0.2 * heavy)


def _ending(end: str, last: dict[str, Any], x: float, z: float, floor: float) -> list[dict[str, Any]]:
    """What becomes of them after the last blow. floor: how far down lying flat is."""
    r, u, f = last["way"]
    size = max(1e-6, math.sqrt(r * r + u * u + f * f))
    side, rise = -r / size, u / size
    if end == "down" and rise < -0.62:  # face down, and a bounce
        return [dict(id="floored", move="slam", **{"in": 4}, go=[x, floor + 0.1, z - 0.2], flip=86, body="square", arms="wide", legs="hang", head="with", fx=[{"impact": 1.2}]),
                dict(id="bounce", move="leap", **{"in": 8}, go=[x, floor + 1.1, z - 0.7], flip=70, body="arch*0.6", arms="fling", legs="trail"),
                dict(id="lie", move="fall", **{"in": 9}, go=[x, floor, z - 1.2], flip=90, body="square", arms="wide low*0.4", legs="hang", head="with", hold=40, fx=[{"impact": 0.6}])]
    if end == "down":
        spin = -450 if abs(side) > 0.7 else -90
        return [dict(id="fly", move="leap", **{"in": 13}, go=[x + 0.8 * side, 1.5 + 2.2 * max(0.0, rise), z - 3.6], flip=-34 if spin == -90 else -190,
                     body="arch*0.5" if rise > 0.3 else "fold*0.5", head="back*0.5", arms="reach", r_leg={"aim": [0.1, -0.5, 0.85]}, l_leg={"aim": [-0.15, -0.8, 0.6], "reach": 0.9}),
                dict(id="land", move="fall", **{"in": 12}, go=[x + 1.2 * side, floor + 0.05, z - 6.4], flip=spin, body="square", head="with", arms="wide", legs="hang", fx=[{"impact": 1.2}]),
                dict(id="bounce", move="leap", **{"in": 7}, go=[x + 1.3 * side, floor + 0.7, z - 7.2], flip=spin + 8, body="fold*0.4", arms="fling", r_leg={"aim": [0.1, -0.8, 0.5]}, l_leg={"aim": [-0.2, -0.9, 0.3]}),
                dict(id="lie", move="fall", **{"in": 8}, go=[x + 1.4 * side, floor, z - 8.0], flip=spin, body="square", head={"turn": 24, "follow": 1}, arms="wide low*0.5", legs="hang", hold=44,
                     fx=[{"impact": 0.5}])]
    if end == "launch":
        return [dict(id="launched", move="leap", **{"in": 20}, go=[x, 6.5, z - 1.4], flip=-58, body="arch", head="back", arms="fling", legs="trail", hold=6),
                dict(id="hang", move="drift", **{"in": 26}, go=[x, 6.2, z - 1.8], flip=-150, body="arch*0.5", head="with", arms="limp", legs="hang", hold=4)]
    if end == "slide":
        return [dict(id="skid", move="settle", **{"in": 26}, go=[x, 0, z - 3.4], body=["low", {"lean": 34, "turn": 20}], head="down", arms="guard", r_arm="floor near*0.5", legs="deep_l", hold=8),
                dict(id="glare", move="ease", **{"in": 22}, body="lean_in*0.6", head="glare", arms="guard", legs="fight_l", hold=16, fx=["pant"])]
    if end == "kneel":
        return [dict(id="reel", move="settle", **{"in": 16}, go=[x, 0, z - 1.4], body="sag*1.4", head="bowed", arms="limp", legs="back_r"),
                dict(id="buckle", move="fall", **{"in": 16}, go=[x, 0, z - 1.6], body=["sag", {"lean": 30}], head="bowed", arms="limp", r_arm="gut", legs="kneel_r", hold=34, fx=[{"impact": 0.5}, "pant"])]
    if end == "stand":
        return [dict(id="reel", move="settle", **{"in": 18}, go=[x, 0, z - 1.0], body="lean_back*0.5", head="front", arms="ready", legs="back_r"),
                dict(id="ready", move="ease", **{"in": 24}, body="turn_r*0.6", arms="guard", l_arm="lead", legs="fight_l", hold=14)]
    return [dict(id="reel", move="settle", **{"in": 14}, go=[x + 0.4 * side, 0, z - 1.2], body=["snap_back*0.6", {"turn": round(26 * side)}], head="back*0.4", arms="fling low*0.6", legs="back_r"),
            dict(id="catch", move="ease", **{"in": 13}, go=[x + 0.2 * side, 0, z - 2.2], body=["sag*1.4", {"turn": round(-14 * side)}], head="down", arms="limp", l_arm="gut", legs="back_l"),
            dict(id="hurt", move="ease", **{"in": 20}, go=[x, 0, z - 2.6], body=["sag", {"lean": 22}], head="glare", arms="ready", l_arm="gut", legs="fight_l", hold=24, fx=["pant"])]


START = {"idle": dict(body="square", arms="loose", legs="easy"), "guard": dict(body="turn_r*0.6", arms="guard", l_arm="lead", legs="fight_l"),
         "block": dict(body="hunch*0.6", arms="block", legs="fight_l low")}


def victim(sheet, perf, puppet, end: str = "auto", start: str = "idle", gap: Optional[float] = None) -> tuple[dict[str, Any], float, float]:
    """(clip document, how far ahead of the attacker the victim stands, and how far to its right)."""
    found = blows(sheet, perf)
    if not found:
        raise ReactError("that clip has no hits to react to: put hit on the poses that land (edit: {\"set\": {\"<pose>.hit\": \"r_hand\"}})")
    if end not in ENDS:
        raise ReactError(f"end is one of {', '.join(ENDS)}")
    if start not in START:
        raise ReactError(f"start is one of {', '.join(START)}")
    ahead = [b["at"][2] + 0.45 for b in found]
    first = float(gap) if gap is not None else max(1.2, ahead[0])
    across = max(-0.6, min(0.6, 0.6 * found[0]["at"][0]))
    floor = -(puppet.centre_height - 0.52)
    top = max(b["speed"] for b in found) or 1.0
    poses: list[dict[str, Any]] = []
    f0 = found[0]["frame"]
    into = min(2, f0)
    poses.append(dict(id="before", hold=max(0, f0 - into), **START[start]))
    away = 0.0  # how far back they have been driven
    n = len(found)
    for k, blow in enumerate(found):
        final = k == n - 1
        heavy = min(1.0, (0.35 if not final else 0.8) + 0.4 * blow["speed"] / top * (1 if final else 0.4))
        spot = max(away, (ahead[k] - ahead[0]) * 0.9)
        struck = _struck(blow, heavy, k)
        up = struck.pop("up")
        before = poses[-1]
        here = sum(0 if i == 0 else p.get("in", 0) for i, p in enumerate(poses)) + sum(p.get("hold", 0) + p.get("stop", 0) for p in poses)
        into = max(1, blow["frame"] - here) if k == 0 or blow["frame"] - here <= 4 else 2
        spare = blow["frame"] - here - into
        if k and spare > 0:  # reeling until the next one lands
            r = min(spare, 14)
            side = -1 if k % 2 else 1
            poses.append(dict(id=f"reel{k}", move="settle", **{"in": r}, hold=spare - r, go=[0, 0, round(-(away + 0.35), 3)], body=["sag", {"turn": 12 * side}], head="down*0.6", arms="ready", legs="back_r*0.7"))
        del before
        poses.append(dict(id=f"hit{k + 1}" if n > 1 else "hit", move="snap", **{"in": into}, stop=blow["stop"], hold=0 if not final else 1,
                          go=[0, round(up, 2), round(-spot, 3)], **struck, fx=[{"fx": "shake", "amount": round(0.5 + 0.7 * heavy, 2), "for": max(4, blow["stop"])}]))
        away = spot + (0.5 if not final else 0.8)
    last = found[-1]
    if end == "auto":
        rise = last["way"][1] / max(1e-6, last["speed"])
        end = "down" if abs(rise) > 0.6 or last["speed"] > 90 or n > 2 else "stagger"
    poses += _ending(end, last, 0.0, round(-away, 3), floor)
    doc = dict(style="battleground", poses=poses, fx=[])
    return doc, first, across
