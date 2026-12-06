"""Contact corrections must join fixed motion without discarding boundary data."""
import copy
import unittest
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import Plan, Beat, FootLock
from animation_mcp.trajectory_fairing import fair_projected_vectors


class ContactRootEdgeTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library();self.rig=self.lib.rig('r6_classic')

    def solve(self,plan):
        program=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(self.rig.raw,plan.fps);engine.solve(program)
        return program,engine.bake()

    def test_fixed_path_and_loop_reach_a_stationary_free_solution(self):
        # An independent finite-difference energy check exposes incomplete
        # convergence at fixed boundaries. It does not call the matrix builder.
        for loop in (False,True):
            with self.subTest(loop=loop):
                count=61;fps=120;seconds=.08
                reference=[(0.,0.,0.)]*count
                reference[0]=reference[1]=(1.,0.,0.)
                reference[-1]=reference[-2]=(-.25,0.,0.)
                movable=range(2,count-2)
                values=fair_projected_vectors(reference,{f:seconds for f in range(count)},movable,lambda f,p:p,fps,loop)
                for f in (0,1,count-2,count-1):self.assertEqual(values[f],reference[f])
                def energy(points):
                    speed_pairs=zip(points,points[1:]+points[:1]) if loop else zip(points,points[1:])
                    triples=zip(points[-1:]+points[:-1],points,points[1:]+points[:1]) if loop else zip(points,points[1:],points[2:])
                    return (sum(K.vdist(a,b)**2 for a,b in zip(points,reference))
                        +(fps*seconds)**2*sum(K.vdist(a,b)**2 for a,b in speed_pairs)
                        +(fps*seconds)**4*sum(K.vlen(K.vadd(K.vsub(a,K.vscale(b,2)),c))**2 for a,b,c in triples))
                for f in movable:
                    plus=list(values);minus=list(values)
                    plus[f]=K.vadd(plus[f],(1e-5,0,0));minus[f]=K.vadd(minus[f],(-1e-5,0,0))
                    self.assertLess(abs((energy(plus)-energy(minus))/2e-5),1e-4)

    def test_faded_melee_uses_zero_boundaries_without_extending_root_edits(self):
        for fps,acceleration_limit in ((60,300),(120,600)):
            with self.subTest(fps=fps):
                plan=build_study('melee',self.rig,fps=fps);base_program,original=self.solve(plan)
                plan.foot_locks=[FootLock('left','anticipation','recover',ground_y=0,
                    contact_point='support',root_adjustment='pose',max_root_adjustment=.65,
                    swing_clearance=.005,fade_in=.1,fade_out=.1)]
                program,bake=self.solve(plan);span=program.locks[0]
                for f in range(bake.frames):
                    if f<=span.start or f>=span.end:self.assertEqual(bake.root_pos[f],original.root_pos[f])
                for joint in ('Torso','Head','Left Arm','Right Arm'):
                    self.assertEqual(bake.local_quats[joint],original.local_quats[joint])
                self.assertEqual(base_program.markers,program.markers)
                self.assertEqual(base_program.gameplay_root,program.gameplay_root)
                contact=next(d for d in bake.diagnostics if d.get('source')=='foot_lock')
                self.assertLess(contact['root_correction_motion']['peak_acceleration'],acceleration_limit)
                self.assertLess(contact['max_error'],1e-8)
                self.assertLessEqual(contact['max_root_adjustment'],.65+1e-8)

    def test_disjoint_fades_leave_gaps_and_disabled_spans_unchanged(self):
        plan=Plan(rig=self.rig.name,fps=60,beats=[
            Beat('start',t=0,dur=0),Beat('a',t=.2,dur=0,root_offset=[0,.06,0]),
            Beat('b',t=.8,dur=0,root_offset=[0,.1,0]),Beat('gap',t=1.1,dur=0,root_offset=[0,.04,0]),
            Beat('c',t=1.4,dur=0,root_offset=[0,.12,0]),Beat('d',t=2,dur=0,root_offset=[0,.07,0]),
            Beat('end',t=2.2,dur=0)])
        _,original=self.solve(plan)
        plan.foot_locks=[FootLock('left','a','b',ground_y=0,contact_point='support',root_adjustment='pose',
            max_root_adjustment=.4,fade_in=.15,fade_out=.15),
            FootLock('right','c','d',ground_y=0,contact_point='support',root_adjustment='pose',
                max_root_adjustment=.4,fade_in=.15,fade_out=.15,root_smooth_seconds=0)]
        program,bake=self.solve(plan)
        disabled=copy.deepcopy(plan);disabled.foot_locks[0].root_smooth_seconds=0
        _,independent=self.solve(disabled)
        first,second=program.locks
        for f in range(bake.frames):
            if first.end<=f<=second.start:self.assertEqual(bake.root_pos[f],original.root_pos[f])
            if f>=second.start:self.assertEqual(bake.root_pos[f],independent.root_pos[f])
        self.assertTrue(all(d['max_error']<1e-8 for d in bake.diagnostics))

    def test_zero_boundary_constraints_remain_exact_in_a_faded_loop(self):
        plan=Plan(rig=self.rig.name,fps=60,loop=True,beats=[Beat('a',t=0,dur=0),
            Beat('mid',t=.5,dur=0,root_offset=[0,.12,0]),Beat('z',t=1,dur=0,root_offset=[0,0,0])],
            foot_locks=[FootLock('left','a','z',ground_y=0,contact_point='support',root_adjustment='pose',
                max_root_adjustment=.4,fade_in=.2,fade_out=.2)])
        _,bake=self.solve(plan)
        self.assertEqual(bake.root_pos[0],(0.,0.,0.))
        self.assertEqual(bake.root_pos[-1],bake.root_pos[0])
        self.assertTrue(all(d['max_error']<1e-8 for d in bake.diagnostics))


if __name__=='__main__':unittest.main()
