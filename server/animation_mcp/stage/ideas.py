"""Different ways to stage a move, the user's own taste, and whether a clip repeats an earlier one.

Left alone, an AI animates the first version it thinks of: a neutral stance, a turn of the hips, a hand out, back
to the stance. This deals it unlike starting points instead (how it opens, where the power comes from, the
rhythm, how it ends), each already a pose chart that plays, to take further or argue with.
"""

from __future__ import annotations

import json
import math
import random
import re
import time
from pathlib import Path
from typing import Any, Optional

from . import sheet as SH

# ---------------------------------------------------------------- how a clip opens
OPENINGS: dict[str, tuple[str, dict[str, Any]]] = {
    "back turned": ("back turned, as if the fight were over", dict(face=180, body="tall", arms="down", legs="easy", head="down*0.6", hold=12)),
    "kneeling": ("down on one knee, spent", dict(body="sag", arms="limp", r_arm="floor near", legs="kneel_r", head="bowed", hold=14)),
    "arms folded": ("arms folded, unimpressed", dict(body="tall", arms="folded", legs="easy", head="cock_r", hold=12)),
    "prowling": ("low and prowling like a beast", dict(body=["hunch", {"drop": 0.3}], arms="claw low*0.6", legs="fight_l wide", head="glare", hold=8)),
    "falling in": ("already in the air, dropping in", dict(go=[0, 3.4, 0], body="arch*0.6", arms="wings", legs="tuck", hold=0)),
    "reeling": ("knocked back by the last hit, turning it into this one", dict(body="snap_back", arms="fling", legs="back_r", head="back*0.6", hold=3)),
    "side on": ("side on, one hand out, the other hidden behind", dict(body="side_on_r", l_arm="lead", r_arm="behind", legs="fight_l", hold=8)),
    "hands behind": ("hands behind the back, perfectly still", dict(body="tall", arms="behind", legs="stand", head="chin_up", hold=16)),
    "mid-stride": ("caught mid-stride, walking in", dict(body="lean_in*0.5", l_arm="run_b*0.6", r_arm="run_f*0.5", legs="stride_l", hold=2)),
    "head down": ("head bowed, arms hanging, then the eyes come up", dict(body="hunch*0.6", arms="limp", legs="stand", head="bowed", hold=18)),
    "crouched": ("down in a sprinter's crouch", dict(body=["coil", {"lean": 34}], r_arm="floor near*0.5", l_arm="low_back", legs="crouch", head="glare", hold=8)),
    "laughing": ("laughing at them, arms open", dict(body="arch*0.7", arms="open", legs="wide*0.6", head="back*0.7", hold=20, fx=["laugh"])),
    "wide and low": ("sunk in a wide stance, palms down", dict(body="low", arms="low_guard", legs="horse", head="glare", hold=10)),
    "hand on hilt": ("hand across on a hilt, weight back", dict(body=["turn_l", {"drop": 0.25}], r_arm="draw", l_arm="hip", legs="back_r", head="glare", hold=14)),
}

