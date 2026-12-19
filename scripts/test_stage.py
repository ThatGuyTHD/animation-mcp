"""Clips made with animate: the pose chart, the performance, and the tools on top of them."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from animation_mcp import kinematics as K  # noqa: E402
from animation_mcp import server as api  # noqa: E402
from animation_mcp import tool_surface  # noqa: E402
from animation_mcp.compiler import compile_plan  # noqa: E402
from animation_mcp.geometry import world_transforms  # noqa: E402
from animation_mcp.library import Library  # noqa: E402
from animation_mcp.schemas import BakeResult, Plan  # noqa: E402
from animation_mcp.stage import bridge, changes, draw, edit, fx, ideas, motion, react, sheet, strikes, viewer, words  # noqa: E402
from animation_mcp.stage.model import puppet_for, yaw_q  # noqa: E402

LIB = Library()
R6 = LIB.rig("r6_classic")
PUPPET = puppet_for(R6)

PUNCH = [
    dict(id="ready", hold=6, body="turn_r*0.6", arms="guard", l_arm="lead", legs="fight_l"),
    {"id": "coil", "in": 20, "move": "slow", "hold": 8, "body": ["wind_r", {"drop": 0.3}], "r_arm": "cocked", "l_arm": "reach"},
    {"id": "hit", "in": 4, "move": "strike", "stop": 8, "hold": 10, "hit": "r_hand", "go": [0, 2.0], "body": ["throw_r", {"lean": 24}], "r_arm": "punch_high", "l_arm": "pulled",
     "legs": "lunge_l"},
    {"id": "end", "in": 24, "move": "settle", "hold": 10, "like": "ready"},
]


def read(poses, rig=R6, **doc):
    return sheet.read(dict(name="t", poses=poses, **doc), puppet_for(rig))


def perform(poses, rig=R6, **doc):
    s = read(poses, rig, **doc)
    return s, motion.perform(s, puppet_for(rig))


def program(poses, rig="r6_classic", **doc):
    plan = Plan(name="T", rig=rig, fps=60, loop=bool(doc.pop("loop", False)))
    plan.sheet = dict(poses=edit.settle(poses), **doc)
    prog = compile_plan(plan, LIB)
    return plan, prog, bridge.bake(LIB.rig(rig), prog)


class Chart(unittest.TestCase):
    def test_times_are_counted_from_the_pose_before(self):
        s = read(PUNCH)
        self.assertEqual([(p.id, p.arrive, p.leave) for p in s.poses], [("ready", 0, 6), ("coil", 26, 34), ("hit", 38, 56), ("end", 80, 90)])
        self.assertEqual((s.frames, s.p_frames), (91, 83))      # the freeze lasts eight frames and no time passes in it
        self.assertEqual([s.clock[f] for f in (38, 42, 46, 47)], [38, 38, 38, 39])

    def test_lengths_in_seconds_and_beats(self):
        s = read([dict(id="a", hold="0.5s"), {"id": "b", "in": "1b", "hold": "2b"}], bpm=120)
        self.assertEqual([p.arrive for p in s.poses], [0, 60])
        self.assertEqual(s.poses[1].hold, 60)
        with self.assertRaisesRegex(sheet.SheetError, "bpm"):
            read([dict(id="a"), {"id": "b", "in": "1b"}])

    def test_what_a_pose_leaves_out_stays(self):
        s = read([dict(id="a", arms="guard", legs="wide", body="low"), {"id": "b", "in": 8, "r_arm": "punch"}])
        a, b = s.poses[0].state, s.poses[1].state
        self.assertEqual(a.arm["l"].v, b.arm["l"].v)
        self.assertEqual(a.leg["r"].v, b.leg["r"].v)
        self.assertEqual(a.body, b.body)
        self.assertNotEqual(a.arm["r"].v, b.arm["r"].v)

    def test_like_is_an_earlier_body_where_the_character_is_now(self):
        s = read([dict(id="a", arms="guard", legs="wide", body="low"), {"id": "b", "in": 8, "go": [0, 3], "face": 90, "arms": "wide", "legs": "stand", "body": "tall"},
                  {"id": "c", "in": 8, "like": "a"}])
        self.assertEqual(s.poses[2].state.arm["r"].v, s.poses[0].state.arm["r"].v)
        self.assertEqual(s.poses[2].state.body, s.poses[0].state.body)
        self.assertEqual(s.poses[2].state.root[2:4], [3.0, 90.0])
        with self.assertRaisesRegex(sheet.SheetError, "no earlier pose 'z'"):
            read([dict(id="a"), {"id": "b", "in": 4, "like": "z"}])

    def test_numbers_go_over_words_and_plus_adds(self):
        body = sheet.read_body(["wind_r", {"lean": 30, "+turn": 10}], "body")
        self.assertEqual((body["lean"], body["turn"]), (30.0, words.BODY["wind_r"]["turn"] + 10))
        self.assertAlmostEqual(sheet.read_body("wind_r*0.5 low", "body")["drop"], 0.5 * 0.12 + 0.45)
        left, right = words.body_words("throw_l"), words.body_words("throw_r")
        self.assertEqual((left["turn"], left["lean"]), (-right["turn"], right["lean"]))

    def test_a_repeat_is_written_out_mirrored_quicker_and_varied(self):
        out = sheet.expand([{"repeat": 4, "mirror": True, "faster": 0.5, "vary": 0.5, "id": "rush",
                             "poses": [{"id": "p", "in": 8, "body": "throw_r", "r_arm": "punch", "l_arm": "chamber", "hit": "r_hand"}]}])
        self.assertEqual([p["id"] for p in out], ["p1", "p2", "p3", "p4"])
        self.assertEqual([p["hit"] for p in out], ["r_hand", "l_hand"] * 2)
        self.assertEqual(len({json.dumps(p["l_arm"]) for p in out}), 4)
        self.assertGreater(out[0]["in"], out[2]["in"])

    def test_mirroring_twice_is_the_same_clip(self):
        pose = {"id": "a", "body": ["wind_r", {"turn": 20, "right": 0.3}], "r_arm": {"aim": [1, 0, 1], "blade": [1, 0, 0]}, "l_arm": "cocked", "legs": {"r": [0.5, 1], "l": [-0.5, 0]},
                "go": [1, 2, 3], "face": 40, "hit": "r_hand", "head": "look_r"}
        once = sheet.mirror_pose(pose)
        self.assertEqual(once["l_arm"]["aim"], [-1, 0, 1])
        self.assertEqual(once["go"], [-1, 2, 3])
        self.assertEqual(sheet.mirror_pose(once), pose)

    def test_mistakes_say_what_to_write(self):
        for poses, message in (
            ([dict(id="a", arms="gaurd")], "guard"), ([dict(id="a", legs="figth_l")], "fight_l"), ([dict(id="a"), {"id": "b", "move": "strik"}], "strike"),
            ([dict(id="a", bdy="low")], "body"), ([dict(id="a"), dict(id="a")], "two poses are called 'a'"), ([dict(id="a"), {"id": "b", "in": 0}], "cut"),
            ([dict(id="a", hit="nose")], "r_hand"), ([dict(id="a", r_arm={"aim": [0, 0, 0]})], "no direction"), ([], "needs poses"),
            ([dict(id="a", r_arm={"reach": 1.2})], "say where the arm goes"),
        ):
            with self.assertRaisesRegex(sheet.SheetError, message):
                read(poses)
        with self.assertRaisesRegex(sheet.SheetError, "no style 'anme'.*anime"):
            read([dict(id="a")], style="anme")
        with self.assertRaisesRegex(fx.FxError, "shake"):
            perform([dict(id="a", hold=10, fx=["shak"])])

    def test_every_word_plays(self):
        for word in words.ARMS:
            read([dict(id="a", arms=word)])
        for table, field in ((words.STANCES, "legs"), (words.BODY, "body"), (words.HEAD, "head")):
            for word in table:
                for name in (word, word[:-2] + "_l") if word.endswith("_r") else (word,):
                    read([dict(id="a", **{field: name})])
        for word in words.LEG1:
            read([dict(id="a", r_leg=word)])
        for name in sheet.STYLES:
            perform([dict(id="a", hold=4), {"id": "b", "in": 8, "arms": "wide", "hit": "hands"}], style=name)
        for name, spec in fx.EFFECTS.items():
            extra = {"math": {"on": "body.turn", "add": "10*sin(t*6)"}}.get(name, {})
            perform([dict(id="a", hold=40, fx=[{"fx": name, **extra}])])


class Performance(unittest.TestCase):
    def test_the_fist_is_where_the_pose_put_it_when_it_lands(self):
        s, perf = perform(PUNCH)
        f = s.poses[2].arrive
        v = K.vsub(perf.hands[f]["r"], perf.hands[f]["l"])
        self.assertLess(v[2], -2.0)                                     # out ahead of the other one
        self.assertAlmostEqual(perf.reach[f]["r"], 1.28, delta=0.05)
        for g in range(f, f + 9):                                       # and frozen there, but for the jolt
            self.assertLess(K.vdist(perf.hands[g]["r"], perf.hands[f]["r"]), 0.6)

    def test_a_planted_foot_stays_put(self):
        s, perf = perform([dict(id="a", hold=10, legs="fight_l"), {"id": "b", "in": 20, "hold": 10, "body": ["wind_r", {"drop": 0.4}]},
                           {"id": "c", "in": 8, "body": "throw_r*0.8", "hold": 10}], style="exact")
        for side in "rl":
            spots = [p[side] for p in perf.feet]
            self.assertLess(max(math.hypot(p[0] - spots[0][0], p[2] - spots[0][2]) for p in spots), 0.12)

    def test_feet_stay_while_the_character_moves_over_them(self):
        s, perf = perform([dict(id="a", hold=4, legs="fight_l"), {"id": "b", "in": 16, "go": [0, 0.5], "legs": "stay", "hold": 6}], style="exact")
        self.assertLess(max(math.hypot(p["l"][0] - perf.feet[0]["l"][0], p["l"][2] - perf.feet[0]["l"][2]) for p in perf.feet), 0.08)

    def test_spins_count_on(self):
        s, perf = perform([dict(id="a", hold=2), {"id": "b", "in": 40, "face": 720, "move": "drift"}], style="exact")
        turns, last = 0.0, None
        for f in range(s.frames):
            x, _, z = K.qrot(perf.quats[f]["Torso"], (0.0, 0.0, -1.0))
            a = math.degrees(math.atan2(x, -z))
            if last is not None:
                turns += (a - last + 180) % 360 - 180
            last = a
        self.assertAlmostEqual(turns, 720, delta=1)

    def test_a_loop_closes(self):
        s, perf = perform([{"id": "a", "in": 30, "body": "wind_r", "arms": "guard", "legs": "fight_l"}, {"id": "b", "in": 30, "body": "throw_r*0.5", "arms": "open"}], loop=True,
                          fx=["sway"])
        first, last = perf.quats[0], perf.quats[-1]
        for j in first:
            self.assertLess(K.q_angle_deg(first[j], last[j]), 1.5, j)
        self.assertLess(K.vdist(perf.root[0], perf.root[-1]), 0.02)

    def test_a_crouch_keeps_its_feet_together(self):
        s, perf = perform([dict(id="a", legs="stand", hold=2), {"id": "b", "in": 10, "body": {"drop": 0.8}, "hold": 4}], style="exact")
        f = s.poses[1].arrive
        self.assertLess(perf.body[f]["up"], -0.75)
        self.assertLess(abs(perf.feet[f]["r"][2] - perf.feet[f]["l"][2]), 0.1)
        self.assertTrue(any(K.vlen(v) > 0.3 for v in perf.slides[f].values()))   # the legs slid up into the body instead of splitting

    def test_nothing_jumps_between_frames(self):
        for example in json.loads((ROOT / "assets" / "stage" / "examples.json").read_text(encoding="utf-8")):
            rig = LIB.rig(example["rig"])
            s, perf = perform(example["poses"], rig, **{k: v for k, v in example.items() if k in ("style", "loop", "fx")})
            hits = {p.arrive for p in s.poses if p.hit or p.move in ("snap", "strike", "slam", "whip")}
            for f in range(1, s.frames):
                if any(h - 4 <= f <= h + 16 for h in hits):
                    continue
                self.assertLess(K.vdist(perf.root[f], perf.root[f - 1]), 1.3, f"{example['name']} f{f}")

    def test_bad_numbers_never_come_out(self):
        for rig in ("r6_classic", "r15_native", "r6_sword"):
            _, prog, bake = program(PUNCH, rig, fx=["shake"], style="cartoon")
            for j in bake.joints:
                for q in bake.local_quats[j]:
                    self.assertTrue(all(math.isfinite(c) for c in q))
                    self.assertAlmostEqual(sum(c * c for c in q), 1.0, places=5)
            if rig == "r15_native":
                self.assertEqual(bake.local_pos, {})   # bending limbs keep their sockets

    def test_a_weapon_points_where_it_is_told(self):
        rig = LIB.rig("r6_sword")
        _, prog, bake = program([dict(id="a", r_arm=["overhead", {"blade": [0, 0, 1]}], hold=4), {"id": "b", "in": 10, "r_arm": ["wide", {"blade": [1, 0, 0]}], "hold": 4}], "r6_sword", style="exact")
        for f, want in ((0, (0, 0, -1)), (prog.beat_frames["b"], (1, 0, 0))):
            _, rot = world_transforms(rig, bake.pose(f), bake.root_pos[f])
            self.assertLess(math.degrees(math.acos(max(-1, min(1, K.vdot(K.qrot(rot["Sword"], (0, 0, -1)), want))))), 3)


class ArticulatedMotion(unittest.TestCase):
    def test_flight_passes_through_a_parabolic_arc_without_hanging_at_takeoff(self):
        poses = [{"id": "push", "legs": "wide", "hold": 0}]
        for i, y in enumerate((1.5, 2, 1.5, 0), 1):
            poses.append({"id": f"key{i}", "in": 5, "move": "flight", "go": [0, y, 0],
                          "legs": "tuck" if y else "wide", "hold": 0})
        s, perf = perform(poses, LIB.rig("r15_native"), style="exact")
        self.assertEqual(s.frames, 21)
        for f, body in enumerate(perf.body):
            self.assertAlmostEqual(body["y"], 0.02 * f * (20 - f), places=6)

    def test_jump_kick_idea_preserves_the_rebound_and_mirrors_leg_aims(self):
        for lead in ("right", "left"):
            idea, = ideas.deal(f"{lead} spinning jump kick into a corkscrew backflip", 1, seed=3)
            poses = json.loads(ideas._compact(idea["poses"]))
            self.assertEqual(poses, idea["poses"])
            self.assertIn(lead[0] + "_leg", next(p for p in poses if p["id"] == "kick"))
            for name in ("r15_native", "r15_blocky", "r6_classic"):
                s, perf = perform(poses, LIB.rig(name), style="exact")
                self.assertEqual(s.frames, 151)
                self.assertEqual(s.poses[-1].state.root[4], -360)
                self.assertLess(K.vdist(perf.root[0], perf.root[-1]), 0.001)
                if name.startswith("r15"):
                    # The chest passes through the hand-routing threshold
                    # on the way from arch to tuck. Never jump to a new arc.
                    a, b = (next(p.arrive for p in s.poses if p.id == tag) for tag in ("arch", "tuck"))
                    h = [row[lead[0]] for row in perf.hands[a:b + 1]]
                    accel = [K.vdist(K.vsub(z, y), K.vsub(y, x)) for x, y, z in zip(h, h[1:], h[2:])]
                    self.assertLess(max(accel), 0.60)

    def test_high_kick_keeps_its_bend_plane_through_horizontal(self):
        for name in ("r15_native", "r15_blocky"):
            rig = LIB.rig(name)
            puppet = puppet_for(rig)
            for side, sign in (("r", 1), ("l", -1)):
                with self.subTest(rig=name, side=side):
                    leg = side + "_leg"
                    _, perf = perform([
                        {"id": "turn", "go": [0.35, 1.87, 0.75], "face": -180 * sign, "legs": "tuck"},
                        {"id": "load", "in": 5, "move": "drift", "go": [0.55, 2.24, 1.17], "face": -269 * sign,
                         leg: {"aim": [0.32 * sign, 0.15, 1], "reach": 0.63}},
                        {"id": "extend", "in": 5, "move": "drift", "go": [0.73, 2.25, 1.62], "face": -345 * sign,
                         leg: {"aim": [0.2 * sign, 0.59, 1], "reach": 1}},
                        {"id": "return", "in": 12, "move": "drift", "legs": "tuck"},
                    ], rig, style="exact")
                    limb = puppet.limbs["leg", side]
                    thigh, shin = limb.joints
                    self.assertGreater(min(K.qrot(q[thigh], (1, 0, 0))[0] for q in perf.quats), 0.5)
                    for joint in (thigh, shin, limb.effector):
                        self.assertLess(max(K.q_angle_deg(a[joint], b[joint]) for a, b in zip(perf.quats, perf.quats[1:])), 44)
                    # FK, not the desired handle: a bent sole must reach the load mark.
                    f = 5
                    pos, rot = world_transforms(rig, perf.quats[f], K.vsub(perf.root[f], (0, puppet.floor, 0)))
                    actual = K.vadd(pos[limb.effector], K.qrot(rot[limb.effector], puppet.sole[side]))
                    self.assertLess(K.vdist(actual, perf.feet[f][side]), 0.005)

    def test_flip_acquires_the_plant_without_reaching_for_a_distant_floor(self):
        for name in ("r15_native", "r15_blocky"):
            rig = LIB.rig(name)
            puppet = puppet_for(rig)
            s, perf = perform([
                {"id": "load", "legs": "wide", "body": {"drop": 0.3}},
                {"id": "tuck", "in": 16, "move": "drift", "go": [1, 3.4, 2.5], "flip": -156, "legs": "tuck"},
                {"id": "open", "in": 9, "move": "drift", "go": [1.5, 2.5, 4.0], "flip": -254, "legs": "leap_l"},
                {"id": "land", "in": 14, "move": "drift", "go": [2, 6], "flip": -360,
                 "legs": "fight_l", "body": {"drop": 0.35}, "hold": 3},
            ], rig, style="exact")
            for f, q in enumerate(perf.quats):
                pos, rot = world_transforms(rig, q, K.vsub(perf.root[f], (0, puppet.floor, 0)))
                for side in ("r", "l"):
                    leg = puppet.limbs["leg", side]
                    self.assertLess(K.vdist(perf.feet[f][side], pos[leg.joints[0]]), puppet.leg * 1.12, (name, side, f))
                    if f == 0 or f >= s.poses[-1].arrive:
                        # Heel lift can move the ankle, but the front edge
                        # must stay at the exact footprint on the floor.
                        state = s.poses[0 if f == 0 else -1].state
                        edge = (0, 0, -puppet.toe_depth[side])
                        target = K.vadd(perf.feet[f][side], K.qrot(yaw_q(state.leg[side].toe), edge))
                        actual = K.vadd(pos[leg.effector], K.qrot(rot[leg.effector], K.vadd(puppet.sole[side], edge)))
                        self.assertLess(K.vdist(actual, target), 0.005)
                        self.assertAlmostEqual(actual[1], 0, places=3)

    def test_compressed_landing_keeps_the_toe_fixed_and_the_shin_clear(self):
        for name in ("r15_native", "r15_blocky"):
            rig = LIB.rig(name)
            puppet = puppet_for(rig)
            s, perf = perform([
                {"id": "plant", "legs": "fight_l", "hold": 0, "body": {"drop": 0.18}},
                {"id": "load", "in": 8, "move": "ease", "legs": "stay",
                 "body": {"turn": 24, "lean": 52, "drop": 0.86, "tilt": 12}},
            ], rig, style="exact")
            cast = draw.Cast(rig)
            leg = puppet.limbs["leg", "r"]
            edge = (0, 0, -puppet.toe_depth["r"])
            target = K.vadd(perf.feet[0]["r"], K.qrot(yaw_q(s.poses[0].state.leg["r"].toe), edge))
            for f, q in enumerate(perf.quats):
                pos, rot = cast.pose(q, perf.root[f], perf.slides[f])
                tip = K.vadd(pos[leg.effector], K.qrot(rot[leg.effector], K.vadd(puppet.sole["r"], edge)))
                self.assertLess(K.vdist(tip, target), 0.005)
                for j, offset, rest, size, *_ in cast.boxes:
                    if j == leg.joints[1]:
                        centre = K.vadd(pos[j], K.qrot(rot[j], offset))
                        y = K.mat_from_quat(K.qmul(rot[j], rest))[1]
                        self.assertGreater(centre[1] - sum(abs(a) * b / 2 for a, b in zip(y, size)), -0.03)

    def test_elbow_swing_through_the_old_pole_does_not_reverse(self):
        rig = LIB.rig("r15_native")
        puppet = puppet_for(rig)
        for side, sign in (("r", 1), ("l", -1)):
            arm = side + "_arm"
            _, perf = perform([{"id": str(i), "in": 10, "move": "drift",
                                arm: {"aim": [x * sign, -0.75, -0.85], "reach": 0.73, "in": "chest"}}
                               for i, x in enumerate((0.65, 0.35, 0.05))], rig, style="exact")
            shoulder = puppet.limbs["arm", side].joints[0]
            self.assertLess(max(K.q_angle_deg(a[shoulder], b[shoulder]) for a, b in zip(perf.quats, perf.quats[1:])), 8)

    def test_review_flags_a_single_joint_pop_but_skips_cuts_and_masks(self):
        from animation_mcp.stage import notes
        rig = LIB.rig("r15_native")
        puppet = puppet_for(rig)
        s, perf = perform([{"id": "ready", "hold": 0}, {"id": "still", "in": 4, "hold": 0}], rig, style="exact")
        joint = puppet.limbs["leg", "r"].joints[0]
        perf.quats[-1][joint] = K.q_axis_angle((0, 1, 0), math.pi)
        message, = list(notes._limb_notes(s, perf, puppet))
        self.assertIn(joint, message)
        self.assertIn("f3–4", message)
        s.parts = "upper"
        self.assertFalse(list(notes._limb_notes(s, perf, puppet)))
        s.parts, s.poses[-1].move = "all", "cut"
        self.assertFalse(list(notes._limb_notes(s, perf, puppet)))


class OnePartAtATime(unittest.TestCase):
    AB = [dict(id="a", hold=4, body="wind_r", arms="guard", legs="fight_l"),
          {"id": "b", "in": 20, "hold": 10, "body": "throw_r", "r_arm": "punch", "l_arm": "pulled", "legs": "lunge_l", "go": [0, 1.5], "head": "look_l"}]

    def times(self, part, at=2, **pose):
        s = read([*PUNCH[:2], {**PUNCH[2], **pose}, PUNCH[3]])
        t = motion.Timing(s)
        return s, t, t.depart[part][at - 1], t.arrive[part][at]

    def test_a_part_can_be_early_late_or_quick(self):
        _, _, leave, reach = self.times("body", timing={"hips": -2})
        self.assertEqual((leave, reach), (32.0, 36.0))          # the same four frames, two sooner
        _, _, leave, reach = self.times("l_arm", timing={"l_arm": 5})
        self.assertEqual((leave, reach), (39.0, 43.0))
        _, _, leave, reach = self.times("r_arm", timing={"r_arm": {"in": 3}})
        self.assertEqual((leave, reach), (35.0, 38.0))          # it waits, then is there on the hit
        _, _, leave, reach = self.times("head", timing={"head": {"late": 4, "in": 2}})
        self.assertEqual((leave, reach), (40.0, 42.0))
        _, t, _, reach = self.times("r_arm", timing={"arms": 3, "l_arm": 6})
        self.assertEqual((reach, t.arrive["l_arm"][2]), (38.0, 44.0))    # what lands the hit is not late for it
        self.assertIn("lands the hit", t.said[0])

    def test_a_part_kept_from_its_time_says_so(self):
        s, t, _, reach = self.times("l_arm", timing={"l_arm": 90, "head": -90, "legs": {"in": 99}})
        self.assertLess(reach, t.arrive["l_arm"][3])
        self.assertEqual(len([x for x in t.said if "at most" in x]), 4)
        self.assertTrue(all(a <= b for g in t.order for a, b in zip(t.arrive[g], t.arrive[g][1:])))
        for wrong, why in (({"elbow": 3}, "names a part"), ({"l_arm": {"speed": 3}}, "has no 'speed'"), ({"l_arm": {"move": "strik"}}, "no move"), (4, "own time")):
            with self.assertRaisesRegex(sheet.SheetError, why):
                read([*PUNCH[:2], {**PUNCH[2], "timing": wrong}, PUNCH[3]])

    def test_only_what_was_told_to_is_late(self):
        a, b = perform(PUNCH)[1], perform([*PUNCH[:2], {**PUNCH[2], "timing": {"l_arm": 6}}, PUNCH[3]])[1]
        for f in range(len(a.root)):
            self.assertEqual(a.hands[f]["r"], b.hands[f]["r"])
            self.assertEqual((a.root[f], a.feet[f], a.body[f]["turn"]), (b.root[f], b.feet[f], b.body[f]["turn"]))
        self.assertGreater(max(K.vdist(a.hands[f]["l"], b.hands[f]["l"]) for f in range(len(a.root))), 0.5)

    def test_a_breakdown_leaves_the_rest_of_the_body_alone(self):
        over = {"id": "over", "breakdown": True, "in": 9, "r_arm": {"aim": [0.4, 1, 0.2]}}
        (s0, a), (s1, b) = perform(self.AB), perform([self.AB[0], over, {**self.AB[1], "in": 11}])
        self.assertEqual(s0.frames, s1.frames)
        for f in range(s0.frames):
            self.assertEqual((a.root[f], a.feet[f], a.hands[f]["l"]), (b.root[f], b.feet[f], b.hands[f]["l"]))
            self.assertEqual([a.body[f][k] for k in ("turn", "lean", "tilt", "x", "z")], [b.body[f][k] for k in ("turn", "lean", "tilt", "x", "z")])
        self.assertGreater(b.hands[13]["r"][1], a.hands[13]["r"][1] + 0.8)                       # over the top
        step = [K.vdist(b.hands[f]["r"], b.hands[f - 1]["r"]) for f in range(8, 20)]
        self.assertGreater(min(step), 0.12)                                                     # and it does not stop there
        pose = s1.poses[1]
        self.assertEqual((sorted(pose.keys), pose.arrive), (["r_arm"], 13))

    def test_a_breakdown_on_the_way_somewhere_is_where_the_character_is(self):
        s, perf = perform([dict(id="a", legs="stand"), {"id": "step", "breakdown": True, "in": 10, "r_foot": [0.5, 0.6]}, {"id": "b", "in": 10, "go": [0, 4], "r_foot": "stay", "hold": 6}])
        z = s.poses[1].state.root[2]
        self.assertTrue(1.0 < z < 3.0, z)                       # half way there
        planted = perf.feet[10]["r"]
        self.assertAlmostEqual(-planted[2], z + 0.6, delta=0.12)
        for f in range(11, s.frames):                           # and the foot put down there stays
            self.assertLess(K.vdist(perf.feet[f]["r"], planted), 0.45 if f > 16 else 0.12)
        self.assertEqual(s.poses[2].state.root[2], 4.0)

    def test_a_hit_can_land_partway_through_a_spin(self):
        s, perf = perform([dict(id="a", hold=6, body="wind_r", arms="wide", legs="fight_l"),
                           *({"id": f"cut{k}", "breakdown": ["r_arm"], "in": 6, "r_arm": "wide", "hit": "r_hand", "stop": 2} for k in range(3)),
                           {"id": "z", "in": 6, "move": "drift", "face": 720, "hold": 10}])
        self.assertEqual([p.arrive for p in s.poses], [0, 12, 20, 28, 36])
        face = [perf.body[f]["face"] for f in (6, 12, 14, 20, 22, 28, 30, 36)]
        self.assertTrue(all(abs(b - a - 180) < 0.01 for a, b in zip(face[::2], face[1::2])), face)       # it turns evenly through all three
        self.assertEqual((face[1], face[3]), (face[2], face[4]))                                        # and freezes with the clip

    def test_breakdowns_are_between_poses(self):
        for poses, why in (([dict(id="a", breakdown=True, r_arm="punch"), {"id": "b", "in": 4}], "cannot be a breakdown"),
                           ([dict(id="a"), {"id": "b", "in": 4, "breakdown": True, "r_arm": "punch"}], "cannot be the last"),
                           ([dict(id="a"), {"id": "b", "in": 4, "breakdown": True}, {"id": "c", "in": 4}], "say where they go")):
            with self.assertRaisesRegex(sheet.SheetError, why):
                read(poses)
        read([dict(id="a", **{"in": 8}), {"id": "b", "in": 4, "breakdown": True, "r_arm": "punch"}], loop=True)      # a loop goes on to its first pose

    def test_mirrors_and_speed_take_the_timing_along(self):
        pose = {"id": "a", "in": 8, "timing": {"r_arm": 4, "left_leg": {"in": 3}, "body": -2}, "breakdown": ["r_arm", "head"]}
        other = sheet.mirror_pose(pose)
        self.assertEqual((other["timing"], other["breakdown"]), ({"l_arm": 4, "right_leg": {"in": 3}, "body": -2}, ["l_arm", "head"]))
        doc = dict(poses=[dict(id="z"), dict(pose)])
        edit.faster(doc, 2.0)
        self.assertEqual(doc["poses"][1]["timing"], {"r_arm": 2, "left_leg": {"in": 1}, "body": -1})
        edit.put(doc, "a.timing.right_arm.in", 2)
        edit.nudge(doc, "a.timing.hips", -3)
        self.assertEqual(doc["poses"][1]["timing"], {"r_arm": {"late": 2, "in": 2}, "left_leg": {"in": 1}, "body": {"late": -4}})
        edit.put(doc, "a.timing.body", None)
        edit.put(doc, "a.timing.r_arm.late", None)
        self.assertEqual(doc["poses"][1]["timing"], {"r_arm": {"in": 2}, "left_leg": {"in": 1}})
        with self.assertRaisesRegex(edit.EditError, "late, in, move or ease"):
            edit.put(doc, "a.timing.r_arm.speed", 2)

    def test_an_ease_can_be_drawn(self):
        s = read([dict(id="a"), {"id": "b", "in": 20, "ease": [0.1, 0.9, 0.2, 1]}, {"id": "c", "in": 20, "ease": "cubic-bezier(.42,0,.58,1)"}])
        ease = motion.curve(s.poses[1].ease)
        self.assertEqual((ease(0), ease(1)), (0, 1))
        self.assertGreater(ease(0.25), 0.8)
        self.assertAlmostEqual(motion.curve(s.poses[2].ease)(0.5), 0.5, places=4)
        self.assertLess(motion.curve("bezier(0.6,-0.4,0.7,0.2)")(0.3), 0)          # it dips first
        for bad in ([0.1, 0.9], [2, 0, 0, 1], [0, 5, 0, 1], "bouncy", "bezier(a,b)"):
            with self.assertRaisesRegex(sheet.SheetError, "cubic-bezier"):
                read([dict(id="a"), {"id": "b", "in": 4, "ease": bad}])

    def test_a_hand_can_swing_by_anywhere(self):
        a = [dict(id="a", r_arm="limp"), {"id": "b", "in": 20, "r_arm": {"aim": [0, 0.2, 1], "path": [1, 0, 0]}}]
        out, straight = perform(a)[1], perform([a[0], {"id": "b", "in": 20, "r_arm": {"aim": [0, 0.2, 1]}}])[1]
        self.assertGreater(out.hands[10]["r"][0], straight.hands[10]["r"][0] + 0.5)
        self.assertEqual(sheet.mirror_pose(a[1])["l_arm"]["path"], [-1, 0, 0])


class Changes(unittest.TestCase):
    def report(self, poses):
        return changes.report(perform(PUNCH)[:2], perform(poses)[:2])

    def test_an_edit_says_what_it_did(self):
        self.assertEqual(self.report(PUNCH), "changed: nothing you could see")
        text = self.report([*PUNCH[:2], {**PUNCH[2], "l_arm": "wide"}, PUNCH[3]])
        self.assertIn("the left hand", text)
        self.assertIn("the rest is as it was", text)
        self.assertNotIn("right hand", text)
        text = self.report([PUNCH[0], {**PUNCH[1], "hold": 12}, *PUNCH[2:]])
        self.assertIn("everything from 'hit' on is 4 frames later; 4 frames longer", text)
        text = self.report([*PUNCH[:2], {"id": "dip", "in": 6, "body": "low"}, *PUNCH[2:]])
        self.assertIn("new: 'dip' at f40", text)
        self.assertIn("the whole body", self.report([PUNCH[0], PUNCH[1], {**PUNCH[2], "body": "bow", "legs": "wide", "arms": "sky"}, PUNCH[3]]))

    def test_frames_are_matched_by_the_poses_they_are_near(self):
        was, now = read(PUNCH), read([PUNCH[0], {**PUNCH[1], "hold": 28}, *PUNCH[2:]])
        marks = changes.anchors(was, now)
        for p, q in zip(was.poses, now.poses):
            self.assertEqual(changes.partner(marks, q.arrive), p.arrive)
        self.assertEqual(changes.partner(marks, now.frames - 1), was.frames - 1)


class Strikes(unittest.TestCase):
    CUT = [dict(id="a", hold=8, body="wind_r", r_arm=["swept", {"blade": [1, 0.6, 0.2]}], legs="fight_l"),
           {"id": "h", "in": 6, "move": "strike", "hit": "item", "stop": 4, "hold": 10, "body": "throw_r", "r_arm": ["across", {"blade": [-0.8, -0.4, 0.6]}], "legs": "lunge_l"}]

    def hits(self, poses, rig="r6_classic", **doc):
        plan, prog, bake = program(poses, rig, **doc)
        return strikes.strikes(LIB.rig(rig), prog, bake), strikes.text(LIB.rig(rig), prog, bake), bake

    def test_a_punch_lands_where_the_fist_is_and_goes_ahead(self):
        (hit,), text, _ = self.hits(PUNCH)
        _, perf = perform(PUNCH)
        self.assertLess(K.vdist(hit["point"], K.vsub(perf.hands[38]["r"], (0, 3, 0))), 0.3)
        self.assertLess(hit["direction"][2], -0.95)
        self.assertIsNone(hit["swing"])
        self.assertIn("CFrame.lookAlong(Vector3.new(", text)
        self.assertNotIn("slash", text)

    def test_a_cut_has_a_plane_that_the_blade_is_in(self):
        (hit,), text, bake = self.hits(self.CUT, "r6_sword")
        s = hit["swing"]
        self.assertEqual(hit["limb"], "item")
        self.assertIn("from upper right to lower left", text)
        self.assertLess(hit["direction"][0], -0.8)              # to the left
        self.assertLess(hit["point"][2], -3.0)                  # in front of the character
        self.assertGreater(s["start"], 60)
        self.assertLess(s["end"], -60)
        self.assertAlmostEqual(K.vdot(s["look"], s["up"]), 0.0, places=6)
        right = K.vcross(s["look"], s["up"])                    # as CFrame.lookAlong(centre, look, up) has it
        for degrees, end in ((s["start"], s["first"]), (s["end"], s["last"])):
            a = math.radians(degrees)
            edge = K.vadd(K.vscale(s["look"], math.cos(a)), K.vscale(right, math.sin(a)))
            self.assertGreater(K.vdot(edge, K.vnorm(K.vsub(end, s["centre"]))), 0.9)

    def test_mirrored_it_goes_the_other_way(self):
        kick = [dict(id="a", hold=8, body="wind_r", arms="guard", legs="fight_l"),
                {"id": "h", "in": 6, "move": "strike", "hit": "r_foot", "hold": 10, "body": "throw_r", "legs": "kick_round_r"}]
        (a,), _, _ = self.hits(kick)
        (b,), _, _ = self.hits([sheet.mirror_pose(p) for p in kick])
        for k in ("point", "direction"):
            self.assertLess(K.vdist((-a[k][0], *a[k][1:]), b[k]), 0.02)
        self.assertEqual((a["limb"], b["limb"]), ("r_foot", "l_foot"))

    def test_every_hit_of_a_combo_and_clips_without_one(self):
        combo = [*PUNCH[:3], {"id": "two", "in": 8, "move": "strike", "hit": "l_hand", "stop": 3, "hold": 6, "body": "throw_l", "l_arm": "punch", "r_arm": "pulled"}, PUNCH[3]]
        hits, text, _ = self.hits(combo, travel="game")
        self.assertEqual([(h["index"], h["limb"]) for h in hits], [(1, "r_hand"), (2, "l_hand")])
        self.assertLess(abs(hits[0]["point"][2]), 4.6)          # the game has carried the character, so it is measured from there
        self.assertIn("2. f", text)
        self.assertIn("no hits", self.hits(PUNCH[:2])[1])
        for rig in ("r15_native", "r15_blocky"):
            self.assertEqual(len(self.hits(PUNCH, rig)[0]), 1)

    def test_the_pack_carries_them(self):
        from animation_mcp.game_pack import clip_info, luau

        plan, prog, bake = program(self.CUT, "r6_sword")
        info = clip_info(LIB.rig("r6_sword"), prog, bake, plan)
        self.assertEqual(len(info["hits"]), 1)
        self.assertEqual(info["strike"]["point"], info["hits"][0]["point"])
        self.assertIn("slash = {", luau(info))


class Pipeline(unittest.TestCase):
    def test_hits_freezes_and_marks_reach_the_program(self):
        _, prog, bake = program([*PUNCH[:2], dict(PUNCH[2], marks=["VFX:flash", {"name": "SFX", "value": "boom", "at": 2}]), PUNCH[3]])
        self.assertEqual([(m.name, m.value, m.frame) for m in prog.markers], [("VFX", "flash", 38), ("Hit", "1", 38), ("SFX", "boom", 40)])
        self.assertEqual(prog.pauses, [(38, 46)])
        self.assertEqual(prog.hits[0]["effector"], "right_hand")
        self.assertEqual(bake.frames, 91)
        self.assertEqual(BakeResult.from_dict(json.loads(json.dumps(bake.to_dict()))).local_pos.keys(), bake.local_pos.keys())

    def test_the_game_carries_what_the_clip_does_not(self):
        poses = [dict(id="a", hold=4, legs="fight_l"), {"id": "b", "in": 10, "go": [0, 4], "face": 180, "hold": 10}, {"id": "c", "in": 20, "go": [1, 6]}]
        plan, prog, still = program(poses, travel="game")
        _, _, moving = program(poses)
        path = bridge.path(bridge.performance(R6, prog.sheet)[0])
        for f, (x, z, face) in enumerate(path):
            a, _ = world_transforms(R6, moving.pose(f), moving.root_pos[f])
            b, _ = world_transforms(R6, still.pose(f), still.root_pos[f])
            for j in a:
                self.assertLess(K.vdist(K.vadd(K.qrot(yaw_q(face), b[j]), (x, 0, -z)), a[j]), 1e-6)
        points = bridge.journey(bridge.performance(R6, prog.sheet)[0])
        self.assertLess(len(points), len(path) / 2)
        self.assertEqual(points[-1][1:], [1.0, 6.0, 180.0])
        from animation_mcp.game_pack import clip_info, luau

        info = clip_info(R6, prog, still, plan)
        self.assertEqual(info["travel"][-1][1:], [1.0, 6.0, 180.0])
        self.assertLess(info["rootTravel"], 1.0)
        self.assertIn("travel = {", luau(info))

    @unittest.skipUnless(shutil.which("lune"), "Lune is not installed")
    def test_the_game_moves_the_character_along_the_path(self):
        result = subprocess.run([shutil.which("lune"), "run", "scripts/test_anim_pack.luau"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(report["failed"], 0, report)

    @unittest.skipUnless(shutil.which("lune"), "Lune is not installed")
    def test_a_pack_with_a_travelling_clip_builds(self):
        from animation_mcp import game_pack

        plan, prog, bake = program(PUNCH, travel="game")
        with tempfile.TemporaryDirectory() as folder:
            built = game_pack.build("TestPack", [("Punch", R6, plan, prog, bake, None)], folder, studio=False)
            self.assertTrue(Path(built["pack"]).is_file())
            self.assertIn("travel = {", Path(built["manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(built["clips"]["Punch"]["travel"][-1][2], 2.0)
            # the KeyframeSequence itself carries the slide of a limb, not only its turn
            check = Path(folder) / "check.luau"
            check.write_text("""
