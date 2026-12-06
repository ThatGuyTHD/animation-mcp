"""Video reference to key poses (M8), on synthetic landmark tracks: a human-proportioned body posed by
known parameters, so key times, the body controls and the R6 limb directions have ground truth."""

import codecs
import json
import math
import random
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from animation_mcp import kinematics as K
from animation_mcp import server as api
from animation_mcp import video_reference as VR
from animation_mcp.body_pose import body_rotation
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from test_game_context import call
from test_scene_context import ContextBase

FFMPEG = shutil.which("ffmpeg") or (r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"
                                    if Path(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe").is_file() else None)
SIZES = dict(hip=0.1, shoulder=0.18, torso=0.5, upper_arm=0.29, forearm=0.27, thigh=0.44, shin=0.43, neck=0.12,
             head=0.11)


def _limb(direction, upper, lower, bend_deg, pole):
    d = K.vnorm(direction)
    reach = math.sqrt(upper ** 2 + lower ** 2 + 2 * upper * lower * math.cos(math.radians(bend_deg)))
    a = math.acos(max(-1.0, min(1.0, (upper ** 2 + reach ** 2 - lower ** 2) / (2 * upper * reach))))
    side = K.vsub(pole, K.vscale(d, K.vdot(pole, d)))
    side = K.vnorm(side) if K.vlen(side) > 1e-9 else (1.0, 0.0, 0.0)
    return K.vadd(K.vscale(d, upper * math.cos(a)), K.vscale(side, upper * math.sin(a))), K.vscale(d, reach)


def body_points(p):
    """Landmarks for pose parameters: yaw (facing, deg right of -Z), torso (turn, lean, tilt) relative to the
    facing, hip (x, z), limbs {key: (direction in the torso frame, bend deg)}, head (turn, nod), air."""
    s = SIZES
    yaw = K.q_axis_angle((0, 1, 0), math.radians(-p["yaw"]))
    q = K.qmul(yaw, body_rotation(*p["torso"]))
    hip = (p["hip"][0], 1.0, p["hip"][1])
    out = {}
    for side, sign in (("left", -1.0), ("right", 1.0)):
        out[f"{side}_hip"] = K.vadd(hip, K.qrot(q, (sign * s["hip"], 0.0, 0.0)))
        out[f"{side}_shoulder"] = K.vadd(hip, K.qrot(q, (sign * s["shoulder"], s["torso"], 0.0)))
    for key, (root, mid, end, upper, lower, pole) in {
            "right_hand": ("right_shoulder", "right_elbow", "right_wrist", s["upper_arm"], s["forearm"], (0, 0, 1)),
            "left_hand": ("left_shoulder", "left_elbow", "left_wrist", s["upper_arm"], s["forearm"], (0, 0, 1)),
            "right_foot": ("right_hip", "right_knee", "right_ankle", s["thigh"], s["shin"], (0, 0, -1)),
            "left_foot": ("left_hip", "left_knee", "left_ankle", s["thigh"], s["shin"], (0, 0, -1))}.items():
        direction, bend = p["limbs"][key]
        joint, tip = _limb(direction, upper, lower, bend, pole)
        out[mid] = K.vadd(out[root], K.qrot(q, joint))
        out[end] = K.vadd(out[root], K.qrot(q, tip))
    for side in ("left", "right"):
        ankle = out[f"{side}_ankle"]
        out[f"{side}_heel"] = K.vadd(ankle, K.vadd((0, -0.07, 0), K.qrot(yaw, (0, 0, 0.05))))
        out[f"{side}_foot_index"] = K.vadd(ankle, K.vadd((0, -0.06, 0), K.qrot(yaw, (0, 0, -0.15))))
    head_q = K.qmul(q, body_rotation(p["head"][0], p["head"][1], 0.0))
    centre = K.vadd(K.vadd(hip, K.qrot(q, (0.0, s["torso"] + s["neck"], 0.0))), K.qrot(head_q, (0.0, s["head"], 0.0)))
    for side, sign in (("left", -1.0), ("right", 1.0)):
        out[f"{side}_ear"] = K.vadd(centre, K.qrot(head_q, (sign * 0.075, 0.0, 0.0)))
        out[f"{side}_eye"] = K.vadd(centre, K.qrot(head_q, (sign * 0.03, 0.0, -0.08)))
    out["nose"] = K.vadd(centre, K.qrot(head_q, (0.0, -0.02, -0.1)))
    low = min(out[n][1] for n in ("left_heel", "right_heel", "left_foot_index", "right_foot_index"))
    return {n: (v[0], v[1] + p.get("air", 0.0) - low, v[2]) for n, v in out.items()}  # on the floor


def frames_between(keys, noise=0.0, seed=1, visibility=None):
    """Every parameter eased (smoothstep) from key to key, so the body stops at each key. visibility:
    optional f(frame, name) -> visibility (0.99 otherwise)."""
    rng = random.Random(seed)

    def mix(a, b, w):
        lerp = lambda x, y: x + (y - x) * w  # noqa: E731
        return dict(yaw=lerp(a["yaw"], b["yaw"]), torso=[lerp(x, y) for x, y in zip(a["torso"], b["torso"])],
                    hip=[lerp(x, y) for x, y in zip(a["hip"], b["hip"])], air=lerp(a.get("air", 0), b.get("air", 0)),
                    head=[lerp(x, y) for x, y in zip(a["head"], b["head"])],
                    limbs={k: (K.vnorm(K.vadd(K.vscale(K.vnorm(a["limbs"][k][0]), 1 - w), K.vscale(K.vnorm(b["limbs"][k][0]), w))),
                               lerp(a["limbs"][k][1], b["limbs"][k][1])) for k in a["limbs"]})
    poses = []
    for a, b in zip(keys, keys[1:]):
        for f in range(a["frame"], b["frame"]):
            u = (f - a["frame"]) / (b["frame"] - a["frame"])
            poses.append(body_points(mix(a, b, u * u * (3 - 2 * u))))
    poses.append(body_points(keys[-1]))
    return [{n: (v[0] + rng.gauss(0, noise), v[1] + rng.gauss(0, noise), v[2] + rng.gauss(0, noise),
                 visibility(f, n) if visibility else 0.99)
             for n, v in pts.items()} for f, pts in enumerate(poses)]


STAND = dict(yaw=180.0, torso=[0, 0, 0], hip=[0, 0], head=[0, 0],
             limbs={"right_hand": ((0.05, -1, 0), 10), "left_hand": ((-0.05, -1, 0), 10),
                    "right_foot": ((0.02, -1, 0), 2), "left_foot": ((-0.02, -1, 0), 2)})
THROW = [
    dict(STAND, frame=0),
    dict(frame=14, yaw=180.0, torso=[35, -8, 4], hip=[0.02, 0.03], head=[-25, 5],
         limbs={"right_hand": ((0.4, 0.5, 0.75), 35), "left_hand": ((-0.5, -0.3, -0.8), 20),
                "right_foot": ((0.15, -1, 0.05), 25), "left_foot": ((-0.15, -1, -0.05), 25)}),
    dict(frame=22, yaw=180.0, torso=[-40, 25, -6], hip=[-0.05, -0.12], head=[10, 15],
         limbs={"right_hand": ((0.05, 0.1, -1.0), 5), "left_hand": ((-0.3, -0.8, 0.5), 30),
                "right_foot": ((0.1, -1, 0.35), 20), "left_foot": ((-0.1, -1, -0.3), 15)}),
    dict(frame=34, yaw=180.0, torso=[-55, 35, -10], hip=[-0.08, -0.18], head=[20, 25],
         limbs={"right_hand": ((-0.5, -0.7, -0.4), 15), "left_hand": ((-0.2, -0.9, 0.3), 30),
                "right_foot": ((0.05, -1, 0.4), 25), "left_foot": ((-0.1, -1, -0.25), 20)}),
    dict(STAND, frame=52)]
# a deep crouch, reaching forward: the knees bent 110 deg, the hip-to-ankle lines well off vertical
CROUCH = dict(yaw=180.0, torso=[0, 30, 0], hip=[0, 0.02], head=[0, -15],
              limbs={"right_hand": ((0.15, -0.4, -1.0), 15), "left_hand": ((-0.15, -0.4, -1.0), 15),
                     "right_foot": ((0.15, -0.75, 0.55), 110), "left_foot": ((-0.15, -0.75, 0.55), 110)})


def angle(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(K.vnorm(a), K.vnorm(b))))))