# ---------------------------------------------------------------- where the power comes from (r = right-sided)
BUILDS: dict[str, tuple[str, list[dict[str, Any]]]] = {
    "long coil": ("a slow coil that keeps tightening", [dict(id="coil", move="slow", body=["wind_r*1.2", {"drop": 0.3}], r_arm="cocked", l_arm="reach", legs="fight_l long", head="glare")]),
    "no wind-up": ("none: dead still, then gone", [dict(id="still", move="drift", body="tall", head="front")]),
    "a full spin": ("one whole turn on the ball of the foot", [dict(id="turn", move="ease", face=-200, body="tilt_l*0.5", arms="folded", legs="knee_r"),
                                                             dict(id="round", move="ease", face=-330, body="wind_r*0.6", r_arm="side_load", l_arm="swept", legs="fight_l")]),
    "a leap": ("all their weight from above", [dict(id="sink", move="ease", body="coil", arms="low_back", legs="crouch", head="glare"),
                                                dict(id="up", move="leap", go=[0, 3.8, 1.2], body="arch", arms="overhead", legs="tuck", head="down")]),
    "measuring": ("the free hand reaches out and measures them first", [dict(id="measure", move="ease", body="turn_r*0.6", l_arm="reach", r_arm="chamber", legs="fight_l"),
                                                                           dict(id="load", move="ease", body="wind_r", l_arm="reach far*0.5", r_arm="cocked", legs="fight_l long")]),
    "gathering": ("something gathered between the hands at the hip", [dict(id="gather", move="slow", body=["wind_r*0.8", {"drop": 0.3}], r_arm={"at": [1.3, 2.4, 0.1], "in": "front"},
                                                                         l_arm={"at": [0.5, 2.3, 0.7], "in": "front"}, legs="fight_l wide", head="glare",
                                                                         fx=[{"fx": "shake", "amount": 0.8, "grow": True}])]),
    "a feint": ("a half-strike that stops short", [dict(id="feint", move="strike", body="throw_l*0.5", l_arm="punch near", r_arm="guard", legs="fight_l"),
                                                   dict(id="real", move="ease", body="wind_r*1.1", r_arm="cocked", l_arm="pulled", legs="fight_l")]),
    "a dropped shoulder": ("ducking under something first", [dict(id="duck", move="pop", body="slip_l", arms="guard", legs="fight_l low", head="glare"),
                                                             dict(id="rise", move="ease", body=["wind_r*0.8", {"drop": 0.4}], r_arm="low_back", l_arm="guard", legs="fight_l")]),
    "stored up": ("shaking with it until it cannot be held", [dict(id="hold", move="ease", body="hunch", arms="tense", legs="wide", head="bowed",
                                                                        fx=[{"fx": "shake", "amount": 1.2, "grow": True}])]),
    "backing off": ("a slide backward before coming in", [dict(id="slide", move="settle", go=[0, -1.4], body=["lean_in", {"drop": 0.3}], arms="ready", legs="back_r low")]),
}

