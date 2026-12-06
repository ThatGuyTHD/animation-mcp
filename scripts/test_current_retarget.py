"""Edited performances, target rig replacement and concrete hit bindings survive."""
import copy
import unittest

from animation_mcp import kinematics as K
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_assets import retarget_current
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Beat, HitPause, MarkerSpec, Plan, RootMotionSeg
from animation_mcp.server import Session
from test_motion_retargeting import solve, comparison


def edited_fixture(rig):
    root=rig.root_joint; hand=rig.chains['arm_r']['effector']
    plan=Plan(name='edited_performance',rig=rig.name,fps=30,intent='combat',beats=[
        Beat('start',t=0,dur=0,joints={root:[0,0,0]}),
        Beat('strike',t=.4,dur=0,joints={root:[15,25,0]},tags=['effector:'+hand,'strike:cross_r']),
        Beat('finish',t=1,dur=0,joints={root:[0,40,0]})],
        hit_pauses=[HitPause('strike',frames=3)],
        markers=[MarkerSpec('strike','Hit','1'),MarkerSpec('strike','VFX','burst'),
                 MarkerSpec('strike','VFX','burst'),MarkerSpec('finish','VFX','cleanup')],
        root_motion=[RootMotionSeg('drift','start','finish',(0,0,-1.2),'linear','both')],
        constraints=[dict(id='body_height',kind='root_position',joint=root,
            from_beat='start',to_beat='finish',position_axes=['y'],offset=list(K.vadd(rig.pivot(root),(0,.15,0))),
            fade_in=.15,fade_out=.15,max_root_adjustment=.2)],
        metadata=dict(provenance={'author':'regression fixture'},acting_note='retain the authored gaze'))
    plan.pose_layers=[dict(id='gaze',keys=[dict(time=0,joints={'Head':[0,0,0]}),
        dict(time=.6,joints={'Head':[0,35,0]}),dict(time=1.1,joints={'Head':[0,-10,0]})])]
    return plan


