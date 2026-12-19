"""The pose vocabulary: parts of a pose by name, freely combined.

An AI reads and writes poses in words far better than in joint angles. Each word is one part of a pose
(an arm, a stance, what the torso does, where the head looks), made to look right on block limbs; a pose is
any combination, so the vocabulary multiplies instead of listing finished poses that make every clip look
alike. Any word takes an amount ("wind_r*1.3", "guard*0.5") and several add up ("wind_r low", "guard high").
Numbers go over words: ["wind_r", {"lean": 30}].

Arm and leg vectors here are [out, up, forward]: out is away from the body's middle, so one entry
serves both sides.
"""

from __future__ import annotations

import difflib
import re
from typing import Any, Optional

# ---------------------------------------------------------------- arms
# in: "front" aims in the direction the character faces whatever its chest does (strikes, reaching at
# someone); "chest" turns with the torso (hanging, wound up). reach 1 = the arm's natural length; below
# it the fist draws back toward the shoulder, above it reaches. loose: how much it drags behind the body.
ARMS: dict[str, dict[str, Any]] = {
    # at ease
    "down": dict(aim=(0.10, -1.0, 0.05), reach=1.0, loose=1.0, say="hanging at the side"),
    "loose": dict(aim=(0.24, -0.92, 0.24), reach=0.96, loose=1.0, say="hanging a little out and forward"),
    "ready": dict(aim=(0.34, -0.74, 0.58), reach=0.9, loose=0.7, say="low and open in front, about to move"),
    "tense": dict(aim=(0.42, -0.88, -0.12), reach=0.86, loose=0.3, say="fists out from the hips, clenched"),
    # guards
    "guard": dict(aim=(-0.16, 0.36, 0.92), reach=0.74, at="front", loose=0.45, say="fist up by the chin"),
    "lead": dict(aim=(-0.04, 0.22, 1.0), reach=1.0, at="front", loose=0.45, say="the front hand of a guard, held out"),
    "block": dict(aim=(-0.46, 0.82, 0.55), reach=0.86, at="front", loose=0.2, say="forearm across the face"),
    "low_guard": dict(aim=(0.02, -0.42, 0.9), reach=0.84, at="front", loose=0.5, say="fist low in front of the belt"),
    # winding up
    "cocked": dict(aim=(0.62, 0.14, -0.78), reach=1.0, loose=0.3, say="drawn back behind the shoulder for a big punch"),
    "cocked_high": dict(aim=(0.42, 0.72, -0.62), reach=1.0, loose=0.3, say="drawn back over the shoulder, to throw or chop"),
    "chamber": dict(aim=(0.06, -0.02, 1.0), reach=0.2, loose=0.15, shift=(-0.1, -0.5, 0.0), say="fist at the ribs pointing forward, elbow behind"),
    "hip": dict(aim=(0.1, -0.2, 1.0), reach=0.3, loose=0.2, shift=(-0.12, -1.05, 0.0), say="fist at the hip pointing forward, elbow behind"),
    "low_back": dict(aim=(0.26, -0.8, -0.6), reach=1.0, loose=0.5, say="low behind the hip, for an uppercut or a throw"),
    "swept": dict(aim=(0.3, -0.4, -0.95), reach=1.0, loose=0.6, say="swept straight back, a runner's or a ninja's"),
    "pulled": dict(aim=(0.3, -0.3, -0.7), reach=0.8, loose=0.3, say="yanked back as the other hand strikes"),
    "overhead": dict(aim=(0.12, 0.94, -0.4), reach=1.04, loose=0.3, say="raised over and behind the head, to slam"),
    "side_load": dict(aim=(0.98, 0.12, -0.28), reach=1.0, loose=0.3, say="straight out to its own side, to swing in"),
    # strikes
    "punch": dict(aim=(-0.12, 0.05, 1.0), reach=1.28, at="front", loose=0.0, say="driven straight ahead"),
    "punch_high": dict(aim=(-0.1, 0.36, 0.95), reach=1.28, at="front", loose=0.0, say="driven at a head"),
    "punch_low": dict(aim=(-0.1, -0.48, 0.92), reach=1.26, at="front", loose=0.0, say="driven at the gut"),
    "hook": dict(aim=(-0.66, 0.1, 0.78), reach=1.12, at="front", loose=0.0, say="swung round across the front"),
    "upper": dict(aim=(-0.1, 0.94, 0.46), reach=1.2, at="front", loose=0.0, say="driven up under a chin"),
    "slam": dict(aim=(-0.08, -0.66, 0.82), reach=1.24, at="front", loose=0.0, say="brought down in front"),
    "floor": dict(aim=(0.05, -0.97, 0.5), reach=1.3, at="front", loose=0.0, say="driven into the floor in front"),
    "backfist": dict(aim=(0.94, 0.12, 0.4), reach=1.16, at="front", loose=0.0, say="swung out to its own side"),
    "palm": dict(aim=(-0.04, 0.12, 1.0), reach=1.16, at="front", loose=0.15, say="open palm thrust ahead, a blast"),
    "elbow": dict(aim=(-0.5, 0.3, 0.9), reach=0.36, at="front", loose=0.0, say="an elbow thrown across"),
    # reaching and showing
    "reach": dict(aim=(0.06, 0.1, 1.0), reach=1.14, at="front", loose=0.4, say="reaching ahead"),
    "grab": dict(aim=(-0.22, 0.12, 1.0), reach=1.1, at="front", loose=0.2, say="hand closing on something ahead"),
    "point": dict(aim=(-0.02, 0.16, 1.0), reach=1.1, at="front", loose=0.15, say="pointing ahead"),
    "beckon": dict(aim=(0.1, 0.1, 0.95), reach=0.7, at="front", loose=0.4, say="held out, calling someone in"),
    "claw": dict(aim=(0.28, 0.4, 0.95), reach=1.02, at="front", loose=0.3, say="raised ahead like a claw"),
    "sky": dict(aim=(0.06, 1.0, 0.08), reach=1.14, loose=0.2, say="straight up"),
    "raised": dict(aim=(0.5, 0.85, 0.15), reach=1.06, loose=0.4, say="up and out, cheering or summoning"),
    "wide": dict(aim=(1.0, 0.02, 0.06), reach=1.06, loose=0.4, say="straight out to the side"),
    "open": dict(aim=(0.85, -0.3, 0.45), reach=1.04, loose=0.5, say="spread low and open, come at me"),
    "wings": dict(aim=(0.9, 0.42, -0.4), reach=1.06, loose=0.5, say="out, up and back like wings"),
    "wings_low": dict(aim=(0.82, -0.62, -0.4), reach=1.0, loose=0.6, say="out, down and back"),
    # across and onto the body
    "across": dict(aim=(-0.95, -0.1, 0.36), reach=1.0, loose=0.3, say="across the chest"),
    "across_high": dict(aim=(-0.74, 0.5, 0.5), reach=1.0, loose=0.3, say="over to the far shoulder, for a backhand"),
    "draw": dict(aim=(-0.72, -0.62, 0.42), reach=0.95, loose=0.2, say="across to the far hip, hand on a hilt"),
    "folded": dict(aim=(-0.98, -0.16, 0.22), reach=0.92, loose=0.2, say="folded over the chest"),
    "akimbo": dict(aim=(-0.72, -0.7, 0.16), reach=0.94, loose=0.2, shift=(0.72, -0.28, -0.1), say="hand on the hip, elbow out"),
    "prayer": dict(point=(0.3, 0.0, 1.16), reach=1.0, loose=0.15, say="hands together in front of the chest"),
    "seal": dict(point=(0.2, 0.42, 1.05), reach=1.0, loose=0.1, say="one hand sign in front of the face"),
    "heart": dict(point=(-0.1, -0.35, 0.85), reach=1.0, loose=0.2, say="hand to the chest"),
    "face": dict(point=(0.12, 1.02, 0.86), reach=1.0, loose=0.1, say="hand over the face"),
    "chin": dict(point=(0.25, 0.5, 0.85), reach=1.0, loose=0.2, say="hand to the chin, thinking"),
    "gut": dict(point=(0.1, -1.05, 0.72), reach=1.0, loose=0.3, say="clutching the stomach"),
    "ball": dict(point=(0.5, -0.45, 1.35), reach=1.0, loose=0.15, say="cupped round something in front"),
    "behind": dict(aim=(-0.62, -0.78, -0.12), reach=0.96, loose=0.2, shift=(0.1, -0.1, -0.72), say="behind the back"),
    # carried by the motion
    "run_f": dict(aim=(-0.05, -0.5, 0.9), reach=0.8, loose=0.3, say="a running arm, forward"),
    "run_b": dict(aim=(0.16, -0.55, -0.82), reach=0.84, loose=0.3, say="a running arm, back"),
    "fling": dict(aim=(0.72, 0.5, 0.62), reach=1.05, loose=1.0, say="thrown loose by a hit"),
    "limp": dict(aim=(0.12, -0.98, 0.3), reach=1.02, loose=1.0, say="dead weight"),
}
ARM_MODS = {  # nudge the word before them
    "high": dict(up=0.4), "low": dict(up=-0.4), "out": dict(out=0.4), "in": dict(out=-0.4), "ahead": dict(forward=0.4),
    "back": dict(forward=-0.4), "far": dict(reach=0.2), "near": dict(reach=-0.3), "stiff": dict(loose=-0.5),
    "floppy": dict(loose=0.6),
}