def lowest_corner(rig, pos, rot):
    """The lowest corner of any measured R6 part (studs; the floor is 0)."""
    low = math.inf
    for part, data in rig.raw.get("parts", {}).items():
        if part not in rot or "size" not in data:
            continue
        rest = data.get("rest_cframe")
        q = K.qmul(rot[part], K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY)
        centre = K.vadd(pos[part], K.qrot(rot[part], K.vsub(tuple(data["center"]), rig.pivot(part))))
        sx, sy, sz = data["size"]
        low = min(low, min(K.vadd(centre, K.qrot(q, (dx * sx / 2, dy * sy / 2, dz * sz / 2)))[1]
                           for dx in (-1, 1) for dy in (-1, 1) for dz in (-1, 1)))
    return low


class Track(unittest.TestCase):
    def test_a_track_is_validated(self):
        good = VR.write_track(30.0, frames_between(THROW[:2]))
        self.assertEqual(len(VR.read_track(good)["frames"]), 15)
        bad = [({**good, "format": "x"}, "format"), ({**good, "fps": 0}, "fps"), ({**good, "fps": 0.001}, "at least 1"),
               ({**good, "frames": good["frames"][:2]}, "at least 3"), ({**good, "fps": 1e9}, "at most"),
               ({**good, "frames": [[[1e300, 0, 0, 1]] * len(good["joints"])] * 3}, "within 10000"),
               ({**good, "joints": [j for j in good["joints"] if j != "left_wrist"]}, "left_wrist"),
               ({**good, "frames": [[[0, 0]] * len(good["joints"])] * 3}, "a point is"),
               ({**good, "source": "clip.mp4"}, "source is an object")]
        for data, message in bad:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                VR.read_track(data)

    def test_a_track_whose_legs_never_straighten_measures_them_along_the_bones(self):
        squat = dict(STAND, frame=0, limbs=dict(STAND["limbs"], right_foot=((0.1, -1, 0.4), 110),
                                                 left_foot=((-0.1, -1, 0.4), 110)))
        held = frames_between([squat, dict(squat, frame=20)])
        straight = VR.leg_length(frames_between([dict(STAND, frame=0), dict(STAND, frame=20)]))
        self.assertEqual(VR.check_conventions(held), [])  # not taken for another unit
        self.assertLess(abs(VR.leg_length(held) - straight) / straight, 0.05)  # nor drafted at twice the size

    def test_a_track_whose_axes_or_sides_break_the_format_is_refused(self):
        frames = frames_between(THROW)
        self.assertEqual(VR.check_conventions(frames), [])
        upside_down = [{n: (v[0], -v[1], -v[2], v[3]) for n, v in f.items()} for f in frames]  # +Y down
        with self.assertRaisesRegex(ValueError, "points down"):
            VR.check_conventions(upside_down)
        mirrored = [{n: (v[0], v[1], -v[2], v[3]) for n, v in f.items()} for f in frames]
        with self.assertRaisesRegex(ValueError, "mirrored"):
            VR.check_conventions(mirrored)
        side = {"left": "right", "right": "left"}
        swapped = [{side.get(n.split("_", 1)[0], n.split("_", 1)[0]) + n[len(n.split("_", 1)[0]):]: v
                    for n, v in f.items()} for f in frames]
        with self.assertRaisesRegex(ValueError, "swapped"):
            VR.check_conventions(swapped)
        no_nose = [{n: v for n, v in f.items() if n != "nose"} for f in mirrored]  # the toes and knees vote too
        with self.assertRaisesRegex(ValueError, "mirrored"):
            VR.check_conventions(no_nose)
        for factor, unit in ((100.0, "centimetres"), (1 / 0.28, "studs"), (0.25, "image")):
            scaled = [{n: (v[0] * factor, v[1] * factor, v[2] * factor, v[3]) for n, v in f.items()} for f in frames]
            with self.subTest(unit=unit), self.assertRaisesRegex(ValueError, "coordinates are metres"):
                VR.check_conventions(scaled)
        # a handstand stands on its hands (the wrists below the head): not a track with +Y down
        handstand = [{n: (v[0], 2.2 - v[1], -v[2], v[3]) for n, v in f.items()} for f in frames_between([dict(STAND, frame=0), dict(
            STAND, frame=10, limbs=dict(STAND["limbs"], right_hand=((0.1, 1, 0), 5), left_hand=((-0.1, 1, 0), 5)))])]
        handstand = [{n: (v[0], v[1] - min(p[1] for p in f.values()), v[2], v[3]) for n, v in f.items()} for f in handstand]
        self.assertEqual(VR.check_conventions(handstand[6:]), [])

    def test_a_track_that_holds_its_hips_still_gets_its_travel_back(self):
        # the hips sway over still feet, then the left foot steps 0.3 m forward while the right holds them
        base = body_points(dict(STAND, frame=0))
        frames = []
        for t in range(31):
            u = min(1.0, t / 10)
            v = min(1.0, max(0.0, (t - 10) / 10))
            hip = (0.1 * u, 0.0, -0.15 * v)
            left = (0.0, 0.1 * math.sin(math.pi * v), -0.3 * v)
            frame = {}
            for n, p in base.items():
                if n.startswith("left_") and n.split("_", 1)[1] in ("ankle", "heel", "foot_index"):
                    shift = left
                elif n.startswith("right_") and n.split("_", 1)[1] in ("ankle", "heel", "foot_index"):
                    shift = (0.0, 0.0, 0.0)
                elif n.endswith("_knee"):
                    shift = K.vscale(K.vadd(hip, left if n.startswith("left") else (0.0, 0.0, 0.0)), 0.5)
                else:
                    shift = hip
                frame[n] = (*K.vadd(p, shift), 0.99)
            frames.append(frame)
        centred = [{n: (v[0] - h[0], v[1] - h[1], v[2] - h[2], v[3]) for n, v in f.items()}
                   for f in frames for h in [VR.midpoint(f, "left_hip", "right_hip")]]
        self.assertTrue(VR.hips_held(centred))
        self.assertFalse(VR.hips_held(frames))
        rebuilt = VR.rebuild_travel(centred)
        start = VR.midpoint(frames[0], "left_hip", "right_hip")
        for f in range(31):  # the hips travel as the subject's did, at the same height over the floor
            here, truth = VR.midpoint(rebuilt[f], "left_hip", "right_hip"), VR.midpoint(frames[f], "left_hip", "right_hip")
            self.assertLess(math.hypot(here[0] - (truth[0] - start[0]), here[2] - (truth[2] - start[2])), 0.005, f)
            self.assertAlmostEqual(here[1], truth[1], delta=0.005)
        right = [VR.point(f, "right_heel") for f in rebuilt]  # the right foot stands still throughout
        self.assertLess(max(math.dist((a[0], a[2]), (right[0][0], right[0][2])) for a in right), 0.005)
        left = VR.point(rebuilt[30], "left_heel"), VR.point(rebuilt[0], "left_heel")
        self.assertAlmostEqual(left[1][2] - left[0][2], 0.3, delta=0.005)  # the step, 0.3 m forward

    def test_short_gaps_are_bridged_and_long_ones_stay_missing(self):
        def lost(f, name):
            return 0.1 if (name == "right_wrist" and 10 <= f <= 12) or (name == "left_wrist" and 20 <= f <= 29) else 0.99
        clean, frames = frames_between(THROW), frames_between(THROW, visibility=lost)
        filled, spans = VR.fill_gaps(frames, 4)
        self.assertEqual(spans, {"right_wrist": [[10, 12]]})
        self.assertIsNone(VR.point(filled[25], "left_wrist"))
        # a straight line between the frames on either side that see it
        a, b = VR.point(clean[9], "right_wrist"), VR.point(clean[13], "right_wrist")
        for f in range(10, 13):
            self.assertLess(K.vdist(VR.point(filled[f], "right_wrist"), K.vlerp(a, b, (f - 9) / 4)), 1e-12)

    def test_a_camera_pitched_down_is_levelled(self):
        rig = Library().rig("r6_classic")
        q = K.q_axis_angle((1, 0, 0), math.radians(20))  # the camera's view of a body seen from 20 deg above
        seen = [{n: (*K.qrot(q, v[:3]), v[3]) for n, v in f.items()} for f in frames_between(THROW)]
        tilted = VR.controls(seen[0], VR.Reference(seen, 0, rig))["body"]["pelvis"]
        self.assertAlmostEqual(tilted["lean"], 20.0, delta=0.01)  # the body reads as leaning toward the camera
        level = VR.level(seen, 20.0)
        upright = VR.controls(level[0], VR.Reference(level, 0, rig))["body"]["pelvis"]
        self.assertEqual([upright["turn"], upright["lean"], upright["tilt"]], [0.0, 0.0, 0.0])


