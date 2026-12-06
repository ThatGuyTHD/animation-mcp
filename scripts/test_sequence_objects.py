"""Shared scene identities survive retiming, placement and character joins."""
import copy
import unittest
from unittest.mock import patch

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import Beat, HitPause, MarkerSpec, Plan
from animation_mcp.sequence_authoring import assemble


class SequenceObjectTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()

    def plan(self, rig='r6_classic', fps=30):
        profile = self.lib.rig(rig); hand = profile.chains['arm_r']['effector']
        return Plan(rig=rig, fps=fps, beats=[Beat('a', t=0, dur=0, root_offset=[3, 0, 4]),
            Beat('b', t=1, dur=0, root_offset=[3, 0, 2], joints={profile.root_joint: [0, 0, 0]}, ease='linear')],
            objects={'target': dict(keys=[dict(time=0, position=[4, 1, 4]),
                                          dict(time=1, position=[4, 1, 2], quaternion=K.q_from_euler_deg([0, 60, 0]), ease='cubic_in_out')]),
                     'held': dict(parent_joint=hand, position=[.2, -.4, 0], quaternion=K.q_from_euler_deg([15, 0, 0]),
                                  asset={'id': 'unchanged-source-attachment'})},
            markers=[MarkerSpec('b', 'VFX', 'release'), MarkerSpec('b', 'VFX', 'release')])

    def solve(self, plan):
        program = compile_plan(plan, self.lib); rig = self.lib.rig(plan.rig)
        engine = FallbackEngine(); engine.new_scene(rig.raw, plan.fps); engine.solve(program)
        return program, engine.bake()

    def assert_vector(self, first, last):
        self.assertLess(K.vdist(first, last), 1e-8)

    def assert_rotation(self, first, last):
        self.assertLess(K.q_angle_deg(first, last), 1e-5)

    def test_explicit_choice_preserves_default_rejection_and_character_motion(self):
        source = self.plan(); before = source.to_dict()
        with self.assertRaisesRegex(ValueError, "object_mode='match'"):
            assemble('default', [dict(plan=before)], self.lib, source.rig)
        result = assemble('objects', [dict(plan=before, repeat=2, transition=.2)], self.lib, source.rig, object_mode='match')
        plain = copy.deepcopy(source); plain.objects = {}
        control = assemble('control', [dict(plan=plain.to_dict(), repeat=2, transition=.2)], self.lib, source.rig)
        self.assertEqual(source.to_dict(), before)
        self.assertEqual(self.solve(result)[1].local_quats, self.solve(control)[1].local_quats)
        self.assertEqual(self.solve(result)[1].root_pos, self.solve(control)[1].root_pos)
        self.assertEqual(self.solve(result)[0].markers, self.solve(control)[0].markers)

    def test_world_paths_follow_trim_speed_repeat_and_heading_around_first_root(self):
        for rig in ('r6_classic', 'r15_native'):
            with self.subTest(rig=rig):
                source = self.plan(rig)
                result = assemble('staged', [dict(plan=source.to_dict(), start_time=.2, end_time=.8, speed=2,
                    repeat=2, transition=0, heading_offset_deg=90)], self.lib, rig, fps=60, object_mode='match')
                p, bake = self.solve(result); track = ObjectTrack(result.objects['target'])
                original = ObjectTrack(source.objects['target']); rotation = K.q_from_euler_deg([0, 90, 0])
                # First selected root is (3,0,3.6), not the world origin.
                first_root = (3, 0, 3.6)
                for occurrence, start in enumerate((0, 18)):
                    offset = (-1.2 * occurrence, 0, 0)
                    for f in range(19):
                        # A zero-overlap join has one shared sample owned by the incoming clip.
                        if occurrence == 0 and f == 18:
                            continue
                        position, q = original.sample(6 + f*18/18, source.fps)
                        expected = K.vadd(K.vadd(first_root, offset), K.qrot(rotation, K.vsub(position, first_root)))
                        actual_p, actual_q = track.sample(start+f, 60)
                        self.assert_vector(actual_p, expected); self.assert_rotation(actual_q, K.qmul(rotation, q))
                self.assertEqual(bake.frames, 37)
                self.assertEqual(len(result.objects['target']['keys']), 37)
                self.assertFalse(p.markers)  # Both source release events are outside the cut.
                self.assertEqual([len(b['omitted_markers']) for b in result.metadata['boundaries']], [2, 2])

    def test_attached_transforms_stay_local_and_follow_the_assembled_parent(self):
        for rig in ('r6_classic', 'r15_native'):
            with self.subTest(rig=rig):
                source = self.plan(rig); profile = self.lib.rig(rig)
                result = assemble('turn', [dict(plan=source.to_dict(), heading_offset_deg=90)], self.lib, rig, object_mode='match')
                _, bake = self.solve(result); obj = result.objects['held']; parent = obj['parent_joint']
                self.assertEqual(obj['asset'], source.objects['held']['asset'])
                self.assertIsNot(obj['asset'], source.objects['held']['asset'])
                p, q = ObjectTrack(obj).sample(30, 60)
                self.assert_vector(p, source.objects['held']['position'])
                self.assert_rotation(q, source.objects['held']['quaternion'])
                pose = {j: qs[30] for j, qs in bake.local_quats.items()}
                wp, wq = world_transforms(profile, pose, bake.root_pos[30])
                world_tip = K.vadd(wp[parent], K.qrot(wq[parent], p))
                _, original = self.solve(source)
                op, oq = world_transforms(profile, {j: qs[15] for j, qs in original.local_quats.items()}, original.root_pos[15])
                original_tip = K.vadd(op[parent], K.qrot(oq[parent], p))
                expected_tip = K.vadd((3, 0, 4), K.qrot(K.q_from_euler_deg([0, 90, 0]), K.vsub(original_tip, (3, 0, 4))))
                self.assert_vector(world_tip, expected_tip)

    def test_shared_world_and_attached_tracks_crossfade_with_pose_weights(self):
        source = self.plan(fps=10); incoming = copy.deepcopy(source)
        source.objects['target'] = dict(position=[0, 1, 0], quaternion=K.q_from_euler_deg([0, 20, 0]))
        incoming.objects['target'] = dict(position=[8, 1, 0], quaternion=K.q_from_euler_deg([0, 100, 0]))
        incoming.objects['held']['position'] = [1.2, -.4, 0]
        result = assemble('blend', [dict(plan=source.to_dict(), transition=0),
            dict(plan=incoming.to_dict(), transition=.4, root_alignment='absolute')], self.lib, source.rig, fps=10, object_mode='match')
        for f in range(5):
            u = f/4; w = u*u*u*(10 + u*(-15+6*u))
            p, q = ObjectTrack(result.objects['target']).sample(6+f, 10)
            self.assert_vector(p, [8*w, 1, 0])
            self.assert_rotation(q, K.q_from_euler_deg([0, 20+80*w, 0]))
            self.assert_vector(ObjectTrack(result.objects['held']).sample(6+f, 10)[0], [.2+w, -.4, 0])
        self.assertEqual(len(self.solve(result)[0].markers), 4)

    def test_velocity_root_blend_does_not_drag_external_scenery(self):
        source = self.plan(fps=10); incoming = copy.deepcopy(source)
        source.beats[0].root_offset = [0, 0, 0]; source.beats[-1].root_offset = [0, 0, -2]
        for beat in incoming.beats:
            beat.root_offset = [0, 0, 0]
        for plan in (source, incoming):
            plan.objects['target'] = dict(position=[1, 0, 0])
        result = assemble('stop', [dict(plan=source.to_dict(), transition=0),
            dict(plan=incoming.to_dict(), transition=.4, root_blend='velocity')], self.lib, source.rig, fps=10, object_mode='match')
        _, bake = self.solve(result)
        # Incoming scenery gets the rigid overlap-start offset (-1.2), while
        # the visual root decelerates farther. An attached object follows that root.
        track = ObjectTrack(result.objects['target'])
        for f in range(10, bake.frames):
            self.assert_vector(track.sample(f, 10)[0], [1, 0, -1.2])
        self.assertLess(bake.root_pos[-1][2], -1.5)
        self.assert_vector(ObjectTrack(result.objects['held']).sample(bake.frames-1, 10)[0], [.2, -.4, 0])

    def test_solved_pause_times_and_eased_object_motion_use_the_same_source_window(self):
        source = self.plan(); source.hit_pauses = [HitPause('a', 6)]
        source_program, _ = self.solve(source)
        duration = (source_program.frames-1)/source.fps
        result = assemble('pause', [dict(plan=source.to_dict(), start_time=.2, end_time=duration,
            transition=0, speed=2)], self.lib, source.rig, fps=60, object_mode='match')
        current = ObjectTrack(result.objects['target']); original = ObjectTrack(source.objects['target'])
        for f in range(len(result.beats)):
            a, q = current.sample(f, 60); b, r = original.sample(6+f, 30)
            self.assert_vector(a, b); self.assert_rotation(q, r)
        self.assertEqual(len(self.solve(result)[0].markers), 2)

    def test_inconsistent_scene_identities_and_modes_reject_without_editing_sources(self):
        source = self.plan(); original = source.to_dict()
        for change in ('missing', 'extra', 'parent', 'attribute'):
            incoming = copy.deepcopy(source)
            if change == 'missing':
                del incoming.objects['held']
            elif change == 'extra':
                incoming.objects['extra'] = dict(position=[0, 0, 0])
            elif change == 'parent':
                incoming.objects['held']['parent_joint'] = 'Head'
            else:
                incoming.objects['held']['asset']['id'] = 'different-asset'
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'same named objects|non-transform attributes'):
                assemble('bad', [dict(plan=original), dict(plan=incoming.to_dict())], self.lib, source.rig, object_mode='match')
        with self.assertRaisesRegex(ValueError, 'object_mode'):
            assemble('bad', [dict(plan=original)], self.lib, source.rig, object_mode='discard')
        self.assertEqual(source.to_dict(), original)

    def test_object_budget_rejects_before_source_solving(self):
        source = self.plan()
        with patch('animation_mcp.sequence_objects.MAX_OBJECT_SAMPLES', 10), \
             patch.object(FallbackEngine, 'solve', side_effect=AssertionError('Should not solve a rejected job')):
            with self.assertRaisesRegex(ValueError, 'object-transform sample budget'):
                assemble('too_big', [dict(plan=source.to_dict())], self.lib, source.rig, object_mode='match')


if __name__ == '__main__':
    unittest.main(verbosity=2)
