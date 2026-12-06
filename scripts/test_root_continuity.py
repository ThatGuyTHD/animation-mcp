"""Support corrections must remain reachable and avoid discarded-boundary pops."""
import copy
import math
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import measure_part_ground
from animation_mcp.foot_contacts import correction_motion
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.motion_studies import build_study
from animation_mcp.rigid_support import pose_rigid_translation
from animation_mcp.schemas import Beat, FootLock, Plan


class RootContinuityTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        program=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(self.lib.rig(plan.rig).raw,plan.fps);engine.solve(program)
        return program,engine.bake()

    def test_root_cap_boundary_keeps_a_feasible_floor_solution(self):
        # The old fitter discarded the nearest floor-circle point when it
        # exceeded the cap, even though another point on that circle fit.
        center=(.86,-2.23,.68);radius=math.sqrt(5.25);preferred=(-.09,-.16,.45)
        points=[]
        for cap in (.66,.655,.65,.645,.64):
            point=pose_rigid_translation([(center,radius)],cap,preferred,minimum_y=0)
            self.assertGreaterEqual(point[1],-1e-8)
            self.assertLessEqual(K.vlen(point),cap+1e-8)
            self.assertAlmostEqual(K.vdist(point,center),radius,places=8)
            points.append(point)
        self.assertLess(max(K.vdist(a,b) for a,b in zip(points,points[1:])),.05)
        point=points[2]
        # Independent feasible samples on the horizontal intersection circle
        # bound the objective without repeating the projection implementation.
        radial=math.sqrt(radius*radius-center[1]*center[1])
        samples=[(center[0]+radial*math.cos(i*math.tau/4096),0,center[2]+radial*math.sin(i*math.tau/4096)) for i in range(4096)]
        feasible=[p for p in samples if K.vlen(p)<=.65]
        self.assertTrue(feasible)
        self.assertLessEqual(K.vdist(point,preferred),min(K.vdist(p,preferred) for p in feasible)+1e-7)

    def test_simultaneous_supports_preserve_reach_order_and_translation_limit(self):
        spheres=[((-.5,-2,0),math.sqrt(4.25)),((.5,-2,0),math.sqrt(4.25))]
        point=pose_rigid_translation(spheres,.65,(.3,-.3,1),minimum_y=-.05)
        self.assertGreaterEqual(point[1],-.05-1e-8)
        self.assertLessEqual(K.vlen(point),.65+1e-8)
        for center,radius in spheres:self.assertAlmostEqual(K.vdist(point,center),radius,places=8)
        self.assertLess(K.vdist(point,pose_rigid_translation(spheres[::-1],.65,(.3,-.3,1),-.05)),1e-8)

    def test_impossible_height_retains_reach_and_cap_at_the_highest_feasible_point(self):
        spheres=[((0,-2,0),2)]
        point=pose_rigid_translation(spheres,.2,(.1,-.1,.1),minimum_y=.5)
        self.assertAlmostEqual(point[1],0,places=8)
        self.assertAlmostEqual(K.vdist(point,spheres[0][0]),2,places=8)
        self.assertLessEqual(K.vlen(point),.2+1e-8)
        self.assertLess(point[1],.5)
        impossible=pose_rigid_translation([((0,-4,0),1)],.2,(0,0,0),minimum_y=0)
        self.assertLessEqual(K.vlen(impossible),.2+1e-8)
        self.assertGreater(abs(K.vdist(impossible,(0,-4,0))-1),1)

    def test_smoothing_reduces_melee_correction_steps_without_losing_the_plant(self):
        rig=self.lib.rig('r6_classic');plan=build_study('melee',rig,fps=60)
        original_program,original=self.solve(plan)
        plan.foot_locks=[FootLock('left','guard','settle',ground_y=rig.raw['ground_y'],
            contact_point='support',root_adjustment='pose',max_root_adjustment=.65,
            swing_clearance=.005,tolerance=.002,root_smooth_seconds=0)]
        _,independent=self.solve(plan)
        plan.foot_locks[0].root_smooth_seconds=.08
        program,smoothed=self.solve(plan)
        peak=lambda rows:max(K.vdist(a,b) for a,b in zip(rows,rows[1:]))
        self.assertLess(peak(smoothed.root_pos),.6*peak(independent.root_pos))
        self.assertLess(peak(smoothed.root_pos),.14)
        self.assertEqual(smoothed.root_pos[0],independent.root_pos[0])
        self.assertEqual(smoothed.root_pos[-1],independent.root_pos[-1])
        for joint in ('Torso','Head','Left Arm','Right Arm'):
            self.assertEqual(smoothed.local_quats[joint],original.local_quats[joint])
        self.assertEqual(program.markers,original_program.markers)
        self.assertEqual(program.gameplay_root,original_program.gameplay_root)
        self.assertLessEqual(max(K.vdist(a,b) for a,b in zip(smoothed.root_pos,original.root_pos)),.65+1e-8)
        report=next(d for d in smoothed.diagnostics if d.get('source')=='foot_lock')
        self.assertLess(report['max_error'],1e-8)
        self.assertLess(report['root_correction_motion']['peak_speed'],8)
        # The temporal acceleration objective removes the previously measured
        # 426-stud/s^2 pop without loosening contact or editing the acting.
        self.assertLess(report['root_correction_motion']['peak_acceleration'],150)
        result=review(smoothed,program,plan,rig)
        self.assertFalse(any(f['gate']=='contact_root_motion' for f in result['findings']))

    def test_matching_loop_endpoints_remain_identical_with_pose_smoothing(self):
        rig=self.lib.rig('r6_classic')
        for fps in (30,60):
            plan=build_study('weight_shift',rig,fps=fps)
            for lock in plan.foot_locks:lock.root_adjustment='pose';lock.root_smooth_seconds=.08
            program,bake=self.solve(plan)
            self.assertLess(K.vdist(bake.root_pos[0],bake.root_pos[-1]),1e-9)
            self.assertTrue(all(d['max_error']<1e-8 for d in bake.diagnostics))
            self.assertEqual(review(bake,program,plan,rig)['mechanical_status'],'passed')

    def test_free_leg_clearance_does_not_lower_the_floor_to_match_bad_source_motion(self):
        rig=self.lib.rig('r6_classic');plan=build_study('melee',rig,fps=60)
        plan.foot_locks=[FootLock('left','guard','settle',ground_y=0,contact_point='support',
            root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,tolerance=.002)]
        _,bake=self.solve(plan)
        measured=measure_part_ground(rig,bake,1)
        self.assertGreaterEqual(min(s['minimum_y'] for s in measured['samples']),-1.1e-8)
        swing=next(d for d in bake.diagnostics if d.get('source')=='rigid_swing')
        self.assertEqual(swing['status'],'passed')
        self.assertFalse(swing['fixed_pose_failed_frames'])

    def test_fixed_free_foot_poses_are_preserved_and_report_penetration(self):
        rig=self.lib.rig('r6_classic');plan=build_study('melee',rig,fps=60)
        plan.foot_locks=[FootLock('right','guard','settle',ground_y=0,contact_point='support',
            root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,tolerance=.002)]
        _,bake=self.solve(plan)
        swing=next(d for d in bake.diagnostics if d.get('source')=='rigid_swing')
        self.assertEqual(swing['status'],'failed')
        self.assertIn(0,swing['fixed_pose_failed_frames'])
        self.assertGreater(swing['max_error'],.009)

    def test_non_pose_modes_ignore_the_pose_smoothing_control(self):
        plan=Plan(rig='r6_classic',fps=30,beats=[Beat('a',t=0,dur=0),
            Beat('b',t=1,dur=0,root_offset=[.2,.1,-.1],ease='linear')],
            foot_locks=[FootLock('left','a','b',root_adjustment='translate',root_smooth_seconds=0)])
        _,before=self.solve(plan);plan.foot_locks[0].root_smooth_seconds=.5;_,after=self.solve(plan)
        self.assertEqual(before.root_pos,after.root_pos)
        self.assertEqual(before.local_quats,after.local_quats)

    def test_smoothing_control_roundtrips_and_rejects_invalid_values(self):
        plan=Plan(rig='r6_classic',beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            foot_locks=[FootLock('left','a','z',root_adjustment='pose',root_smooth_seconds=.12)])
        self.assertEqual(Plan.from_dict(plan.to_dict()).foot_locks[0].root_smooth_seconds,.12)
        self.assertEqual(compile_plan(plan,self.lib).locks[0].root_smooth_seconds,.12)
        for value in (True,-.1,.51,math.inf,math.nan,'slow'):
            plan.foot_locks[0].root_smooth_seconds=value
            self.assertTrue(plan.validate(),value)
        legacy=plan.to_dict();legacy['foot_locks'][0].pop('root_smooth_seconds')
        self.assertEqual(Plan.from_dict(legacy).foot_locks[0].root_smooth_seconds,.08)

    def test_correction_metrics_separate_authored_travel_and_include_release(self):
        original=[(f*2.,0,0) for f in range(31)]
        self.assertEqual(correction_motion(original,original,60,0,30)['peak_speed'],0)
        adjusted=list(original)
        for f in range(5,20):adjusted[f]=K.vadd(adjusted[f],(0,.1,0))
        measured=correction_motion(original,adjusted,60,10,19)
        self.assertAlmostEqual(measured['peak_speed'],6)
        self.assertAlmostEqual(measured['peak_acceleration'],360)
        self.assertEqual(measured['speed_frame'],20)
        self.assertEqual(measured['end'],20)
        # Same physical quadratic correction gives the same acceleration in
        # seconds at different source frame rates.
        for fps in (30,60,120):
            source=[(f/fps,0,0) for f in range(fps+1)]
            edited=[(x,(f/fps)**2,z) for f,(x,_,z) in enumerate(source)]
            self.assertAlmostEqual(correction_motion(source,edited,fps,0,fps)['peak_acceleration'],2,places=8)


if __name__=='__main__':unittest.main()
