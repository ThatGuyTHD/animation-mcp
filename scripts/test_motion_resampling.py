"""Denser contact solves retain the source clock and avoid repeated corrections."""
import copy
import os
import unittest
from unittest.mock import patch
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.constraints import interpolated_contact_errors
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.mechanical_review import review
from animation_mcp.motion_resampling import resample
from animation_mcp.motion_studies import build_study
from animation_mcp.object_tracks import prepare_tracks
from animation_mcp.schemas import Beat, FootLock, HitPause, MarkerSpec, Plan


class MotionResamplingTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        prog=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(self.lib.rig(plan.rig).raw,plan.fps);engine.solve(prog)
        return prog,engine.bake()

    def fixture(self,rn):
        root=self.lib.rig(rn).root_joint
        return Plan(rig=rn,fps=30,beats=[Beat('a',t=0,dur=0),
            Beat('hit',t=.515,dur=0,role='contact',joints={root:[0,30,0]},root_offset=[0,0,-1],
                tags=['hit:1','effector:right_hand']),
            Beat('end',t=1.015,dur=0,joints={root:[0,60,0]},root_offset=[0,0,-2])],
            hit_pauses=[HitPause('hit',frames=3)],
            markers=[MarkerSpec('hit','VFX','pulse'),MarkerSpec('hit','VFX','pulse'),
                MarkerSpec('hit','Hit','1'),MarkerSpec('end','VFX','finish')],
            gameplay_root_keys=[dict(time=0,position=[0,0,0]),dict(time=1,position=[0,0,-2])],
            objects={'prop':dict(parent_joint=root,keys=[dict(time=0,position=[0,0,0]),
                dict(time=1.2,position=[1,2,3],quaternion=K.q_from_euler_deg([0,90,0]))])})

    def test_source_clock_poses_objects_and_cue_multiplicity_survive(self):
        for rn in ('r6_classic','r15_native'):
            with self.subTest(rig=rn):
                plan=self.fixture(rn);program,bake=self.solve(plan);source=copy.deepcopy(plan.to_dict())
                result=resample(plan,program,bake,120,self.lib);actual,dense=self.solve(result)
                self.assertEqual(plan.to_dict(),source)
                self.assertEqual(result.metadata['resampling_source'],source)
                self.assertEqual((dense.frames-1)/dense.fps,(bake.frames-1)/bake.fps)
                self.assertEqual([(m.frame,m.name,m.value) for m in actual.markers],
                    [(m.frame*4,m.name,m.value) for m in program.markers])
                self.assertEqual(actual.pauses,[(a*4,b*4) for a,b in program.pauses])
                self.assertEqual([(h['frame'],h['effector']) for h in actual.hits],
                    [(h['frame']*4,h['effector']) for h in program.hits])
                self.assertEqual(result.hit_pauses,[])
                for f in range(bake.frames):
                    self.assertLess(K.vdist(bake.root_pos[f],dense.root_pos[f*4]),1e-9)
                    for j in bake.joints:self.assertLess(K.q_angle_deg(bake.local_quats[j][f],dense.local_quats[j][f*4]),1e-5)
                source_game=dict(program.gameplay_root);dense_game=dict(actual.gameplay_root)
                for f,p in source_game.items():self.assertLess(K.vdist(p,dense_game[f*4]),1e-9)
                a=prepare_tracks(program.objects)['prop'];b=prepare_tracks(actual.objects)['prop']
                for f in (0,12.5,20,29.125,program.frames-1):
                    p,q=a.sample(f,30);pp,qq=b.sample(f*4,120)
                    self.assertLess(K.vdist(p,pp),1e-9);self.assertLess(K.q_angle_deg(q,qq),1e-5)

    def test_contact_is_resolved_once_and_remains_editable(self):
        for rn in ('r6_classic','r15_native'):
            rig=self.lib.rig(rn)
            plan=Plan(rig=rn,fps=30,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)],
                constraints=[dict(id='body',kind='root_position',joint=rig.root_joint,
                    from_beat='a',to_beat='z',offset=K.vadd(rig.pivot(rig.root_joint),(.1,.1,.1)),
                    fade_in=.3,fade_out=.3,max_root_adjustment=.4)])
            program,bake=self.solve(plan);result=resample(plan,program,bake,120,self.lib)
            actual,dense=self.solve(result)
            self.assertEqual((actual.constraints[0]['start'],actual.constraints[0]['end']),(0,120))
            self.assertLess(max(K.vdist(a,dense.root_pos[f*4]) for f,a in enumerate(bake.root_pos)),1e-10)
            # Removing the still-live constraint reveals the untouched source,
            # rather than a previously solved correction hidden in dense keys.
            result.constraints=[];_,unlocked=self.solve(result)
            self.assertTrue(all(K.vlen(p)<1e-12 for p in unlocked.root_pos))

    def test_fractional_plant_warning_uses_declared_tolerance_and_refines(self):
        rig=self.lib.rig('r6_classic');plan=build_study('melee',rig,fps=30)
        plan.foot_locks=[FootLock('left','anticipation','recover',ground_y=0,
            contact_point='support',root_adjustment='pose',max_root_adjustment=.65,
            swing_clearance=.005,fade_in=.1,fade_out=.1,tolerance=.002)]
        program,bake=self.solve(plan);before=review(bake,program,plan,rig)
        self.assertTrue(any(f['gate']=='interpolated_contacts' for f in before['findings']))
        self.assertGreater(before['stats']['interpolated_contacts'][0]['max_error'],.002)
        result=resample(plan,program,bake,120,self.lib);actual,dense=self.solve(result)
        after=review(dense,actual,result,rig)
        self.assertLess(after['stats']['interpolated_contacts'][0]['max_error'],.001)
        self.assertFalse(any(f['gate']=='interpolated_contacts' for f in after['findings']))
        old=next(d['resolved_contact'] for d in bake.diagnostics if d.get('source')=='foot_lock')
        new=next(d['resolved_contact'] for d in dense.diagnostics if d.get('source')=='foot_lock')
        self.assertLess(K.vdist(old['offset'],new['offset']),1e-12)
        self.assertLess(K.vdist(old['effector_offset'],new['effector_offset']),1e-12)
        self.assertTrue(result.foot_locks)
        override=review(bake,program,plan,rig,{'interpolated_contact_warn':.05})
        self.assertFalse(any(f['gate']=='interpolated_contacts' for f in override['findings']))

    def test_between_key_report_distinguishes_no_full_strength_samples(self):
        rig=self.lib.rig('r6_classic')
        plan=Plan(rig=rig.name,fps=30,beats=[Beat('a',t=0,dur=0),Beat('z',t=1/30,dur=0)],
            foot_locks=[FootLock('left','a','z',fade_in=1/60,fade_out=1/60)])
        program,bake=self.solve(plan)
        program.constraints=[next(d['resolved_contact'] for d in bake.diagnostics if d.get('source')=='foot_lock')]
        rows=interpolated_contact_errors(rig,program,bake)
        self.assertEqual(rows[0]['samples'],1)  # Only the middle reaches full strength.
        self.assertEqual(rows[0]['status'],'sampled')
        program.constraints[0]['fade_in']=program.constraints[0]['fade_out']=1/30
        rows=interpolated_contact_errors(rig,program,bake)
        self.assertEqual(rows[0]['samples'],0)
        self.assertEqual(rows[0]['status'],'not_sampled')

    def test_invalid_rates_budget_and_stale_evidence_do_not_edit_source(self):
        plan=self.fixture('r6_classic');program,bake=self.solve(plan);source=plan.to_dict()
        for fps in (True,0,30,45,60.0,241,480):
            with self.subTest(fps=fps),self.assertRaises(ValueError):resample(plan,program,bake,fps,self.lib)
        with patch.dict(os.environ,{'ANIMMCP_MAX_FRAMES':'40'}),self.assertRaises(ValueError):
            resample(plan,program,bake,120,self.lib)
        program.locks.append(type('Lock',(),{})())
        with self.assertRaisesRegex(ValueError,'evidence is missing'):resample(plan,program,bake,120,self.lib)
        self.assertEqual(plan.to_dict(),source)


if __name__=='__main__':unittest.main()