# ---------------------------------------------------------------- what lands, by kind of move
HITS: dict[str, dict[str, tuple[str, list[dict[str, Any]]]]] = {
    "punch": {
        "straight through": ("a straight right, all the way through", [dict(id="hit", move="strike", go=[0, 2.2], body=["throw_r*1.1", {"lean": 24}], r_arm="punch_high", l_arm="pulled", legs="lunge_l", hit="r_hand")]),
        "uppercut": ("an uppercut that takes both feet off the floor", [dict(id="hit", move="strike", go=[0, 0.9, 0.8], body=["arch", {"turn": -40}], r_arm="upper", l_arm="low_back", legs="leap_l", head="up", hit="r_hand")]),
        "hook": ("a hook that turns them right round", [dict(id="hit", move="whip", body=["throw_r", {"turn": -75}], r_arm="hook", l_arm="guard", legs="fight_l wide", hit="r_hand")]),
        "hammer": ("both fists brought down", [dict(id="hit", move="slam", go=[0, 0, 1.4], body=["bow*0.6", {"drop": 0.5}], arms="slam", legs="lunge_l", head="down", hit="hands")]),
        "one inch": ("a fist laid on them, then one inch of push", [dict(id="touch", move="ease", body="turn_l*0.6", r_arm="punch near*1.2", l_arm="guard", legs="fight_l"),
                                                                     dict(id="hit", move="snap", body=["throw_r*0.7", {"drop": 0.2}], r_arm="punch far*0.5", l_arm="pulled", legs="lunge_l", hit="r_hand")]),
    },
    "kick": {
        "roundhouse": ("a roundhouse over a planted leg", [dict(id="chamber", move="ease", body="tilt_l*0.8", arms="guard", legs="kick_load_r"),
                                                           dict(id="hit", move="strike", face=-50, body=["tilt_l", {"lean": -12}], r_arm="swept", l_arm="guard", legs="kick_round_r high*0.4", hit="r_foot")]),
        "axe": ("straight up, a pause, and down", [dict(id="lift", move="whip", body="lean_back", arms="wings_low", legs="axe_r"),
                                                   dict(id="hit", move="slam", body=["lean_in", {"drop": 0.4}], arms="low_back", legs="lunge_r", hit="r_foot")]),
        "flying": ("a flying side kick", [dict(id="hit", move="strike", go=[0, 1.8, 2.6], body=["lean_back", {"turn": 50}], r_arm="swept", l_arm="guard", legs={"r": "kick", "l": "tuck"}, hit="r_foot")]),
        "stomp": ("a stomp that cracks the floor", [dict(id="lift", move="ease", body="lean_back*0.5", arms="wings_low", legs="stomp_r", head="down"),
                                                    dict(id="hit", move="slam", body=["hunch", {"drop": 0.5}], arms="tense", legs="horse", head="glare", hit="r_foot")]),
        "spinning": ("a spinning back kick", [dict(id="turn", move="ease", face=-170, body="hunch*0.6", arms="folded", legs="knee_r", head="side_l"),
                                              dict(id="hit", move="strike", face=-190, body=["lean_in*1.2"], arms="wings_low", legs="kick_back_r", head="side_l", hit="r_foot")]),
    },
    "slash": {
        "draw cut": ("drawn and cut in one line", [dict(id="hit", move="strike", go=[0, 2.4], body=["turn_r*1.6", {"lean": 14}], r_arm="backfist", l_arm="swept", legs="lunge_r", hit="item")]),
        "downward": ("a cut from over the head to the floor", [dict(id="raise", move="ease", body="arch", arms="overhead", legs="fight_l"),
                                                               dict(id="hit", move="slam", go=[0, 1.2], body=["bow*0.5", {"drop": 0.5}], arms="slam low*0.4", legs="lunge_l", hit="item")]),
        "rising": ("a cut up from the floor", [dict(id="low", move="ease", body=["wind_r", {"drop": 0.5}], r_arm="low_back", l_arm="draw", legs="fight_l low"),
                                               dict(id="hit", move="whip", go=[0, 0.5, 0.6], body=["arch", {"turn": -50}], r_arm="across_high far", l_arm="swept", legs="leap_l", hit="item")]),
        "pass through": ("past them: the cut is seen only after", [dict(id="hit", move="snap", go=[0, 5.0], body=["lean_in*1.4", {"drop": 0.5, "turn": -40}], r_arm="backfist low*0.4", l_arm="swept", legs="deep_r", hit="item")]),
    },
    "cast": {
        "two palms": ("both palms thrust out", [dict(id="hit", move="snap", body=["lean_in", {"drop": 0.2}], arms="palm", legs="lunge_l", head="glare", hit="hands", fx=["recoil"])]),
        "sky to floor": ("called down from the sky", [dict(id="call", move="slow", body="arch*0.8", r_arm="sky", l_arm="open", legs="wide*0.7", head="up"),
                                                       dict(id="hit", move="slam", body=["hunch", {"drop": 0.4}], r_arm="slam", l_arm="swept", legs="lunge_l", head="down*0.5", hit="r_hand")]),
        "seal and release": ("one hand sign, held, then everything opens", [dict(id="seal", move="pop", body="hunch*0.3", arms="prayer", legs="stand", head="bowed*0.5", fx=[{"fx": "shake", "amount": 0.7, "grow": True}]),
                                                                              dict(id="hit", move="snap", go=[0, 0.6, 0], body="arch", arms="wings", legs="wide", head="back*0.5", hit="body")]),
        "snap of the fingers": ("a lazy snap of the fingers", [dict(id="raise", move="ease", body="tall", r_arm="point near high*0.6", l_arm="behind", legs="easy", head="cock_l"),
                                                                dict(id="hit", move="snap", body="tall", r_arm="point high*0.3", l_arm="behind", legs="easy", head="cock_l", hit="r_hand")]),
        "pulled out of the air": ("something grabbed and crushed", [dict(id="grab", move="strike", body="lean_in*0.6", r_arm="grab high*0.4", l_arm="low_back", legs="fight_l"),
                                                                     dict(id="hit", move="slam", body=["hunch", {"turn": -20}], r_arm="heart", l_arm="tense", legs="fight_l", head="glare", hit="r_hand")]),
    },
    "move": {
        "vanish": ("gone and behind them", [dict(id="crouch", move="pop", body="coil", arms="swept", legs="crouch", head="glare"),
                                             dict(id="there", move="cut", go=[0, 5.5], face=180, body=["low", {"lean": 20}], arms="wings_low", legs="deep_l", head="glare")]),
        "slide": ("a slide on the knees under something", [dict(id="run", move="ease", go=[0, 2.0], body="lean_in*1.2", l_arm="run_f", r_arm="run_b", legs="stride_r"),
                                                            dict(id="slide", move="settle", go=[0, 6.0], body=["lean_back*1.3", {"drop": 0.95}], arms="wings_low", legs="kneel_r")]),
        "somersault": ("over the top", [dict(id="sink", move="ease", body="coil", arms="low_back", legs="crouch"),
                                         dict(id="over", move="leap", go=[0, 3.6, 2.0], flip=200, body="hunch", arms="folded", legs="tuck"),
                                         dict(id="down", move="fall", go=[0, 0, 3.6], flip=360, body=["deep", {"lean": 20}], arms="wings_low", legs="crouch wide", fx=["impact"])]),
        "dash": ("a dash so low the hand trails on the floor", [dict(id="dash", move="snap", go=[0, 4.5], body=["lean_in*1.8", {"drop": 0.7}], r_arm="floor near*0.6", l_arm="swept", legs="deep_l")]),
    },
    "act": {
        "come on": ("one hand out, calling them in", [dict(id="out", move="ease", body="side_on_l*0.6", r_arm="reach", l_arm="behind", legs="easy", head="chin_up"),
                                                       dict(id="curl", move="pop", body="side_on_l*0.6", r_arm="beckon", l_arm="behind", legs="easy", head="cock_r")]),
        "roar": ("a roar from the bottom of the lungs", [dict(id="curl", move="slow", body=["hunch*1.4", {"drop": 0.4}], arms="folded", legs="crouch", head="bowed"),
                                                          dict(id="roar", move="whip", body="arch*1.3", arms="wings_low", legs="wide", head="back", fx=[{"fx": "shake", "amount": 1.4}], hold=40)]),
        "bow": ("a slow, mocking bow", [dict(id="sweep", move="ease", body="tall", r_arm="wide", l_arm="behind", legs="easy"),
                                         dict(id="bow", move="slow", body="bow", r_arm="heart", l_arm="behind", legs="back_r", head="down", hold=20)]),
        "power up": ("something waking up inside", [dict(id="clench", move="slow", body=["hunch", {"drop": 0.35}], arms="tense", legs="wide", head="bowed", fx=[{"fx": "shake", "amount": 1.3, "grow": True}], hold=40),
                                                     dict(id="burst", move="snap", body="arch*1.2", arms="wings_low", legs="wide", head="back*0.8", fx=["impact"], hold=30)]),
        "collapse": ("the strength going out of them", [dict(id="sway", move="float", body="sag*1.4", arms="limp", legs="easy", head="bowed", fx=["stagger"], hold=24),
                                                         dict(id="knee", move="fall", body=["sag", {"lean": 30}], arms="limp", legs="kneel_r", head="bowed", fx=[{"impact": 0.5}], hold=20)]),
    },
}