class CurrentRetargetTests(unittest.TestCase):
    def setUp(self):
        self.session=Session(session_id='a'*32,engine_preference='fallback',rig_name='r15_native',fps=30)
        self.session.plan=edited_fixture(self.session.lib.rig('r15_native'))
        self.session.mark_dirty();self.session.ensure_solved()

    def tearDown(self):
        if self.session.engine:self.session.engine.close()

    def test_current_layers_contacts_pauses_and_travel_survive_same_skeleton(self):
        s=self.session; source=s.require_plan();source_record=s.record();binding=s.provenance()
        rig=s.lib.rig(source.rig);program,bake=s.ensure_solved()
        target=copy.deepcopy(rig.raw);target['name']='new_actor'
        result=retarget_current(s,'new_actor',rig_profile=target,root_scale=1)
        self.assertEqual(result['source_revision'],source_record['revision'])
        self.assertEqual(s.revision,source_record['revision']+1)
        self.assertEqual(s.plan.metadata['source_plan'],source.to_dict())
        self.assertEqual(s.plan.metadata['retarget_source_rig'],rig.raw)
        self.assertEqual(s.plan.metadata['retarget_source_session'],{k:binding[k] for k in ('session_id','revision','source_hash')})
        self.assertFalse(s.plan.pose_layers or s.plan.constraints or s.plan.hit_pauses)
        current,after=s.ensure_solved()
        delta=comparison(rig,bake,s.lib.rig('new_actor'),after)
        self.assertLess(delta['rotation_error_deg'],1e-5);self.assertLess(delta['world_position_error'],1e-8)
        self.assertEqual(current.pauses,program.pauses)
        self.assertEqual([(m.frame,m.name,m.value) for m in current.markers],[(m.frame,m.name,m.value) for m in program.markers])
        self.assertLess(max(K.vdist(p,q) for (_,p),(_,q) in zip(current.gameplay_root,program.gameplay_root)),1e-10)
        unedited=copy.deepcopy(source);unedited.pose_layers=[];_,plain=solve(unedited,rig)
        self.assertGreater(max(K.q_angle_deg(a,b) for a,b in zip(plain.local_quats['Head'],after.local_quats['Head'])),20)

    def test_r15_edits_retarget_to_r6_without_reloading_the_import(self):
        s=self.session; source=s.lib.rig(s.rig_name);program,bake=s.ensure_solved()
        expected=retarget(s.plan,bake,source,s.lib.rig('r6_classic'),root_scale=.8,program=program)
        _,expected_bake=solve(expected,s.lib.rig('r6_classic'))
        retarget_current(s,'r6_classic',root_scale=.8)
        current,after=s.ensure_solved()
        self.assertEqual(after.to_dict(),expected_bake.to_dict())
        self.assertEqual(len(after.joints),6)
        self.assertEqual(current.hits[0]['effector'],'Right Arm')
        self.assertAlmostEqual(current.gameplay_root[-1][1][2],-.96)
        self.assertEqual(s.plan.metadata['acting_note'],'retain the authored gaze')

    def test_same_name_profile_change_keeps_reconstructable_source_geometry(self):
        s=self.session;source_plan=copy.deepcopy(s.plan);source_rig=s.lib.rig(s.rig_name)
        _,before=s.ensure_solved(); target=copy.deepcopy(s.lib.rig('r6_classic').raw)
        target['name']=source_rig.name
        retarget_current(s,source_rig.name,rig_profile=target,root_scale=1)
        self.assertEqual(len(s.lib.rig(source_rig.name).joints),6)
        restored_rig=RigProfile.load(s.plan.metadata['retarget_source_rig'])
        restored_plan=Plan.from_dict(s.plan.metadata['source_plan'])
        _,restored=solve(restored_plan,restored_rig)
        self.assertEqual(restored.to_dict(),before.to_dict())
        self.assertEqual(restored_plan.to_dict(),source_plan.to_dict())

    def test_invalid_destination_and_scene_inputs_do_not_commit(self):
        s=self.session
        invalid=[dict(rig='missing_rig'),dict(rig='wrong_name',rig_profile=s.lib.rig('r6_classic').raw),
                 dict(rig='r6_classic',joint_map={'Head':'missing_bone'}),
                 dict(rig='r6_classic',effector_map={'RightHand':'missing_target'})]
        for args in invalid:
            before=s.record()
            with self.subTest(args=args),self.assertRaises((ValueError,KeyError)):
                retarget_current(s,**args)
            self.assertEqual(s.record(),before)
        s.plan.objects={'prop':dict(position=[0,0,0])}; before=s.record()
        with self.assertRaisesRegex(ValueError,'Scene objects'):retarget_current(s,'r6_classic')
        self.assertEqual(s.record(),before)

    def test_explicit_object_bake_keeps_solved_guides_and_retains_source_tracks(self):
        s=self.session;root=s.lib.rig(s.rig_name).root_joint
        position=list(K.vadd(s.lib.rig(s.rig_name).pivot(root),(0,.15,0)))
        s.plan.objects={'body_guide':dict(position=position),'held_prop':dict(parent_joint='RightHand',position=[0,0,0])}
        s.plan.constraints[0].update(target_object='body_guide',offset=[0,0,0])
        s.mark_dirty();_,before=s.ensure_solved();source=copy.deepcopy(s.plan.to_dict())
        retarget_current(s,s.rig_name,root_scale=1,object_mode='bake')
        _,after=s.ensure_solved()
        self.assertEqual(before.root_pos,after.root_pos)
        self.assertEqual(s.plan.metadata['source_plan'],source)
        self.assertFalse(s.plan.objects or s.plan.constraints)
        self.assertEqual(s.plan.metadata['retarget']['object_adaptation']['omitted_tracks'],['body_guide','held_prop'])

    def test_concrete_hands_rebind_while_duplicate_hits_keep_their_own_tags(self):
        lib=Library();source=lib.rig('r15_native');target=lib.rig('r6_classic')
        plan=Plan(rig=source.name,beats=[Beat('a',t=0,dur=0),
            Beat('right',t=.3,dur=0,tags=['effector:RightHand']),
            Beat('left',t=.3,dur=0,tags=['effector:LeftHand']),Beat('z',t=.8,dur=0)],
            markers=[MarkerSpec('right','Hit','1'),MarkerSpec('left','Hit','1'),
                     MarkerSpec('left','VFX','pulse'),MarkerSpec('left','VFX','pulse')])
        program,bake=solve(plan,source);original=copy.deepcopy(program.to_dict())
        result=retarget(plan,bake,source,target,root_scale=1,program=program)
        current,_=solve(result,target)
        self.assertEqual([h['effector'] for h in current.hits],['Right Arm','Left Arm'])
        self.assertEqual([(m.frame,m.name,m.value) for m in current.markers],[(m.frame,m.name,m.value) for m in program.markers])
        self.assertEqual(program.to_dict(),original)

    def test_unrepresented_measured_hit_requires_an_explicit_destination(self):
        s=self.session;s.plan.beats[1].tags=['effector:LowerTorso'];s.mark_dirty();s.ensure_solved()
        before=s.record()
        with self.assertRaisesRegex(ValueError,'effector_map'):retarget_current(s,'r6_classic')
        self.assertEqual(s.record(),before)
        retarget_current(s,'r6_classic',effector_map={'LowerTorso':'Torso'})
        program,_=s.ensure_solved();self.assertEqual(program.hits[0]['effector'],'Torso')

    def test_explicit_joint_mapping_drives_hit_side_and_external_names_are_visible(self):
        s=self.session
        retarget_current(s,'r15_native',joint_map={'LeftHand':'RightHand','RightHand':'LeftHand'},root_scale=1)
        program,_=s.ensure_solved();self.assertEqual(program.hits[0]['effector'],'LeftHand')
        s.plan.beats[program.hits[0]['frame']].tags=['effector:weapon_attachment']
        s.mark_dirty();s.ensure_solved()
        retarget_current(s,'r15_native',root_scale=1)
        program,_=s.ensure_solved()
        self.assertEqual(program.hits[0]['effector'],'weapon_attachment')
        self.assertEqual(s.plan.metadata['retarget']['effector_adaptation']['external_selectors'],['weapon_attachment'])

    def test_duplicate_hits_apply_a_swapped_effector_mapping_once(self):
        s=self.session
        s.plan.beats.append(Beat('left',t=1.2,dur=0,tags=['effector:LeftHand']))
        s.plan.markers=[MarkerSpec('strike','Hit','1'),MarkerSpec('strike','Hit','1'),MarkerSpec('left','Hit','2')]
        s.mark_dirty()
        retarget_current(s,'r15_native',joint_map={'LeftHand':'RightHand','RightHand':'LeftHand'},root_scale=1)
        program,_=s.ensure_solved()
        self.assertEqual([h['effector'] for h in program.hits],['LeftHand','LeftHand','RightHand'])


if __name__=='__main__':unittest.main(verbosity=2)
