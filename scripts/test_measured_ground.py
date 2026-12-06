"""Measured native studies must not change height when the rig origin moves."""
import copy
import math
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import part_bottom
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_studies import build_study, KINDS
from animation_mcp.rigging import validate_rig


class MeasuredGroundTests(unittest.TestCase):
    def shifted(self, rig, delta=(2,-3,4)):
        raw=copy.deepcopy(rig.raw);raw['name']='shifted_'+rig.name
        raw['schema']='animmcp-rig/2';raw.pop('ground_y',None);raw.pop('ground_reference',None)
        for info in raw['joints'].values():info['pivot']=list(K.vadd(info['pivot'],delta))
        for part in raw['parts'].values():
            part['center']=list(K.vadd(part['center'],delta))
            if 'rest_cframe' in part:part['rest_cframe'][:3]=list(K.vadd(part['rest_cframe'][:3],delta))
        return raw

    def test_native_r6_r15_infer_pivot_relative_rest_floor_without_changing_geometry(self):
        for name in ('r6_classic','r15_native'):
            rig=Library().rig(name);raw=self.shifted(rig);before=copy.deepcopy(raw)
            measured=validate_rig(raw)
            self.assertEqual(raw,before)
            self.assertEqual(measured['joints'],before['joints'])
            self.assertEqual(measured['parts'],before['parts'])
            expected=min(part_bottom(rig,rig.chains[s]['effector'],rig.pivot(rig.chains[s]['effector']),K.IDENTITY)
                for s in ('leg_l','leg_r'))-3
            self.assertAlmostEqual(measured['ground_y'],expected)
            self.assertFalse(measured['ground_reference']['scene_surface_measured'])
            self.assertEqual(validate_rig(measured),measured)

    def test_all_study_root_curves_are_invariant_to_native_origin_translation(self):
        lib=Library()
        for name in ('r6_classic','r15_native'):
            original=lib.rig(name)
            raw=copy.deepcopy(original.raw);raw.pop('ground_y');raw['schema']='animmcp-rig/2'
            original=RigProfile.load(raw);shifted=RigProfile.load(self.shifted(original))
            lib._rigs[original.name]=original;lib._rigs[shifted.name]=shifted
            for kind in KINDS:
                with self.subTest(rig=name,kind=kind):
                    bakes=[]
                    for rig in (original,shifted):
                        plan=build_study(kind,rig,fps=30)
                        engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps)
                        engine.solve(compile_plan(plan,lib));bakes.append(engine.bake())
                    a,b=bakes
                    self.assertLess(max(K.vdist(x,y) for x,y in zip(a.root_pos,b.root_pos)),1e-8)
                    self.assertLess(max(K.q_angle_deg(x,y) for j in a.joints for x,y in zip(a.local_quats[j],b.local_quats[j])),.00001)

    def test_rotated_measured_feet_use_oriented_bounds(self):
        raw=self.shifted(Library().rig('r6_classic'))
        for side in ('leg_l','leg_r'):
            part=raw['parts'][raw['chains'][side]['effector']]
            q=K.q_from_euler_deg([30,0,20]);matrix=K.mat_from_quat(q)
            part['rest_cframe']=part['center']+[v for row in matrix for v in row]
        measured=validate_rig(raw)
        corners=[part['center'][1]+sum(matrix[1][i]*signs[i]*part['size'][i]/2 for i in range(3))
            for part in [raw['parts']['Left Leg'],raw['parts']['Right Leg']]
            for signs in __import__('itertools').product((-1,1),repeat=3)]
        self.assertAlmostEqual(measured['ground_y'],min(corners))

    def test_explicit_surface_is_preserved_and_must_be_finite(self):
        raw=self.shifted(Library().rig('r6_classic'));raw['ground_y']=0
        self.assertEqual(validate_rig(raw)['ground_y'],0)
        self.assertNotIn('ground_reference',validate_rig(raw))
        for value in (math.nan,math.inf,True,'-3',None):
            raw['ground_y']=value
            with self.assertRaisesRegex(ValueError,'ground_y'):validate_rig(raw)

    def test_incomplete_foot_measurement_does_not_infer_a_scene_surface(self):
        raw=self.shifted(Library().rig('r6_classic'));raw['parts'].pop('Right Leg')
        self.assertNotIn('ground_y',validate_rig(raw))
        raw=self.shifted(Library().rig('r6_classic'));raw['parts']['Right Leg']['size']=[1,math.nan,1]
        with self.assertRaisesRegex(ValueError,'foot bounds'):validate_rig(raw)


if __name__=='__main__':unittest.main()