local fs, process, roblox = require("@lune/fs"), require("@lune/process"), require("@lune/roblox")
local most = {}
for _, item in roblox.deserializeModel(fs.readFile(process.args[1]))[1]:GetDescendants() do
	if item.ClassName == "Pose" then
		most[item.Name] = math.max(most[item.Name] or 0, item.CFrame.Position.Magnitude)
	end
end
print(most["Right Arm"], most["Right Leg"], most["Head"])
""", encoding="utf-8")
            out = subprocess.run([shutil.which("lune"), "run", str(check), built["pack"]], capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            arm, leg, head = (float(v) for v in out.stdout.split())
            self.assertGreater(arm, 0.3)
            self.assertGreater(leg, 0.1)
            self.assertLess(head, 1e-3)

    def test_a_clip_can_leave_the_legs_to_something_else(self):
        from animation_mcp.roblox_export import build_anim_json

        whole = {"Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg"}
        for rig, parts, joints in (("r6_classic", "all", whole), ("r6_classic", "upper", whole - {"Right Leg", "Left Leg"}), ("r6_sword", "r_arm", {"Right Arm", "Sword"}),
                                   ("r6_classic", "arms", {"Right Arm", "Left Arm", "Head"})):
            plan, prog, bake = program(PUNCH, rig, parts=parts)
            data = build_anim_json(bake, prog, plan, LIB.rig(rig))
            self.assertEqual((set(data["joints"]) - ({"Sword"} if parts == "all" else set()), set(data["keys"])), (joints, set(data["joints"])))
            self.assertIn("Left Leg", data["hierarchy"])
        r15 = LIB.rig("r15_native")
        _, prog, bake = program(PUNCH, "r15_native", parts="upper")
        self.assertNotIn("LowerTorso", bridge.joints_of(r15, "upper"))
        _, whole_prog, _ = program(PUNCH, "r15_native")
        f = whole_prog.beat_frames["coil"]
        chest = K.qmul(bake.local_quats["LowerTorso"][f], bake.local_quats["UpperTorso"][f])
        x, _, z = K.qrot(chest, (0.0, 0.0, -1.0))
        self.assertGreater(math.degrees(math.atan2(x, -z)), 40)     # wound up as far as ever, with the hips where they were
        s, perf = perform(PUNCH, parts="upper")
        self.assertEqual(s.unheard, ["ready", "hit"])               # the poses that spoke of legs or going anywhere
        self.assertLess(max(K.vdist(perf.feet[0][side], perf.feet[f][side]) for f in range(s.frames) for side in "rl"), 0.1)
        with self.assertRaisesRegex(sheet.SheetError, "parts is how much"):
            read(PUNCH, parts="knees")

    @unittest.skipUnless(shutil.which("lune"), "Lune is not installed")
    def test_an_upper_body_clip_keys_no_legs_in_roblox(self):
        from animation_mcp import game_pack

        plan, prog, bake = program(PUNCH, parts="upper")
        with tempfile.TemporaryDirectory() as folder:
            built = game_pack.build("UpperPack", [("Punch", R6, plan, prog, bake, None)], folder, studio=False)
            check = Path(folder) / "check.luau"
            check.write_text("""
