"""Contact acquisition follows authored spatial paths without stretching limbs."""
import copy
import json
import math
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import blend_bend_pole, contact_fade
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.schemas import Beat, MarkerSpec, Plan, Program
from scripts.test_workbench import custom_rig


class EffectorContactTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library();self.rig=RigProfile.load(custom_rig())
        self.lib._rigs[self.rig.name]=self.rig

    def solve(self,plan):
        rig=self.lib.rig(plan.rig);prog=compile_plan(plan,self.lib)
        engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
        return rig,prog,engine.bake()

    def plan(self,kind='grip'):
        plan=Plan(rig=self.rig.name,fps=60,beats=[Beat('a',t=0,dur=0,
            joints={'Shoulder':[25,10,5],'Elbow':[-50,0,0]}),Beat('z',t=1,dur=0)],
            markers=[MarkerSpec('a','VFX','pulse'),MarkerSpec('a','VFX','pulse')])
        rig,prog,bake=self.solve(plan)
        wp,wq=self.world(rig,bake,0);offset=(.1,-.15,0)
        point=K.vadd(wp['Tool'],K.qrot(wq['Tool'],offset))
        plan.constraints=[dict(id='hand',kind=kind,chain='manipulator',from_beat='a',to_beat='z',
            offset=K.vadd(point,(.1,.2,-.25)),effector_offset=offset,quaternion=wq['Tool'],
            fade_in=.4,fade_out=.4,blend_space='effector',approach_offset=[.05,.15,0],pole=[0,0,-1])]
        return plan

    def world(self,rig,bake,frame):
        return world_transforms(rig,{j:bake.local_quats[j][frame] for j in rig.order},bake.root_pos[frame])

    def test_curved_path_endpoints_segment_lengths_and_duplicate_cues(self):
        plan=self.plan();original=plan.to_dict();base=copy.deepcopy(plan);base.constraints=[]
        rig,_,before=self.solve(base);_,prog,bake=self.solve(plan);c=prog.constraints[0]
        # Calculate expected points from the authored curve independently of IK.
        for f in range(bake.frames):
            wp,wq=self.world(rig,bake,f);bp,bq=self.world(rig,before,f)
            u=contact_fade(c,f,60)
            initial=K.vadd(bp['Tool'],K.qrot(bq['Tool'],c['effector_offset']))
            expected=K.vadd(K.vlerp(initial,c['offset'],u),K.vscale(c['approach_offset'],16*u*u*(1-u)*(1-u)))
            actual=K.vadd(wp['Tool'],K.qrot(wq['Tool'],c['effector_offset']))
            self.assertLess(K.vdist(actual,expected),1e-8)
            for a,b in [('Shoulder','Elbow'),('Elbow','Tool')]:
                self.assertAlmostEqual(K.vdist(wp[a],wp[b]),K.vdist(rig.pivot(a),rig.pivot(b)))
        for f in (0,bake.frames-1):
            for j in rig.order:self.assertLess(K.q_angle_deg(before.local_quats[j][f],bake.local_quats[j][f]),1e-5)
        self.assertLess(bake.diagnostics[0]['max_transition_path_error'],1e-8)
        self.assertEqual(len(prog.markers),2);self.assertEqual(plan.to_dict(),original)
        self.assertEqual(Program.from_dict(prog.to_dict()).constraints,prog.constraints)
        self.assertEqual(Plan.from_dict(json.loads(json.dumps(original))).to_dict(),json.loads(json.dumps(original)))

    def test_position_contact_with_offset_reaches_even_without_orientation_request(self):
        for blend in ('joint','effector'):
            plan=self.plan('position');c=plan.constraints[0]
            c.update(blend_space=blend,fade_in=0,fade_out=0,quaternion=K.q_from_euler_deg([0,130,0]))
            if blend=='joint':del c['approach_offset']
            _,_,bake=self.solve(plan)
            self.assertLess(bake.diagnostics[0]['max_error'],1e-8)
            self.assertEqual(bake.diagnostics[0]['unreachable_frames'],[])

    def test_target_object_approach_uses_object_frame_before_grip_rotation(self):
        plan=self.plan();c=plan.constraints[0];q=K.q_from_euler_deg([0,75,0]);point=c['offset']
        local=K.qrot(K.qconj(q),point)
        plan.objects={'grip':dict(position=[0,0,0],quaternion=q)}
        c.update(target_object='grip',offset=local,quaternion=K.qmul(K.qconj(q),c['quaternion']))
        # Equivalent world authoring rotates only the approach vector.
        equivalent=copy.deepcopy(plan);equivalent.objects={};d=equivalent.constraints[0]
        del d['target_object'];d.update(offset=point,quaternion=K.qmul(q,c['quaternion']),
            approach_offset=K.qrot(q,c['approach_offset']))
        _,_,a=self.solve(plan);_,_,b=self.solve(equivalent)
        for f in range(a.frames):
            for j in a.joints:self.assertLess(K.q_angle_deg(a.local_quats[j][f],b.local_quats[j][f]),1e-5)

    def test_actor_rotation_carries_joint_target_approach_and_elbow_frame(self):
        plan=self.plan();c=plan.constraints[0];c.update(target_joint='Base',pole_joint='Base')
        rotated=copy.deepcopy(plan);turn=K.q_from_euler_deg([0,137,0])
        rotated.beats[0].joint_quaternions['Base']=turn
        rig,_,a=self.solve(plan);_,_,b=self.solve(rotated)
        for f in range(a.frames):
            for j in rig.order:
                self.assertLess(K.vdist(K.qrot(turn,a.world_pos[j][f]),b.world_pos[j][f]),1e-8)
        self.assertLess(a.diagnostics[0]['max_transition_path_error'],1e-8)
        self.assertLess(b.diagnostics[0]['max_transition_path_error'],1e-8)

    def test_keyed_attached_pole_object_matches_joint_frame(self):
        plan=self.plan();plan.beats[0].joint_quaternions['Base']=K.q_from_euler_deg([0,90,0])
        c=plan.constraints[0];c.update(target_joint='Base',pole_joint='Base')
        other=copy.deepcopy(plan);d=other.constraints[0];del d['pole_joint'];d['pole_object']='pole'
        other.objects={'pole':dict(parent_joint='Base',keys=[dict(time=0,quaternion=K.IDENTITY),dict(time=1,quaternion=K.IDENTITY)])}
        _,_,a=self.solve(plan);_,_,b=self.solve(other)
        self.assertEqual(a.local_quats,b.local_quats)

    def test_body_translation_carries_the_acquisition_origin(self):
        plan=self.plan();plan.constraints[0].update(target_joint='Base',pole_joint='Base')
        other=copy.deepcopy(plan)
        other.constraints.insert(0,dict(id='body',kind='root_position',joint='Base',offset=[.1,.2,.1],
            from_beat='a',to_beat='z',max_root_adjustment=.4,priority=-10))
        _,_,a=self.solve(plan);_,_,b=self.solve(other)
        for f in range(a.frames):
            for j in a.joints:
                self.assertLess(K.q_angle_deg(a.local_quats[j][f],b.local_quats[j][f]),1e-5)
                self.assertLess(K.vdist(K.vadd(a.world_pos[j][f],(.1,.2,.1)),b.world_pos[j][f]),1e-8)

    def test_opposite_elbow_planes_do_not_flip_at_shortest_angle_branch(self):
        previous=None;directions=[]
        for deg in (179,179.9,180,180.1,181):
            target=K.qrot(K.q_axis_angle((0,0,1),math.radians(deg)),(1,0,0))
            pole,previous=blend_bend_pole((1,0,0),target,(0,0,1),.5,previous)
            directions.append(pole)
            self.assertAlmostEqual(K.vlen(pole),1.)
        self.assertLess(max(K.vdist(a,b) for a,b in zip(directions,directions[1:])),.02)
        self.assertTrue(all(p[1]>.99 for p in directions))

    def test_r6_reports_off_radius_path_without_stretching_or_false_contact(self):
        rig=self.lib.rig('r6_classic');chain=rig.chains['arm_l'];eff=chain['effector']
        offset=chain['effector_offset'];target=K.vadd(rig.pivot(eff),K.vscale(offset,.5))
        plan=Plan(rig=rig.name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            constraints=[dict(id='hand',kind='position',chain='arm_l',from_beat='a',to_beat='z',
                offset=target,blend_space='effector',fade_in=.3,fade_out=.3)])
        _,_,bake=self.solve(plan);report=bake.diagnostics[0]
        self.assertEqual(report['status'],'failed');self.assertGreater(report['unreachable_frames_count'],0)
        self.assertGreater(report['max_transition_path_error'],.1)
        for f in range(bake.frames):
            wp,wq=self.world(rig,bake,f);point=K.vadd(wp[eff],K.qrot(wq[eff],offset))
            self.assertAlmostEqual(K.vdist(point,wp[eff]),K.vlen(offset))

    def test_disabled_approach_does_not_change_the_pose(self):
        plan=self.plan();plan.constraints[0]['weight']=0
        _,_,a=self.solve(plan);plan.constraints=[];_,_,b=self.solve(plan)
        self.assertEqual(a.local_quats,b.local_quats);self.assertEqual(a.root_pos,b.root_pos)

    def test_invalid_options_reject_before_solving(self):
        for changes in (dict(blend_space='magic'),dict(pole_joint='absent'),dict(pole_object='absent'),
                        dict(pole_joint='Base',pole_object='thing'),dict(approach_offset=[0,float('nan'),0]),
                        dict(blend_space='joint'),dict(approach_offset=[0,1])):
            plan=self.plan();plan.objects={'thing':{}};plan.constraints[0].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):compile_plan(plan,self.lib)
        plan=self.plan();plan.constraints[0].update(kind='root_position',joint='Base')
        with self.assertRaisesRegex(ValueError,'only to limb'):compile_plan(plan,self.lib)


if __name__=='__main__':unittest.main(verbosity=2)
