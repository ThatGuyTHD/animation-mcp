"""Rigid legs under a performed clip: planted feet stay put, the stance is drawn for legs without knees,
a foot the body leaves steps, and the kept performance survives cuts and retimes."""
import math
import unittest

from animation_mcp import kinematics as K
from animation_mcp import leg_grounding as G
from animation_mcp import leg_report
from animation_mcp.library import Library
from animation_mcp.schemas import BakeResult

RIG = Library().rig('r6_classic')
LEGS = G.rigid_legs(RIG)
JOINTS = list(RIG.order)


def lean(deg, heading):
    """A leg rotation whose long axis leans `deg` from straight down toward heading (x, z)."""
    size = math.hypot(*heading)
    return G._with_tilt(K.IDENTITY, math.radians(deg), (heading[0] / size, 0.0, heading[1] / size))


def clip(frames, pelvis=lambda f: (0.0, 0.0, 0.0), left=lambda f: K.IDENTITY, right=lambda f: K.IDENTITY,
         torso=lambda f: K.IDENTITY):
    poses = []
    for f in range(frames):
        pose = {j: K.IDENTITY for j in JOINTS}
        pose['Torso'] = torso(f)
        pose['Left Leg'] = K.qmul(K.qconj(torso(f)), left(f))
        pose['Right Leg'] = K.qmul(K.qconj(torso(f)), right(f))
        poses.append(pose)
    return poses, [pelvis(f) for f in range(frames)]


def bake_of(poses, roots, fps=60):
    return BakeResult(fps=fps, frames=len(poses), joints=JOINTS,
                      local_quats={j: [tuple(p[j]) for p in poses] for j in JOINTS}, root_pos=[tuple(r) for r in roots],
                      world_pos={})


def soles(poses, roots):
    out = {'left': [], 'right': []}
    for pose, root in zip(poses, roots):
        feet = leg_report.frame_feet(RIG, pose, root)
        for side in out:
            out[side].append(feet[side])
    return out


class Grounding(unittest.TestCase):
    def test_a_wide_performed_stance_is_drawn_narrower_and_stands_on_the_floor(self):
        poses, roots = clip(30, left=lambda f: lean(48, (-1, 0)), right=lambda f: lean(48, (1, 0)),
                            pelvis=lambda f: (0, -0.4, 0))
        masks = {'left': [True] * 30, 'right': [True] * 30}
        out_poses, out_roots, report = G.ground(RIG, poses, roots, masks)
        self.assertTrue(report['grounded'])
        feet = soles(out_poses, out_roots)
        for side in ('left', 'right'):
            self.assertLess(max(f['angle'] for f in feet[side]), G.STYLE['plant_limit_deg'] + 3)
            self.assertLess(max(abs(f['height']) for f in feet[side]), G.STYLE['sink'] + 0.02)

    def test_planted_feet_do_not_slide_while_the_pelvis_sways(self):
        sway = lambda f: (0.45 * math.sin(f / 60 * 2 * math.pi), 0.0, 0.2 * math.cos(f / 60 * 2 * math.pi))
        poses, roots = clip(61, pelvis=sway, left=lambda f: lean(18, (-1, 0.3)), right=lambda f: lean(18, (1, -0.3)))
        masks = {'left': [True] * 61, 'right': [True] * 61}
        out_poses, out_roots, report = G.ground(RIG, poses, roots, masks)
        feet = soles(out_poses, out_roots)
        for side in ('left', 'right'):
            xs = [f['sole'][0] for f in feet[side]]; zs = [f['sole'][2] for f in feet[side]]
            self.assertLess(max(xs) - min(xs), 0.02, side)
            self.assertLess(max(zs) - min(zs), 0.02, side)
        self.assertEqual(report['max_plant_miss']['left'], 0.0)
        measured = leg_report.measure(RIG, bake_of(out_poses, out_roots))
        self.assertEqual(measured['feet']['left']['slide_while_standing'], 0)

    def test_a_foot_the_body_walks_away_from_steps(self):
        poses, roots = clip(90, pelvis=lambda f: (0.0, 0.0, -3.0 * f / 89))
        masks = {'left': [True] * 90, 'right': [True] * 90}
        out_poses, out_roots, report = G.ground(RIG, poses, roots, masks)
        self.assertGreater(len(report['plants']['left']), 1)
        self.assertTrue(any(p.get('stepped') for p in report['plants']['left']))
        for side in ('left', 'right'):
            self.assertLess(report['max_tilt_deg'][side], G.STYLE['reach_limit_deg'] + 1)

    def test_a_clip_in_the_air_is_left_as_performed(self):
        poses, roots = clip(20, pelvis=lambda f: (0, 2.0, 0), left=lambda f: lean(60, (0, -1)))
        out_poses, out_roots, report = G.ground(RIG, poses, roots, {'left': [False] * 20, 'right': [False] * 20})
        for a, b in zip(poses, out_poses):
            self.assertLess(K.q_angle_deg(tuple(a['Left Leg']), tuple(b['Left Leg'])), 1e-3)
        self.assertLess(max(abs(a[1] - b[1]) for a, b in zip(roots, out_roots)), 1e-6)

    def test_a_spot_can_be_given(self):
        poses, roots = clip(20, left=lambda f: lean(10, (-1, 0)), right=lambda f: lean(10, (1, 0)))
        masks = {'left': [True] * 20, 'right': [True] * 20}
        _, _, report = G.ground(RIG, poses, roots, masks, spots={'left': [{'frame': 5, 'at': [-1.0, -0.6]}]})
        self.assertEqual(report['plants']['left'][0]['at'], [-1.0, -0.6])

    def test_a_rig_with_knees_is_returned_unchanged(self):
        r15 = Library().rig('r15_blocky')
        poses, roots = [{j: K.IDENTITY for j in r15.order}], [(0, 0, 0)]
        out_poses, out_roots, report = G.ground(r15, poses, roots, {'left': [True], 'right': [True]})
        self.assertFalse(report['grounded'])
        self.assertIs(out_poses, poses)