class Keys(unittest.TestCase):
    def test_keys_land_on_the_poses_within_two_frames_with_noise(self):
        truth = [k["frame"] for k in THROW]
        for noise in (0.0, 0.01):
            with self.subTest(noise=noise):
                keys = VR.pick_keys(frames_between(THROW, noise=noise), 30.0)["keys"]
                self.assertEqual(len(keys), len(truth), keys)
                self.assertLessEqual(max(abs(a - b) for a, b in zip(keys, truth)), 1 if noise == 0 else 2, keys)

    def test_a_hold_keys_its_arrival_and_holds_to_its_departure_under_noise(self):
        held = [THROW[0], THROW[1], dict(THROW[1], frame=26), dict(THROW[2], frame=34), dict(THROW[4], frame=50)]
        for noise in (0.0, 0.01):
            with self.subTest(noise=noise):
                picked = VR.pick_keys(frames_between(held, noise=noise), 30.0)
                arrival = min(picked["holds"], key=lambda k: abs(k - 14))
                self.assertLessEqual(abs(arrival - 14), 1 if noise == 0 else 2, picked)
                self.assertLessEqual(abs(picked["holds"][arrival] - 26), 1 if noise == 0 else 2, picked)
                self.assertFalse([k for k in picked["keys"] if 16 < k < 26], picked)  # nothing keyed inside the hold
                self.assertTrue(any(abs(t - 26) <= 2 for t in VR.key_times(picked)), picked)

    def test_a_fast_in_slow_out_extreme_stays_on_its_frame(self):
        wind = dict(THROW[1], frame=12)
        strike = dict(THROW[2], frame=16)  # 4 frames in, 18 frames out
        keys = VR.pick_keys(frames_between([THROW[0], wind, strike, dict(THROW[4], frame=34)]), 30.0)["keys"]
        self.assertEqual(keys, [0, 12, 16, 34])

    def test_a_head_leading_a_turn_is_a_key(self):
        look = dict(STAND, frame=8, head=[40, 0])               # the head turns alone
        turned = dict(STAND, frame=22, yaw=225.0, head=[0, 0])  # then the body follows
        picked = VR.pick_keys(frames_between([dict(STAND, frame=0), look, turned, dict(turned, frame=40)]), 30.0)
        self.assertTrue(any(abs(k - 8) <= 2 for k in picked["keys"]), picked["keys"])
        self.assertTrue(any(abs(k - 22) <= 2 for k in VR.key_times(picked)), picked)

    def test_a_body_held_while_the_head_turns_is_no_hold(self):
        looking = [dict(STAND, frame=0), dict(STAND, frame=12), dict(STAND, frame=30, head=[40, 0]),
                   dict(STAND, frame=42, head=[40, 0])]
        for noise in (0.0, 0.01):
            with self.subTest(noise=noise):
                picked = VR.pick_keys(frames_between(looking, noise=noise), 30.0)
                self.assertFalse([a for a, d in picked["holds"].items() if a <= 16 and d >= 26], picked)

    def test_a_still_clip_is_one_key_holding_to_the_end(self):
        for noise in (0.0, 0.01):
            with self.subTest(noise=noise):
                picked = VR.pick_keys(frames_between([dict(STAND, frame=0), dict(STAND, frame=29)], noise=noise), 30.0)
                self.assertEqual((picked["keys"], picked["holds"]), ([0], {0: 29}))
                self.assertEqual(VR.key_times(picked), [0, 29])

    def test_a_hold_lasting_to_the_end_ends_the_clip_instead_of_a_raw_last_key(self):
        settle = [dict(STAND, frame=0), dict(THROW[1], frame=10), dict(STAND, frame=22), dict(STAND, frame=40)]
        for noise in (0.0, 0.01):
            with self.subTest(noise=noise):
                picked = VR.pick_keys(frames_between(settle, noise=noise), 30.0)
                self.assertNotIn(40, picked["keys"])
                last = picked["keys"][-1]
                self.assertLessEqual(abs(last - 22), 2, picked["keys"])
                self.assertEqual(picked["holds"][last], 40)

    def test_a_larger_min_gap_folds_a_hold_into_the_first_key_only_when_the_clip_starts_in_it(self):
        # a fast move into a hold arriving within min_gap of the start: key 0 keeps frame 0's own pose
        moving = [dict(STAND, frame=0), dict(THROW[1], frame=8), dict(THROW[1], frame=24), dict(STAND, frame=36)]
        picked = VR.pick_keys(frames_between(moving), 30.0, min_gap=0.5)
        self.assertNotIn(0, picked["holds"], picked)
        default = VR.pick_keys(frames_between(moving), 30.0)
        self.assertTrue(any(abs(k - 8) <= 2 for k in default["holds"]), default)  # the hold itself is found

    def test_jitter_is_measured_from_the_track(self):
        self.assertLess(max(VR.jitter(frames_between(THROW))), 0.001)  # a fast clean throw is not jitter
        for noise in (0.005, 0.02):
            with self.subTest(noise=noise):
                measured = VR.jitter(frames_between(THROW, noise=noise))
                self.assertTrue(all(0.8 * noise < x < 1.3 * noise for x in measured), measured)


