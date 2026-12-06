"""External motion must preserve geometry, elapsed time and source evidence."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library
from animation_mcp.motion_assets import motion_result
from animation_mcp.motion_data import load_joint_motion
from animation_mcp.schemas import Plan, Beat


class MotionDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name)/'motion.json'
        self.lib = Library()
        rig = self.lib.rig('r6_classic')
        roots, local, world = [], {j:[] for j in rig.order}, {j:[] for j in rig.order}
        for f in range(31):
            pose = {j:K.q_from_euler_deg([f*1.3 if 'Arm' in j else 0, 0, 0]) for j in rig.order}
            p, _ = world_transforms(rig, pose, [0, f*.01, -f*.04])
            roots.append(p[rig.root_joint])
            for j in rig.order:
                local[j].append(pose[j]); world[j].append(p[j])
        self.data = dict(schema='animmcp-joint-motion/1', coordinates='right-handed,+Y-up,-Z-forward',
                         name='measured', rig=rig.raw, fps=30, root_positions=roots,
                         local_quaternions=local, world_positions=world,
                         provenance=dict(provider='test fixture', licence='test'),
                         contact_observations={'Left Leg':[True]*31},
                         cues=[dict(frame=15,name='VFX',value='burst')]*2)

    def write(self, data=None):
        self.file.write_text(json.dumps(self.data if data is None else data))
        return self.file

    def test_exact_replay_timing_duplicate_events_and_attribution(self):
        result = load_joint_motion(self.write())
        plan = Plan.from_dict(result['plan'])
        prog = compile_plan(plan, self.lib)
        engine = FallbackEngine(); engine.new_scene(result['rig'],30); engine.solve(prog)
        bake = engine.bake()
        self.assertEqual((bake.frames,bake.fps), (31,30))
        self.assertEqual(len(prog.markers),2)
        self.assertEqual([m.frame for m in prog.markers],[15,15])
        for j in bake.joints:
            self.assertLess(max(K.vdist(a,b) for a,b in zip(bake.world_pos[j],self.data['world_positions'][j])),1e-8)
        self.assertEqual(plan.metadata['source_contact_observations']['rig'],'r6_classic')
        self.assertEqual(plan.metadata['provenance'],self.data['provenance'])
        self.assertEqual(plan.metadata['source_asset']['sha256'],hashlib.sha256(self.file.read_bytes()).hexdigest())

    def test_rejects_inconsistent_or_unrepresentable_source_data(self):
        variations=[]
        data=copy.deepcopy(self.data); data['world_positions']['Head'][5]=[3,4,5]; variations.append(data)
        data=copy.deepcopy(self.data); data['local_quaternions']['Head'][4]=[0,0,0,0]; variations.append(data)
        data=copy.deepcopy(self.data); data['root_positions'][0]=[0,float('nan'),0]; variations.append(data)
        data=copy.deepcopy(self.data); data['local_quaternions']['Head'].pop(); variations.append(data)
        data=copy.deepcopy(self.data); data['coordinates']='Y-up'; variations.append(data)
        data=copy.deepcopy(self.data); data['cues'][0]['frame']=99; variations.append(data)
        data=copy.deepcopy(self.data); data['contact_observations']['Left Leg'][0]=1; variations.append(data)
        for data in variations:
            with self.subTest(data=str(data)[:90]), self.assertRaises(ValueError):
                load_joint_motion(self.write(data))

    def test_hash_and_source_selection_fail_closed(self):
        self.write()
        with self.assertRaises(ValueError): load_joint_motion(self.file,expected_sha256='0'*64)
        with self.assertRaises(ValueError): motion_result()
        with self.assertRaises(ValueError): motion_result(job_id='a'*32,motion_file=str(self.file))
        self.assertEqual(motion_result(motion_file=str(self.file))['rig']['name'],'r6_classic')


class GifPlaybackTests(unittest.TestCase):
    def test_one_second_motion_encodes_near_one_second_at_multiple_rates(self):
        from PIL import Image, ImageSequence
        for fps in (24,30,60,120):
            for loop in (False,True):
                with self.subTest(fps=fps,loop=loop), tempfile.TemporaryDirectory() as directory:
                    lib=Library()
                    plan=Plan(name='timed',rig='r6_classic',fps=fps,loop=loop,beats=[
                        Beat('a',t=0,dur=0), Beat('b',t=.5,dur=0,joints={'Right Arm':[75,0,0]}),
                        Beat('c',t=1,dur=0,joints={'Right Arm':[0,0,0]})])
                    prog=compile_plan(plan,lib)
                    engine=FallbackEngine();engine.new_scene(lib.rig(plan.rig).raw,fps);engine.solve(prog)
                    files=engine.preview(directory,mode='gif')
                    with Image.open(files['gif']) as gif:
                        self.assertEqual('loop' in gif.info,loop)
                        durations=[f.info['duration'] for f in ImageSequence.Iterator(gif)]
                    self.assertTrue(all(t>=20 for t in durations))
                    self.assertAlmostEqual(sum(durations)/1000,1 if loop else 1.02,places=2)
                    timing=json.loads(Path(files['gif_timing']).read_text())
                    self.assertAlmostEqual(timing['encoded_duration_seconds'],sum(durations)/1000)


if __name__ == '__main__': unittest.main()