# ---------------------------------------------------------------- body (the torso over the feet)
# turn + right, lean + forward, tilt + right, drop = lower than the stance's own height.
BODY: dict[str, dict[str, Any]] = {
    "square": dict(say="facing straight ahead, upright"),
    "tall": dict(lean=-5, drop=-0.02, say="chest up, proud"),
    "wind_r": dict(turn=56, lean=-3, tilt=5, forward=-0.22, drop=0.12, say="wound up for a right-side strike"),
    "throw_r": dict(turn=-54, lean=20, tilt=-3, forward=0.36, drop=0.06, say="right side thrown forward, a right strike landing"),
    "side_on_r": dict(turn=72, lean=2, say="right shoulder back, side on (a fencer's stance)"),
    "turn_r": dict(turn=32, say="chest turned to the right"),
    "tilt_r": dict(tilt=16, right=0.12, say="tipped to the right, weight on that leg"),
    "slip_r": dict(tilt=24, right=0.5, lean=10, drop=0.3, say="ducked out to the right"),
    "lean_in": dict(lean=18, forward=0.22, say="leaning in"),
    "lean_back": dict(lean=-18, forward=-0.18, say="leaning away"),
    "arch": dict(lean=-26, forward=0.2, drop=0.05, say="chest thrown out, back arched"),
    "hunch": dict(lean=24, drop=0.14, say="hunched, menacing or tired"),
    "bow": dict(lean=48, forward=-0.15, say="bowed"),
    "low": dict(drop=0.45, lean=8, say="crouched"),
    "deep": dict(drop=0.85, lean=16, say="right down low"),
    "dive": dict(lean=76, forward=0.5, say="flat out, diving"),
    "fold": dict(lean=46, forward=-0.42, drop=0.2, say="folded over a hit to the gut"),
    "snap_back": dict(lean=-30, forward=-0.36, say="knocked back by a hit to the head"),
    "sag": dict(lean=14, drop=0.22, tilt=5, say="sagging, spent"),
    "coil": dict(lean=20, drop=0.5, turn=24, say="gathered low, about to spring"),
}