class Contacts(unittest.TestCase):
    def test_low_and_slow_stands_with_hysteresis(self):
        heights = [0.0] * 10 + [0.3] * 6 + [0.0] * 10
        speeds = [0.0] * 10 + [2.0] * 6 + [0.05] * 10
        mask = G.detect_contacts(heights, speeds, 1.0, 60)
        self.assertEqual(G.runs(mask), [(0, 9), (16, 25)])

    def test_short_gaps_close_and_short_contacts_drop(self):
        mask = [True] * 8 + [False] * 2 + [True] * 8 + [False] * 6 + [True] * 2 + [False] * 6
        self.assertEqual(G.runs(G.clean_mask(mask)), [(0, 17)])


class Performance(unittest.TestCase):
    def setUp(self):
        poses, roots = clip(40, pelvis=lambda f: (0.0, 0.0, -2.0 * f / 39), left=lambda f: lean(20, (0, -1)))
        self.poses, self.roots = poses, roots
        self.masks = {'left': [f < 20 for f in range(40)], 'right': [True] * 40}
        self.kept = G.pack_performance(poses, roots, self.masks, ['Left Leg', 'Right Leg'])

    def test_round_trip(self):
        data = G.unpack_performance(self.kept)
        self.assertEqual(data['contacts'], self.masks)
        self.assertEqual(data['frames'], 40)

    def test_remap_follows_the_new_frames(self):
        half = G.remap_performance(self.kept, [f * 2 for f in range(20)])
        self.assertEqual(half['frames'], 20)
        self.assertEqual(G.runs(G.mask_from(half['contacts']['left'], 20)), [(0, 9)])
        held = G.remap_performance(self.kept, [10.0] * 5)
        self.assertEqual(held['pelvis'][0], held['pelvis'][4])

    def test_reground_can_limit_travel_and_replace_contacts(self):
        out_poses, out_roots, report, kept = G.reground(RIG, self.poses, self.kept, travel=0.5)
        self.assertLess(max(math.hypot(r[0], r[2]) for r in out_roots), 0.5 + G.STYLE['nudge'] + 1e-6)
        _, _, report, _ = G.reground(RIG, self.poses, self.kept, contacts={'left': [True] * 40}, travel=0.0)
        self.assertEqual(report['plants']['left'][0]['frames'][0], 0)
        with self.assertRaises(ValueError):
            G.reground(RIG, self.poses[:10], self.kept)


class Report(unittest.TestCase):
    def test_a_sliding_foot_and_a_splayed_leg_are_named(self):
        poses, roots = clip(30, pelvis=lambda f: (0.0, -0.75, -2.0 * f / 29), left=lambda f: lean(50, (-1, 0)),
                            right=lambda f: lean(50, (1, 0)))
        text = '\n'.join(leg_report.summary(leg_report.measure(RIG, bake_of(poses, roots)), 'clip').split('\n'))
        self.assertIn('slides', text)
        self.assertIn('from vertical', text)

    def test_a_loop_seam_is_measured(self):
        swing = lambda f: K.q_axis_angle((1, 0, 0), math.radians(20 * math.sin(f / 30 * 2 * math.pi)))
        poses, roots = clip(31, left=swing)
        seam = leg_report.seam(RIG, bake_of(poses, roots))
        self.assertLess(seam['pose_gap_deg'], 0.01)
        poses, roots = clip(25, left=swing)
        self.assertGreater(leg_report.seam(RIG, bake_of(poses, roots))['pose_gap_deg'], 5)


if __name__ == '__main__':
    unittest.main()
