"""Floor correction must smooth ridges without sacrificing bounds or motion."""
import math
import unittest

from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import measure_part_ground
from animation_mcp.library import Library
from animation_mcp.motion_studies import build_study
from animation_mcp.schemas import Beat,Plan
from animation_mcp.surface_ground import lift_from_measurements


class GroundLiftSmoothingTests(unittest.TestCase):
    def setUp(self):self.lib=Library()

    def solve(self,plan):
        program=compile_plan(plan,self.lib);engine=FallbackEngine()
        engine.new_scene(self.lib.rig(plan.rig).raw,program.fps);engine.solve(program)
        return program,engine.bake()

    def fixture(self,required,fps=120,loop=False,root_y=None):
        plan=Plan(rig='r6_classic',fps=fps,loop=loop,beats=[
            Beat(str(f),t=f/fps,dur=0,ease='linear',root_offset=[0,root_y[f] if root_y else 0,0]) for f in range(len(required))])
        program,bake=self.solve(plan);assert bake.frames==len(required)
        samples=[]
        for k in range((bake.frames-1)*4+1):
            f=k/4;a=int(f);b=min(len(required)-1,a+1);u=f-a
            samples.append(dict(frame=f,minimum_y=.01-required[a]*(1-u)-required[b]*u))
        measured=dict(frames=bake.frames,fps=fps,subsamples=4,ground_y=0.,samples=samples)
        return plan,program,bake,measured

    def test_ridged_lift_is_smoothed_and_all_subframes_stay_clear(self):
        required=[.1+.03*math.sin(f*.5)+.01*math.sin(f*2.3) for f in range(121)]
        plan,program,bake,measured=self.fixture(required)
        fitted=lift_from_measurements(plan,program,bake,measured)
        report=fitted.metadata['surface_ground_fit'];smoothing=report['smoothing']
        self.assertEqual(smoothing['method'],'filtered_envelope')
        _,after=self.solve(fitted);y=[p[1] for p in after.root_pos]
        acceleration=max(abs(c-2*b+a)*after.fps**2 for a,b,c in zip(y,y[1:],y[2:]))
        self.assertAlmostEqual(acceleration,smoothing['after']['peak_vertical_acceleration'],places=8)
        self.assertLess(acceleration,smoothing['before']['peak_vertical_acceleration']*.5)
        self.assertLessEqual(max(y),max(required)+1e-12)
        for s in measured['samples']:
            f=s['frame'];a=int(f);b=min(len(y)-1,a+1);u=f-a
            self.assertGreaterEqual(s['minimum_y']+y[a]*(1-u)+y[b]*u,.01-1e-10)
        self.assertEqual(fitted.metadata['surface_fit_source'],plan.to_dict())
        self.assertEqual(after.local_quats,bake.local_quats)

    def test_motion_guard_retains_run_when_smoother_lifts_increase_body_acceleration(self):
        rig=self.lib.rig('r6_classic');plan=build_study('run',rig,fps=60)
        program,bake=self.solve(plan);measurement=measure_part_ground(rig,bake,4)
        result=lift_from_measurements(plan,program,bake,measurement,clearance=.002)
        report=result.metadata['surface_ground_fit']['smoothing']
        self.assertEqual(report['method'],'envelope')
        self.assertIn('peak_vertical_acceleration',report['rejected_metrics'])
        self.assertLess(report['proposed']['peak_added_acceleration'],report['before']['peak_added_acceleration'])
        self.assertEqual(report['after'],report['before'])

    def test_loop_metrics_include_velocity_change_across_the_seam(self):
        root_y=[0,3,5,6,5,3,0]
        for loop,expected in ((False,2.),(True,6.)):
            p,program,bake,m=self.fixture([.01]*7,fps=1,loop=loop,root_y=root_y)
            result=lift_from_measurements(p,program,bake,m)
            report=result.metadata['surface_ground_fit']['smoothing']
            self.assertAlmostEqual(report['after']['peak_vertical_acceleration'],expected)
            self.assertEqual(result.metadata['surface_ground_fit']['lifts'][0],result.metadata['surface_ground_fit']['lifts'][-1])

    def test_zero_smoothing_keeps_required_lifts_and_short_periods_remain_finite(self):
        required=[.1,.02,.3,.01,.15]
        p,program,bake,m=self.fixture(required)
        result=lift_from_measurements(p,program,bake,m,smooth_seconds=0)
        # A subframe's requirement is conservatively assigned to both adjacent
        # keys, even when smoothing is off.
        lifts=result.metadata['surface_ground_fit']['lifts']
        self.assertEqual(result.metadata['surface_ground_fit']['smoothing']['method'],'envelope')
        for index,value in enumerate(required):self.assertGreaterEqual(lifts[index],value-1e-12)
        # Compiled animations have at least two samples.
        for required,loop in (([.1,.3],False),([.1,.3],True)):
            p,program,bake,m=self.fixture(required,fps=1,loop=loop)
            result=lift_from_measurements(p,program,bake,m,smooth_seconds=2)
            values=result.metadata['surface_ground_fit']['lifts']
            self.assertEqual(len(values),len(required))
            self.assertTrue(all(math.isfinite(v) and r-1e-12<=v<=max(required)+1e-12 for r,v in zip(required,values)))
            if loop:self.assertEqual(values[0],values[-1])

    def test_filtered_loop_preserves_bounds_and_cyclic_motion_peaks(self):
        required=[.15+.04*math.cos(2*math.pi*f/60)+.01*math.sin(14*math.pi*f/60) for f in range(61)]
        required[-1]=required[0]
        p,program,bake,m=self.fixture(required,fps=60,loop=True)
        result=lift_from_measurements(p,program,bake,m);report=result.metadata['surface_ground_fit']
        self.assertEqual(report['smoothing']['method'],'filtered_envelope')
        self.assertEqual(report['lifts'][0],report['lifts'][-1])
        for key in ('peak_vertical_speed','peak_vertical_acceleration','peak_added_acceleration'):
            self.assertLessEqual(report['smoothing']['after'][key],report['smoothing']['before'][key]+1e-8)
        for sample in m['samples']:
            f=sample['frame'];a=int(f);b=min(60,a+1);u=f-a
            self.assertGreaterEqual(sample['minimum_y']+(1-u)*report['lifts'][a]+u*report['lifts'][b],.01-1e-10)


if __name__=='__main__':unittest.main()
