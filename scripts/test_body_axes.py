"""Body steering must not erase independent authored axes or hide selected-axis misses."""
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade, interpolated_contact_errors
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.roblox_export import build_anim_json
from animation_mcp.schemas import Beat, FootLock, MarkerSpec, Plan, Program


class BodyAxisTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()

    def solve(self, plan):
        rig = self.lib.rig(plan.rig); program = compile_plan(plan, self.lib)
        engine = FallbackEngine(); engine.new_scene(rig.raw, plan.fps); engine.solve(program)
        return rig, program, engine.bake()

    def base(self, name='r15_native'):
        root = self.lib.rig(name).root_joint
        return Plan(rig=name, fps=60, beats=[
            Beat('a', t=0, dur=0, joints={root: [0, 35, 0]}, root_offset=[0, -.1, 0]),
            Beat('b', t=.5, dur=0, joints={'Head': [12, 10, -5]}, root_offset=[.1, -.3, .1], ease='spline'),
            Beat('z', t=1, dur=0, joints={'Head': [0, 0, 0]}, root_offset=[0, -.15, .2], ease='spline')],
            markers=[MarkerSpec('b', 'VFX', 'pulse'), MarkerSpec('b', 'VFX', 'pulse')],
            gameplay_root_keys=[dict(time=0, position=[0, 0, 0]), dict(time=1, position=[0, 0, -2])])

    def body(self, rig, **kw):
        return dict(id='steering', kind='root_position', joint=rig.root_joint,
                    from_beat='a', to_beat='z', offset=[.3, 1000, -1000],
                    position_axes=['x'], max_root_adjustment=.5, **kw)

    def test_r6_r15_selective_steering_preserves_crouch_travel_pose_and_cues(self):
        for name in ('r6_classic', 'r15_native'):
            with self.subTest(rig=name):
                plan = self.base(name); rig, old, baseline = self.solve(plan)
                plan.constraints = [self.body(rig)]
                _, program, bake = self.solve(plan)
                self.assertEqual(bake.local_quats, baseline.local_quats)
                self.assertEqual(program.markers, old.markers)
                self.assertEqual(program.gameplay_root, old.gameplay_root)
                for f in range(bake.frames):
                    self.assertEqual(bake.root_pos[f][1:], baseline.root_pos[f][1:])
                    self.assertAlmostEqual(bake.world_pos[rig.root_joint][f][0], .3)
                diagnostic = bake.diagnostics[0]
                self.assertEqual(diagnostic['status'], 'passed')
                self.assertGreater(diagnostic['max_unmasked_target_distance'], 1000)
                self.assertEqual(diagnostic['position_axes'], ['x'])
                self.assertLess(interpolated_contact_errors(rig, program, bake)[0]['max_error'], 1e-9)

    def test_weight_and_fades_apply_once_and_free_axes_do_not_consume_cap(self):
        plan = self.base(); rig, _, baseline = self.solve(plan)
        plan.constraints = [self.body(rig, weight=.4, fade_in=.25, fade_out=.25)]
        _, program, bake = self.solve(plan)
        c = program.constraints[0]
        for f, root in enumerate(bake.root_pos):
            initial = baseline.world_pos[rig.root_joint][f][0]
            expected = initial + (.3 - initial) * .4 * contact_fade(c, f, 60)
            self.assertAlmostEqual(bake.world_pos[rig.root_joint][f][0], expected)
            self.assertEqual(root[1:], baseline.root_pos[f][1:])
        # Full-strength error still reports the deliberate partial-weight miss.
        self.assertEqual(bake.diagnostics[0]['status'], 'failed')
        plan.constraints[0].update(weight=1, fade_in=0, fade_out=0, max_root_adjustment=.04)
        _, _, bake = self.solve(plan)
        for a, b in zip(bake.root_pos, baseline.root_pos):
            self.assertLessEqual(K.vdist(a, b), .04000000001)
        self.assertEqual(bake.diagnostics[0]['status'], 'failed')

    def test_world_axes_apply_after_target_and_body_offsets_rotate(self):
        plan = self.base(); rig, _, baseline = self.solve(plan)
        q = K.q_from_euler_deg([0, 90, 0])
        plan.objects = {'guide': dict(keys=[dict(time=0, position=[.1, 100, 100], quaternion=q),
                                            dict(time=1, position=[.2, 200, 200], quaternion=q)])}
        plan.constraints = [self.body(rig)]
        plan.constraints[0].update(joint='Head', target_object='guide', offset=[0, 0, .1],
                                   effector_offset=[.05, .03, -.1])
        _, program, bake = self.solve(plan)
        self.assertLess(bake.diagnostics[0]['max_error'], 1e-8)
        for f in range(bake.frames):
            p, wq = world_transforms(rig, {j: bake.local_quats[j][f] for j in rig.order}, bake.root_pos[f])
            point = K.vadd(p['Head'], K.qrot(wq['Head'], [.05, .03, -.1]))
            self.assertAlmostEqual(point[0], .2 + .1*f/60)
            self.assertEqual(bake.root_pos[f][1:], baseline.root_pos[f][1:])
        self.assertLess(interpolated_contact_errors(rig, program, bake)[0]['max_error'], .0001)

    def test_disjoint_axes_cooperate_and_share_the_total_translation_limit(self):
        plan = self.base(); rig, _, baseline = self.solve(plan)
        plan.constraints = [self.body(rig), self.body(rig)]
        plan.constraints[1].update(id='depth', position_axes=['z'], offset=[1000, 1000, -.1], priority=1)
        _, _, bake = self.solve(plan)
        self.assertTrue(all(d['status'] == 'passed' for d in bake.diagnostics), bake.diagnostics)
        for f, p in enumerate(bake.world_pos[rig.root_joint]):
            self.assertAlmostEqual(p[0], .3); self.assertAlmostEqual(p[2], -.1)
            self.assertEqual(p[1], baseline.world_pos[rig.root_joint][f][1])
        plan.constraints[0]['max_root_adjustment'] = .04
        _, _, bake = self.solve(plan)
        self.assertLessEqual(max(K.vdist(a, b) for a, b in zip(bake.root_pos, baseline.root_pos)), .04000000001)
        self.assertTrue(any(d['status'] == 'failed' for d in bake.diagnostics))

    def test_lateral_shift_keeps_supported_r15_crouch_and_full_foot_contacts(self):
        plan = self.base(); rig = self.lib.rig(plan.rig)
        plan.beats[0].joints = {}; plan.beats[0].root_offset = [0, -.2, 0]
        plan.beats[1].root_offset = [0, -.4, 0]; plan.beats[-1].root_offset = [0, -.2, 0]
        plan.foot_locks = [FootLock(side, 'a', 'z', root_adjustment='none', ground_y=rig.raw['ground_y'])
                           for side in ('left', 'right')]
        _, _, baseline = self.solve(plan)
        plan.constraints = [self.body(rig, fade_in=.25, fade_out=.25, priority=-10)]
        plan.constraints[0]['offset'] = [.08, 1000, 1000]
        _, _, bake = self.solve(plan)
        self.assertTrue(all(d['status'] == 'passed' for d in bake.diagnostics), bake.diagnostics)
        self.assertEqual([p[1:] for p in bake.root_pos], [p[1:] for p in baseline.root_pos])
        self.assertAlmostEqual(bake.root_pos[30][0], .08)
        self.assertLess(max(d['max_error'] for d in bake.diagnostics), 1e-6)

    def test_invalid_masks_reject_in_plan_and_direct_program(self):
        rig = self.lib.rig('r15_native')
        for axes in (None, [], 'x', ['X'], ['x', 'x'], [True], [['x']], [0, 1, 0], ['x', 'y', 'z', 'x']):
            plan = self.base(); plan.constraints = [self.body(rig)]
            _, valid, _ = self.solve(plan)
            plan.constraints[0]['position_axes'] = axes
            before = plan.to_dict()
            with self.subTest(axes=axes), self.assertRaisesRegex(ValueError, 'position_axes'):
                compile_plan(plan, self.lib)
            direct = Program.from_dict(valid.to_dict()); direct.constraints[0]['position_axes'] = axes
            engine = FallbackEngine(); engine.new_scene(rig.raw, 60)
            engine.solve(direct)
            with self.assertRaisesRegex(ValueError, 'position_axes'): engine.bake()
            self.assertEqual(before, plan.to_dict())
        for kind in ('aim', 'clearance', 'position', 'grip'):
            plan = self.base(); plan.constraints = [self.body(rig)]; plan.constraints[0]['kind'] = kind
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'position_axes'):
                compile_plan(plan, self.lib)

    def test_default_xyz_is_unchanged_and_blender_export_keeps_free_motion(self):
        plan = self.base(); rig = self.lib.rig(plan.rig)
        plan.constraints = [self.body(rig)]; plan.constraints[0].update(offset=[.1, 2.1, .1])
        del plan.constraints[0]['position_axes']
        _, _, original = self.solve(plan)
        plan.constraints[0]['position_axes'] = ['x', 'y', 'z']
        _, _, explicit = self.solve(plan)
        self.assertEqual(original.root_pos, explicit.root_pos)
        self.assertEqual(original.local_quats, explicit.local_quats)
        plan.constraints[0]['position_axes'] = ['x']
        _, program, expected = self.solve(plan)
        engine = object.__new__(BlenderEngine); engine._rig_profile = rig.raw; engine._fps = 60
        sent = {}; engine.call = lambda command, **kw: sent.update(command=command, **kw) or {}
        engine.solve(program)
        self.assertFalse(sent['program']['constraints'])
        replay = FallbackEngine(); replay.new_scene(rig.raw, 60); replay.solve(Program.from_dict(sent['program']))
        self.assertEqual(replay.bake().root_pos, expected.root_pos)
        animation = build_anim_json(expected, program, plan, rig)
        self.assertEqual(len([m for m in animation['markers'] if m['name'] == 'VFX']), 2)
        self.assertLessEqual(animation['stats']['pre_serialization_max_position_error'], .002)
        root_keys = animation['keys'][rig.root_joint]
        self.assertGreater(len({round(k['p'][1], 5) for k in root_keys}), 2)


if __name__ == '__main__': unittest.main(verbosity=2)
