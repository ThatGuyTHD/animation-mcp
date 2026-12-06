"""Long performances retain facing, route, pose structure and events at joins."""
import copy
import math
import os
import unittest
from unittest.mock import patch
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.sequence_authoring import assemble


class SequenceAlignmentTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        rig=self.lib.rig(plan.rig);prog=compile_plan(plan,self.lib)
        engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
        return rig,prog,engine.bake()

    def clips(self,rig_name='r6_classic',fps=60):
        root=self.lib.rig(rig_name).root_joint
        turn=Plan(rig=rig_name,fps=fps,beats=[Beat('a',t=0,dur=0),
            Beat('z',t=1,dur=0,joints={root:[0,90,0]},ease='linear')])
        walk=Plan(rig=rig_name,fps=fps,beats=[Beat('a',t=0,dur=0),
            Beat('z',t=1,dur=0,root_offset=[0,0,-2],ease='linear')],
            gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-2])],
            markers=[MarkerSpec('z','Footstep','left'),MarkerSpec('z','VFX','dust'),MarkerSpec('z','VFX','dust')])
        return turn,walk

    def test_turn_then_travel_matches_heading_and_rotates_both_root_paths(self):
        for name in ('r6_classic','r15_native'):
            turn,walk=self.clips(name);original=(turn.to_dict(),walk.to_dict())
            result=assemble('turn_walk',[dict(plan=turn.to_dict(),transition=0),
                dict(plan=walk.to_dict(),transition=.2,heading_alignment='match')],self.lib,name)
            rig,prog,bake=self.solve(result)
            self.assertLess(K.q_angle_deg(bake.local_quats[rig.root_joint][-1],K.q_from_euler_deg([0,90,0])),1e-5)
            self.assertLess(K.vdist(bake.root_pos[-1],[-2,0,0]),1e-8)
            self.assertLess(K.vdist(prog.gameplay_root[-1][1],[-2,0,0]),1e-8)
            self.assertEqual(original,(turn.to_dict(),walk.to_dict()))
            self.assertEqual(len(prog.markers),3)
            self.assertEqual(sum(m.name=='VFX' for m in prog.markers),2)
            self.assertAlmostEqual(result.metadata['boundaries'][1]['heading_rotation_deg'],90)

    def test_preserve_default_retains_authored_world_heading(self):
        turn,walk=self.clips()
        result=assemble('legacy',[dict(plan=turn.to_dict()),dict(plan=walk.to_dict(),transition=.2)],self.lib,turn.rig)
        rig,_,bake=self.solve(result)
        self.assertLess(K.q_angle_deg(bake.local_quats[rig.root_joint][-1],K.IDENTITY),1e-8)
        self.assertLess(K.vdist(bake.root_pos[-1],[0,0,-2]),1e-8)

    def test_explicit_heading_offset_rotates_about_the_first_root_position(self):
        _,walk=self.clips();walk.beats[0].root_offset=[4,1,6];walk.beats[-1].root_offset=[4,1,4]
        walk.gameplay_root_keys=[dict(time=0,position=[10,2,8]),dict(time=1,position=[10,2,6])]
        result=assemble('stage',[dict(plan=walk.to_dict(),heading_offset_deg=90,root_alignment='absolute')],self.lib,walk.rig)
        rig,prog,bake=self.solve(result)
        self.assertLess(K.vdist(bake.root_pos[0],[4,1,6]),1e-8)
        self.assertLess(K.vdist(bake.root_pos[-1],[2,1,6]),1e-8)
        self.assertLess(K.vdist(prog.gameplay_root[-1][1],[8,2,8]),1e-8)
        self.assertLess(K.q_angle_deg(bake.local_quats[rig.root_joint][-1],K.q_from_euler_deg([0,90,0])),1e-5)

    def test_heading_match_is_equivariant_under_a_stage_rotation(self):
        turn,walk=self.clips('r15_native')
        specs=[dict(plan=turn.to_dict(),transition=0),dict(plan=walk.to_dict(),transition=.2,heading_alignment='match')]
        baseline=assemble('base',specs,self.lib,turn.rig)
        shifted=copy.deepcopy(specs);shifted[0]['heading_offset_deg']=37
        rotated=assemble('rotated',shifted,self.lib,turn.rig)
        rig,_,a=self.solve(baseline);_,_,b=self.solve(rotated);q=K.q_from_euler_deg([0,37,0])
        for f in range(a.frames):
            self.assertLess(K.vdist(K.qrot(q,a.root_pos[f]),b.root_pos[f]),1e-8)
            for j in rig.order:
                if j!=rig.root_joint:self.assertLess(K.q_angle_deg(a.local_quats[j][f],b.local_quats[j][f]),1e-5)

    def test_repeated_turns_accumulate_orientation_and_keep_all_end_cues(self):
        turn,_=self.clips();turn.markers=[MarkerSpec('z','VFX','turn'),MarkerSpec('z','VFX','turn')]
        result=assemble('turns',[dict(plan=turn.to_dict(),repeat=4,transition=0,heading_alignment='match')],self.lib,turn.rig)
        rig,prog,bake=self.solve(result)
        self.assertEqual(bake.frames,241)
        self.assertEqual(len(prog.markers),8)
        for f,yaw in ((60,90),(120,180),(180,270),(240,360)):
            self.assertLess(K.q_angle_deg(bake.local_quats[rig.root_joint][f],K.q_from_euler_deg([0,yaw,0])),1e-5)

    def test_resampling_retains_heading_and_every_named_event(self):
        turn,walk=self.clips(fps=30)
        result=assemble('retimed',[dict(plan=turn.to_dict(),transition=0,speed=2),
            dict(plan=walk.to_dict(),transition=.1,heading_alignment='match',speed=2,repeat=2)],self.lib,turn.rig,fps=120)
        rig,prog,bake=self.solve(result)
        self.assertEqual(bake.fps,120);self.assertEqual(len(prog.markers),6)
        self.assertLess(K.q_angle_deg(bake.local_quats[rig.root_joint][-1],K.q_from_euler_deg([0,90,0])),1e-5)

    def test_frame_budget_counts_actual_overlapping_output(self):
        _,walk=self.clips(fps=10)
        with patch.dict(os.environ,{'ANIMMCP_MAX_FRAMES':'20'}):
            result=assemble('fits',[dict(plan=walk.to_dict(),repeat=2,transition=.2)],self.lib,walk.rig,fps=10)
            self.assertEqual(len(result.beats),19)
            with self.assertRaisesRegex(ValueError,'resource budget'):
                assemble('too_large',[dict(plan=walk.to_dict(),repeat=3,transition=.2)],self.lib,walk.rig,fps=10)

    def test_velocity_blend_removes_position_pullback_at_a_stop(self):
        for rig in ('r6_classic','r15_native'):
            _,walk=self.clips(rig)
            hold=Plan(rig=rig,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)])
            specs=[dict(plan=walk.to_dict(),transition=0),dict(plan=hold.to_dict(),transition=.2)]
            _,_,legacy=self.solve(assemble('position',specs,self.lib,rig))
            specs[1]['root_blend']='velocity'
            result=assemble('velocity',specs,self.lib,rig);_,prog,bake=self.solve(result)
            self.assertTrue(any(b[2]>a[2]+1e-6 for a,b in zip(legacy.root_pos,legacy.root_pos[1:])))
            speeds=[(a[2]-b[2])*60 for a,b in zip(bake.root_pos,bake.root_pos[1:])]
            self.assertTrue(all(-1e-8<=v<=2+1e-8 for v in speeds))
            self.assertLess(K.vdist(bake.root_pos[-1],[0,0,-1.8]),1e-8)
            self.assertLess(K.vdist(prog.gameplay_root[-1][1],bake.root_pos[-1]),1e-8)

    def test_velocity_blend_rotates_travel_and_rejects_absolute_anchors(self):
        turn,walk=self.clips()
        specs=[dict(plan=turn.to_dict(),transition=0),dict(plan=walk.to_dict(),transition=.2,
            heading_alignment='match',root_blend='velocity')]
        result=assemble('turn_then_walk',specs,self.lib,turn.rig);_,prog,bake=self.solve(result)
        self.assertLess(K.vdist(bake.root_pos[-1],[-1.8,0,0]),1e-8)
        self.assertLess(K.vdist(prog.gameplay_root[-1][1],[-1.8,0,0]),1e-8)
        self.assertTrue(all(b[0]<=a[0]+1e-8 for a,b in zip(bake.root_pos,bake.root_pos[1:])))
        specs[1]['root_alignment']='absolute'
        with self.assertRaisesRegex(ValueError,'relative root alignment'):
            assemble('invalid',specs,self.lib,turn.rig)

    def test_ambiguous_vertical_heading_requires_an_explicit_choice(self):
        turn,walk=self.clips();root=self.lib.rig(turn.rig).root_joint
        turn.beats[-1].joints[root]=[90,0,0]
        with self.assertRaisesRegex(ValueError,'vertical'):
            assemble('ambiguous',[dict(plan=turn.to_dict()),dict(plan=walk.to_dict(),heading_alignment='match')],self.lib,turn.rig)
        # An authored yaw offset remains usable for floor/ceiling performances.
        result=assemble('explicit',[dict(plan=turn.to_dict(),heading_offset_deg=45)],self.lib,turn.rig)
        self.assertTrue(result.beats)

    def test_invalid_controls_reject_without_changing_the_source(self):
        turn,walk=self.clips();original=walk.to_dict()
        for changes in (dict(heading_alignment='auto_magic'),dict(heading_offset_deg=float('nan')),
                        dict(heading_offset_deg=float('inf')),dict(heading_offset_deg='90')):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                assemble('bad',[dict(plan=walk.to_dict(),**changes)],self.lib,walk.rig)
        self.assertEqual(original,walk.to_dict())


if __name__=='__main__':unittest.main(verbosity=2)
