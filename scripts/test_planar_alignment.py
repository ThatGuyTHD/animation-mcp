"""Shared-floor sequences retain stance height without accumulating vertical offsets."""
import copy
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_metrics import evaluate_transitions
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import Beat,MarkerSpec,Plan
from animation_mcp.sequence_authoring import assemble


class PlanarAlignmentTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        program=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(self.lib.rig(plan.rig).raw,plan.fps);engine.solve(program)
        return program,engine.bake()

    def sources(self,rig='r6_classic',fps=60):
        guard=Plan(rig=rig,fps=fps,beats=[Beat('a',t=0,dur=0,root_offset=[4,.4,6],ease='linear'),
            Beat('z',t=1,dur=0,root_offset=[4,.4,4],ease='linear')],
            gameplay_root_keys=[dict(time=0,position=[0,2,0]),dict(time=1,position=[0,2,-2])])
        rise=Plan(rig=rig,fps=fps,beats=[Beat('a',t=0,dur=0,root_offset=[0,-1,0],ease='linear'),
            Beat('z',t=1,dur=0,root_offset=[0,0,-1],ease='linear')],
            gameplay_root_keys=[dict(time=0,position=[0,-.5,0]),dict(time=1,position=[0,.5,-1])],
            markers=[MarkerSpec('z','Phase','upright'),MarkerSpec('z','Phase','upright')])
        return guard,rise

    def test_stance_change_preserves_incoming_height_on_r6_and_r15(self):
        for name in ('r6_classic','r15_native'):
            guard,rise=self.sources(name);before=(guard.to_dict(),rise.to_dict())
            for blend in ('position','velocity'):
                specs=[dict(plan=guard.to_dict(),transition=0),dict(plan=rise.to_dict(),transition=.2,root_alignment='planar',root_blend=blend)]
                result=assemble('rise',specs,self.lib,name);p,b=self.solve(result);_,source=self.solve(rise)
                boundary=result.metadata['boundaries'][1]
                for f in range(boundary['transition_frames'],source.frames):
                    at=boundary['start_frame']+f
                    self.assertAlmostEqual(b.root_pos[at][1],source.root_pos[f][1])
                    for j in b.world_pos:self.assertAlmostEqual(b.world_pos[j][at][1],source.world_pos[j][f][1])
                    self.assertAlmostEqual(dict(p.gameplay_root)[at][1],-.5+f/60)
                self.assertEqual(len(p.markers),2)
            self.assertEqual(before,(guard.to_dict(),rise.to_dict()))

    def test_velocity_blend_keeps_horizontal_behavior_but_fits_height(self):
        guard,rise=self.sources();specs=[dict(plan=guard.to_dict(),transition=0),
            dict(plan=rise.to_dict(),transition=.2,root_blend='velocity',heading_offset_deg=37)]
        legacy=assemble('relative',specs,self.lib,guard.rig);_,a=self.solve(legacy)
        specs[1]['root_alignment']='planar';planar=assemble('planar',specs,self.lib,guard.rig);p,b=self.solve(planar)
        specs[1]['root_blend']='position';_,height_reference=self.solve(assemble('position',specs,self.lib,guard.rig))
        for f in range(b.frames):
            self.assertAlmostEqual(a.root_pos[f][0],b.root_pos[f][0]);self.assertAlmostEqual(a.root_pos[f][2],b.root_pos[f][2])
            self.assertAlmostEqual(b.root_pos[f][1],height_reference.root_pos[f][1])
        start=planar.metadata['boundaries'][1]['start_frame']
        for f in range(13):
            u=f/12;w=u**3*(10+u*(-15+6*u));incoming=-1+f/60
            self.assertAlmostEqual(b.root_pos[start+f][1],.4*(1-w)+incoming*w)
        self.assertGreater(abs(a.root_pos[-1][1]),1)
        self.assertEqual(b.root_pos[-1][1],0)

    def test_trim_speed_repeat_and_turn_do_not_accumulate_stance_height(self):
        guard,rise=self.sources('r15_native',fps=30);rise.markers=[MarkerSpec('z','outside','omitted')]
        result=assemble('repeated',[dict(plan=guard.to_dict(),transition=0),dict(plan=rise.to_dict(),
            start_time=.2,end_time=.8,speed=2,repeat=3,transition=.05,root_alignment='planar',
            root_blend='velocity',heading_alignment='match',heading_offset_deg=25)],self.lib,guard.rig,fps=120)
        _,b=self.solve(result)
        self.assertAlmostEqual(b.root_pos[-1][1],-.2)
        self.assertEqual([r['root_alignment'] for r in result.metadata['boundaries'][1:]],['planar']*3)
        self.assertEqual([len(r['omitted_markers']) for r in result.metadata['boundaries'][1:]],[1]*3)
        for previous,current in zip(result.metadata['boundaries'][1:],result.metadata['boundaries'][2:]):
            self.assertAlmostEqual(b.root_pos[current['start_frame']+current['transition_frames']][1],-.7)
        self.assertEqual(result.metadata['composition'][1]['plan'],rise.to_dict())

    def test_world_scene_heights_and_attached_local_transforms_survive(self):
        for name in ('r6_classic','r15_native'):
            guard,rise=self.sources(name);hand=self.lib.rig(name).chains['arm_r']['effector']
            for plan in (guard,rise):
                plan.objects={'floor_marker':dict(position=[1,0,2]),'held':dict(parent_joint=hand,position=[.2,.3,.4])}
            result=assemble('scene',[dict(plan=guard.to_dict()),dict(plan=rise.to_dict(),transition=.2,
                root_alignment='planar',heading_offset_deg=45,root_blend='velocity')],self.lib,name,object_mode='match')
            world=ObjectTrack(result.objects['floor_marker']);attached=ObjectTrack(result.objects['held'])
            for f in range(len(result.beats)):
                self.assertEqual(world.sample(f,60)[0][1],0)
                self.assertLess(K.vdist(attached.sample(f,60)[0],[.2,.3,.4]),1e-12)

    def test_evaluation_accepts_planar_settings_and_keeps_source_immutable(self):
        guard,rise=self.sources();program,bake=self.solve(guard);before=(guard.to_dict(),rise.to_dict())
        result=evaluate_transitions(guard,program,bake,rise,self.lib,
            [dict(label='grounded',incoming_settings=dict(transition=.2,root_alignment='planar',root_blend='velocity'))],
            {'root':dict(joint=self.lib.rig(guard.rig).root_joint)},context_seconds=.1,subsamples=2)
        self.assertTrue(result['all_evaluated'])
        self.assertEqual(result['candidates'][0]['boundaries'][1]['root_alignment'],'planar')
        self.assertEqual(before,(guard.to_dict(),rise.to_dict()))

    def test_previous_modes_stay_exact_and_invalid_modes_reject(self):
        guard,rise=self.sources();specs=[dict(plan=guard.to_dict()),dict(plan=rise.to_dict(),transition=.2)]
        _,default=self.solve(assemble('default',specs,self.lib,guard.rig))
        explicit=copy.deepcopy(specs)
        for row in explicit:row['root_alignment']='relative'
        _,unchanged=self.solve(assemble('explicit',explicit,self.lib,guard.rig))
        self.assertEqual(default.to_dict(),unchanged.to_dict())
        absolute=assemble('absolute',[dict(plan=rise.to_dict(),root_alignment='absolute')],self.lib,guard.rig)
        self.assertLess(max(K.vdist(a,b) for a,b in zip(self.solve(absolute)[1].root_pos,self.solve(rise)[1].root_pos)),1e-12)
        for mode in ('floor',True,0,None):
            with self.assertRaises(ValueError):assemble('bad',[dict(plan=rise.to_dict(),root_alignment=mode)],self.lib,guard.rig)


if __name__=='__main__':unittest.main(verbosity=2)