# ---------------------------------------------------------------- legs
# A foot on the floor is (out, forward) with toe degrees out; a leg off it is aimed like an arm.
STANCES: dict[str, dict[str, Any]] = {  # r and l as written; *_l mirrors *_r
    "stand": dict(r=dict(at=(0.5, 0.0), toe=5), l=dict(at=(0.5, 0.0), toe=5), say="feet under the hips"),
    "easy": dict(r=dict(at=(0.56, -0.16), toe=16), l=dict(at=(0.5, 0.16), toe=4), say="weight on one leg"),
    "fight_r": dict(r=dict(at=(0.46, 0.5), toe=2), l=dict(at=(0.6, -0.52), toe=36), say="fighting stance, right foot ahead"),
    "stride_r": dict(r=dict(at=(0.46, 0.8), toe=0), l=dict(at=(0.5, -0.6), toe=24), say="mid-step, right foot ahead"),
    "lunge_r": dict(r=dict(at=(0.42, 1.0), toe=0), l=dict(at=(0.56, -0.72), toe=44), drop=0.04, say="driving lunge, right foot ahead"),
    "deep_r": dict(r=dict(at=(0.42, 1.3), toe=0), l=dict(at=(0.6, -1.08), toe=48), drop=0.2, say="full-stretch lunge, right foot ahead"),
    "wide": dict(r=dict(at=(1.0, 0.0), toe=26), l=dict(at=(1.0, 0.0), toe=26), say="feet apart, powerful"),
    "horse": dict(r=dict(at=(1.3, 0.0), toe=36), l=dict(at=(1.3, 0.0), toe=36), drop=0.22, say="wide and sunk, knees out"),
    "crouch": dict(r=dict(at=(0.68, -0.28), toe=22), l=dict(at=(0.66, 0.3), toe=12), drop=0.62, say="crouched, ready to spring"),
    "kneel_r": dict(r=dict(aim=(0.06, -0.62, -0.95), reach=0.8, at_floor=True), l=dict(at=(0.5, 0.62), toe=4), drop=0.86,
                    say="right knee down"),
    "cross_r": dict(r=dict(at=(-0.28, 0.42), toe=-8), l=dict(at=(0.4, -0.18), toe=20), say="right foot crossed in front"),
    "back_r": dict(r=dict(at=(0.56, -0.9), toe=40), l=dict(at=(0.5, 0.2), toe=4), say="right foot slid back"),
    "tiptoe": dict(r=dict(at=(0.46, 0.0), toe=0), l=dict(at=(0.46, 0.0), toe=0), drop=-0.16, say="up on the toes"),
    # one leg up
    "knee_r": dict(r=dict(aim=(0.04, -0.2, 1.0), reach=0.56), l=dict(at=(0.3, 0.0), toe=16), say="right knee raised"),
    "kick_r": dict(r=dict(aim=(-0.08, 0.06, 1.0), reach=1.1), l=dict(at=(0.26, -0.1), toe=40), say="right leg kicked straight ahead"),
    "kick_high_r": dict(r=dict(aim=(-0.06, 0.72, 0.8), reach=1.1), l=dict(at=(0.22, -0.1), toe=40), say="right kick at head height"),
    "kick_low_r": dict(r=dict(aim=(-0.1, -0.66, 0.85), reach=1.06), l=dict(at=(0.36, -0.1), toe=30), say="right kick at the shins, a sweep"),
    "kick_load_r": dict(r=dict(aim=(0.9, -0.22, -0.2), reach=0.8), l=dict(at=(0.3, 0.0), toe=30), say="right leg out to the side, loaded to swing round"),
    "kick_round_r": dict(r=dict(aim=(-0.5, 0.3, 0.9), reach=1.12), l=dict(at=(0.2, 0.0), toe=70), say="right roundhouse landing"),
    "kick_side_r": dict(r=dict(aim=(0.98, 0.1, 0.1), reach=1.1), l=dict(at=(0.24, 0.0), toe=20), say="right leg thrust out to the side"),
    "kick_back_r": dict(r=dict(aim=(0.04, 0.1, -1.0), reach=1.1), l=dict(at=(0.3, 0.1), toe=10), say="right leg kicked out behind"),
    "axe_r": dict(r=dict(aim=(0.04, 0.95, 0.5), reach=1.08), l=dict(at=(0.26, -0.1), toe=20), say="right leg straight up, to drop"),
    "stomp_r": dict(r=dict(aim=(0.1, 0.08, 0.95), reach=0.62), l=dict(at=(0.36, -0.06), toe=20), say="right knee high, to stomp"),
    # off the floor (use with go: up)
    "hang": dict(r=dict(aim=(0.1, -1.0, -0.12), reach=1.0), l=dict(aim=(0.08, -0.98, 0.16), reach=0.96), say="hanging in the air"),
    "tuck": dict(r=dict(aim=(0.12, -0.5, 0.86), reach=0.56), l=dict(aim=(0.12, -0.42, 0.9), reach=0.52), say="knees up, tucked"),
    "trail": dict(r=dict(aim=(0.1, -0.6, -0.8), reach=1.0), l=dict(aim=(0.1, -0.74, -0.66), reach=0.96), say="legs streaming behind"),
    "leap_r": dict(r=dict(aim=(0.06, -0.36, 0.94), reach=0.8), l=dict(aim=(0.1, -0.6, -0.8), reach=1.02), say="mid-leap, right knee ahead"),
    "split_r": dict(r=dict(aim=(0.06, -0.12, 1.0), reach=1.08), l=dict(aim=(0.06, -0.12, -1.0), reach=1.08), say="full split in the air"),
    "run_r": dict(r=dict(aim=(0.04, -0.66, 0.76), reach=0.84), l=dict(aim=(0.04, -0.8, -0.64), reach=0.98), say="running stride, right knee ahead"),
    "sit": dict(r=dict(aim=(0.1, -0.16, 1.0), reach=0.92), l=dict(aim=(0.1, -0.16, 1.0), reach=0.92), say="legs out in front, seated"),
    "lotus": dict(r=dict(aim=(-0.4, -0.3, 0.8), reach=0.6), l=dict(aim=(-0.4, -0.3, 0.8), reach=0.6), say="cross-legged"),
}
LEG1: dict[str, dict[str, Any]] = {  # one leg's own words, for r_leg / l_leg
    "stand": dict(at=(0.5, 0.0), toe=5), "ahead": dict(at=(0.45, 0.7), toe=2), "behind": dict(at=(0.55, -0.8), toe=36),
    "out": dict(at=(1.0, 0.0), toe=24),
    "knee": dict(aim=(0.04, -0.2, 1.0), reach=0.56), "kick": dict(aim=(-0.08, 0.06, 1.0), reach=1.1),
    "kick_high": dict(aim=(-0.06, 0.72, 0.8), reach=1.1), "kick_low": dict(aim=(-0.1, -0.66, 0.85), reach=1.06),
    "kick_load": dict(aim=(0.9, -0.22, -0.2), reach=0.8), "kick_round": dict(aim=(-0.5, 0.3, 0.9), reach=1.12),
    "kick_side": dict(aim=(0.98, 0.1, 0.1), reach=1.1), "kick_back": dict(aim=(0.04, 0.1, -1.0), reach=1.1),
    "axe": dict(aim=(0.04, 0.95, 0.5), reach=1.08), "stomp": dict(aim=(0.1, 0.08, 0.95), reach=0.62),
    "hang": dict(aim=(0.1, -1.0, -0.12), reach=1.0), "tuck": dict(aim=(0.12, -0.46, 0.88), reach=0.54),
    "trail": dict(aim=(0.1, -0.66, -0.74), reach=0.98),
}
LEG_MODS = {"wide": dict(out=0.3), "narrow": dict(out=-0.2), "long": dict(forward=1.25), "short": dict(forward=0.6),
            "low": dict(drop=0.35), "deep": dict(drop=0.7), "high": dict(up=0.35)}

