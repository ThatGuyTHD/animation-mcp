"""Clearance must not erase contact blends or kick resting rigid feet."""
import copy
import unittest
from unittest.mock import patch
from animation_mcp import kinematics as K, rigid_swing
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import contact_fade
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms,part_bottom
from animation_mcp.library import Library
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import Plan,Beat,FootLock


class ContactFadeClearanceTests(unittest.TestCase):
    def setUp(self):self.lib=Library();self.rig=self.lib.rig('r6_classic')

    def solve(self,plan):
        captured={};original=rigid_swing.fit_swing_paths
        def capture(rig,prog,contacts,local,root,original_pos,original_rot,positions,rotations):
            captured.update(contacts=copy.deepcopy(contacts),rotations=copy.deepcopy(rotations),
                local=copy.deepcopy(local),root=copy.deepcopy(root))
            return original(rig,prog,contacts,local,root,original_pos,original_rot,positions,rotations)
        prog=compile_plan(plan,self.lib);engine=FallbackEngine();engine.new_scene(self.rig.raw,plan.fps)
        with patch.object(rigid_swing,'fit_swing_paths',side_effect=capture):
            engine.solve(prog);bake=engine.bake()
        return prog,bake,captured

    def test_faded_melee_keeps_its_clear_solved_contact_blend(self):
        plan=build_study('melee',self.rig,fps=60)
        plan.foot_locks=[FootLock('left','anticipation','recover',ground_y=0,contact_point='support',
            root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,fade_in=.1,fade_out=.1)]
        prog,bake,requested=self.solve(plan);c=requested['contacts'][0];eff=self.rig.chains[c['chain']]['effector']
        self.assertEqual(bake.root_pos,requested['root'])
        for joint in ('Torso','Head','Left Arm','Right Arm'):
            self.assertEqual(bake.local_quats[joint],[q[joint] for q in requested['local']])
        seen=0
        for f in range(c['start'],c['end']+1):
            if not 1e-10<contact_fade(c,f,60)<1-1e-8:continue
            p,q=world_transforms(self.rig,{j:bake.local_quats[j][f] for j in self.rig.order},bake.root_pos[f])
            self.assertLess(K.q_angle_deg(q[eff],requested['rotations'][f][eff]),1e-4)
            seen+=1
        self.assertEqual(seen,10)
        swing=next(d for d in bake.diagnostics if d['id']=='rigid_swing_leg_l')
        self.assertLess(swing['max_contact_blend_adjustment_deg'],1e-4)

    def test_fading_flat_feet_do_not_receive_a_free_swing_lift(self):
        plan=Plan(rig=self.rig.name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
            foot_locks=[FootLock(side,'a','z',ground_y=0,contact_point='support',root_adjustment='pose',
                max_root_adjustment=.65,swing_clearance=.01,fade_in=.4,fade_out=.4) for side in ('left','right')])
        _,bake,requested=self.solve(plan)
        for c in requested['contacts']:
            eff=self.rig.chains[c['chain']]['effector']
            for f in range(bake.frames):
                p,q=world_transforms(self.rig,{j:bake.local_quats[j][f] for j in self.rig.order},bake.root_pos[f])
                self.assertLess(K.q_angle_deg(q[eff],K.IDENTITY),1e-4)
                self.assertAlmostEqual(part_bottom(self.rig,eff,p[eff],q[eff]),0,places=8)
        self.assertTrue(all(d['max_error']<1e-8 for d in bake.diagnostics))

    def test_intruding_contact_transition_still_receives_floor_correction(self):
        plan=Plan(rig=self.rig.name,fps=60,
            beats=[Beat('a',t=0,dur=0,root_offset=[0,-.1,0]),Beat('z',t=1,dur=0,root_offset=[0,-.1,0])],
            foot_locks=[FootLock(side,'a','z',ground_y=0,contact_point='support',root_adjustment='pose',
                max_root_adjustment=0,swing_clearance=.01,fade_in=.4,fade_out=.4) for side in ('left','right')])
        _,bake,requested=self.solve(plan)
        for c in requested['contacts']:
            eff=self.rig.chains[c['chain']]['effector']
            for f in range(bake.frames):
                if not 1e-10<contact_fade(c,f,60)<1-1e-8:continue
                p,q=world_transforms(self.rig,{j:bake.local_quats[j][f] for j in self.rig.order},bake.root_pos[f])
                self.assertGreaterEqual(part_bottom(self.rig,eff,p[eff],q[eff]),-1.1e-8)
        swings=[d for d in bake.diagnostics if d.get('source')=='rigid_swing']
        self.assertTrue(all(d['max_contact_blend_adjustment_deg']>1 for d in swings))
        # The zero root cap makes the full plants unreachable. Clearing the
        # transitions must not disguise that distinct constraint failure.
        self.assertTrue(any(d.get('source')=='foot_lock' and d['status']=='failed' for d in bake.diagnostics))


if __name__=='__main__':unittest.main()
