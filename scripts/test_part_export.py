"""Measured body surfaces must survive export after controls are baked away."""
import copy
import itertools
import math
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.curves import Curve
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.export_sampling import measurement_points
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library,RigProfile
from animation_mcp.motion_studies import build_study
from animation_mcp.roblox_export import build_anim_json
from animation_mcp.schemas import Beat,FootLock,MarkerSpec,Plan
from animation_mcp.sequence_authoring import assemble


def decode(rig,animation):
    curves={j:Curve([(k['t'],k['q'],'linear',0) for k in rows],rotation=True) for j,rows in animation['keys'].items()}
    root=Curve([(k['t'],k['p'],'linear',0) for k in animation['keys'][rig.root_joint]])
    def at(t):
        pose={j:K.qmul(K.qmul(rig.joints[j]['basis_quaternion'],curves[j].sample(t)),K.qconj(rig.joints[j]['basis_quaternion'])) for j in rig.order}
        return world_transforms(rig,pose,K.qrot(rig.joints[rig.root_joint]['basis_quaternion'],root.sample(t)))
    return at


class PartExportTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        rig=self.lib.rig(plan.rig);program=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(rig.raw,plan.fps);engine.solve(program)
        return rig,program,engine.bake()

    def test_off_axis_part_motion_is_preserved_when_the_joint_tip_barely_moves(self):
        raw=copy.deepcopy(self.lib.rig('r6_classic').raw)
        raw['parts']['Right Arm']['size']=[8,2,1]
        self.lib._rigs[raw['name']]=RigProfile.load(raw)
        plan=Plan(rig=raw['name'],fps=30,beats=[Beat('a',t=0,dur=0),
            Beat('b',t=.5,dur=0,joints={'Right Arm':[0,.1,0]},ease='linear'),Beat('z',t=1,dur=0,ease='linear')])
        rig,prog,bake=self.solve(plan);animation=build_anim_json(bake,prog,plan,rig);sample=decode(rig,animation)
        ep,eq=sample(.5);bp,bq=world_transforms(rig,{j:bake.local_quats[j][15] for j in rig.order},bake.root_pos[15])
        offset=(-4.5,-1,0)
        self.assertLess(K.vdist(K.vadd(ep['Right Arm'],K.qrot(eq['Right Arm'],offset)),
            K.vadd(bp['Right Arm'],K.qrot(bq['Right Arm'],offset))),.002001)
        self.assertGreater(len(animation['keys']['Right Arm']),2)
        self.assertEqual(animation['stats']['position_checked_part_corners'],48)

    def test_composed_support_corner_stays_protected_without_live_contacts(self):
        rig=self.lib.rig('r6_classic');source=build_study('melee',rig,fps=60)
        source.foot_locks=[FootLock('left','guard','settle',ground_y=0,contact_point='support',
            root_adjustment='pose',max_root_adjustment=.65,swing_clearance=.005,tolerance=.002)]
        _,_,original=self.solve(source)
        contact=next(d['resolved_contact'] for d in original.diagnostics if d.get('source')=='foot_lock')
        plan=assemble('supported_sequence',[dict(plan=source.to_dict(),repeat=2,transition=0)],self.lib,rig.name,fps=60)
        rig,prog,bake=self.solve(plan);before=copy.deepcopy(bake.to_dict())
        self.assertFalse(prog.locks);self.assertFalse(bake.diagnostics)
        self.assertIn((rig.chains['leg_l']['effector'],tuple(contact['effector_offset']),None),measurement_points(rig,prog,bake))
        animation=build_anim_json(bake,prog,plan,rig);sample=decode(rig,animation)
        maximum=0.
        for n in range((bake.frames-1)*8+1):
            p,q=sample(n/8/bake.fps)
            actual=K.vadd(p['Left Leg'],K.qrot(q['Left Leg'],contact['effector_offset']))
            maximum=max(maximum,K.vdist(actual,contact['offset']))
        self.assertLess(maximum,.002)
        self.assertEqual(bake.to_dict(),before)
        self.assertEqual([(m['frame'],m['name'],m['value']) for m in animation['markers'] if m['name']=='VFX'],
            [(m.frame,m.name,m.value) for m in prog.markers if m.name=='VFX'])

    def test_rotated_asymmetric_bounds_use_the_measured_part_frame(self):
        raw=copy.deepcopy(self.lib.rig('r15_native').raw);joint='RightHand';part=raw['parts'][joint]
        rest_q=K.q_from_euler_deg((30,15,65));matrix=K.mat_from_quat(rest_q)
        part['size']=[1.7,.5,2.3]
        part['rest_cframe']=[*part['center'],*(c for row in matrix for c in row)]
        rig=RigProfile.load(raw);self.lib._rigs[rig.name]=rig
        plan=Plan(rig=rig.name,fps=30,beats=[Beat('a',t=0,dur=0),
            Beat('b',t=.4,dur=0,joints={joint:[.45,.3,.2]},ease='linear'),Beat('z',t=.8,dur=0,ease='linear')])
        rig,prog,bake=self.solve(plan);animation=build_anim_json(bake,prog,plan,rig);sample=decode(rig,animation)
        offsets=[K.vadd(K.vsub(part['center'],rig.pivot(joint)),K.qrot(rest_q,[s*size/2 for s,size in zip(signs,part['size'])])) for signs in itertools.product((-1,1),repeat=3)]
        for n in range((bake.frames-1)*2+1):
            f=n/2;a=int(f);b=min(a+1,bake.frames-1);u=f-a
            ep,eq=sample(f/30);bp,bq=world_transforms(rig,{j:K.qslerp(q[a],q[b],u) for j,q in bake.local_quats.items()},K.vlerp(bake.root_pos[a],bake.root_pos[b],u))
            for offset in offsets:self.assertLessEqual(K.vdist(K.vadd(ep[joint],K.qrot(eq[joint],offset)),K.vadd(bp[joint],K.qrot(bq[joint],offset))),.002001)
        self.assertEqual(animation['stats']['position_checked_part_corners'],120)

    def test_absent_bounds_are_not_invented_and_static_holds_remain_reduced(self):
        raw=copy.deepcopy(self.lib.rig('r6_classic').raw);raw.pop('parts')
        rig=RigProfile.load(raw);self.lib._rigs[rig.name]=rig
        plan=Plan(rig=rig.name,fps=30,beats=[Beat('a',t=0,dur=0),Beat('z',t=4,dur=0)],
            markers=[MarkerSpec('z','VFX','off'),MarkerSpec('z','VFX','off')])
        rig,prog,bake=self.solve(plan);animation=build_anim_json(bake,prog,plan,rig)
        self.assertEqual(animation['stats']['position_checked_part_corners'],0)
        self.assertEqual(animation['stats']['total_keys'],2*len(rig.joints))
        self.assertEqual(len([m for m in animation['markers'] if m['name']=='VFX']),2)


if __name__=='__main__':unittest.main()