# ---------------------------------------------------------------- head (over looking ahead)
HEAD: dict[str, dict[str, Any]] = {
    "front": dict(say="eyes ahead whatever the body does (the default)"),
    "with": dict(follow=1.0, say="carried by the torso"),
    "down": dict(nod=28, say="looking down"), "bowed": dict(nod=44, say="chin on the chest"),
    "up": dict(nod=-28, say="looking up"), "back": dict(nod=-42, say="thrown back, roaring or hit"),
    "look_r": dict(turn=48, say="looking to the right"), "side_r": dict(turn=72, say="looking right over the shoulder"),
    "cock_r": dict(tilt=16, say="tilted to the right, curious or mocking"),
    "chin_up": dict(nod=-12, say="chin up, arrogant"), "glare": dict(nod=12, say="head low, glaring up from under"),
}


# Words whose two arms lie across each other: how far the left one moves [up, forward] when both are told at once.
CROSSED = {"across": (0.3, 0.34), "folded": (0.3, 0.3), "across_high": (0.2, 0.4), "block": (0.0, 0.0), "draw": (0.34, 0.2), "heart": (0.3, 0.3),
           "gut": (0.3, 0.2), "face": (0.15, 0.3)}


class WordError(ValueError):
    pass


def _tokens(text: str) -> list[tuple[str, float]]:
    out = []
    for raw in re.split(r"[\s,+]+", text.strip().lower()):
        if not raw:
            continue
        word, _, amount = raw.partition("*")
        try:
            out.append((word.replace("-", "_"), float(amount) if amount else 1.0))
        except ValueError:
            raise WordError(f"'{raw}': the amount after * is a number, e.g. {word}*1.3") from None
    return out


