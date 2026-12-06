"""Support controls must preserve geometry and expose lost/incompatible plants."""
import copy
import json
import math
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.foot_contacts import sole_geometry
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.schemas import Beat, FootLock, MarkerSpec, Plan, Program


def solve(plan):
    lib = Library()
    rig = lib.rig(plan.rig)
    prog = compile_plan(plan, lib)
    engine = FallbackEngine()
    engine.new_scene(rig.raw, plan.fps)
    engine.solve(prog)
    return rig, prog, engine.bake()


def performance(rig='r15_native', **lock_options):
    return Plan(rig=rig, fps=60, beats=[Beat('a', t=0, dur=0),
        Beat('b', t=1, dur=0, root_offset=[0, .3, -.3], ease='linear')],
        foot_locks=[FootLock('left', 'a', 'b', **lock_options)])


class FootContactTests(unittest.TestCase):
    def test_unreachable_vertical_plant_is_a_failure(self):
        plan = performance()
        plan.beats[-1].root_offset = [0, 1, 0]
        rig, prog, bake = solve(plan)
        checked = review(bake, prog, plan, rig)
        contact = checked['stats']['foot_contacts'][0]
        self.assertGreater(contact['max_vertical_drift'], .9)
        self.assertLess(contact['max_horizontal_drift'], .002)
        self.assertEqual(bake.diagnostics[0]['status'], 'failed')
        self.assertEqual(checked['mechanical_status'], 'failed')

    def test_bounded_height_correction_preserves_r15_support_and_cues(self):
        plan = performance(root_adjustment='vertical')
        plan.beats[-1].joints = {'RightUpperArm': [45, 0, 0]}
        plan.markers = [MarkerSpec('a', 'VFX', 'dust'), MarkerSpec('a', 'VFX', 'dust')]
        plan.gameplay_root_keys = [dict(time=0, position=[0,0,0]), dict(time=1, position=[0,0,-2])]
        original = plan.to_dict()
        base = copy.deepcopy(plan); base.foot_locks = []
        _, before_prog, before = solve(base)
        rig, prog, bake = solve(plan)
        checked = review(bake, prog, plan, rig)
        self.assertLess(checked['stats']['foot_contacts'][0]['max_error'], .00001)
        self.assertLess(checked['stats']['interpolated_contacts'][0]['max_error'], .0001)
        self.assertGreater(bake.diagnostics[0]['max_root_adjustment'], .3)
        self.assertLessEqual(bake.diagnostics[0]['max_root_adjustment'], .5)
        self.assertEqual(prog.gameplay_root, before_prog.gameplay_root)
        self.assertEqual([(m.frame, m.name, m.value) for m in prog.markers],
                         [(m.frame, m.name, m.value) for m in before_prog.markers])
        for f in range(bake.frames):
            self.assertEqual(bake.root_pos[f][::2], before.root_pos[f][::2])
            self.assertLess(K.q_angle_deg(bake.local_quats['RightUpperArm'][f], before.local_quats['RightUpperArm'][f]), .00001)
            self.assertLess(K.vdist(bake.world_pos['RightFoot'][f], before.world_pos['RightFoot'][f]), .001)
        self.assertEqual(plan.to_dict(), original)

    def test_r6_root_correction_keeps_a_single_point_without_stretching(self):
        plan = performance('r6_classic', root_adjustment='vertical')
        rig, prog, bake = solve(plan)
        self.assertEqual(len(bake.joints), 6)
        self.assertLess(bake.diagnostics[0]['max_error'], 1e-10)
        for f in range(bake.frames):
            self.assertAlmostEqual(K.vdist(bake.world_pos['Left Leg'][f], bake.world_pos['Left LegTip'][f]), math.sqrt(4.25))
        # A planted point does not mean every tilted block corner clears a plane.
        self.assertTrue(any(f['gate'] == 'ground_clearance' for f in review(bake, prog, plan, rig)['findings']))

    def test_conflicting_r6_plants_remain_failed_and_order_independent(self):
        plan = performance('r6_classic', root_adjustment='vertical')
        plan.beats[-1].root_offset = [.5, .3, 0]
        plan.foot_locks.append(FootLock('right', 'a', 'b', root_adjustment='vertical'))
        _, _, bake = solve(plan)
        self.assertTrue(any(d['status'] == 'failed' for d in bake.diagnostics))
        reversed_plan = copy.deepcopy(plan); reversed_plan.foot_locks.reverse()
        _, _, other = solve(reversed_plan)
        for a, b in zip(bake.root_pos, other.root_pos):
            self.assertLess(K.vdist(a, b), 1e-10)

    def test_height_cap_and_unrepairable_horizontal_travel_stay_visible(self):
        for vector in ([0, 2, 0], [0, 0, -4]):
            plan = performance(root_adjustment='vertical', max_root_adjustment=.1)
            plan.beats[-1].root_offset = vector
            _, _, bake = solve(plan)
            self.assertEqual(bake.diagnostics[0]['status'], 'failed')
            self.assertLessEqual(bake.diagnostics[0]['max_root_adjustment'], .1 + 1e-9)
            self.assertEqual(bake.root_pos[-1][::2], tuple(vector[::2]))

    def test_fades_keep_authored_endpoints_and_measure_only_full_contacts(self):
        plan = performance(root_adjustment='vertical', fade_in=.2, fade_out=.2, ground_y=0)
        base = copy.deepcopy(plan); base.foot_locks = []
        _, _, before = solve(base)
        rig, prog, bake = solve(plan)
        for f in (0, 60):
            self.assertEqual(bake.root_pos[f], before.root_pos[f])
            for j in rig.order:
                self.assertLess(K.q_angle_deg(bake.local_quats[j][f], before.local_quats[j][f]), 1e-5)
        diag = bake.diagnostics[0]
        self.assertEqual(diag['resolved_contact']['anchor_frame'], 12)
        self.assertEqual(diag['full_strength_frames'], 37)
        self.assertEqual(diag['transition_frames'], 24)
        self.assertEqual(diag['status'], 'passed')
        self.assertLess(max(K.q_angle_deg(a,b) for j in rig.order for a,b in zip(bake.local_quats[j],bake.local_quats[j][1:])), 10)
        self.assertLess(review(bake, prog, plan, rig)['stats']['foot_contacts'][0]['max_error'], 1e-5)

    def test_fractional_acquisition_captures_first_full_strength_sample(self):
        plan = performance(fade_in=.04)
        plan.fps = 30  # Acquisition ends at frame 1.2, never capture early at 1.
        _, _, bake = solve(plan)
        self.assertEqual(bake.diagnostics[0]['resolved_contact']['anchor_frame'], 2)

    def test_measured_sole_is_used_for_a_raised_rotated_ankle(self):
        plan = Plan(rig='r15_native', fps=30, beats=[Beat('a', t=0, dur=0,
            joints={'LeftFoot':[25, 10, 0]}), Beat('b', t=.2, dur=0)],
            foot_locks=[FootLock('left', 'a', 'b', ground_y=0, root_adjustment='vertical')])
        rig, _, bake = solve(plan)
        offset, _ = sole_geometry(rig, rig.chains['leg_l'])
        for f in range(bake.frames):
            wp, wq = world_transforms(rig, {j:bake.local_quats[j][f] for j in rig.order}, bake.root_pos[f])
            self.assertLess(abs(K.vadd(wp['LeftFoot'], K.qrot(wq['LeftFoot'], offset))[1]), 1e-5)
        self.assertGreater(bake.world_pos['LeftFoot'][0][1], .25)

    def test_turning_pose_keeps_its_authored_knee_side(self):
        plan = Plan(rig='r15_native', fps=30, beats=[Beat('a', t=0, dur=0,
            joints={'LowerTorso':[0,150,0], 'LeftUpperLeg':[25,0,0], 'LeftLowerLeg':[-50,0,0]}),
            Beat('b', t=.2, dur=0)], foot_locks=[FootLock('left','a','b',orientation='preserve')])
        base = copy.deepcopy(plan); base.foot_locks=[]
        _, _, before = solve(base)
        _, _, bake = solve(plan)
        self.assertEqual(bake.diagnostics[0]['status'], 'passed')
        self.assertLess(K.vdist(before.world_pos['LeftLowerLeg'][0], bake.world_pos['LeftLowerLeg'][0]), .002)

    def test_tiny_swing_compensation_does_not_replace_authored_segment_twist(self):
        from animation_mcp.foot_contacts import compensate_articulated_feet
        rig = Library().rig('r15_native')
        pose = {j:K.IDENTITY for j in rig.order}
        pose['RightUpperLeg'] = K.q_from_euler_deg([20,35,0])
        pose['RightLowerLeg'] = K.q_from_euler_deg([-40,-15,0])
        wp, wq = world_transforms(rig, pose, (0,0,0))
        local = [pose.copy(), pose.copy()]
        compensate_articulated_feet(rig, [-.000001,0], [wp,wp], [wq,wq], local, [(0,-.000001,0),(0,0,0)])
        for j in ('RightUpperLeg','RightLowerLeg','RightFoot'):
            self.assertLess(K.q_angle_deg(local[0][j], local[1][j]), .01)

    def test_nearly_straight_source_knee_does_not_flip_under_pelvis_correction(self):
        from animation_mcp.foot_contacts import compensate_articulated_feet
        rig = Library().rig('r15_native')
        poses, positions, rotations = [], [], []
        for degrees in (-6,-3,0,3,6):
            pose = {j:K.IDENTITY for j in rig.order}
            pose['RightLowerLeg'] = K.q_from_euler_deg([degrees,0,0])
            wp,wq = world_transforms(rig,pose,(0,0,0))
            poses.append(pose); positions.append(wp); rotations.append(wq)
        compensate_articulated_feet(rig,[-.15]*5,positions,rotations,poses,[(0,-.15,0)]*5)
        for j in ('RightUpperLeg','RightLowerLeg','RightFoot'):
            self.assertLess(max(K.q_angle_deg(a[j],b[j]) for a,b in zip(poses,poses[1:])), 8)

    def test_schema_roundtrip_and_invalid_or_reversed_spans(self):
        plan = performance(fade_in=.1, fade_out=.1, root_adjustment='vertical', ground_y=0,
                           anchor=[-.5,0,0], effector_offset=[0,-.26,0], orientation='preserve')
        rig, prog, _ = solve(Plan.from_dict(json.loads(json.dumps(plan.to_dict()))))
        self.assertEqual(Program.from_dict(prog.to_dict()).locks, prog.locks)
        for field, value in [('fade_in',-1), ('fade_out',float('nan')), ('root_adjustment','stretch'),
                             ('orientation','magic'), ('anchor',[0,1]), ('tolerance',0), ('ground_y',float('inf'))]:
            bad = copy.deepcopy(plan); setattr(bad.foot_locks[0], field, value)
            with self.assertRaises(ValueError): solve(bad)
        bad = copy.deepcopy(plan)
        bad.foot_locks[0].from_beat = 'b'; bad.foot_locks[0].to_beat = 'a'
        with self.assertRaises(ValueError): solve(bad)

    def test_shortest_rotation_retains_sub_degree_and_near_opposite_motion(self):
        for degrees in (.00001, .01, .1, 179.99, 179.99999, 180):
            target = K.qrot(K.q_from_euler_deg([degrees,0,0]), (0,-1,0))
            actual = K.qrot(K.q_from_to((0,-1,0),target), (0,-1,0))
            self.assertLess(K.vdist(actual,target), 1e-10)


if __name__ == '__main__':
    unittest.main()
