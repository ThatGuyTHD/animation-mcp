"""Loops cut from clips that only roughly repeat, and the data a game pack carries."""
import importlib.util
import math
import random
import tempfile
import unittest
from pathlib import Path

from animation_mcp import game_pack, kinematics as K, leg_report, loop_maker
from animation_mcp.library import Library
from animation_mcp.schemas import BakeResult

ROOT = Path(__file__).resolve().parents[1]
RIG = Library().rig('r6_classic')
JOINTS = list(RIG.order)
PERIOD = 40


def walkish(frames, period=PERIOD, speed=3.0, noise=0.0, drift=0.0, fps=60):
    """Arms and legs swinging with one period, the root bobbing and travelling forward; optional
    noise and a slow drift so the clip never repeats exactly."""
    rng = random.Random(7)
    quats = {j: [] for j in JOINTS}
    roots = []
    for f in range(frames):
        phase = 2 * math.pi * f / period
        wobble = lambda: math.radians(noise * (rng.random() - 0.5))
        swing = math.radians(28) * math.sin(phase) + math.radians(drift) * f / frames
        quats['Left Leg'].append(K.q_axis_angle((1, 0, 0), swing + wobble()))
        quats['Right Leg'].append(K.q_axis_angle((1, 0, 0), -swing + wobble()))
        quats['Left Arm'].append(K.q_axis_angle((1, 0, 0), -0.7 * swing + wobble()))
        quats['Right Arm'].append(K.q_axis_angle((1, 0, 0), 0.7 * swing + wobble()))
        quats['Torso'].append(K.q_axis_angle((0, 1, 0), math.radians(6) * math.sin(phase)))
        quats['Head'].append(K.IDENTITY)
        roots.append((0.02 * math.sin(phase), 0.08 * math.cos(2 * phase), -speed * f / fps))
    return BakeResult(fps=fps, frames=frames, joints=JOINTS, local_quats=quats, root_pos=roots, world_pos={})


class Cycle(unittest.TestCase):
    def test_it_finds_the_stride_not_the_step(self):
        bake = walkish(200)
        found = loop_maker.find_cycle(RIG, bake, 0.3, 1.0)
        self.assertEqual(found['frames'], PERIOD)
        self.assertLess(found['mismatch_deg'], 0.5)

    def test_a_noisy_drifting_clip_still_closes_exactly(self):
        bake = walkish(220, noise=3.0, drift=6.0)
        found = loop_maker.find_cycle(RIG, bake, 0.4, 1.0)
        self.assertAlmostEqual(found['frames'], PERIOD, delta=2)
        quats, roots, travel = loop_maker.make_cycle(RIG, bake, found['first'], found['last'])
        for j in JOINTS:
            self.assertLess(K.q_angle_deg(quats[j][0], quats[j][-1]), 1e-6, j)
        self.assertLess(K.vdist(roots[0], roots[-1]), 1e-9)
        speed = math.hypot(travel[0], travel[2]) / (found['frames'] / bake.fps)
        self.assertAlmostEqual(speed, 3.0, delta=0.05)
        # in place: the root stays near the origin over the cycle
        self.assertLess(max(math.hypot(p[0], p[2]) for p in roots), 0.2)

    def test_the_travel_can_be_kept(self):
        bake = walkish(160)
        quats, roots, travel = loop_maker.make_cycle(RIG, bake, 20, 20 + PERIOD, in_place=False)
        self.assertAlmostEqual(roots[-1][2] - roots[0][2], travel[2], places=6)

    def test_only_cuts_that_travel_when_asked(self):
        # first second standing still, then walking
        still = walkish(60, speed=0.0)
        moving = walkish(160)
        offset = still.root_pos[-1]
        bake = BakeResult(fps=60, frames=220, joints=JOINTS,
                          local_quats={j: still.local_quats[j] + moving.local_quats[j] for j in JOINTS},
                          root_pos=still.root_pos + [(p[0], p[1], p[2] + offset[2]) for p in moving.root_pos], world_pos={})
        found = loop_maker.find_cycle(RIG, bake, 0.3, 1.0, min_travel_speed=2.0)
        a, b = bake.root_pos[found['first']], bake.root_pos[found['last']]
        self.assertGreaterEqual(abs(b[2] - a[2]) / (found['frames'] / 60), 2.0)
        with self.assertRaises(ValueError):
            loop_maker.find_cycle(RIG, bake, 0.3, 1.0, min_travel_speed=50.0)

    def test_a_closed_cycle_has_no_seam(self):
        bake = walkish(220, noise=2.0)
        found = loop_maker.find_cycle(RIG, bake, 0.4, 1.0)
        quats, roots, _ = loop_maker.make_cycle(RIG, bake, found['first'], found['last'])
        loop = BakeResult(fps=60, frames=len(roots), joints=JOINTS, local_quats=quats, root_pos=roots, world_pos={})
        seam = leg_report.seam(RIG, loop)
        self.assertLess(seam['pose_gap_deg'], 1e-4)
        self.assertLess(seam['root_gap'], 1e-6)

    def test_too_short_a_clip_says_so(self):
        with self.assertRaises(ValueError):
            loop_maker.find_cycle(RIG, walkish(30), 1.0, 2.0)


