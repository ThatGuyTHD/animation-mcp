"""Weighted replacement must preserve unselected motion and contact timing."""
import copy
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.library import Library
from animation_mcp.pose_layers import edit_contact_layer, apply_pose_layer
from animation_mcp.schemas import Plan, Beat, MarkerSpec, HitPause, FootLock, Program


class LayerBlendingTests(unittest.TestCase):
    def setUp(self): self.lib = Library()

    def solve(self, plan):
        program = compile_plan(plan, self.lib)
        engine = FallbackEngine(); engine.new_scene(self.lib.rig(plan.rig).raw, program.fps); engine.solve(program)
        return program, engine.bake()

    def base(self, rig='r6_classic'):
        joints = {j: [10, 20, 5] for j in self.lib.rig(rig).joints}
        return Plan(rig=rig, beats=[Beat('a', t=0, dur=0, joints=joints, root_offset=[1, 2, 3]),
                                   Beat('b', t=1, dur=0, root_offset=[2, 2, 3])])

    def test_override_masks_unnamed_joints_and_root_on_both_topologies(self):
        for rig in ('r6_classic', 'r15_native'):
            with self.subTest(rig=rig):
                base = self.base(rig); program, old = self.solve(base)
                target = K.q_from_euler_deg([-20, 75, 0])
                plan, _ = edit_contact_layer(base, [dict(time=0, joint_quaternions={'Head': target})],
                    self.lib, 'look', mode='override', weight=.4)
                compiled, new = self.solve(plan)
                for f in range(new.frames):
                    self.assertLess(K.q_angle_deg(new.local_quats['Head'][f],
                        K.qslerp(old.local_quats['Head'][f], target, .4)), .00001)
                for joint in set(old.joints)-{'Head'}:
                    self.assertEqual(old.local_quats[joint], new.local_quats[joint])
                self.assertEqual(old.root_pos, new.root_pos)
                self.assertEqual(compiled.fk_keys, program.fk_keys)
                self.assertEqual({k['joint'] for k in compiled.pose_layers[0]['fk_keys']}, {'Head'})

    def test_envelope_multiplies_weight_once_and_zero_is_exact(self):
        for mode in ('additive', 'override'):
            base = self.base(); _, old = self.solve(base)
            keys = [dict(time=0, joints={'Head': [0, 90, 0]}, root_offset=[4, 0, 0])]
            weights = [dict(time=0, weight=0), dict(time=.2, weight=0),
                       dict(time=.6, weight=1, ease='linear'), dict(time=.8, weight=1), dict(time=1, weight=0)]
            plan, _ = edit_contact_layer(base, keys, self.lib, 'blend', mode=mode, weight=.5, weight_keys=weights)
            _, new = self.solve(plan); f = 24; delta = K.q_from_euler_deg([0, 90, 0])
            expected = K.qslerp(old.local_quats['Head'][f], delta, .25) if mode == 'override' else K.qmul(old.local_quats['Head'][f], K.q_scale(delta, .25))
            self.assertLess(K.q_angle_deg(new.local_quats['Head'][f], expected), .00001)
            root = K.vlerp(old.root_pos[f], [4, 0, 0], .25) if mode == 'override' else K.vadd(old.root_pos[f], [1, 0, 0])
            self.assertLess(K.vdist(new.root_pos[f], root), 1e-10)
            for f in list(range(13)) + [60]:
                self.assertEqual({j: old.local_quats[j][f] for j in old.joints}, {j: new.local_quats[j][f] for j in new.joints})
                self.assertEqual(old.root_pos[f], new.root_pos[f])

    def test_replacement_settings_and_noncommutative_order_survive_edits(self):
        base = self.base(); keys = [dict(time=0, joints={'Head': [0, 40, 0]})]
        first, _ = edit_contact_layer(base, keys, self.lib, 'replace', mode='override', weight=.6,
                                      weight_keys=[dict(time=0, weight=.5)])
        second, _ = edit_contact_layer(first, [dict(time=0, joints={'Head': [30, 0, 0]})], self.lib, 'nod')
        new_keys = [dict(time=0, joints={'Head': [0, 60, 0]})]
        updated, _ = edit_contact_layer(second, new_keys, self.lib, 'replace')
        layer = updated.pose_layers[0]
        self.assertEqual((layer['mode'], layer['weight'], layer['weight_keys']), ('override', .6, [dict(time=0, weight=.5)]))
        _, bake = self.solve(updated); _, old = self.solve(base)
        expected = K.qmul(K.qslerp(old.local_quats['Head'][0], K.q_from_euler_deg([0, 60, 0]), .3), K.q_from_euler_deg([30, 0, 0]))
        self.assertLess(K.q_angle_deg(bake.local_quats['Head'][0], expected), .00001)
        cleared, _ = edit_contact_layer(updated, new_keys, self.lib, 'replace', weight_keys=[])
        self.assertEqual(cleared.pose_layers[0]['weight_keys'], [])
        removed, _ = edit_contact_layer(cleared, [], self.lib, 'replace')
        removed, _ = edit_contact_layer(removed, [], self.lib, 'nod')
        self.assertEqual(removed.to_dict(), base.to_dict())
        self.assertEqual(first.pose_layers[0]['keys'], keys)

    def test_root_only_override_preserves_rotation_and_gameplay_root(self):
        base = self.base(); base.gameplay_root_keys = [dict(time=0, position=[0,0,0]), dict(time=1, position=[0,0,-3])]
        program, old = self.solve(base)
        plan, _ = edit_contact_layer(base, [dict(time=0, root_offset=[9,8,7])], self.lib, 'travel', mode='override')
        compiled, new = self.solve(plan)
        self.assertEqual(old.local_quats, new.local_quats)
        self.assertTrue(all(K.vdist(p, [9,8,7]) < 1e-10 for p in new.root_pos))
        self.assertEqual(program.gameplay_root, compiled.gameplay_root)
        self.assertTrue(all(k['quat'] is None for k in compiled.pose_layers[0]['fk_keys']))

    def test_replacement_precedes_planted_contacts_without_double_fades(self):
        base = Plan(rig='r15_native', beats=[Beat('a', t=0, dur=0), Beat('b', t=1, dur=0)],
            foot_locks=[FootLock('left','a','b'), FootLock('right','a','b')])
        _, old = self.solve(base)
        plan, _ = edit_contact_layer(base, [dict(time=0, root_offset=[0,-.2,0])], self.lib, 'lower',
            mode='override', weight_keys=[dict(time=0,weight=0), dict(time=.5,weight=1), dict(time=1,weight=0)])
        compiled, new = self.solve(plan)
        self.assertAlmostEqual(new.root_pos[30][1], -.2)
        for joint in ('LeftFoot','RightFoot'):
            self.assertLess(K.vdist(old.world_pos[joint][0], new.world_pos[joint][30]), 1e-7)
        self.assertTrue(all(d['status']=='passed' for d in new.diagnostics))
        self.assertEqual(len(compiled.locks), 2)

    def test_baked_and_editable_modes_share_blends_on_resolved_pause_clock(self):
        for mode in ('additive', 'override'):
            base = self.base(); base.fps = 120
            base.hit_pauses = [HitPause('a', frames=6)]
            base.markers = [MarkerSpec('b','VFX','burst'), MarkerSpec('b','VFX','burst')]
            program, old = self.solve(base); duration = (old.frames-1)/old.fps
            keys = [dict(time=0, joints={'Head':[15,50,0]}, root_offset=[2,0,1])]
            envelope = [dict(time=0,weight=0), dict(time=.333,weight=.7), dict(time=duration,weight=0)]
            editable, _ = edit_contact_layer(base, keys, self.lib, 'layer', mode=mode, weight_keys=envelope)
            new_program, expected = self.solve(editable)
            flattened = apply_pose_layer(base, program, old, keys, self.lib, mode=mode, weight_keys=envelope)
            flat_program, actual = self.solve(flattened)
            for joint in old.joints:
                for a,b in zip(actual.local_quats[joint], expected.local_quats[joint]):
                    self.assertLess(K.q_angle_deg(a,b), .00001)
            self.assertEqual(new_program.markers, program.markers)
            self.assertEqual(flat_program.markers, program.markers)
            self.assertEqual(new_program.pauses, program.pauses)
            self.assertEqual(flat_program.gameplay_root, program.gameplay_root)
            self.assertEqual(flattened.metadata['pose_layer_blend']['mode'], mode)

    def test_invalid_blends_are_atomic(self):
        base = self.base(); before = base.to_dict(); keys = [dict(time=0,joints={'Head':[0,20,0]})]
        for options in [dict(mode='mixed'), dict(weight=True), dict(weight=float('nan')), dict(weight=-.1), dict(weight=1.1),
                        dict(weight_keys=[dict(time=0,weight=float('inf'))]), dict(weight_keys=[dict(time=1.1,weight=1)]),
                        dict(weight_keys=[dict(time=0,weight=0),dict(time=0,weight=1)]),
                        dict(weight_keys=[dict(time=0,weight=1,ease='back_out')]),
                        dict(weight_keys=[dict(time=False,weight=1)]), dict(weight_keys=[dict(time=0,weight=1,typo=1)])]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                edit_contact_layer(base,keys,self.lib,'invalid',**options)
            self.assertEqual(base.to_dict(), before)
        bad = copy.deepcopy(base); bad.pose_layers = [dict(id='bad',keys=keys,unknown=0)]
        with self.assertRaises(ValueError): self.solve(bad)

    def test_blender_transport_applies_override_and_envelope_once(self):
        base = self.base()
        plan,_ = edit_contact_layer(base,[dict(time=0,joints={'Head':[0,80,0]})],self.lib,'look',mode='override',
            weight=.8,weight_keys=[dict(time=0,weight=0),dict(time=.7,weight=1),dict(time=1,weight=0)])
        program,expected = self.solve(plan)
        restored = Program.from_dict(program.to_dict())
        engine=object.__new__(BlenderEngine);engine._rig_profile=self.lib.rig(base.rig).raw;engine._fps=60
        sent={};engine.call=lambda command,**kw:sent.update(command=command,**kw) or {}
        engine.solve(restored)
        self.assertFalse(sent['program']['pose_layers'])
        replay=FallbackEngine();replay.new_scene(engine._rig_profile,60);replay.solve(Program.from_dict(sent['program']))
        actual=replay.bake()
        for joint in expected.joints:
            for a,b in zip(actual.local_quats[joint],expected.local_quats[joint]):
                self.assertLess(K.q_angle_deg(a,b),.00001)


if __name__ == '__main__': unittest.main()
