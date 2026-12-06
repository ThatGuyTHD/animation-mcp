"""Plane fitting, edit bounds, rollback and source retention without fake geometry."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from animation_mcp.compiler import compile_plan
from animation_mcp.library import Library, RigProfile
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.surface_support import (corrected_objects, fit_supports, regions_for_rig,
    sample_budget, support_errors, support_specs)


class MeasurementOracle:
    """Controlled measurement response for orchestration tests, not a skin model."""
    def __init__(self, response=.8, reachable=True, new_penetration=False, root_change=False):
        self.response=response;self.reachable=reachable;self.new_penetration=new_penetration
        self.root_change=root_change
        self.closed=False;self.solves=0

    def new_scene(self, raw, fps): pass

    def solve(self, program): self.program=program;self.solves+=1

    def bake(self):
        return SimpleNamespace(diagnostics=[dict(id=c['id'],status='passed' if self.reachable else 'failed')
                                            for c in self.program.constraints],
            root_pos=[[0,.1 if self.root_change and self.solves>1 else 0,0] for _ in range(self.program.frames)])

    def call(self, name, **kwargs):
        n=kwargs['subsamples']
        if name=='measure_surface_ground':
            minimum=-.2 if self.solves>1 and self.new_penetration else .005
            return dict(ground_y=0,samples=[dict(frame=k/n,minimum_y=minimum)
                for k in range((self.program.frames-1)*n+1)])
        regions={}
        for label,spec in kwargs['regions'].items():
            track=ObjectTrack(self.program.objects[spec['target_object']]);samples=[]
            for k in range((spec['end_frame']-spec['start_frame'])*n+1):
                frame=spec['start_frame']+k/n
                distance=.06+self.response*track.sample(frame,self.program.fps)[0][1]
                samples.append(dict(frame=frame,minimum_distance=distance))
            regions[label]=dict(samples=samples,eligible_vertices=1)
        return dict(regions=regions,subsamples=n)

    def close(self): self.closed=True


class SurfaceSupportTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library();raw=copy.deepcopy(self.lib.rig('r15_native').raw)
        # Placeholder provenance is consumed only by the measurement mock; no asset is created.
        raw['mesh_source']={'path':'not_loaded_by_unit_test'};self.rig=RigProfile.load(raw)
        self.lib._rigs[self.rig.name]=self.rig
        self.plan=Plan(rig=self.rig.name,fps=30,beats=[Beat('a',t=0,dur=0),
            Beat('z',t=1,dur=0,joints={'LeftUpperArm':[30,0,0]})],
            objects={'guide':dict(keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,0])]),
                     'unrelated':dict(position=[4,5,6])},
            constraints=[dict(id='left',kind='grip',chain='leg_l',target_object='guide',
                              from_beat='a',to_beat='z',fade_in=.1,fade_out=.1)],
            markers=[MarkerSpec('z','VFX','pulse')]*2,
            gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[1,0,0])],
            metadata={'surface_ground_fit':{'minimum_clearance':.005}})
        self.program=compile_plan(self.plan,self.lib)
        self.supports={'left':dict(constraint_id='left',joints=['LeftFoot'],plane_point=[0,0,0],clearance=.005)}

    def fit(self,oracle,**kw):
        with patch('animation_mcp.surface_support.BlenderEngine',return_value=oracle):
            return fit_supports(self.plan,self.program,self.rig,self.lib,self.supports,**kw)

    def test_measured_feedback_converges_and_preserves_editable_source_events_and_root(self):
        source=self.plan.to_dict();oracle=MeasurementOracle()
        fitted=self.fit(oracle,tolerance=.0001)
        report=fitted.metadata['surface_support_fit']
        self.assertLessEqual(report['history'][-1]['regions']['left']['max_error'],.0001)
        self.assertGreater(report['iterations'],1)
        self.assertEqual(fitted.metadata['surface_support_source'],source)
        self.assertNotIn('surface_ground_fit',fitted.metadata)
        self.assertEqual(fitted.objects['unrelated'],self.plan.objects['unrelated'])
        self.assertEqual(fitted.to_dict()['beats'],self.plan.to_dict()['beats'])
        self.assertEqual(fitted.gameplay_root_keys,self.plan.gameplay_root_keys)
        self.assertEqual([(m.frame,m.name,m.value) for m in compile_plan(fitted,self.lib).markers],
                         [(m.frame,m.name,m.value) for m in self.program.markers])
        self.assertEqual(source,self.plan.to_dict());self.assertTrue(oracle.closed)

    def test_total_adjustment_cap_cannot_accumulate_across_iterations(self):
        source=self.plan.to_dict();oracle=MeasurementOracle()
        with self.assertRaisesRegex(ValueError,'did not converge'):
            self.fit(oracle,max_adjustment=.01,iterations=3)
        for key in oracle.program.objects['guide']['keys']:
            self.assertLessEqual(abs(key['position'][1]),.010000001)
        self.assertEqual(self.plan.to_dict(),source);self.assertTrue(oracle.closed)

    def test_clearance_mode_retains_existing_swing_height(self):
        self.supports['left']['mode']='clearance';oracle=MeasurementOracle()
        result=self.fit(oracle)
        self.assertEqual(result.objects,self.plan.objects)
        self.assertEqual(result.metadata['surface_support_fit']['iterations'],0)

    def test_unreachable_or_new_floor_penetration_prevents_commit(self):
        source=self.plan.to_dict()
        for oracle,message in ((MeasurementOracle(reachable=False),'not reachable'),
                               (MeasurementOracle(new_penetration=True),'additional floor'),
                               (MeasurementOracle(root_change=True),'move the root')):
            with self.subTest(message=message),self.assertRaisesRegex(ValueError,message):
                self.fit(oracle)
            self.assertEqual(self.plan.to_dict(),source);self.assertTrue(oracle.closed)

    def test_plane_projection_preserves_tangential_coordinates_and_rotation(self):
        self.supports['left']['plane_normal']=[2,0,0]
        specs=support_specs(self.supports,self.program,self.rig)
        samples=[dict(frame=k/2,minimum_distance=.055) for k in range(6,55)]
        measurement=dict(subsamples=2,regions={'left':dict(samples=samples,eligible_vertices=1)})
        objects,maximum=corrected_objects(self.program,self.plan.objects,specs,measurement,.12)
        self.assertAlmostEqual(maximum,.05)
        for f in (0,2,3,15,27,28,30):
            key=objects['guide']['keys'][f]
            self.assertEqual(key['position'][1:],[0,0]);self.assertEqual(key['quaternion'],[0,0,0,1])
            self.assertAlmostEqual(key['position'][0],-.05)  # Existing fade, not guide position, controls acquisition.

    def test_region_validation_and_resource_bounds_reject_invalid_input(self):
        for change in ({'plane_normal':[0,0,0]},{'min_weight':True},{'min_weight':float('nan')},
                       {'joints':['LeftFoot','LeftFoot']},{'joints':['unknown']},{'plane_point':[0,float('inf'),0]}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                regions_for_rig({'left':dict(self.supports['left'],**change)},self.rig)
        specs=support_specs(self.supports,self.program,self.rig)
        with self.assertRaises(ValueError):sample_budget(self.program,self.rig,specs,True)
        with self.assertRaises(ValueError):sample_budget(SimpleNamespace(frames=300001),self.rig,specs,2)

    def test_sloped_surface_correction_does_not_smear_between_neighboring_frames(self):
        specs=support_specs(self.supports,self.program,self.rig)
        samples=[dict(frame=k/2,minimum_distance=.005+.001*(k/2)) for k in range(6,55)]
        measurement=dict(subsamples=2,regions={'left':dict(samples=samples,eligible_vertices=1)})
        objects,_=corrected_objects(self.program,self.plan.objects,specs,measurement,.12)
        track=ObjectTrack(objects['guide'])
        for s in samples:
            fitted_distance=s['minimum_distance']+track.sample(s['frame'],30)[0][1]
            self.assertAlmostEqual(fitted_distance,.005,places=10)

    def test_subframe_intrusion_is_cleared_by_interpolated_neighbor_corrections(self):
        specs=support_specs(self.supports,self.program,self.rig)
        samples=[dict(frame=k/2,minimum_distance=-.015 if k==31 else .005) for k in range(6,55)]
        measurement=dict(subsamples=2,regions={'left':dict(samples=samples,eligible_vertices=1)})
        objects,_=corrected_objects(self.program,self.plan.objects,specs,measurement,.12)
        track=ObjectTrack(objects['guide'])
        for s in samples:
            self.assertGreaterEqual(s['minimum_distance']+track.sample(s['frame'],30)[0][1],.005-1e-10)

    def test_shared_targets_and_transition_only_constraints_are_rejected(self):
        for extra in ('shared','attached','fade','weight'):
            plan=Plan.from_dict(self.plan.to_dict())
            if extra=='shared':plan.constraints.append(dict(plan.constraints[0],id='other'))
            if extra=='attached':plan.objects['guide']['parent_joint']=self.rig.root_joint
            if extra=='fade':plan.constraints[0]['fade_in']=1.1
            if extra=='weight':plan.constraints[0]['weight']=.5
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                support_specs(self.supports,compile_plan(plan,self.lib),self.rig)

    def test_incomplete_surface_samples_and_native_part_only_rigs_are_rejected(self):
        specs=support_specs(self.supports,self.program,self.rig)
        with self.assertRaisesRegex(ValueError,'complete ordered'):
            support_errors(dict(subsamples=2,regions={'left':dict(samples=[],eligible_vertices=1)}),specs)
        native=Library().rig('r6_classic')
        with patch('animation_mcp.surface_support.BlenderEngine') as engine:
            with self.assertRaisesRegex(ValueError,'imported existing skin'):
                fit_supports(self.plan,self.program,native,self.lib,self.supports)
            engine.assert_not_called()

    def test_edit_cannot_open_a_previously_closed_object_loop(self):
        self.plan.loop=True;self.plan.constraints[0].update(fade_in=0,fade_out=.5)
        program=compile_plan(self.plan,self.lib);specs=support_specs(self.supports,program,self.rig)
        measurement=dict(subsamples=1,regions={'left':dict(eligible_vertices=1,
            samples=[dict(frame=f,minimum_distance=.055) for f in range(16)])})
        # A fade reaching the seam gives equal guide corrections. A window ending early cannot do so.
        specs['left']['active_end']=20
        with self.assertRaisesRegex(ValueError,'closed loop'):
            corrected_objects(program,self.plan.objects,specs,measurement,.12)


if __name__=='__main__':unittest.main()
