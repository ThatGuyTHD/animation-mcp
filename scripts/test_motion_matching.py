"""Clip windows and landmark search preserve semantics while selecting real poses."""
import copy
import math
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_matching import find_transition, Features
from animation_mcp.schemas import Plan, Beat, MarkerSpec
from animation_mcp.sequence_authoring import assemble
import test_timeline_preservation as timeline_cases


class MotionMatchingTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()

    def solve(self, plan):
        program = compile_plan(plan, self.lib)
        engine = FallbackEngine(); engine.new_scene(self.lib.rig(plan.rig).raw, plan.fps); engine.solve(program)
        return program, engine.bake()

    def fixture(self, name='r6_classic', fps=60):
        rig = self.lib.rig(name); joint = rig.chains['leg_l']['joints'][0]
        point = dict(joint=joint, offset=[0, -2, 0])
        outgoing = Plan(rig=name, fps=fps, beats=[Beat('a', t=0, dur=0),
            Beat('b', t=.5, dur=0, ease='linear', joints={joint:[60, 0, 0]}),
            Beat('z', t=1, dur=0, ease='linear', joints={joint:[0, 0, 0]})])
        incoming = Plan(rig=name, fps=fps, beats=[Beat('a', t=0, dur=0, joints={joint:[60, 0, 0]}),
            Beat('z', t=1, dur=0)])
        return outgoing, incoming, {'leg_tip':point}

    def search(self, outgoing, incoming, points, **kwargs):
        program, bake = self.solve(outgoing)
        return find_transition(outgoing, program, bake, incoming, self.lib,
            kwargs.pop('outgoing_range', [.25, .75]), kwargs.pop('incoming_range', [0, 0]), points, **kwargs)

    def test_r6_and_r15_select_actual_rigid_tip_pose_without_modifying_sources(self):
        for name in ('r6_classic', 'r15_native'):
            out, inc, points = self.fixture(name); before=(out.to_dict(),inc.to_dict())
            report = self.search(out, inc, points, transition=0, velocity_weight=0)
            best = report['candidates'][0]
            self.assertEqual(best['outgoing_end_time'], .5)
            self.assertLess(best['position_rms'], 1e-10)
            self.assertEqual(before, (out.to_dict(), inc.to_dict()))
            result = assemble('matched', [dict(plan=out.to_dict(), transition=0, **best['outgoing_settings']),
                dict(plan=inc.to_dict(), **best['incoming_settings'])], self.lib, name)
            self.assertEqual(result.metadata['boundaries'][0]['source_end_frame'], 30)

    def test_velocity_resolves_equal_pose_with_opposite_direction(self):
        rig=self.lib.rig('r6_classic'); j='Left Arm'; points={'tip':dict(joint=j,offset=[0,-2,0])}
        out=Plan(rig=rig.name,beats=[Beat(str(i),t=i/4,dur=0,ease='linear',joints={j:[angle,0,0]})
            for i,angle in enumerate([0,-30,0,30,0])])
        inc=Plan(rig=rig.name,beats=[Beat('a',t=0,dur=0),Beat('z',t=.25,dur=0,ease='linear',joints={j:[-30,0,0]})])
        kwargs=dict(transition=0,outgoing_range=[.5,1],sample_step_frames=30)
        pose=self.search(out,inc,points,velocity_weight=0,**kwargs)
        velocity=self.search(out,inc,points,velocity_weight=.1,**kwargs)
        self.assertEqual(pose['candidates'][0]['outgoing_end_time'],.5)
        self.assertEqual(velocity['candidates'][0]['outgoing_end_time'],1)
        # One-sided endpoint chords retain a small radial difference; the
        # opposite angular direction must still be decisively more expensive.
        self.assertLess(velocity['candidates'][0]['velocity_rms'],velocity['candidates'][1]['velocity_rms']*.05)

    def test_world_translation_and_yaw_do_not_change_heading_matched_costs(self):
        out,inc,points=self.fixture('r15_native'); out.beats[-1].root_offset=[0,0,-2]
        base=self.search(out,inc,points,transition=.1);_,original=self.solve(out)
        moved=copy.deepcopy(out); root=self.lib.rig(out.rig).root_joint; q=K.q_from_euler_deg([0,37,0])
        for b in moved.beats:
            b.joint_quaternions[root]=list(q)
            p=original.root_pos[round(b.t*out.fps)];b.root_offset=list(K.vadd(K.qrot(q,p),[8,2,-4]))
        aligned=self.search(moved,inc,points,transition=.1)
        for a,b in zip(base['candidates'],aligned['candidates']):
            self.assertEqual(a['outgoing_end_frame'],b['outgoing_end_frame'])
            self.assertAlmostEqual(a['cost'],b['cost'],places=9)

    def test_overlap_cost_uses_assembly_resampling_at_different_rates(self):
        out,inc,points=self.fixture(fps=24);inc.fps=30
        report=self.search(out,inc,points,outgoing_range=[11/24,11/24],incoming_range=[2/30,2/30],transition=.12,fps=60)
        row=report['candidates'][0]
        assembled=assemble('rates',[dict(plan=out.to_dict(),transition=0,**row['outgoing_settings']),
            dict(plan=inc.to_dict(),**row['incoming_settings'])],self.lib,out.rig,fps=60)
        boundary=assembled.metadata['boundaries'][1]
        self.assertEqual(boundary['transition_frames'],7)
        expected=2+7/(round(28/30*60))*28
        self.assertAlmostEqual(row['incoming_overlap_end_frame'],expected)
        self.assertAlmostEqual(report['transition_seconds'],7/60)

    def test_invalid_ranges_landmarks_and_budgets_reject(self):
        out,inc,points=self.fixture(); before=out.to_dict()
        for kwargs in (dict(outgoing_range=[0,1e308]),dict(incoming_range=[1,1]),
            dict(transition=math.inf),dict(velocity_weight=-1),dict(top_k=True),dict(sample_step_frames=0),
            dict(outgoing_range=[0,0]),dict(incoming_range=[True,1])):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError):self.search(out,inc,points,**kwargs)
        for invalid in ({},{'a':dict(joint='missing')},{'a':dict(joint='Left Leg',weight=0)},
                        {'a':dict(joint='Left Leg',offset=[0,math.nan,0])}):
            with self.assertRaises(ValueError):self.search(out,inc,invalid)
        out.beats[-1].t=4;inc.beats[-1].t=4
        with self.assertRaisesRegex(ValueError,'50000'):
            self.search(out,inc,points,outgoing_range=[0,4],incoming_range=[0,4])
        self.assertEqual(before['beats'][:-1],out.to_dict()['beats'][:-1])

    def test_vertical_heading_can_use_preserve_with_an_authored_offset(self):
        out,inc,points=self.fixture();root=self.lib.rig(out.rig).root_joint
        for b in inc.beats:b.joints[root]=[90,0,0]
        with self.assertRaisesRegex(ValueError,'vertical'):self.search(out,inc,points)
        result=self.search(out,inc,points,heading_alignment='preserve',heading_offset_deg=45)
        self.assertTrue(result['candidates'])

    def test_trim_resample_repeat_keeps_pose_roots_and_boundary_cues(self):
        for name in ('r6_classic','r15_native'):
            out,_,_=self.fixture(name,fps=30);out.beats[-1].root_offset=[0,0,-2]
            out.gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-2])]
            out.markers=[MarkerSpec('a','VFX','outside'),MarkerSpec('b','VFX','pulse'),MarkerSpec('b','VFX','pulse'),MarkerSpec('z','VFX','end')]
            before=out.to_dict();source,original=self.solve(out)
            result=assemble('window',[dict(plan=out.to_dict(),start_time=.2,end_time=.6,speed=2,repeat=2,transition=0)],self.lib,name,fps=60)
            program,bake=self.solve(result)
            self.assertEqual(bake.frames,25)
            self.assertEqual(len(program.markers),4)
            self.assertEqual([m.frame for m in program.markers],[9,9,21,21])
            self.assertLess(K.vdist(bake.root_pos[0],original.root_pos[6]),1e-9)
            self.assertLess(K.vdist(program.gameplay_root[0][1],[0,0,-.4]),1e-9)
            for j in bake.joints:self.assertLess(K.q_angle_deg(bake.local_quats[j][12],original.local_quats[j][6]),1e-5)
            self.assertEqual(len(result.metadata['boundaries'][0]['omitted_markers']),2)
            self.assertEqual(out.to_dict(),before)

    def test_trim_preserves_simultaneous_strikes_and_clips_baked_pauses(self):
        fixture=timeline_cases.TimelinePreservationTests();fixture.setUp();plan=fixture.plan
        result=assemble('strike_window',[dict(plan=plan.to_dict(),start_time=.5,end_time=.55,transition=0)],self.lib,plan.rig)
        program,bake=self.solve(result)
        self.assertEqual(bake.frames,4);self.assertEqual(program.pauses,[(0,3)])
        self.assertEqual({h['effector'] for h in program.hits},{'left_hand','right_hand'})
        self.assertEqual(len(program.markers),4)
        result=assemble('inside_pause',[dict(plan=plan.to_dict(),start_time=.55,end_time=.7,transition=0)],self.lib,plan.rig)
        program,_=self.solve(result)
        self.assertEqual(program.markers,[]);self.assertEqual(program.pauses,[(0,3)])

    def test_trim_includes_duplicate_cues_at_both_source_endpoints(self):
        out,_,_=self.fixture();out.markers=[MarkerSpec('b','VFX','entry'),MarkerSpec('b','VFX','entry'),MarkerSpec('z','VFX','exit')]
        result=assemble('edges',[dict(plan=out.to_dict(),start_time=.5,end_time=1,transition=0)],self.lib,out.rig)
        program,_=self.solve(result)
        self.assertEqual([(m.frame,m.value) for m in program.markers],[(0,'entry'),(0,'entry'),(30,'exit')])

    def test_invalid_trim_and_extreme_speed_fail_before_sampling(self):
        out,_,_=self.fixture();before=out.to_dict()
        for params in (dict(start_time=.5,end_time=.5),dict(start_time=.6,end_time=.5),
                       dict(start_time=-1),dict(end_time=2),dict(end_time=1e308),
                       dict(speed=1e-320),dict(speed=1e308),dict(transition=1e308),
                       dict(speed=True),dict(transition=False)):
            with self.subTest(params=params),self.assertRaises(ValueError):
                assemble('bad',[dict(plan=out.to_dict(),**params)],self.lib,out.rig)
        self.assertEqual(before,out.to_dict())


if __name__=='__main__':unittest.main(verbosity=2)
