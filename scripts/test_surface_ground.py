"""Surface correction preserves motion and remains above sampled geometry."""
import copy
import unittest

from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.surface_ground import lift_from_measurements


class SurfaceGroundTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library()
        self.plan=Plan(name='surface',rig='r6_classic',fps=30,beats=[Beat('a',t=0,dur=0),
            Beat('b',t=.5,dur=0,joints={'Right Arm':[45,0,0]}),Beat('c',t=1,dur=0,joints={'Right Arm':[0,0,0]})],
            markers=[MarkerSpec('b','VFX','a'),MarkerSpec('b','VFX','a')])
        self.program=compile_plan(self.plan,self.lib)
        engine=FallbackEngine();engine.new_scene(self.lib.rig(self.plan.rig).raw,30);engine.solve(self.program)
        self.bake=engine.bake()
        self.measured=dict(frames=31,fps=30,subsamples=2,ground_y=0.,samples=[
            dict(frame=k/2,minimum_y=-.3 if k==31 else .05) for k in range(61)])

    def test_subframe_intrusion_is_cleared_without_pose_or_cue_changes(self):
        result=lift_from_measurements(self.plan,self.program,self.bake,self.measured)
        report=result.metadata['surface_ground_fit']
        for s in self.measured['samples']:
            a=int(s['frame']);b=min(30,a+1);t=s['frame']-a
            lift=report['lifts'][a]*(1-t)+report['lifts'][b]*t
            self.assertGreaterEqual(s['minimum_y']+lift,.01-1e-8)
        compiled=compile_plan(result,self.lib)
        self.assertEqual([(m.frame,m.name,m.value) for m in compiled.markers],[(m.frame,m.name,m.value) for m in self.program.markers])
        self.assertEqual(compiled.frames,self.program.frames)
        for f,b in enumerate(result.beats):
            if not b.joint_quaternions: continue
            self.assertEqual(b.joint_quaternions['Right Arm'],list(self.bake.local_quats['Right Arm'][f]))
        self.assertEqual(self.plan.beats[0].root_offset,None)

    def test_loop_lift_wraps_and_rejects_mismatched_or_missing_samples(self):
        self.plan.loop=True
        self.measured['samples'][1]['minimum_y']=-.6
        result=lift_from_measurements(self.plan,self.program,self.bake,self.measured)
        lift=result.metadata['surface_ground_fit']['lifts']
        self.assertEqual(lift[0],lift[-1])
        self.assertGreater(lift[-2],0)
        for key,value in [('frames',32),('fps',60),('samples',self.measured['samples'][:-1])]:
            bad=copy.deepcopy(self.measured);bad[key]=value
            with self.assertRaises(ValueError):lift_from_measurements(self.plan,self.program,self.bake,bad)


if __name__=='__main__':unittest.main()