class Controls(unittest.TestCase):
    def test_the_torso_head_and_limbs_come_back_exactly(self):
        rig = Library().rig("r6_classic")
        frames = frames_between(THROW)
        ref = VR.Reference(frames, 0, rig)
        self.assertAlmostEqual(ref.yaw, 180.0, places=6)
        for key in THROW:
            c = VR.controls(frames[key["frame"]], ref)
            pelvis, head = c["body"]["pelvis"], c["body"]["head"]
            self.assertEqual([pelvis["turn"], pelvis["lean"], pelvis["tilt"]], [float(v) for v in key["torso"]])
            self.assertEqual([head["turn"], head["nod"]], [float(v) for v in key["head"]])
            torso = K.qmul(ref.q0, VR.torso_rotation(frames[key["frame"]]))
            for limb, (direction, _) in key["limbs"].items():
                measured = K.qrot(K.qconj(torso), tuple(c["measured"][limb]))
                self.assertLess(angle(measured, direction), 1e-4, limb)

    def test_a_lifted_leg_swings_only_as_far_as_the_floor_needs_and_the_limit_allows(self):
        down, ahead = (0.0, -1.0, 0.0), (0.0, 0.0, -1.0)

        def corner(d):  # a 2-stud leg's tip below its hip: it rises as the leg swings up
            return 2.0 * d[1]

        def swung(d):
            return math.degrees(math.acos(max(-1.0, min(1.0, -d[1]))))

        limit = math.radians(VR.SWING_LIMIT)
        near = VR._swing_up(corner, down, ahead, -1.97, limit)  # clears at acos(0.985) = 9.9 deg: the least that does
        self.assertAlmostEqual(swung(near), math.degrees(math.acos(0.985)), places=3)
        self.assertLess(near[2], 0.0)  # forward, in the plane it was given
        far = VR._swing_up(corner, down, ahead, -1.9, limit)  # needs 18.2 deg: the limit, no further
        self.assertAlmostEqual(swung(far), VR.SWING_LIMIT, places=3)
        self.assertLess(corner(far), -1.9)

    def test_aiming_straight_along_the_reversed_axis_holds_for_either_side(self):
        for effector in ((0.5, -1.5, 0.0), (-0.5, -1.5, 0.0), (0.0, -2.0, 0.0)):  # right arm, left arm, a leg
            aim = VR.aim_for_axis(effector, (0.0, -1.0, 0.0), (0.0, 1.0, 0.0))  # straight up: a half turn
            self.assertLess(angle(K.qrot(K.q_from_to(effector, aim), (0.0, -1.0, 0.0)), (0.0, 1.0, 0.0)), 0.5, effector)

    def test_aiming_holds_for_a_limb_in_its_rest_plane(self):
        effector, axis = (0.5, -1.5, 0.0), (0.0, -1.0, 0.0)  # the rest plane is z = 0
        for wanted in [K.vnorm((0.3, -1.0, 0.0)), K.vnorm((-0.6, -1.0, 0.0)), K.vnorm((0.9, 0.2, 0.0)), (0.0, -1.0, 0.0)]:
            aim = VR.aim_for_axis(effector, axis, wanted)
            self.assertLess(angle(K.qrot(K.q_from_to(effector, aim), axis), wanted), 1e-4, wanted)

    def test_holds_end_a_whole_output_frame_before_the_next_key(self):
        rig = Library().rig("r6_classic")
        frames = frames_between([dict(k, frame=2 * k["frame"]) for k in THROW])  # a 60 fps track
        ref = VR.Reference(frames, 0, rig)
        poses, _ = VR.poses_for(frames, 60.0, [0, 28, 44], ref, holds={28: 43}, out_fps=30)
        held = next(p for p in poses if p["id"] == "key_28")
        self.assertLessEqual(held["time"] + held["hold"], 44 / 60 - 1 / 30 + 1e-9)
        _, rows = VR.poses_for(frames, 60.0, [0, 28, 29, 44], ref, out_fps=30)
        self.assertIn("within one 30 fps frame", next(r for r in rows if r["frame"] == 29)["skipped"])

    def test_aiming_puts_the_part_axis_on_the_wanted_direction(self):
        effector, axis = (0.5, -1.5, 0.0), (0.0, -1.0, 0.0)  # an R6 arm: pivot to tip, and its length
        rng = random.Random(4)
        for _ in range(50):
            wanted = K.vnorm((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1)))
            aim = VR.aim_for_axis(effector, axis, wanted)
            self.assertLess(angle(K.qrot(K.q_from_to(effector, aim), axis), wanted), 1e-4)