class Looking(unittest.TestCase):
    def test_a_travelling_clip_is_drawn_in_place(self):
        from animation_mcp import playback_render
        bake = walkish(120)
        still, travelled = playback_render.followed(bake)
        self.assertAlmostEqual(travelled, 3.0 * 119 / 60, places=2)
        self.assertLess(max(abs(p[2]) for p in still.root_pos), 1e-9)
        self.assertEqual([p[1] for p in still.root_pos], [p[1] for p in bake.root_pos])   # the bob stays
        same, none = playback_render.followed(walkish(60, speed=0.5))
        self.assertEqual(none, 0.0)

    def test_evenly_timed_frames_cover_both_ends(self):
        from animation_mcp import playback_render
        self.assertEqual(playback_render.even_frames(5, 0, 40), [0, 10, 20, 30, 40])
        self.assertEqual(playback_render.even_frames(12, 0, 3), [0, 1, 2, 3])


class Pack(unittest.TestCase):
    def test_the_strike_is_the_arm_that_travels_into_the_hit(self):
        frames = 20
        quats = {j: [K.IDENTITY] * frames for j in JOINTS}
        # the right arm swings forward and up over the last frames
        quats['Right Arm'] = [K.q_axis_angle((1, 0, 0), math.radians(min(90, 9 * f))) for f in range(frames)]
        bake = BakeResult(fps=60, frames=frames, joints=JOINTS, local_quats=quats, root_pos=[(0, 0, 0)] * frames, world_pos={})
        strike = game_pack.strike_at(RIG, bake, 5)
        self.assertEqual(strike['part'], 'Right Arm')
        self.assertLess(strike['direction'][2], -0.5)       # travelling forward (-Z)
        self.assertGreater(strike['point'][0], 0)           # on the character's right

    def test_the_manifest_is_a_luau_table_with_every_clip(self):
        text = game_pack.manifest_source('M1', 'r6_classic', {'Jab': dict(length=0.4, loop=False, priority='Action',
                                                                      markers={'Hit': [0.1333]}, hit=0.1333)},
                                         asset_ids={'Jab': 123})
        self.assertIn('return {', text)
        self.assertIn('Jab', text)
        self.assertIn('123', text)
        self.assertIn('0.1333', text)

    def test_names_must_be_luau_identifiers(self):
        with self.assertRaises(ValueError):
            game_pack.build('bad name', [], tempfile.mkdtemp())

    def test_publish_writes_ids_into_the_manifest(self):
        spec = importlib.util.spec_from_file_location('publish_pack', ROOT / 'scripts' / 'publish_pack.py')
        publish = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(publish)
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / 'Manifest.luau'
            manifest.write_text(game_pack.manifest_source('M1', 'r6_classic', {'Jab': dict(length=0.4)}), encoding='utf-8')
            self.assertEqual(publish.manifest_ids(manifest.read_text(encoding='utf-8')), {})
            publish.write_ids(manifest, {'Jab': 987654321})
            self.assertEqual(publish.manifest_ids(manifest.read_text(encoding='utf-8')), {'Jab': 987654321})


if __name__ == '__main__':
    unittest.main()
