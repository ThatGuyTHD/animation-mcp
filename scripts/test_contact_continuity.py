"""IK endpoint success must not conceal segment-roll discontinuities."""
import math
import unittest
from types import SimpleNamespace
from animation_mcp import kinematics as K
from animation_mcp.constraints import solve_contacts, interpolated_contact_errors
from animation_mcp.library import RigProfile


def mechanism():
    return RigProfile.load(dict(name='continuity_fixture', root_joint='Base',
        joints={'Base':dict(parent=None,pivot=[0,0,0]),
                'Upper':dict(parent='Base',pivot=[0,1,0]),
                'Lower':dict(parent='Upper',pivot=[0,0,0]),
                'Tool':dict(parent='Lower',pivot=[0,-1,0])},
        chains={'arm':dict(joints=['Upper','Lower'],effector='Tool',pole=[1,0,0])}))


class ContactContinuityTests(unittest.TestCase):
    def test_contact_acquisition_and_release_keep_base_endpoints(self):
        rig=mechanism();n=61
        prog=SimpleNamespace(frames=n,fps=60,objects={},constraints=[dict(id='fade',chain='arm',
            offset=[.5,.2,-1],start=0,end=60,fade_in=.3,fade_out=.3)])
        local=[{j:K.IDENTITY for j in rig.order} for _ in range(n)]
        wp,_,reports=solve_contacts(rig,prog,local,[(0,0,0)]*n)
        self.assertLess(K.vdist(wp[0]['Tool'],rig.pivot('Tool')),1e-6)
        self.assertLess(K.vdist(wp[60]['Tool'],rig.pivot('Tool')),1e-6)
        self.assertLess(K.vdist(wp[30]['Tool'],(.5,.2,-1)),1e-6)
        self.assertEqual(reports[0]['failed_frames_count'],0)
        self.assertEqual(reports[0]['full_strength_frames'],25)
        self.assertLess(max(K.q_angle_deg(local[f]['Upper'],local[f+1]['Upper']) for f in range(60)),15)

    def test_perpendicular_hint_ignores_roundoff_and_retains_reach(self):
        prev = None
        qs = []
        for i in range(120):
            t=i/119
            target=(.1 + .4*t, -.8 + .1*t, -1 + .2*t)
            upper, lower, mid=K.two_bone_ik((0,0,0),target,1,1,(1,0,0),orientation_hint_world=prev)
            prev=K.qrot(upper,(1,0,0)); qs.append(upper)
            self.assertLess(K.vdist(K.vadd(mid,K.qrot(lower,(0,-1,0))),target),1e-6)
        self.assertLess(max(K.q_angle_deg(a,b) for a,b in zip(qs,qs[1:])),2)

    def test_temporal_sign_crossing_does_not_roll_and_pole_controls_elbow(self):
        qs=[]; prev=None
        for i in range(101):
            pole=(1, (i-50)*.002, 0)
            qu,_,mid=K.two_bone_ik((0,0,0),(.1,-.8,-1),1,1,pole,orientation_hint_world=prev)
            prev=K.qrot(qu,(1,0,0));qs.append(qu)
            self.assertGreater(mid[0],0)
        self.assertLess(max(K.q_angle_deg(a,b) for a,b in zip(qs,qs[1:])),2)

    def test_contact_solver_and_subframe_diagnostics(self):
        rig=mechanism(); n=61
        prog=SimpleNamespace(frames=n,fps=60,objects={'target':{'keys':[
            dict(time=0,position=[.1,.2,-1]),dict(time=1,position=[.5,.3,-.8])]}},
            constraints=[dict(id='grip',chain='arm',target_object='target',start=0,end=n-1)])
        local=[{j:K.IDENTITY for j in rig.order} for _ in range(n)]
        wp,_,reports=solve_contacts(rig,prog,local,[(0,0,0)]*n)
        self.assertEqual(reports[0]['failed_frames_count'],0)
        qs={j:[frame[j] for frame in local] for j in rig.order}
        self.assertLess(max(K.q_angle_deg(a,b) for q in qs.values() for a,b in zip(q,q[1:])),3)
        bake=SimpleNamespace(frames=n,local_quats=qs,world_pos={j:[p[j] for p in wp] for j in rig.order})
        self.assertLess(interpolated_contact_errors(rig,prog,bake)[0]['max_error'],.001)

    def test_between_key_drift_is_detected_even_with_valid_endpoints(self):
        rig=mechanism()
        prog=SimpleNamespace(fps=1,objects={'target':dict(position=[0,-1,0])},
            constraints=[dict(id='fixed',chain='arm',target_object='target',start=0,end=1)])
        # Mirrored bent elbows reach the same endpoint. Shortest-path local
        # interpolation follows different rotation branches and loses contact.
        qs={j:[K.IDENTITY,K.IDENTITY] for j in rig.order}
        qs['Upper']=[K.q_axis_angle((1,0,0),math.pi/3),K.q_axis_angle((1,0,0),-math.pi/3)]
        qs['Lower']=[K.q_axis_angle((1,0,0),-2*math.pi/3),K.q_axis_angle((1,0,0),2*math.pi/3)]
        prog.objects['target']['position']=[0,0,0]
        for f in (0,1):
            mid=K.vadd(rig.pivot('Upper'),K.qrot(qs['Upper'][f],(0,-1,0)))
            tip=K.vadd(mid,K.qrot(K.qmul(qs['Upper'][f],qs['Lower'][f]),(0,-1,0)))
            self.assertLess(K.vdist(tip,(0,0,0)),1e-6)
        pos={j:[rig.pivot(j)]*2 for j in rig.order}
        bake=SimpleNamespace(frames=2,local_quats=qs,world_pos=pos)
        self.assertGreater(interpolated_contact_errors(rig,prog,bake)[0]['max_error'],.5)


if __name__=='__main__': unittest.main()