local fs, process, roblox = require("@lune/fs"), require("@lune/process"), require("@lune/roblox")
local moved = {}
for _, item in roblox.deserializeModel(fs.readFile(process.args[1]))[1]:GetDescendants() do
	if item.ClassName == "Pose" and item.Weight > 0 then
		moved[item.Name] = true
	end
end
local names = {}
for name in moved do
	table.insert(names, name)
end
table.sort(names)
print(table.concat(names, ","))
""", encoding="utf-8")
            out = subprocess.run([shutil.which("lune"), "run", str(check), built["pack"]], capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(out.stdout.strip(), "Head,Left Arm,Right Arm,Torso", out.stderr)

    def test_roblox_plays_what_was_drawn(self):
        """The exported keys, put through Roblox's own joint formula (Part1 = Part0 * C0 * Transform * C1:Inverse()),
        land every part, slid limbs and sword included, where the engine meant it."""
        from animation_mcp.roblox_export import build_anim_json

        def frame(values):
            return tuple(values[:3]), K.quat_from_mat([values[3:6], values[6:9], values[9:12]])

        def times(a, b):
            return K.vadd(a[0], K.qrot(a[1], b[0])), K.qmul(a[1], b[1])

        def inverse(a):
            q = K.qconj(a[1])
            return K.qrot(q, K.vscale(a[0], -1)), q

        rig = LIB.rig("r6_sword")
        plan, prog, bake = program([*PUNCH[:2], dict(PUNCH[2], r_arm=["punch_high", {"blade": [0, 0.5, 1]}]), PUNCH[3]], "r6_sword")
        self.assertIn("Right Arm", bake.local_pos)
        keys = build_anim_json(bake, prog, plan, rig)["keys"]
        for f in range(0, bake.frames, 3):
            pos, rot = world_transforms(rig, bake.pose(f), bake.root_pos[f])
            parts = {}
            for j in rig.order:
                lo = max((k for k in keys[j] if k["t"] <= f / 60 + 1e-6), key=lambda k: k["t"])
                hi = min((k for k in keys[j] if k["t"] >= f / 60 - 1e-6), key=lambda k: k["t"], default=lo)
                u = (f / 60 - lo["t"]) / (hi["t"] - lo["t"]) if hi["t"] > lo["t"] + 1e-9 else 0.0
                move = (K.vlerp(tuple(lo.get("p", (0, 0, 0))), tuple(hi.get("p", (0, 0, 0))), u), K.qslerp(tuple(lo["q"]), tuple(hi["q"]), u))
                joint, part = rig.raw["joints"][j], rig.raw["parts"][j]
                offset = K.vsub(tuple(part["center"]), rig.pivot(j))
                if rig.parent(j) is None:
                    base = (rig.pivot(j), tuple(joint.get("basis_quaternion", K.IDENTITY)))
                    parts[j] = times(times(times(base, move), inverse(((0.0, 0.0, 0.0), base[1]))), (offset, K.IDENTITY))
                else:
                    parts[j] = times(times(times(parts[rig.parent(j)], frame(joint["parent_attachment"])), move), inverse(frame(joint["child_attachment"])))
                self.assertLess(K.vdist(parts[j][0], K.vadd(pos[j], K.qrot(rot[j], offset))), 0.01, (j, f))
                self.assertLess(K.q_angle_deg(parts[j][1], rot[j]), 1.0, (j, f))


class Translation(unittest.TestCase):
    def test_a_clip_read_back_as_a_chart_is_the_same_clip(self):
        from animation_mcp.stage import translate

        for rig in ("r6_classic", "r15_native"):
            poses = [dict(p) for p in PUNCH]
            _, prog, bake = program(poses, rig, style="exact")
            doc = translate.chart(LIB.rig(rig), prog, bake, "T")
            self.assertEqual([p["id"] for p in doc["poses"]], ["ready", "coil", "hit", "end"])
            self.assertEqual((doc["poses"][2]["hit"], doc["poses"][2]["stop"]), ("r_hand", 8))
            s, a = perform(poses, LIB.rig(rig), style="exact")
            t, b = perform(doc["poses"], LIB.rig(rig), style="exact")
            for p, q in zip(s.poses, t.poses):
                for side in "rl":
                    self.assertLess(K.vdist(a.hands[p.arrive][side], b.hands[q.arrive][side]), 0.45, (rig, p.id, side))
                    self.assertLess(K.vdist(a.feet[p.arrive][side], b.feet[q.arrive][side]), 0.6, (rig, p.id, side))


class Reactions(unittest.TestCase):
    def test_the_victim_freezes_on_the_same_frames(self):
        poses = [dict(id="a", hold=10, arms="guard", legs="fight_l"), {"id": "jab", "in": 4, "move": "strike", "stop": 4, "hit": "l_hand", "l_arm": "punch_high", "hold": 4},
                 {"id": "hook", "in": 16, "move": "strike", "stop": 6, "hit": "r_hand", "r_arm": "hook", "body": "throw_r", "hold": 8}]
        s, perf = perform(poses)
        for end in react.ENDS:
            doc, ahead, _ = react.victim(s, perf, PUPPET, end)
            v = read(doc["poses"], style=doc["style"])
            struck = {p.id: p for p in v.poses if p.id.startswith("hit")}
            self.assertEqual([struck["hit1"].arrive, struck["hit2"].arrive], [s.poses[1].arrive, s.poses[2].arrive], end)
            self.assertEqual([struck["hit1"].stop, struck["hit2"].stop], [4, 6])
            self.assertGreater(ahead, 1.0)
            motion.perform(v, PUPPET)
        down, _, _ = react.victim(s, perf, PUPPET, "down")
        v, p = perform(down["poses"])
        self.assertLess(p.root[-1][1], -2.0)                      # flat on the floor
        self.assertLess(K.qrot(p.quats[-1]["Torso"], (0, 1, 0))[1], 0.2)
        self.assertGreater(p.root[-1][2], 3.0)                    # and driven back (it faces the attacker)

    def test_there_must_be_a_hit(self):
        s, perf = perform([dict(id="a", hold=10)])
        with self.assertRaisesRegex(react.ReactError, "no hits"):
            react.victim(s, perf, PUPPET)


class Ideas(unittest.TestCase):
    def test_every_idea_plays_and_they_differ(self):
        for concept in ("fire punch", "spinning kick", "katana finisher", "domain expansion", "teleport dash", "victory dance"):
            dealt = ideas.deal(concept, 4, seed=3, puppet=PUPPET)
            self.assertEqual(len(dealt), 4, concept)
            self.assertEqual(len({json.dumps(d["poses"][0]) for d in dealt}), 4)
            for d in dealt:
                perform(d["poses"])

    def test_a_move_is_what_it_is_named_after(self):
        for concept, kind in (("fire punch finisher", "punch"), ("lightning kick", "kick"), ("ice katana slash", "slash"), ("domain expansion", "cast"), ("villain taunt", "act"),
                              ("flash step", "move"), ("black flash", "punch"), ("ground slam", "punch"), ("fireball", "cast"), ("something else", "punch")):
            self.assertEqual(ideas.kind_of(concept), kind, concept)

    def test_no_idea_is_left_in_the_air_or_facing_away(self):
        for seed in range(12):
            for concept in ("punch", "kick", "cast", "slash"):
                for d in ideas.deal(concept, 3, seed=seed, puppet=PUPPET):
                    last = read(d["poses"]).poses[-1].state.root
                    self.assertLess(last[1], 1.2, d["title"])
                    if "leave" not in d["poses"][-1]["id"]:
                        self.assertEqual(last[3] % 360, 0, d["title"])

    def test_it_notices_a_clip_like_the_ones_before(self):
        doc = dict(poses=PUNCH)
        self.assertEqual(ideas.repeats(doc, []), [])
        notes = ideas.repeats(doc, [("A", doc), ("B", doc)])
        self.assertEqual(len(notes), 2)
        self.assertIn("opens on", notes[0])


def tool(_tool, **args):
    out = asyncio.run(api.mcp.call_tool(_tool, args))
    out = out[0] if isinstance(out, tuple) else out
    return "\n".join(c.text for c in out if c.type == "text"), [c for c in out if c.type == "image"]


class Tools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.before = {k: os.environ.get(k) for k in ("ANIMMCP_STATE_DIR", "ANIMMCP_EXPORT_DIR")}
        os.environ["ANIMMCP_STATE_DIR"] = str(Path(cls.folder.name) / "exports" / ".sessions")
        os.environ["ANIMMCP_EXPORT_DIR"] = str(Path(cls.folder.name) / "exports")

    @classmethod
    def tearDownClass(cls):
        for k, v in cls.before.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        api.registry.live.clear()
        cls.folder.cleanup()

    def make(self, name="Punch", poses=PUNCH, **args):
        text, images = tool("animate", name=name, poses=poses, **{"look": "none", **args})
        return re.search(r"session_id=(\w+)", text).group(1), text, images

    def test_animate_makes_a_session_and_shows_it(self):
        sid, text, images = self.make(look="keys")
        self.assertEqual(len(images), 1)
        self.assertIn("f38  hit", text)
        self.assertIn("HIT r_hand", text)
        again, text2, _ = self.make(session_id=sid, name="Other")
        self.assertEqual(again, sid)
        self.assertIn("revision=2", text2)

    def test_reauthoring_a_fork_keeps_its_articulated_rig(self):
        sid, *_ = self.make(rig="r15_native")
        fork = json.loads(tool("fork_session", session_id=sid)[0])["session_id"]
        self.make(session_id=fork, name="NextTake")
        self.assertEqual(api.registry.resolve(fork).plan.rig, "r15_native")
        self.assertEqual(api.registry.resolve(sid).plan.name, "Punch")

    def test_edit_changes_only_what_it_names(self):
        sid, *_ = self.make()
        tool("edit", session_id=sid, set={"hit.body.lean": 31, "coil.hold": 14, "style": "heavy"}, add={"hit.body.turn": -8}, look="none")
        chart, _ = tool("look", session_id=sid, what="chart")
        self.assertIn('"style": "heavy"', chart)
        poses = {p["id"]: p for p in api.registry.resolve(sid).plan.sheet["poses"]}
        self.assertEqual(poses["coil"]["hold"], 14)
        body = sheet.read_body(poses["hit"]["body"], "body")
        self.assertEqual((body["lean"], body["turn"]), (31.0, words.BODY["throw_r"]["turn"] - 8))
        self.assertEqual(poses["ready"], {k: v for k, v in PUNCH[0].items()})
        tool("edit", session_id=sid, insert=[{"after": "hit", "id": "taunt", "in": 10, "arms": "open"}], remove=["coil"], look="none")
        self.assertEqual([p["id"] for p in api.registry.resolve(sid).plan.sheet["poses"]], ["ready", "hit", "taunt", "end"])
        tool("restore_revision", session_id=sid)
        self.assertEqual([p["id"] for p in api.registry.resolve(sid).plan.sheet["poses"]], ["ready", "coil", "hit", "end"])
        text, images = tool("edit", session_id=sid, set={"hit.timing.hips": -2, "hit.timing.r_arm.in": 3}, look="both")
        self.assertTrue(text.startswith("changed: "), text[:80])
        self.assertIn("body -2, r_arm in 3", text)
        self.assertEqual(len(images), 1)
        self.assertIn("impact  root.CFrame", tool("look", session_id=sid, what="hits")[0])
        with self.assertRaisesRegex(Exception, "no pose 'hti'.*hit"):
            tool("edit", session_id=sid, set={"hti.in": 3})
        self.assertEqual(len(api.registry.resolve(sid).plan.sheet["poses"]), 4)

    def test_a_mistake_leaves_the_clip_as_it_was(self):
        sid, *_ = self.make()
        before = json.dumps(api.registry.resolve(sid).plan.to_dict(), sort_keys=True)
        with self.assertRaises(Exception):
            tool("edit", session_id=sid, set={"hit.fx": ["explode"]})
        self.assertEqual(json.dumps(api.registry.resolve(sid).plan.to_dict(), sort_keys=True), before)

    def test_every_way_of_looking(self):
        sid, *_ = self.make()
        for what in ("keys", "action", "strip", "arcs"):
            self.assertEqual(len(tool("look", session_id=sid, what=what)[1]), 1, what)
        self.assertEqual(len(tool("look", session_id=sid, what="pose", pose="hit")[1]), 1)
        self.assertIn("turn lean tilt", tool("look", session_id=sid, what="numbers")[0])
        text, _ = tool("look", session_id=sid, what="viewer")
        page = Path(re.search(r": (.+\.html)", text).group(1)).read_text(encoding="utf-8")
        data = json.loads(re.search(r'id="data">(.*?)</script>', page, re.S).group(1).replace("<\\/", "</"))
        self.assertEqual(data["moves"][0]["takes"][0]["frames"], 91)

    def test_vary_and_react_make_sessions_to_carry_on_with(self):
        sid, *_ = self.make()
        text, images = tool("vary", session_id=sid, ways=list(edit.VARIATIONS[:6]))
        self.assertEqual(len(images), 1)
        ids = re.findall(r"^  ([0-9a-f]{8})  ", text, re.M)
        self.assertEqual(len(ids), 6)
        tool("edit", session_id=ids[0], set={"hit.stop": 12}, look="none")
        text, images = tool("react", session_id=sid)
        self.assertEqual(len(images), 1)
        mate = re.search(r"session ([0-9a-f]{8})", text).group(1)
        text, images = tool("look", session_id=sid, beside=[{"session_id": mate, "at": [0, 5]}])
        self.assertEqual(len(images), 1)

    def test_a_combo_starts_where_the_last_clip_ended(self):
        sid, *_ = self.make(poses=[dict(id="a", arms="guard", legs="fight_l"), {"id": "b", "in": 6, "r_arm": "punch", "body": "throw_r"}])
        _, text, _ = self.make(name="Second", after=sid, poses=[{"id": "c", "in": 6, "l_arm": "hook", "body": "throw_l"}])
        self.assertIn("from", text)
        second = re.search(r"session_id=(\w+)", text).group(1)
        start = api.registry.resolve(second).plan.sheet["poses"][0]
        self.assertEqual((start["r_arm"], start["arms"], start["legs"], start["body"]), ("punch", "guard", "fight_l", "throw_r"))

    def test_taste_and_poses_are_remembered(self):
        self.assertIn("legs under the body", tool("house_style")[0])
        self.assertIn("no clapping", tool("house_style", add="no clapping")[0])
        tool("house_style", save_pose={"name": "God Stance", "body": "tall", "arms": "behind", "legs": "easy"})
        self.assertIn("no clapping", tool("ideas", concept="punch")[0])
        sid, *_ = self.make(poses=[dict(like="god_stance", hold=10), {"id": "x", "in": 10, "like": "pose1", "r_arm": "point"}])
        self.assertEqual(api.registry.resolve(sid).plan.sheet["poses"][0]["arms"], "behind")  # written out, so the clip stands alone
        tool("house_style", remove="no clapping")
        self.assertNotIn("no clapping", tool("house_style")[0])
        with self.assertRaises(Exception):
            tool("house_style", save_pose={"name": "bad", "arms": "gaurd"})

    def test_the_older_tools_say_to_use_edit(self):
        sid, *_ = self.make()
        with self.assertRaisesRegex(Exception, "made with animate.*use edit"):
            tool("edit_poses", session_id=sid, beats=["hit"], set={"pelvis.turn": 10})
        self.assertIn("HIT r_hand", tool("review_motion", session_id=sid)[0])
        self.assertIn('"exported": true', tool("export_for_roblox", session_id=sid, serve=False)[0])

    def test_a_client_is_shown_few_tools_and_can_reach_the_rest(self):
        from mcp import types

        handler = api.mcp._mcp_server.request_handlers[types.ListToolsRequest]
        listed = asyncio.run(handler(types.ListToolsRequest(method="tools/list"))).root.tools
        self.assertEqual({t.name for t in listed}, set(tool_surface.CORE))
        size = sum(len(t.description or "") + len(json.dumps(t.inputSchema)) for t in listed)
        self.assertLess(size, 32000)
        everything = {t.name for t in asyncio.run(api.mcp.list_tools())}
        text, _ = tool("more_tools")
        told = set(re.findall(r"^  (\w+):", text, re.M))
        self.assertEqual(told, everything - set(tool_surface.CORE))
        self.assertIn("session_id", tool("more_tools", name="sample_motion")[0])
        sid, *_ = self.make()
        self.assertIn("turn lean tilt", tool("more_tools", name="sample_motion", args={"session_id": sid})[0])
        with self.assertRaisesRegex(Exception, "no tool 'sample_moton'.*sample_motion"):
            tool("more_tools", name="sample_moton")

    def test_the_manual_is_right(self):
        page = (ROOT / "assets" / "docs" / "animate.md").read_text(encoding="utf-8")
        for effect in fx.EFFECTS:
            self.assertIn(f"`{effect}`", page)
        for move in sheet.MOVES:
            self.assertIn(f"`{move}`", page)
        self.assertIn("## Fixing", tool("guide", topic="fixing")[0])
        for example in json.loads((ROOT / "assets" / "stage" / "examples.json").read_text(encoding="utf-8")):
            self.assertIn('"poses"', json.dumps(example))
            self.assertIn("poses: [", tool("guide", topic="examples", section=example["name"])[0])
        doc = next(t.description for t in asyncio.run(api.mcp.list_tools()) if t.name == "animate")
        for move in sheet.MOVES:
            self.assertIn(move, doc)
        for style in sheet.STYLES:
            self.assertIn(style, doc)
        for effect in fx.EFFECTS:
            self.assertIn(effect, doc)
        everything = {*words.ARMS, *words.BODY, *words.STANCES, *words.HEAD, *words.LEG1}
        for line in re.findall(r"(?:body|arms|legs|head)[^\n]*: ([a-z_ ]+?)(?:\.\.\.|;|,|\n)", doc):
            for word in line.split():
                if "_" in word and len(word) > 3:
                    self.assertTrue(word in everything or word[:-2] + "_r" in everything, word)

    def test_pictures_need_numpy_and_nothing_else(self):
        self.assertTrue(draw.available())
        rig = LIB.rig("r15_native")
        _, prog, bake = program(PUNCH, "r15_native")
        take = viewer.take(rig, prog, bake)
        self.assertEqual(len(take["boxes"]), 15)
        self.assertEqual(len(take["tips"]), 4)


if __name__ == "__main__":
    unittest.main()