# ---------------------------------------------------------------- what is left when it is over
ENDINGS: dict[str, tuple[str, list[dict[str, Any]]]] = {
    "hold it": ("the finishing pose, held far too long", [dict(id="held", move="drift", hold=24)]),
    "walk away": ("straightens, turns and is already leaving", [dict(id="rise", move="settle", body="tall", arms="down", legs="stand"),
                                                                    dict(id="leave", move="ease", face=180, body="tall", arms="loose", legs="easy", head="front", hold=16)]),
    "shake it off": ("flicks the hand clean", [dict(id="flick", move="whip", body="turn_r*0.6", r_arm="backfist low*0.8", l_arm="loose", legs="easy"),
                                                dict(id="rest", move="settle", body="tall", arms="down", legs="easy", head="chin_up", hold=14)]),
    "spent": ("doubles over, breathing", [dict(id="spent", move="settle", body="sag*1.6", arms="limp", legs="wide*0.5", head="bowed", fx=["pant"], hold=40)]),
    "arms open": ("opens the arms: who is next?", [dict(id="open", move="pop", body="arch*0.6", arms="open", legs="wide*0.6", head="chin_up", hold=22)]),
    "ready again": ("straight back to dangerous", [dict(id="ready", move="settle", body="turn_r*0.5 lean_in*0.3", r_arm="guard", l_arm="lead", legs="fight_l", hold=12)]),
    "look back": ("looks back over the shoulder", [dict(id="look", move="ease", body="side_on_r*0.7", arms="loose", legs="easy", head="side_l", hold=20)]),
    "sink": ("sinks to a knee, fist on the floor", [dict(id="sink", move="settle", body=["hunch", {"drop": 0.3}], r_arm="floor near*0.4", l_arm="swept", legs="kneel_l", head="down", hold=20)]),
}