def _unknown(kind: str, word: str, known) -> WordError:
    near = difflib.get_close_matches(word, list(known), n=4, cutoff=0.5)
    hint = f" Closest: {', '.join(near)}." if near else ""
    return WordError(f"no {kind} word '{word}'.{hint} vocabulary('{kind}') lists them all.")


def _sided(table: dict, word: str) -> Optional[tuple[str, float]]:
    """(entry, +1 or -1) for a word whose right-hand version is the one written down."""
    if word in table:
        return word, 1.0
    if word.endswith("_l") and word[:-2] + "_r" in table:
        return word[:-2] + "_r", -1.0
    return None


# ---------------------------------------------------------------- reading a control
def arm_words(text: str) -> dict[str, Any]:
    """An arm's words as one entry: {aim|point: [out, up, forward], reach, in, loose, say}."""
    tokens = _tokens(text)
    if not tokens:
        raise WordError("empty arm word")
    bases = [(w, a) for w, a in tokens if w in ARMS]
    mods = [(w, a) for w, a in tokens if w in ARM_MODS and w not in ARMS]
    for w, _ in tokens:
        if w not in ARMS and w not in ARM_MODS:
            raise _unknown("arms", w, [*ARMS, *ARM_MODS])
    if not bases:
        raise WordError(f"'{text}' only adjusts: start with an arm word, e.g. 'punch {tokens[0][0]}'")
    down = ARMS["down"]
    first = dict(ARMS[bases[0][0]])
    entry = dict(first)
    if len(bases) == 1 and bases[0][1] != 1.0 and "aim" in entry:
        # part of the way there from hanging, or past it
        a = bases[0][1]
        entry["aim"] = tuple(d + (v - d) * a for d, v in zip(down["aim"], entry["aim"]))
        entry["reach"] = down["reach"] + (entry["reach"] - down["reach"]) * a
        if "shift" in entry:
            entry["shift"] = tuple(v * min(1.2, a) for v in entry["shift"])
    elif len(bases) > 1:
        total = sum(abs(a) for _, a in bases) or 1.0
        aims = [(ARMS[w].get("aim"), a) for w, a in bases]
        if all(v for v, _ in aims):
            entry["aim"] = tuple(sum(v[i] * a for v, a in aims) / total for i in range(3))
            entry["reach"] = sum(ARMS[w]["reach"] * a for w, a in bases) / total
        shifts = [(ARMS[w].get("shift", (0.0, 0.0, 0.0)), a) for w, a in bases]
        if any(any(v) for v, _ in shifts):
            entry["shift"] = tuple(sum(v[i] * a for v, a in shifts) / total for i in range(3))
    key = "aim" if "aim" in entry else "point"
    v = list(entry[key])
    for w, a in mods:
        m = ARM_MODS[w]
        v[0] += m.get("out", 0.0) * a
        v[1] += m.get("up", 0.0) * a
        v[2] += m.get("forward", 0.0) * a
        entry["reach"] = max(0.1, entry["reach"] + m.get("reach", 0.0) * a)
        entry["loose"] = min(1.0, max(0.0, entry.get("loose", 0.4) + m.get("loose", 0.0) * a))
    entry[key] = tuple(v)
    entry["reach"] = min(1.6, max(0.12, entry["reach"]))  # "chamber*2" is as far back as an arm goes
    entry["in"] = entry.pop("at", "chest")
    entry.pop("say", None)
    return entry


