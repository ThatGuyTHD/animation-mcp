"""Native observations must measure the same rest-space point as the solver."""
import copy
import unittest
from animation_mcp import kinematics as K
from animation_mcp.foot_contacts import sole_geometry
from animation_mcp.library import Library
from animation_mcp.studio_adapter import prepare_landmarks


class NativeLandmarkTests(unittest.TestCase):
    def test_rigid_limb_rotation_error_is_visible_at_tip_even_when_pivot_matches(self):
        from scripts.compare_native_payload import compare
        from animation_mcp.geometry import world_transforms
        rig=Library().rig('r6_classic');pose={j:K.IDENTITY for j in rig.order}
        positions,rotations=world_transforms(rig,pose,[0,0,0])
        chain=rig.chains['arm_r'];joint=chain['effector'];offset=chain['effector_offset']
        tip=K.vadd(positions[joint],K.qrot(K.q_from_euler_deg([30,0,0]),offset))
        keys={j:[dict(t=0,q=list(K.IDENTITY)),dict(t=1,q=list(K.IDENTITY))] for j in rig.order}
        for key in keys[rig.root_joint]:key['p']=[0,0,0]
        payload=[dict(label='R6',profile=rig.raw,animation=dict(length=1,keys=keys),landmarks={'palm':dict(joint=joint,offset=offset)})]
        report={'R6':dict(loaded_length=1,samples=[dict(animation_time=.5,joint_positions=positions,landmark_positions={'palm':tip})])}
        result=compare(payload,report)['R6']
        self.assertLess(result['max_joint_error'],1e-8)
        self.assertGreater(result['max_landmark_error'],.5)

    def test_native_curve_comparison_excludes_rounded_end_fade_only(self):
        from scripts.compare_native_payload import compare
        from animation_mcp.geometry import world_transforms
        rig=Library().rig('r15_native')
        positions,_=world_transforms(rig,{j:K.IDENTITY for j in rig.joints},[0,0,0])
        keys={j:[dict(t=0,q=list(K.IDENTITY)),dict(t=1.3,q=list(K.IDENTITY))] for j in rig.joints}
        for key in keys[rig.root_joint]:key['p']=[0,0,0]
        animation=dict(length=1.3,keys=keys)
        loaded=1.2999999523162842
        reports={'R15':dict(loaded_length=loaded,samples=[
            dict(animation_time=.5,joint_positions=positions),
            dict(animation_time=loaded,joint_positions={j:K.vadd(v,(0,1,0)) for j,v in positions.items()})])}
        payload=[dict(label='R15',profile=rig.raw,animation=animation)]
        result=compare(payload,reports)['R15']
        self.assertLess(result['max_joint_error'],1e-8)
        self.assertEqual(result['excluded_endpoint_samples'],1)
        reports['R15']['samples'].append(dict(animation_time=1.29,joint_positions={'Head':K.vadd(positions['Head'],(.01,0,0))}))
        self.assertAlmostEqual(compare(payload,reports)['R15']['max_joint_error'],.01)

    def test_native_r6_and_r15_soles_use_actual_part_local_coordinates(self):
        for name in ('r6_classic','r15_native'):
            rig=Library().rig(name)
            for chain in (rig.chains['leg_l'],rig.chains['leg_r']):
                eff=chain['effector'];part=rig.raw['parts'][eff]
                offset,_=sole_geometry(rig,chain)
                point=prepare_landmarks(rig.raw,{'sole':dict(joint=eff,offset=offset)})['sole']
                self.assertLess(K.vdist(point['local_offset'],(0,-part['size'][1]/2,0)),1e-8)

    def test_rotated_part_and_bone_bases_roundtrip(self):
        q=K.q_from_euler_deg([20,50,-30]);m=K.mat_from_quat(q)
        rest=[1,2,3]+[v for row in m for v in row]
        profile=dict(joints={'Foot':dict(pivot=[1.1,2.2,3.3]),
                             'Bone':dict(pivot=[1,2,3],joint_type='Bone',basis_quaternion=q)},
                     parts={'Foot':dict(center=[1,2,3],rest_cframe=rest)})
        offset=[.3,-.4,.5]
        points=prepare_landmarks(profile,{j:dict(joint=j,offset=offset) for j in profile['joints']})
        actual=K.vadd((1,2,3),K.qrot(q,points['Foot']['local_offset']))
        self.assertLess(K.vdist(actual,K.vadd(profile['joints']['Foot']['pivot'],offset)),1e-10)
        self.assertLess(K.vdist(K.qrot(q,points['Bone']['local_offset']),offset),1e-10)
        for bad in ({'a':dict(joint='missing',offset=offset)}, {'a':dict(joint='Foot',offset=[0,float('nan'),0])}):
            with self.assertRaises(ValueError):prepare_landmarks(profile,bad)


if __name__=='__main__':unittest.main()