# ---------------------------------------------------------------- rhythms: (frames into the build, held there, into the hit, frozen, held after, into the end)
RHYTHMS: dict[str, tuple[str, tuple[int, int, int, int, int, int]]] = {
    "coil and crack": ("slow build, instant hit, long freeze", (34, 10, 2, 10, 12, 34)),
    "dead still": ("nothing, nothing, then it has already happened", (10, 44, 2, 6, 26, 28)),
    "rush": ("no time to see it coming", (8, 2, 3, 4, 6, 18)),
    "heavy": ("every part of it takes effort", (44, 4, 8, 12, 18, 46)),
    "stutter": ("stops where it should not", (12, 16, 3, 5, 10, 12)),
    "wave": ("one movement that never quite stops", (26, 0, 10, 0, 4, 30)),
}

WORDS = {  # what a move is named after, most telling first: a fire punch is a punch
    "slash": r"sword|blade|slash|katana|\bcut|scythe|dagger|iaido|cleave|dismantle|spear",
    "kick": r"kick|\bknee|stomp|sweep|roundhouse|\bheel",
    "punch": r"punch|fist|\bjab|\bcross\b|\bhook|uppercut|smash|barrage|\bm1|combo|black flash|haymaker|hammer|slam",
    "cast": r"beam|blast|cast|spell|magic|domain|energy|fire|\bice|lightning|summon|kameha|laser|\bki\b|aura|technique|ultimate|hollow",
    "act": r"idle|taunt|emote|dance|laugh|\bpose|\bbow\b|intro|roar|power ?up|transform|\bcry|death|\bdie|\bwave|\bsit|cheer|react|\bhit\b|stun|victory",
    "move": r"dash|teleport|dodge|\broll|jump|leap|flip|slide|vanish|step|walk|\brun|sprint",
}


def kind_of(concept: str) -> str:
    low = concept.lower()
    return next((kind for kind, pattern in WORDS.items() if re.search(pattern, low)), "punch")


def _compact(poses: list[dict[str, Any]]) -> str:
    order = ("id", "in", "move", "stop", "hold", "go", "face", "flip", "roll", "body", "head", "arms", "r_arm", "l_arm", "legs", "r_leg", "l_leg", "hit", "fx")
    rows = []
    for p in poses:
        rows.append(json.dumps({k: p[k] for k in order if k in p} | p, separators=(", ", ": ")))
    return "[\n   " + ",\n   ".join(rows) + "]"