class Tool(ContextBase):
    def track(self, frames, name="throw", source=None, fps=30.0):
        path = Path(self.temp.name) / f"{name}.landmarks.json"
        path.write_text(json.dumps(VR.write_track(fps, frames, source or {"note": "synthetic"})))
        return path

    def drafted(self, frames=None, name="throw", source=None, track_fps=30.0, **args):
        path = self.track(frames if frames is not None else frames_between(THROW, noise=0.005), name, source, track_fps)
        result = call("import_video_reference", source=str(path), engine="fallback", **args)
        return json.loads(result[1]), json.loads(result[-1])

    def solved_pose(self, out, frame):
        """The R6 pose solved at a key's video frame: the rig, world positions and rotations."""
        call("solve_animation", session_id=out["session_id"])
        s = api.registry.live[out["session_id"]]
        rig, f = s.lib.rig("r6_classic"), s.program.beat_frames[f"key_{frame}"]
        pos, rot = world_transforms(rig, {j: s.bake.local_quats[j][f] for j in s.bake.joints}, s.bake.root_pos[f])
        return rig, pos, rot

    def test_a_landmark_track_drafts_r6_key_poses_whose_limbs_follow_the_video(self):
        out, meta = self.drafted(name="throw_ref")
        self.assertEqual(out["session_id"], meta["session_id"])
        self.assertEqual(out["key_selection"], "detected")
        frames = [k["frame"] for k in out["keys"]]
        self.assertLessEqual(max(abs(a - b) for a, b in zip(frames, [k["frame"] for k in THROW])), 2)
        self.assertEqual(out["key_times"], frames)
        errors = [(limb, v) for k in out["keys"] for limb, v in k["limb_error_deg"].items()]
        self.assertLess(max(v for limb, v in errors if limb.endswith("hand")), 0.5)  # the raw landmarks, as given
        self.assertLessEqual(max(v for limb, v in errors if limb.endswith("foot")), VR.PLANT_TILT)  # planted legs lean
        # the brief's acceptance: every limb within 25 deg of the video's (a lifted leg the floor would cut swings
        # SWING_LIMIT at most); and at no key does a solved leg stand through the floor
        self.assertLess(max(v for _, v in errors), 25.0)
        from animation_mcp.world_feet import lowest_corner

        for key in out["keys"]:
            rig, pos, rot = self.solved_pose(out, key["frame"])
            for leg in ("Right Leg", "Left Leg"):
                self.assertGreater(lowest_corner(rig, leg, pos, rot)[1], -0.01, (key["frame"], leg))
        self.assertTrue(all(k["head_error_deg"] < 5.0 for k in out["keys"]))
        self.assertTrue(Path(out["files"]["sheet"]).is_file())
        landmarks = VR.read_track(json.loads(Path(out["files"]["landmarks"]).read_text()))
        self.assertEqual(len(landmarks["frames"]), 53)
        plan = call("get_plan", session_id=out["session_id"])["plan"]
        self.assertEqual([b["id"] for b in plan["beats"]], [f"key_{f}" for f in frames])
        self.assertEqual(plan["rig"], "r6_classic")
        solved = call("solve_animation", session_id=out["session_id"])
        self.assertEqual(solved["frames"], round(frames[-1] / 30.0 * 60) + 1)

    def test_keys_given_by_frame_and_a_trimmed_span_keep_their_video_frame_names(self):
        out, _ = self.drafted(keys=[14, 22, 34], start=0.3, end=1.2)
        self.assertEqual(out["key_selection"], "given")
        self.assertEqual([(k["frame"], k["id"]) for k in out["keys"]], [(14, "key_14"), (22, "key_22"), (34, "key_34")])
        self.assertEqual(out["frames_used"], [9, 36])
        self.assertEqual([k["time"] for k in out["keys"]], [0.0, round(8 / 30, 4), round(20 / 30, 4)])
        with self.assertRaisesRegex(ValueError, "outside the frames used"):
            self.drafted(keys=[2, 14], start=0.3)

    def test_a_deep_crouch_stands_on_rigid_legs_aimed_along_the_video(self):
        crouch = [dict(STAND, frame=0), dict(CROUCH, frame=15), dict(CROUCH, frame=30), dict(STAND, frame=45)]
        out, _ = self.drafted(frames_between(crouch), name="crouch")
        key = next(k for k in out["keys"] if abs(k["frame"] - 15) <= 2)
        self.assertLessEqual(abs(key["hold_until"] - 30), 1, key)
        self.assertLess(max(key["limb_error_deg"].values()), 0.5)  # the legs, too: no refit to the floor
        self.assertTrue(any("rigid R6 legs cannot bend" in n for n in key["notes"]), key)
        rig, pos, rot = self.solved_pose(out, key["frame"])
        self.assertAlmostEqual(lowest_corner(rig, pos, rot), VR.HOVER, delta=1e-3)
        hips = K.vscale(K.vadd(pos["Right Leg"], pos["Left Leg"]), 0.5)
        self.assertLess(math.hypot(hips[0], hips[2] + 0.02 * out["scale_studs_per_metre"]), 0.1)  # not thrown

    def test_feet_the_video_plants_stay_on_their_spots_between_keys(self):
        turning = [dict(STAND, frame=0), dict(STAND, frame=15, torso=[25, 0, 0]),
                   dict(STAND, frame=30, torso=[-25, 0, 0]), dict(STAND, frame=45)]
        frames = frames_between(turning)
        feet = [n for n in frames[0] if n.split("_", 1)[-1] in ("knee", "ankle", "heel", "foot_index")]
        frames = [dict(f, **{n: frames[0][n] for n in feet}) for f in frames]  # the hips turn over still feet
        out, _ = self.drafted(frames, name="planted")
        self.assertEqual(sorted(p["foot"] for p in out["plants"]), ["left", "right"])
        self.assertTrue(all(p["max_slide"] < 0.01 for p in out["plants"]), out["plants"])
        call("solve_animation", session_id=out["session_id"])
        s = api.registry.live[out["session_id"]]
        rig = s.lib.rig("r6_classic")
        for leg in ("Right Leg", "Left Leg"):
            tips = []
            for f in range(s.bake.frames):
                pos, rot = world_transforms(rig, {j: s.bake.local_quats[j][f] for j in s.bake.joints}, s.bake.root_pos[f])
                tip = K.vadd(pos[leg], K.qrot(rot[leg], tuple(rig.leaf_tail(leg))))
                tips.append((tip[0], tip[2]))
            self.assertLess(max(math.dist(a, b) for a in tips for b in tips), 0.02, leg)  # unplanted: about 0.5
        legs = [v for k in out["keys"] for limb, v in k["limb_error_deg"].items() if limb.endswith("foot")]
        self.assertLessEqual(max(legs), VR.PLANT_TILT)

    def test_a_fast_track_drafts_at_a_slower_output_rate(self):
        doubled = frames_between([dict(k, frame=2 * k["frame"]) for k in THROW], noise=0.005)  # 60 fps
        for out_fps in (30, 24):
            with self.subTest(fps=out_fps):
                out, _ = self.drafted(doubled, name=f"fast{out_fps}", track_fps=60.0, fps=out_fps)
                self.assertEqual(out["video_fps"], 60.0)
                call("solve_animation", session_id=out["session_id"])

    def test_a_track_saved_under_another_extension_reads_as_a_track(self):
        path = self.track(frames_between(THROW), "renamed")
        renamed = path.with_suffix(".landmarks")
        path.rename(renamed)
        out = json.loads(call("import_video_reference", source=str(renamed), engine="fallback")[1])
        self.assertEqual(out["key_selection"], "detected")
        hidden = frames_between(THROW, visibility=lambda f, n: 0.1 if n.endswith("hip") else 0.99)
        with self.assertRaisesRegex(ValueError, "no frame shows the torso"):
            self.drafted(hidden, name="no_torso")

    def test_a_track_file_with_a_byte_order_mark_reads(self):
        path = self.track(frames_between(THROW), "bom")
        path.write_bytes(codecs.BOM_UTF8 + path.read_bytes())
        out = json.loads(call("import_video_reference", source=str(path), engine="fallback")[1])
        self.assertEqual(out["key_selection"], "detected")

    def test_feet_in_the_air_keep_the_body_in_the_air(self):
        jump = [dict(STAND, frame=0), dict(STAND, frame=12, air=0.3), dict(STAND, frame=24)]
        out, _ = self.drafted(frames_between(jump), name="jump")
        first = [p for p in out["plants"] if p["start"] == 0]
        self.assertEqual(len(first), 2)
        self.assertTrue(all(p["end"] <= 12 for p in first), first)  # held until the video's feet leave the floor
        key = next(k for k in out["keys"] if abs(k["frame"] - 12) <= 1)
        rig, pos, rot = self.solved_pose(out, key["frame"])
        self.assertAlmostEqual(lowest_corner(rig, pos, rot), 0.3 * out["scale_studs_per_metre"] + VR.HOVER, delta=0.03)

    def test_what_the_estimator_lost_is_bridged_borrowed_or_reported(self):
        def lost(f, name):
            if name == "right_wrist" and 12 <= f <= 13:
                return 0.1   # bridged
            if name == "left_wrist" and 18 <= f <= 23:
                return 0.1   # longer than 0.15 s: the key at 22 borrows it from frame 24
            if name == "right_ankle" and 28 <= f <= 40:
                return 0.1   # the key at 34 does not see it
            if name in ("left_hip", "left_shoulder") and 9 <= f <= 14:
                return 0.1   # the torso, past bridging: the key at 14 takes frame 15
            return 0.99
        out, _ = self.drafted(frames_between(THROW, visibility=lost), name="lost", keys=[0, 14, 22, 34, 52])
        rows = {k["frame"]: k for k in out["keys"]}
        self.assertEqual(out["bridged"]["right_wrist"], [[12, 13]])
        self.assertEqual(rows[14]["landmarks_from"], 15)
        self.assertEqual(rows[22]["borrowed"], {"left_hand": 24})
        self.assertEqual(rows[34]["unseen"], ["right_foot"])
        self.assertNotIn("right_foot", rows[34]["limb_error_deg"])
        beat = next(b for b in call("get_plan", session_id=out["session_id"])["plan"]["beats"] if b["id"] == "key_34")
        self.assertNotIn("right_foot", beat["body"])  # it keeps its pose from the key before
        hidden = frames_between(THROW, visibility=lambda f, n: 0.1 if n == "left_hip" and f >= 30 else 0.99)
        out, _ = self.drafted(hidden, name="hidden", keys=[0, 14, 34, 52])
        self.assertEqual([k["frame"] for k in out["keys"]], [0, 14])
        self.assertTrue(any("key at video frame 34 skipped" in n for n in out["notes"]), out["notes"])
        with self.assertRaisesRegex(ValueError, "torso"):
            self.drafted(frames_between(THROW, visibility=lambda f, n: 0.1 if n == "left_hip" else 0.99), name="none")

    def test_inputs_are_checked(self):
        path = self.track(frames_between(THROW))
        bad = Path(self.temp.name) / "bad.json"
        bad.write_text("{not json")
        for args, message in (
                (dict(source=str(path), start=float("nan")), "start must be a finite number"),
                (dict(source=str(path), start=1e308), "start must be from"),  # not a raw OverflowError
                (dict(source=str(path), min_gap=1e308), "min_gap must be from"),
                (dict(source=str(path), start=0.5, end=0.2), "end must be after start"),
                (dict(source=str(path), start=9.0), "past the track's last frame"),
                (dict(source=str(path), camera_pitch=95), "camera_pitch must be from"),
                (dict(source=str(path), estimator="openpose"), "estimator is one of"),
                (dict(source=5), "source is the path"),
                (dict(source=str(bad)), "bad.json is not a readable JSON landmark track")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                call("import_video_reference", engine="fallback", **args)

    def test_the_sheet_shows_each_key_from_the_camera_and_from_the_side(self):
        from PIL import Image

        out, _ = self.drafted(keys=[0, 14, 34])
        with Image.open(out["files"]["sheet"]) as sheet:
            self.assertEqual(sheet.width, 4 * VR.PANEL + 5 * 4)  # landmarks | R6, then the same from the side

    @unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
    def test_a_video_needs_an_estimator_and_says_so(self):
        video = Path(self.temp.name) / "clip.mp4"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=1:size=96x64:rate=12",
                        "-pix_fmt", "yuv420p", str(video)], check=True, timeout=60)
        info = VR.probe(str(video))
        self.assertEqual((round(info["fps"]), info["frames"], info["size"]), (12, 12, [96, 64]))
        stills = VR.extract_frames(str(video), Path(self.temp.name) / "stills")
        self.assertEqual(len(stills), 12)
        with self.assertRaisesRegex(ValueError, "pose estimator"):
            call("import_video_reference", source=str(video), engine="fallback")

    @unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
    def test_video_frames_are_matched_by_time(self):
        video = Path(self.temp.name) / "clip15.mp4"  # 15 fps for 1.2 s, under a 30 fps track of 1.77 s
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=duration=1.2:size=96x64:rate=15",
                        "-pix_fmt", "yuv420p", str(video)], check=True, timeout=60)
        out, _ = self.drafted(frames_between(THROW), name="matched", source={"video": "clip15.mp4"},
                              keys=[0, 14, 34, 52])
        self.assertEqual(out["video"]["frames"], 18)
        self.assertTrue(any("matched by time" in n for n in out["notes"]), out["notes"])
        self.assertTrue(any("video frame 26 (track frame 52) is not in the video" in n for n in out["notes"]),
                        out["notes"])
        self.assertEqual(len(list((Path(out["files"]["sheet"]).parent / "frames").glob("frame_*.png"))), 18)


if __name__ == "__main__":
    unittest.main()
