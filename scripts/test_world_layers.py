"""World-directed acting must survive turns, hierarchy changes and transport."""
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.engine_blender import BlenderEngine
from animation_mcp.library import Library
from animation_mcp.pose_layers import edit_contact_layer, apply_pose_layer
from animation_mcp.schemas import Plan, Beat, FootLock, HitPause, MarkerSpec, Program


class WorldLayerTests(unittest.TestCase):
    def setUp(self): self.lib = Library()

    def solve(self, plan):
        program = compile_plan(plan, self.lib)
        engine = FallbackEngine(); engine.new_scene(self.lib.rig(plan.rig).raw, program.fps)
        engine.solve(program)
        return program, engine.bake()

    def turning(self, name):
        root = self.lib.rig(name).root_joint
        return Plan(rig=name, beats=[
            Beat('a', t=0, dur=0, joints={root:[10,0,15], 'Head':[20,30,10]}, root_offset=[0,0,0]),
            Beat('b', t=1, dur=0, joints={root:[-10,150,-15], 'Head':[35,-10,20]}, root_offset=[2,.2,-3])],
            markers=[MarkerSpec('b','VFX','burst'), MarkerSpec('b','VFX','burst')],
            gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[2,0,-3])])

    def world(self, bake, rig, joint, frame):
        chain=[]
        while joint is not None:
            chain.append(joint); joint=rig.parent(joint)
        q=K.IDENTITY
        for j in reversed(chain): q=K.qnorm(K.qmul(q,bake.local_quats[j][frame]))
        return q

    def test_world_override_keeps_head_direction_during_parent_turns(self):
        for name in ('r6_classic','r15_native'):
            with self.subTest(rig=name):
                base=self.turning(name); rig=self.lib.rig(name); original, old=self.solve(base)
                plan,_=edit_contact_layer(base,[dict(time=0,joints={'Head':[0,0,0]})],self.lib,'look',
                    mode='override',rotation_space='world')
                program,new=self.solve(plan)
                for f in range(new.frames):
                    q=self.world(new,rig,'Head',f)
                    self.assertLess(K.vdist(K.qrot(q,(0,0,-1)),(0,0,-1)),1e-9)
                    self.assertLess(K.vdist(K.qrot(q,(0,1,0)),(0,1,0)),1e-9)
                self.assertGreater(K.q_angle_deg(new.local_quats['Head'][0],new.local_quats['Head'][-1]),100)
                for j in set(new.joints)-{'Head'}:self.assertEqual(new.local_quats[j],old.local_quats[j])
                self.assertEqual(old.root_pos,new.root_pos)
                self.assertEqual(program.gameplay_root,original.gameplay_root)
                self.assertEqual(program.markers,original.markers)

    def test_world_additive_rotates_around_fixed_axes_instead_of_local_axes(self):
        delta=K.q_from_euler_deg([45,0,0])
        for name in ('r6_classic','r15_native'):
            base=self.turning(name);rig=self.lib.rig(name);_,old=self.solve(base)
            keys=[dict(time=0,joint_quaternions={'Head':delta})]
            plan,_=edit_contact_layer(base,keys,self.lib,'nod',rotation_space='world')
            _,new=self.solve(plan)
            local,_=edit_contact_layer(base,keys,self.lib,'nod');_,local_bake=self.solve(local)
            for f in range(new.frames):
                old_up=K.qrot(self.world(old,rig,'Head',f),(0,1,0))
                new_up=K.qrot(self.world(new,rig,'Head',f),(0,1,0))
                self.assertLess(K.vdist(new_up,K.qrot(delta,old_up)),1e-9)
            self.assertGreater(K.q_angle_deg(new.local_quats['Head'][-1],local_bake.local_quats['Head'][-1]),30)

    def test_parent_child_world_overrides_are_parent_first_and_order_independent(self):
        for name in ('r6_classic','r15_native'):
            base=self.turning(name);rig=self.lib.rig(name)
            targets={rig.root_joint:[0,60,0], 'Head':[0,-30,0]}
            results=[]
            for ordered in (targets,dict(reversed(list(targets.items())))):
                plan,_=edit_contact_layer(base,[dict(time=0,joints=ordered)],self.lib,'world',
                    mode='override',rotation_space='world')
                _,bake=self.solve(plan);results.append(bake)
                for j,e in targets.items():
                    for f in range(bake.frames):
                        self.assertLess(K.q_angle_deg(self.world(bake,rig,j,f),K.q_from_euler_deg(e)),.00001)
            self.assertEqual(results[0].local_quats,results[1].local_quats)
            _,old=self.solve(base)
            for j in set(old.joints)-set(targets):self.assertEqual(results[0].local_quats[j],old.local_quats[j])

    def test_world_identity_and_unnamed_channels_preserve_original_exactly(self):
        for name in ('r6_classic','r15_native'):
            base=self.turning(name);_,old=self.solve(base)
            for keys in ([dict(time=0,joints={'Head':[0,0,0]})],
                         [dict(time=0,joint_quaternions={'Head':[0,0,0,-1]})],
                         [dict(time=0,root_offset=[0,0,0])]):
                plan,_=edit_contact_layer(base,keys,self.lib,'empty',rotation_space='world')
                _,new=self.solve(plan)
                self.assertEqual(new.local_quats,old.local_quats)
                self.assertEqual(new.root_pos,old.root_pos)

    def test_weight_fades_once_and_local_default_is_unchanged(self):
        base=self.turning('r15_native');rig=self.lib.rig(base.rig);_,old=self.solve(base)
        weights=[dict(time=0,weight=0),dict(time=.2,weight=0),dict(time=.6,weight=1,ease='linear'),
                 dict(time=.8,weight=1),dict(time=1,weight=0)]
        keys=[dict(time=0,joints={'Head':[0,80,0]},root_offset=[1,0,0])]
        for mode in ('additive','override'):
            plan,_=edit_contact_layer(base,keys,self.lib,'weighted',mode=mode,rotation_space='world',weight=.5,weight_keys=weights)
            _,new=self.solve(plan);f=24;target=K.q_from_euler_deg([0,80,0]);previous=self.world(old,rig,'Head',f)
            desired=K.qslerp(previous,target,.25) if mode=='override' else K.qmul(K.q_scale(target,.25),previous)
            self.assertLess(K.q_angle_deg(self.world(new,rig,'Head',f),desired),.00001)
            expected=K.vlerp(old.root_pos[f],[1,0,0],.25) if mode=='override' else K.vadd(old.root_pos[f],[.25,0,0])
            self.assertLess(K.vdist(new.root_pos[f],expected),1e-9)
            for f in list(range(13))+[60]:
                self.assertEqual({j:old.local_quats[j][f] for j in old.joints},{j:new.local_quats[j][f] for j in new.joints})
                self.assertEqual(old.root_pos[f],new.root_pos[f])
            local,_=edit_contact_layer(base,keys,self.lib,'local',mode=mode)
            explicit,_=edit_contact_layer(base,keys,self.lib,'local',mode=mode,rotation_space='local')
            self.assertEqual(self.solve(local)[1],self.solve(explicit)[1])

    def test_world_layer_precedes_contacts_and_head_aim(self):
        base=Plan(rig='r15_native',beats=[Beat('a',t=0,dur=0),Beat('b',t=1,dur=0)],
            foot_locks=[FootLock('left','a','b'),FootLock('right','a','b')],
            constraints=[dict(id='look',kind='aim',joint='Head',offset=[0,5,-5],aim_axis=[0,0,-1],
                up_axis=[0,1,0],from_beat='a',to_beat='b',max_angle_deg=75)])
        _,old=self.solve(base)
        plan,_=edit_contact_layer(base,[dict(time=0,joints={'UpperTorso':[0,0,0]}),
            dict(time=.5,joints={'UpperTorso':[-12,8,5]}),dict(time=1,joints={'UpperTorso':[0,0,0]})],
            self.lib,'lean',rotation_space='world')
        _,new=self.solve(plan)
        self.assertTrue(all(d['status']=='passed' for d in new.diagnostics))
        for j in ('LeftFoot','RightFoot'):
            self.assertEqual(old.world_pos[j],new.world_pos[j])

    def test_world_setting_persists_and_invalid_edits_are_atomic(self):
        base=self.turning('r6_classic');before=base.to_dict();keys=[dict(time=0,joints={'Head':[0,10,0]})]
        plan,_=edit_contact_layer(base,keys,self.lib,'look',rotation_space='world')
        updated,_=edit_contact_layer(plan,keys,self.lib,'look',weight=.3)
        self.assertEqual(updated.pose_layers[0]['rotation_space'],'world')
        for value in ('World','parent','',True,[],{}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                edit_contact_layer(base,keys,self.lib,'look',rotation_space=value)
            self.assertEqual(base.to_dict(),before)
        with self.assertRaises(ValueError):edit_contact_layer(plan,[],self.lib,'look',rotation_space='local')
        removed,_=edit_contact_layer(plan,[],self.lib,'look')
        self.assertEqual(removed.to_dict(),before)
        program,_=self.solve(plan);program.pose_layers[0]['rotation_space']='camera'
        engine=FallbackEngine();engine.new_scene(self.lib.rig(base.rig).raw,60);engine.solve(program)
        with self.assertRaises(ValueError):engine.bake()
        program.pose_layers[0]['rotation_space']='world'
        program.pose_layers[0]['fk_keys'][0]['joint']='missing_joint'
        engine.solve(program)
        with self.assertRaises(ValueError):engine.bake()

    def test_world_baked_route_and_blender_transport_match_once_with_pauses(self):
        for name in ('r6_classic','r15_native'):
            base=self.turning(name);base.hit_pauses=[HitPause('a',frames=6)]
            program,old=self.solve(base);duration=(old.frames-1)/old.fps
            keys=[dict(time=0,joints={'Head':[10,-40,5]})]
            weights=[dict(time=0,weight=0),dict(time=.5,weight=1),dict(time=duration,weight=0)]
            options=dict(mode='override',rotation_space='world',weight=.7,weight_keys=weights)
            editable,_=edit_contact_layer(base,keys,self.lib,'world',**options)
            layered,expected=self.solve(editable)
            flattened=apply_pose_layer(base,program,old,keys,self.lib,**options)
            flat_program,actual=self.solve(flattened)
            self.assertEqual(flattened.metadata['pose_layer_blend']['rotation_space'],'world')
            self.assertEqual(flat_program.markers,program.markers)
            self.assertEqual([f for f,p in flat_program.gameplay_root],[f for f,p in program.gameplay_root])
            self.assertLess(max(K.vdist(a[1],b[1]) for a,b in zip(flat_program.gameplay_root,program.gameplay_root)),1e-12)
            engine=object.__new__(BlenderEngine);engine._rig_profile=self.lib.rig(name).raw;engine._fps=60
            sent={};engine.call=lambda command,**kw:sent.update(command=command,**kw) or {}
            engine.solve(Program.from_dict(layered.to_dict()))
            self.assertFalse(sent['program']['pose_layers'])
            replay=FallbackEngine();replay.new_scene(engine._rig_profile,60);replay.solve(Program.from_dict(sent['program']))
            for result in (actual,replay.bake()):
                self.assertEqual(len(result.root_pos),len(expected.root_pos))
                self.assertLess(max(K.vdist(a,b) for a,b in zip(result.root_pos,expected.root_pos)),1e-12)
                for j in old.joints:
                    for a,b in zip(result.local_quats[j],expected.local_quats[j]):self.assertLess(K.q_angle_deg(a,b),.00001)


if __name__=='__main__':unittest.main()