def _air_kick(concept: str) -> dict[str, Any]:
    """Keep the order of a compound jump, kick and optional rebound intact."""
    spin = bool(re.search(r"spin|turn|tornado|360|540", concept))
    rebound = bool(re.search(r"back[ -]?flip|cork|gainer", concept))
    bank = 1 if re.search(r"cork|tilt|off.axis|twist", concept) else 0
    left = bool(re.search(r"\bleft\b", concept))
    full = -360 if spin else 0
    poses = []

    def key(name, frames, move="flight", **pose):
        poses.append({"id": name, "in": frames, "move": move, **pose})

    poses.append(dict(id="set", hold=0, body=dict(turn=20, drop=0.22, lean=9), legs="fight_l",
                      r_arm="low_guard", l_arm="lead", head="glare"))
    key("coil", 14, "ease", body=dict(turn=48, lean=35, drop=0.75, right=0.16), r_arm="wings_low", l_arm="reach")
    key("lift", 8, "ease", face=-38 if spin else -12, body=dict(turn=-19, lean=9, drop=0.12),
        r_arm="open", l_arm="raised", head="look_l" if spin else "glare", marks=["Lift"])
    # Draw the arms in to turn, delay the extension, then oppose it with the trailing leg.
    key("turn", 10, go=[0.3, 1.98, 0.72], face=-165 if spin else -16, body=dict(turn=-23, lean=7, tilt=-14),
        r_arm="low_guard", l_arm="open", legs="tuck")
    key("load", 7, go=[0.55, 2.53, 1.22], face=-275 if spin else -14, body=dict(turn=6, lean=-7, tilt=-28),
        head="glare", r_arm={"aim": [0.68, -0.32, 0.6], "reach": 0.64, "in": "chest"}, l_arm="wide",
        r_leg=dict(aim=[0.36, -0.53, 0.86], reach=0.59), l_leg=dict(aim=[-0.24, -1, -0.56], reach=0.83))
    key("kick", 5, go=[0.75, 2.49, 1.61], face=full + 14, body=dict(turn=30, lean=-22, tilt=-39),
        r_arm="wings_low", l_arm="raised", r_leg=dict(aim=[0.22, 0.55, 1], reach=1),
        l_leg=dict(aim=[-0.45, -0.72, -1], reach=0.96), marks=["Kick"])
    key("follow", 6, go=[0.95, 1.98, 2.06], face=full - 43, body=dict(turn=14, lean=-8, tilt=-16),
        r_arm="wide", l_arm="open", r_leg=dict(aim=[-0.12, -0.13, 1], reach=0.95), l_leg="hang")
    key("plant", 10, go=[1.2, 2.8], face=full - 30, body=dict(turn=13, lean=20, drop=0.13),
        r_arm="wide", l_arm="wings_low", legs="wide", marks=["Plant"])
    key("absorb", 7, "ease", body=dict(turn=31, drop=0.83, lean=44, tilt=13), r_arm="wings_low", l_arm="low_back")
    if rebound:
        key("rebound", 9, "ease", face=full, body=dict(lean=-12, turn=-8, tilt=-12 * bank), legs="wide",
            r_arm="raised", l_arm="raised" if not bank else "open", head="up", marks=["Rebound"])
        key("arch", 9, go=[0.78, 2.16, 2.16], flip=-58, roll=-32 * bank, body="arch*0.6",
            r_arm="sky", l_arm="wide", r_leg="tuck", l_leg=dict(aim=[-0.15, -1, -0.2], reach=0.86))
        key("tuck", 8, go=[0.31, 3.02, 1.57], flip=-136, roll=-50 * bank, body="hunch*0.7", head="down",
            r_arm="low_guard", l_arm="low_guard", legs="tuck")
        key("invert", 6, go=[0.06, 2.97, 1.14], flip=-214, roll=-46 * bank, body="hunch*0.45", arms="open",
            r_leg=dict(aim=[0.19, -0.96, 0.32], reach=0.7), l_leg="tuck", marks=["Invert"])
        key("open", 7, go=[-0.13, 2.16, 0.58], flip=-293, roll=-18 * bank, body="lean_in*0.65", arms="wide",
            r_leg=dict(aim=[0.17, -0.47, -1], reach=0.98), l_leg=dict(aim=[-0.15, -0.25, 1], reach=0.96), head="glare")
        key("touch", 9, go=[0, 0], roll=0, flip=-360, body=dict(lean=18, tilt=10, drop=0.18),
            r_arm="wide", l_arm="wings_low", legs="fight_l", marks=["Touch"])
        key("catch", 7, "ease", body=dict(turn=24, lean=52, drop=0.86, tilt=12), r_arm="wings_low",
            l_arm={"at": [-0.85, 0.46, 1.28]}, head="down", marks=["Catch"])
    key("balance", 12, "ease", face=full, body=dict(turn=26, lean=20, drop=0.42), legs="fight_l",
        r_arm="low_back", l_arm="ready", head="glare")
    key("reset", 16, "ease", like="set", face=full, flip=-360 if rebound else 0, go=[0, 0], hold=0)
    if left:
        poses = [SH.mirror_pose(p) for p in poses]
    title = ("Spinning " if spin else "") + "jump kick" + (" into a " + ("corkscrew" if bank else "backflip") if rebound else "")
    return dict(title=title, say="Lift the knee first, open the kick near the apex and land into bent legs. Use style exact for the marked timing.", poses=poses)