def body_words(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for w, a in _tokens(text):
        found = _sided(BODY, w)
        if found is None:
            raise _unknown("body", w, [*BODY, *(k[:-2] + "_l" for k in BODY if k.endswith("_r"))])
        name, side = found
        for k, v in BODY[name].items():
            if k == "say":
                continue
            if side < 0 and k in ("turn", "tilt", "right"):
                v = -v
            out[k] = out.get(k, 0.0) + v * a
    return out


def head_words(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for w, a in _tokens(text):
        found = _sided(HEAD, w)
        if found is None:
            raise _unknown("head", w, [*HEAD, *(k[:-2] + "_l" for k in HEAD if k.endswith("_r"))])
        name, side = found
        for k, v in HEAD[name].items():
            if k == "say":
                continue
            if side < 0 and k in ("turn", "tilt"):
                v = -v
            out[k] = out.get(k, 0.0) + v * a
    return out


def leg_words(text: str) -> tuple[dict[str, dict[str, Any]], float]:
    """A stance's words: ({"r": foot, "l": foot}, extra drop of the body)."""
    tokens = _tokens(text)
    base = None
    drop = 0.0
    for w, a in tokens:
        found = _sided(STANCES, w)
        if found and base is None:
            name, side = found
            entry = STANCES[name]
            base = {s: dict(entry[s if side > 0 else ("l" if s == "r" else "r")]) for s in ("r", "l")}
            drop += entry.get("drop", 0.0)
            if a != 1.0:
                for foot in base.values():
                    key = "at" if "at" in foot else "aim"
                    still = (0.5, 0.0) if key == "at" else (0.1, -1.0, 0.0)
                    foot[key] = tuple(s + (v - s) * a for s, v in zip(still, foot[key]))
                drop *= a
        elif w in LEG_MODS:
            m = LEG_MODS[w]
            if base is None:
                raise WordError(f"'{text}': start with a stance, e.g. 'fight_l {w}'")
            drop += m.get("drop", 0.0) * a
            for foot in base.values():
                if "at" in foot:
                    o, f = foot["at"]
                    foot["at"] = (o + m.get("out", 0.0) * a, f * (1 + (m.get("forward", 1.0) - 1) * a))
                elif "up" in m:
                    foot["aim"] = (foot["aim"][0], foot["aim"][1] + m["up"] * a, foot["aim"][2])
        elif found:
            raise WordError(f"'{text}' names two stances; pick one (a second word can be {', '.join(LEG_MODS)})")
        else:
            raise _unknown("legs", w, [*STANCES, *(k[:-2] + "_l" for k in STANCES if k.endswith("_r")), *LEG_MODS])
    if base is None:
        raise WordError("empty stance")
    return base, drop


def leg1_words(text: str) -> dict[str, Any]:
    tokens = _tokens(text)
    base = None
    for w, a in tokens:
        if w in LEG1 and base is None:
            base = dict(LEG1[w])
            if a != 1.0 and "aim" in base:
                base["reach"] = base.get("reach", 1.0) * a
        elif w in LEG_MODS and base is not None:
            m = LEG_MODS[w]
            if "at" in base:
                o, f = base["at"]
                base["at"] = (o + m.get("out", 0.0) * a, f * (1 + (m.get("forward", 1.0) - 1) * a))
            elif "up" in m:
                base["aim"] = (base["aim"][0], base["aim"][1] + m["up"] * a, base["aim"][2])
        else:
            raise _unknown("leg", w, [*LEG1, *LEG_MODS])
    if base is None:
        raise WordError("empty leg word")
    return base


def listing(part: str = "") -> str:
    """The vocabulary as text, one part or all of it."""
    def rows(table, sided=True):
        lines = []
        for name, entry in table.items():
            shown = name[:-2] + "_r/_l" if sided and name.endswith("_r") else name
            lines.append(f"  {shown:14} {entry.get('say', '')}".rstrip())
        return lines

    parts = {
        "arms": ["arms / r_arm / l_arm (either side):", *rows(ARMS, False),
                 "  then, after a word: " + ", ".join(ARM_MODS)],
        "body": ["body (the torso; words add up, *amount scales):", *rows(BODY)],
        "legs": ["legs (both feet at once):", *rows(STANCES), "  then, after a stance: " + ", ".join(LEG_MODS),
                 "  r_leg / l_leg (one leg): " + ", ".join(LEG1), "  r_foot / l_foot: [right, forward] on the floor, or 'stay'"],
        "head": ["head:", *rows(HEAD)],
    }
    part = part.strip().lower()
    alias = {"arm": "arms", "leg": "legs", "stance": "legs", "stances": "legs", "torso": "body"}
    part = alias.get(part, part)
    if part and part not in parts:
        raise ValueError(f"vocabulary has {', '.join(parts)}, moves, styles and effects, not {part!r}")
    return "\n".join("\n".join(lines) for name, lines in parts.items() if not part or name == part)
