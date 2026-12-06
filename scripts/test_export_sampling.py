"""Small rotations and reduced roots must not displace exported contact points."""
import copy
import math
from pathlib import Path
import tempfile
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.curves import Curve
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.roblox_export import build_anim_json, export_all, reduce_quat_keys
from animation_mcp.schemas import Beat, FootLock, MarkerSpec, Plan


class ExportSamplingTests(unittest.TestCase):
    def solve(self,plan):
        lib=Library();rig=lib.rig(plan.rig);prog=compile_plan(plan,lib)
        engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
        return lib,rig,prog,engine.bake()

    def fixture(self):
        return Plan(rig='r6_classic',fps=60,beats=[Beat('a',t=0,dur=0),
            Beat('b',t=.5,dur=0,joints={'Right Arm':[.6,0,0]},root_offset=[0,.009,0],ease='linear'),
            Beat('z',t=1,dur=0,joints={'Right Arm':[0,0,0]},root_offset=[0,0,0],ease='linear')],
            markers=[MarkerSpec('b','VFX','pulse'),MarkerSpec('b','VFX','pulse')])

    def reconstructed(self,rig,animation,t):
        curves={j:Curve([(k['t'],k['q'],'linear',0) for k in keys],rotation=True) for j,keys in animation['keys'].items()}
        rootcurve=Curve([(k['t'],k['p'],'linear',0) for k in animation['keys'][rig.root_joint]])
        pose={j:K.qmul(K.qmul(rig.joints[j]['basis_quaternion'],curves[j].sample(t)),K.qconj(rig.joints[j]['basis_quaternion'])) for j in rig.order}
        return world_transforms(rig,pose,K.qrot(rig.joints[rig.root_joint]['basis_quaternion'],rootcurve.sample(t)))

    def test_sub_degree_rigid_tip_and_root_motion_survive_reduction(self):
        plan=self.fixture();lib,rig,prog,bake=self.solve(plan);before=bake.to_dict()
        self.assertEqual(reduce_quat_keys(bake.local_quats['Right Arm']),[0,60])
        animation=build_anim_json(bake,prog,plan,rig)
        self.assertGreater(animation['stats']['spatially_retained_keys'],0)
        self.assertLessEqual(animation['stats']['pre_serialization_max_position_error'],.002)
        for step in range(121):
            f=step/2;lo=int(f);hi=min(lo+1,60);u=f-lo
            ep,eq=self.reconstructed(rig,animation,f/60)
            bp,bq=world_transforms(rig,{j:K.qslerp(bake.local_quats[j][lo],bake.local_quats[j][hi],u) for j in rig.order},K.vlerp(bake.root_pos[lo],bake.root_pos[hi],u))
            for point in rig.landmarks().values():
                j=point['joint'];offset=point['offset']
                self.assertLessEqual(K.vdist(K.vadd(ep[j],K.qrot(eq[j],offset)),K.vadd(bp[j],K.qrot(bq[j],offset))),.002001)
        self.assertEqual(bake.to_dict(),before)
        self.assertEqual(len([m for m in animation['markers'] if m['name']=='VFX']),2)

    def test_attached_prop_and_long_contact_offset_are_measured(self):
        plan=self.fixture();plan.objects={'staff':dict(parent_joint='Right Arm',position=[0,-8,0])}
        # A disabled constraint does not drive the solve; the real enabled
        # clearance measurement exposes the attached staff point to export.
        plan.constraints=[dict(id='staff_tip',kind='clearance',target_object='staff',offset=[0,-2,0],
            min_y=-20,from_beat='a',to_beat='z')]
        lib,rig,prog,bake=self.solve(plan);animation=build_anim_json(bake,prog,plan,rig)
        for f in range(61):
            ep,eq=self.reconstructed(rig,animation,f/60)
            bp,bq=world_transforms(rig,{j:bake.local_quats[j][f] for j in rig.order},bake.root_pos[f])
            expected=K.vadd(bp['Right Arm'],K.qrot(bq['Right Arm'],(0,-10,0)))
            actual=K.vadd(ep['Right Arm'],K.qrot(eq['Right Arm'],(0,-10,0)))
            self.assertLess(K.vdist(actual,expected),.002001)

    def test_tighter_budget_retains_accuracy_and_static_holds_stay_small(self):
        plan=self.fixture();_,rig,prog,bake=self.solve(plan)
        coarse=build_anim_json(bake,prog,plan,rig,position_tolerance=.01)
        fine=build_anim_json(bake,prog,plan,rig,position_tolerance=.0001)
        self.assertLessEqual(fine['stats']['pre_serialization_max_position_error'],.0001)
        self.assertGreaterEqual(fine['stats']['total_keys'],coarse['stats']['total_keys'])
        static=Plan(rig='r15_native',fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=20,dur=0)])
        _,rig,prog,bake=self.solve(static);animation=build_anim_json(bake,prog,static,rig)
        self.assertEqual(animation['stats']['total_keys'],2*len(rig.joints))
        self.assertEqual(animation['stats']['spatially_retained_keys'],0)

    def test_invalid_spatial_budget_rejects_before_creating_export_directory(self):
        plan=self.fixture();lib,rig,prog,bake=self.solve(plan)
        with tempfile.TemporaryDirectory() as directory:
            for value in (0,-1,float('nan'),float('inf')):
                with self.subTest(value=value),self.assertRaisesRegex(ValueError,'position_tolerance'):
                    export_all(directory,bake,prog,plan,lib,rig,position_tolerance=value)
                self.assertEqual(list(Path(directory).iterdir()),[])

    def test_measured_r6_support_face_and_r15_sole_are_in_the_transport_budget(self):
        from animation_mcp.export_sampling import measurement_points
        for name in ('r6_classic','r15_native'):
            plan=Plan(rig=name,fps=60,beats=[Beat('a',t=0,dur=0),Beat('z',t=.2,dur=0)],
                foot_locks=[FootLock('left','a','z',contact_point='support' if name=='r6_classic' else 'sole')])
            _,rig,prog,bake=self.solve(plan);points=measurement_points(rig,prog,bake)
            contact=bake.diagnostics[0]['resolved_contact'];eff=rig.chains[contact['chain']]['effector']
            self.assertIn((eff,tuple(contact['effector_offset']),None),points)
            if name=='r6_classic':
                self.assertTrue(contact['support_vertices'])
                for corner in contact['support_vertices']:self.assertIn((eff,tuple(corner),None),points)


if __name__=='__main__':unittest.main(verbosity=2)