def deal(concept: str, count: int = 3, seed: Optional[int] = None, avoid: tuple[str, ...] = (), puppet=None) -> list[dict[str, Any]]:
    """Unlike ways to stage a move, each with a pose chart that plays."""
    rng = random.Random(f"{concept}|{seed if seed is not None else time.time()}")
    kind = kind_of(concept)
    pools = {name: rng.sample(list(table), len(table)) for name, table in
             (("open", OPENINGS), ("build", BUILDS), ("hit", HITS[kind]), ("end", ENDINGS), ("beat", RHYTHMS))}
    pools["open"].sort(key=lambda n: n in avoid)
    if kind != "slash":
        pools["open"] = [n for n in pools["open"] if n != "hand on hilt"]
    out: list[dict[str, Any]] = []
    if count > 0 and kind == "kick" and re.search(r"jump|flying|aerial|tornado|back[ -]?flip|cork|gainer", concept.lower()):
        out.append(_air_kick(concept.lower()))
    tries = 0
    while len(out) < count and tries < 40:
        k = len(out) + tries
        tries += 1
        op, bu, hi, en, be = (pools[n][k % len(pools[n])] for n in ("open", "build", "hit", "end", "beat"))
        into, held, strike, stop, after, home = RHYTHMS[be][1]
        poses: list[dict[str, Any]] = [dict(id="start", **json.loads(json.dumps(OPENINGS[op][1])))]
        falling = bool(poses[0].get("go"))  # it opens in the air, and lands on whatever comes next
        if kind not in ("act",):
            built = json.loads(json.dumps(BUILDS[bu][1]))
            for j, p in enumerate(built):
                p["in"] = max(4, round(into / len(built)))
                p["hold"] = held if j == len(built) - 1 else 0
                poses.append(p)
        struck = json.loads(json.dumps(HITS[kind][hi][1]))
        for j, p in enumerate(struck):
            final = j == len(struck) - 1
            if p.get("hit"):
                p["in"], p["stop"], p["hold"] = max(2, strike), stop, after
            elif "hold" not in p:
                p["in"] = max(6, into // 2) if not final else max(4, strike * 2)
                p["hold"] = 4 if not final else after
            if p.get("move") == "cut":
                p.pop("in", None)
            poses.append(p)
        if falling and "go" not in poses[1]:
            poses[1]["jump"] = 0
        at, up = [0, 0, 0], 0
        for p in poses:
            if "go" in p:
                at = p["go"] if len(p["go"]) == 3 else [p["go"][0], 0, p["go"][1]]
                up = at[1]
            up = p.get("jump", up)
        if up > 0.3:  # left in the air: down before anything else
            poses.append(dict(id="land", move="fall", go=[at[0], 0, round(at[2] + 0.4, 2)], body="low lean_in*0.5", arms="wings_low", legs="crouch", hold=6, fx=[{"impact": 0.7}]) | {"in": 11})
        ended = json.loads(json.dumps(ENDINGS[en][1]))
        turned = next((p["face"] for p in reversed(poses) if "face" in p), 0)
        for j, p in enumerate(ended):
            p["in"] = home if j == 0 else 22
            if "face" in p:  # counted on from however far it has spun already
                p["face"] += 360 * round(turned / 360)
            elif j == 0 and kind != "move" and turned % 360:  # it comes the rest of the way round
                p["face"] = 360 * (math.floor(turned / 360) if turned < 0 else math.ceil(turned / 360))
            poses.append(p)
        seen: set[str] = set()
        for p in poses:  # names used once each
            base, n = p["id"], 2
            while p["id"] in seen:
                p["id"] = f"{base}{n}"
                n += 1
            seen.add(p["id"])
        if poses[0].get("face") == 180:  # the opening's turn is undone as the move begins
            for p in poses[1:]:
                if "face" in p:
                    p["face"] += 360 if p["face"] < 0 else 0
                else:
                    p["face"] = 360
                    break
        if puppet is not None:
            try:
                SH.read(dict(name="idea", poses=poses), puppet)
            except (SH.SheetError, ValueError):
                continue
        said = [f"opens {OPENINGS[op][0]}", *([f"the power: {BUILDS[bu][0]}"] if kind != "act" else []), HITS[kind][hi][0],
                f"rhythm: {RHYTHMS[be][0]}", f"ends: {ENDINGS[en][0]}"]
        out.append(dict(title=f"{hi} / {op} / {be}", say="; ".join(said), poses=poses))
    return out


def text(concept: str, dealt: list[dict[str, Any]], taste: list[str], recent: list[str]) -> str:
    lines = [f"{len(dealt)} unlike ways to stage '{concept}'. Each chart plays as it is: pass its poses to animate, then make it this character's "
             "(other words, other frames, effects). Or take the opening of one and the rhythm of another. If it is a move people know, "
             "its real key poses in order come first."]
    if recent:
        lines.append(f"recent clips opened on: {', '.join(recent)}. These do not.")
    for n, idea in enumerate(dealt, 1):
        lines += [f"\n{n}. {idea['title']}", f"   {idea['say']}", "   " + _compact(idea["poses"])]
    if taste:
        lines += ["\nThe user's taste (house_style):", *[f"  - {t}" for t in taste]]
    return "\n".join(lines)


# ---------------------------------------------------------------- does it repeat an earlier clip?
def opening_of(doc: dict[str, Any]) -> str:
    try:
        p = SH.expand(list(doc.get("poses") or []))[0]
    except (SH.SheetError, IndexError, TypeError):
        return ""
    p = {SH.SYNONYMS.get(k, k): v for k, v in p.items()}
    bits = []
    for key in ("legs", "arms", "r_arm", "l_arm", "body"):
        v = p.get(key)
        v = v[0] if isinstance(v, list) and v and isinstance(v[0], str) else v
        if isinstance(v, str):
            bits.append(v.split("*")[0].split()[0])
    return " ".join(bits)


def rhythm_of(doc: dict[str, Any]) -> list[str]:
    try:
        poses = SH.expand(list(doc.get("poses") or []))
    except (SH.SheetError, TypeError):
        return []
    return [str(p.get("move", "ease")) for p in poses[1:]]


def repeats(doc: dict[str, Any], earlier: list[tuple[str, dict[str, Any]]]) -> list[str]:
    """Notes where a clip opens or moves like ones made before it."""
    out = []
    mine = opening_of(doc)
    same = [name for name, d in earlier if mine and opening_of(d) == mine]
    if len(same) >= 2:
        out.append(f"it opens on '{mine}', like {', '.join(same[:4])}. Open on something else (the end of the last move, back turned, mid-stride, kneeling) so they do not look alike.")
    beat = rhythm_of(doc)
    if len(beat) >= 3:
        for name, d in earlier:
            other = rhythm_of(d)
            if other == beat:
                out.append(f"its moves run {' > '.join(beat)}, the same as '{name}'; change where it waits and where it snaps.")
                break
    return out


# ---------------------------------------------------------------- the user's taste, kept between sessions and clients
def _house_file() -> Path:
    from ..sessions import state_dir

    return state_dir().parent / "house_style.json"


def house() -> dict[str, Any]:
    """{"notes": [rules], "poses": {name: pose}}: what the user has said they like, and the poses kept for reuse."""
    from ..paths import resource_dir

    for path in (_house_file(), resource_dir("assets") / "house_style.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return dict(notes=[str(n) for n in data.get("notes", []) if str(n).strip()],
                        poses={str(k): v for k, v in (data.get("poses") or {}).items() if isinstance(v, dict)})
        except (OSError, ValueError, AttributeError):
            continue
    return dict(notes=[], poses={})


def taste() -> list[str]:
    return house()["notes"]


def set_house(data: dict[str, Any]) -> None:
    from ..sessions import atomic_json

    atomic_json(_house_file(), data)
