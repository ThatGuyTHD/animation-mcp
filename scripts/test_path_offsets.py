"""Sparse path shaping survives contacts, attachments, clocks and support fitting."""
import copy
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import interpolated_contact_errors
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.motion_retiming import retime
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.scene_contact_metrics import ContactMeasurements
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.sequence_authoring import assemble
import test_surface_support as support_tests


class PathOffsetTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def plan(self,name='r6_classic'):
        return Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            markers=[MarkerSpec('z','VFX','pulse')]*2)

    def solve(self,plan):
        program=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(self.lib.rig(plan.rig).raw,plan.fps);engine.solve(program)
        return program,engine.bake()

    def test_additive_path_keeps_base_rotation_and_is_an_immutable_snapshot(self):
        q=K.q_from_euler_deg([0,90,0])
        obj=dict(keys=[dict(time=0,position=[1,2,3],quaternion=q),
                       dict(time=1,position=[3,2,3],quaternion=q)],
            position_offsets=[dict(time=0,offset=[0,0,0]),dict(time=1,offset=[0,2,0],ease='quad_in')])
        before=copy.deepcopy(obj);track=ObjectTrack(obj)
        self.assertEqual(track.sample(.5,1)[0],(2.,2.5,3.))
        self.assertLess(K.q_angle_deg(track.sample(.5,1)[1],q),1e-5)
        self.assertEqual(obj,before)
        obj['position_offsets'][1]['offset'][1]=100
        self.assertEqual(track.sample(.5,1)[0],(2.,2.5,3.))
        self.assertEqual(ObjectTrack(dict(position=[1,2,3],position_offsets=[])).sample(2,1)[0],(1,2,3))

    def test_sparse_endpoints_persist_and_closed_spline_keeps_velocity(self):
        obj=dict(position=[2,0,0],position_offsets=[dict(time=t,offset=[x,0,0])
            for t,x in [(0,0),(.3,1),(1,0),(1.7,-1),(2,0)]])
        track=ObjectTrack(obj,loop=True);h=1e-5
        self.assertLess(abs((track.sample(h,1)[0][0]-2)/h-(2-track.sample(2-h,1)[0][0])/h),.001)
        held=ObjectTrack(dict(position_offsets=[dict(time=.2,offset=[1,2,3]),dict(time=.8,offset=[4,5,6])]))
        self.assertEqual(held.sample(0,1)[0],(1.,2.,3.))
        self.assertEqual(held.sample(1,1)[0],(4.,5.,6.))

    def test_native_body_contacts_and_between_frame_metrics_use_displaced_path(self):
        for name in ('r6_classic','r15_native'):
            plan=self.plan(name);rig=self.lib.rig(name)
            plan.objects={'guide':dict(position=list(rig.pivot(rig.root_joint)),position_offsets=[
                dict(time=0,offset=[0,0,0]),dict(time=1,offset=[.2,0,0],ease='quad_in')])}
            plan.constraints=[dict(id='body',kind='root_position',joint=rig.root_joint,target_object='guide',
                from_beat='a',to_beat='z',max_root_adjustment=.3,tolerance=.001)]
            program,bake=self.solve(plan)
            self.assertLess(bake.diagnostics[0]['max_error'],1e-10)
            self.assertAlmostEqual(bake.root_pos[30][0],.05,places=10)
            self.assertAlmostEqual(interpolated_contact_errors(rig,program,bake)[0]['max_error'],.2/(4*60*60),places=10)
            self.assertEqual(len(program.markers),2)

    def test_attached_offsets_follow_parent_axes_without_object_rotation(self):
        for name in ('r6_classic','r15_native'):
            rig=self.lib.rig(name);plan=self.plan(name)
            plan.beats[-1].joints={rig.root_joint:[0,90,0]};program,bake=self.solve(plan)
            obj=dict(parent_joint=rig.root_joint,position=[.1,.2,.3],quaternion=list(K.q_from_euler_deg([0,50,0])),
                position_offsets=[dict(time=0,offset=[.4,0,0])])
            meter=ContactMeasurements(rig,{'p':{}},{'touch':dict(landmark='p',target_object='g')},{'g':obj})
            for f in (0,30,60):
                wp,wq=world_transforms(rig,{j:qs[f] for j,qs in bake.local_quats.items()},bake.root_pos[f])
                expected=K.vadd(wp[rig.root_joint],K.qrot(wq[rig.root_joint],(.5,.2,.3)))
                meter.sample(f,60,{'p':expected},wp,wq)
            self.assertTrue(all(K.vlen(p)<1e-10 for p in meter.samples['touch']))

    def test_retiming_bakes_static_or_keyed_offset_path_once_and_retains_source(self):
        for name in ('r6_classic','r15_native'):
            for base in (dict(position=[2,0,0]),dict(keys=[dict(time=0,position=[2,0,0]),dict(time=1,position=[3,0,0])])):
                plan=self.plan(name);plan.objects={'g':dict(base,position_offsets=[dict(time=0,offset=[0,0,0]),
                    dict(time=1,offset=[0,.4,0],ease='quad_in')])}
                original=plan.to_dict();program,bake=self.solve(plan)
                edited=retime(plan,program,bake,[dict(time=0,source_time=0),dict(time=2,source_time=1)],self.lib)
                self.assertNotIn('position_offsets',edited.objects['g'])
                for f in (0,15,30,60,90,120):
                    self.assertLess(K.vdist(ObjectTrack(edited.objects['g']).sample(f,60)[0],
                        ObjectTrack(plan.objects['g']).sample(f/2,60)[0]),1e-10)
                self.assertEqual(edited.metadata['retime_source'],original)
                self.assertEqual(plan.to_dict(),original);self.assertEqual(len(edited.markers),2)

    def test_shared_sequence_blends_different_offsets_once_and_rotates_world_path(self):
        for name in ('r6_classic','r15_native'):
            plan=self.plan(name);plan.fps=10
            for k in ('world','attached'):
                plan.objects[k]=dict(position=[1,0,0],position_offsets=[dict(time=0,offset=[1,0,0])])
            plan.objects['attached']['parent_joint']=self.lib.rig(name).root_joint
            incoming=Plan.from_dict(plan.to_dict())
            for obj in incoming.objects.values():obj['position_offsets'][0]['offset']=[3,0,0]
            original=plan.to_dict()
            result=assemble('offset_join',[dict(plan=original,transition=0,heading_offset_deg=90),
                dict(plan=incoming.to_dict(),transition=.4,heading_offset_deg=90,root_alignment='absolute')],
                self.lib,name,fps=10,object_mode='match')
            for obj in result.objects.values():self.assertNotIn('position_offsets',obj)
            for f in range(5):
                u=f/4;w=u*u*u*(10+u*(-15+6*u));x=2+2*w
                self.assertLess(K.vdist(ObjectTrack(result.objects['world']).sample(6+f,10)[0],[0,0,-x]),1e-9)
                self.assertLess(K.vdist(ObjectTrack(result.objects['attached']).sample(6+f,10)[0],[x,0,0]),1e-9)
            self.assertEqual(plan.to_dict(),original);self.assertEqual(len(self.solve(result)[0].markers),4)

    def test_skin_support_fitting_does_not_add_offsets_twice(self):
        fixture=support_tests.SurfaceSupportTests();fixture.setUp()
        fixture.plan.objects['guide']['position_offsets']=[dict(time=0,offset=[0,.015,.01])]
        fixture.plan.objects['unrelated']['position_offsets']=[dict(time=0,offset=[0,.2,0])]
        fixture.program=compile_plan(fixture.plan,fixture.lib);before=fixture.plan.to_dict()
        fitted=fixture.fit(support_tests.MeasurementOracle(),tolerance=.0001)
        self.assertNotIn('position_offsets',fitted.objects['guide'])
        self.assertEqual(fitted.objects['unrelated'],fixture.plan.objects['unrelated'])
        self.assertEqual(fitted.metadata['surface_support_source'],before)
        p=ObjectTrack(fitted.objects['guide']).sample(15,30)[0]
        self.assertAlmostEqual(p[2],.01,places=10)
        self.assertLess(abs(.06+.8*p[1]-.005),.0001)

    def test_invalid_offset_edits_reject_without_mutating_plan(self):
        good=[dict(time=0,offset=[0,0,0])]
        bad=[None,{},[None],[dict(time=0)],[dict(time=True,offset=[0,0,0])],
             [dict(time=-1,offset=[0,0,0])],[dict(time=float('inf'),offset=[0,0,0])],
             [dict(time=0,offset=[True,0,0])],[dict(time=0,offset=[float('nan'),0,0])],
             [dict(time=0,offset=[0,0])],[dict(time=0,offset=[0,0,0],quaternion=[0,0,0,1])],
             [dict(time=0,offset=[0,0,0],ease=None)],[dict(time=0,offset=[0,0,0],overshoot=True)],
             [dict(time=0,offset=[0,0,0],overshoot=3)],good*2,good*4097]
        for keys in bad:
            plan=self.plan();plan.objects={'g':dict(position_offsets=keys)};before=copy.deepcopy(plan.to_dict())
            with self.subTest(keys=str(keys)[:60]),self.assertRaises(ValueError):compile_plan(plan,self.lib)
            # JSON-like NaN values do not compare equal to fresh NaNs; the deep
            # copy shares these scalar sentinels and all container content remains.
            self.assertEqual(plan.to_dict(),before)

    def test_preserve_bend_rejects_truthy_strings_and_numbers(self):
        for name in ('r6_classic','r15_native'):
            plan=self.plan(name);plan.objects={'g':dict(position=[0,0,0])}
            contact=dict(id='arm',kind='position',chain='arm_l',target_object='g',from_beat='a',to_beat='z')
            for value in ('false','true',0,1,None,[],{}):
                plan.constraints=[dict(contact,preserve_bend=value)]
                with self.subTest(value=value,rig=name),self.assertRaisesRegex(ValueError,'preserve_bend must be a boolean'):
                    compile_plan(plan,self.lib)
            for value in (False,True):
                plan.constraints=[dict(contact,preserve_bend=value)];compile_plan(plan,self.lib)


if __name__=='__main__':unittest.main()
