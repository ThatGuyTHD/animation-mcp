"""Editable acting layers must not discard or apply contact fades twice."""
import copy
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.library import Library
from animation_mcp.pose_layers import edit_contact_layer
from animation_mcp.schemas import Plan, Beat, FootLock, IKDirective, HitPause, MarkerSpec, Program


class ContactPoseLayerTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library()

    def solve(self,plan):
        program=compile_plan(plan,self.lib)
        engine=FallbackEngine();engine.new_scene(self.lib.rig(plan.rig).raw,program.fps)
        engine.solve(program)
        return program,engine.bake()

    def assert_motion_equal(self,first,last):
        self.assertEqual(first.frames,last.frames)
        for joint in first.joints:
            for a,b in zip(first.local_quats[joint],last.local_quats[joint]):
                self.assertLess(K.q_angle_deg(a,b),.00001,joint)
            for a,b in zip(first.world_pos[joint],last.world_pos[joint]):
                self.assertLess(K.vdist(a,b),1e-10,joint)

    def test_zero_layer_keeps_partial_contact_fades_and_original_beats(self):
        for rig,joint,chain in [('r15_blocky','RightUpperArm','arm_r'),('r6_classic','Right Arm','arm_r')]:
            with self.subTest(rig=rig):
                base=Plan(rig=rig,beats=[Beat('start',t=0,dur=0),Beat('reach',t=.4,dur=0),Beat('end',t=1,dur=0)])
                base.constraints=[dict(id='grip',kind='position',chain=chain,from_beat='start',to_beat='end',
                    offset=[1.5,3.5,-1.5],fade_in=.3,fade_out=.3)]
                program,old=self.solve(base);snapshot=base.to_dict()
                result,_=edit_contact_layer(base,[dict(time=0,joints={joint:[0,0,0]})],self.lib,'zero')
                new_program,new=self.solve(result)
                self.assert_motion_equal(old,new)
                self.assertEqual(base.to_dict(),snapshot)
                self.assertEqual(result.beats,base.beats)
                self.assertEqual(new_program.fk_keys,program.fk_keys)
                self.assertEqual(new_program.constraints,program.constraints)
                self.assertTrue(any(d.get('transition_frames',0)>0 for d in new.diagnostics))

    def test_body_lowering_keeps_explicit_plants_and_changes_knees(self):
        base=Plan(beats=[Beat('a',t=0,dur=0),Beat('b',t=1,dur=0)],
            foot_locks=[FootLock('left','a','b'),FootLock('right','a','b')])
        _,old=self.solve(base)
        keys=[dict(time=0,root_offset=[0,0,0]),dict(time=.5,root_offset=[0,-.2,0]),dict(time=1,root_offset=[0,0,0])]
        result,_=edit_contact_layer(base,keys,self.lib,'compression')
        program,new=self.solve(result)
        self.assertEqual(result.foot_locks,base.foot_locks)
        self.assertAlmostEqual(new.root_pos[30][1],old.root_pos[30][1]-.2)
        for joint in ('LeftFoot','RightFoot'):
            self.assertLess(K.vdist(old.world_pos[joint][0],new.world_pos[joint][30]),1e-7)
        self.assertGreater(K.q_angle_deg(old.local_quats['RightLowerLeg'][30],new.local_quats['RightLowerLeg'][30]),10)
        self.assertTrue(all(d['status']=='passed' for d in new.diagnostics))
        self.assertEqual(len(program.locks),2)

    def test_zero_layer_does_not_shorten_ik_hold_or_release(self):
        base=Plan(beats=[Beat('a',t=0,dur=0),Beat('b',t=.3,dur=0,hold=.2),
            Beat('c',t=1,dur=0,joints={'RightUpperArm':[45,0,0]})],
            ik=[IKDirective('right_hand','a','b','chest')])
        # Use an actual configured anchor without relying on a preset alias.
        base.ik[0].anchor=next(iter(self.lib.rig(base.rig).anchors))
        program,old=self.solve(base)
        result,_=edit_contact_layer(base,[dict(time=0,joints={'Head':[0,0,0]})],self.lib,'zero')
        new_program,new=self.solve(result)
        self.assertEqual(new_program.ik_tasks,program.ik_tasks)
        self.assertEqual(new_program.fk_keys,program.fk_keys)
        self.assert_motion_equal(old,new)

    def test_layer_order_root_space_and_program_roundtrip(self):
        base=Plan(rig='r6_classic',beats=[Beat('a',t=0,dur=0,joints={'Torso':[0,90,0]}),Beat('b',t=1,dur=0)])
        first,_=edit_contact_layer(base,[dict(time=0,joints={'Head':[30,0,0]},root_offset=[.1,0,0])],self.lib,'nod')
        result,_=edit_contact_layer(first,[dict(time=0,joints={'Head':[0,40,0]},root_offset=[0,-.2,0])],self.lib,'turn')
        program,bake=self.solve(result)
        expected=K.qmul(K.q_from_euler_deg([30,0,0]),K.q_from_euler_deg([0,40,0]))
        self.assertLess(K.q_angle_deg(bake.local_quats['Head'][30],expected),.00001)
        self.assertLess(K.vdist(bake.root_pos[30],[.1,-.2,0]),1e-10)
        restored=Program.from_dict(program.to_dict())
        engine=FallbackEngine();engine.new_scene(self.lib.rig(base.rig).raw,program.fps);engine.solve(restored)
        self.assert_motion_equal(bake,engine.bake())
        self.assertEqual(len(bake.joints),6)

    def test_replace_and_remove_layer_keep_order_and_restore_source(self):
        base=Plan(beats=[Beat('a',t=0,dur=0),Beat('b',t=1,dur=0)])
        first,_=edit_contact_layer(base,[dict(time=0,joints={'Head':[0,10,0]})],self.lib,'look')
        second,_=edit_contact_layer(first,[dict(time=0,joints={'Head':[0,0,5]})],self.lib,'tilt')
        updated,_=edit_contact_layer(second,[dict(time=0,joints={'Head':[0,30,0]})],self.lib,'look')
        self.assertEqual([r['id'] for r in updated.pose_layers],['look','tilt'])
        removed,_=edit_contact_layer(updated,[],self.lib,'look')
        removed,_=edit_contact_layer(removed,[],self.lib,'tilt')
        self.assertEqual(removed.to_dict(),base.to_dict())
        self.assertEqual(first.pose_layers[0]['keys'][0]['joints']['Head'],[0,10,0])

    def test_hit_pause_and_duplicate_cues_use_existing_resolved_clock(self):
        base=Plan(fps=120,beats=[Beat('a',t=0,dur=0),Beat('hit',t=.5,dur=0,tags=['effector:right_hand']),
            Beat('end',t=1,dur=0)],hit_pauses=[HitPause('hit',frames=6)],
            markers=[MarkerSpec('hit','Hit','1'),MarkerSpec('hit','VFX','burst'),MarkerSpec('hit','VFX','burst')])
        program,old=self.solve(base);duration=(program.frames-1)/program.fps
        result,_=edit_contact_layer(base,[dict(time=0,joints={'Head':[0,0,0]}),
            dict(time=duration,joints={'Head':[0,15,0]})],self.lib,'look')
        new_program,new=self.solve(result)
        for field in ('frames','pauses','hits','markers','beat_meta','gameplay_root'):
            self.assertEqual(getattr(program,field),getattr(new_program,field),field)
        self.assertLess(K.q_angle_deg(new.local_quats['Head'][-1],K.q_from_euler_deg([0,15,0])),.00001)

    def test_invalid_layers_are_rejected_without_mutating_source(self):
        base=Plan(beats=[Beat('a',t=0,dur=0),Beat('b',t=1,dur=0)])
        snapshot=base.to_dict()
        for keys in ([],[dict(time=True)],[dict(time=0,hold=-.1)],[dict(time=float('nan'))],
                     [dict(time=0,hold=float('inf'))],[dict(time=1.1)],[dict(time=0,joints={'missing':[0,0,0]})]):
            with self.subTest(keys=keys),self.assertRaises(ValueError):edit_contact_layer(base,keys,self.lib,'test')
            self.assertEqual(base.to_dict(),snapshot)
        bad=copy.deepcopy(base);bad.pose_layers=[dict(id='same',keys=[dict(time=0)]),dict(id='same',keys=[dict(time=0)])]
        with self.assertRaises(ValueError):compile_plan(bad,self.lib)

    def test_blender_transport_contains_solved_layer_exactly_once(self):
        base=Plan(beats=[Beat('a',t=0,dur=0),Beat('b',t=.2,dur=0)])
        result,_=edit_contact_layer(base,[dict(time=0,joints={'Head':[0,35,0]},root_offset=[0,-.1,0])],self.lib,'acting')
        program,expected=self.solve(result)
        # Intercept only the RPC transport; the real canonical solver still runs.
        engine=object.__new__(BlenderEngine);engine._rig_profile=self.lib.rig(base.rig).raw;engine._fps=120
        sent={}
        engine.call=lambda command,**kw:sent.update(command=command,**kw) or {}
        engine.solve(program)
        self.assertEqual(sent['program']['pose_layers'],[])
        self.assertTrue(program.pose_layers)
        replay=FallbackEngine();replay.new_scene(engine._rig_profile,program.fps)
        replay.solve(Program.from_dict(sent['program']))
        self.assert_motion_equal(expected,replay.bake())


if __name__=='__main__':unittest.main()
