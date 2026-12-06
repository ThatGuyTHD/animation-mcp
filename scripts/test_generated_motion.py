"""Clips from motion generators and exporters must land on the floor of a Roblox rig in one step."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.geometry import world_transforms
from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_assets import motion_result, read_generated_motion
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Plan

ROOT = Path(__file__).resolve().parents[1]

# A small skeleton with SMPL limb names. Its rest pose sits at the origin (pelvis
# near 0, soles 3 units below), the way SMPL exporters write it.
SMPL_REST = {
    'Pelvis': (None, (0, 0, 0)),
    'Spine3': ('Pelvis', (0, 1.2, 0)), 'Head': ('Spine3', (0, 1.9, 0)),
    'L_Shoulder': ('Spine3', (-.6, 1.4, 0)), 'L_Elbow': ('L_Shoulder', (-1.4, 1.4, 0)), 'L_Wrist': ('L_Elbow', (-2.2, 1.4, 0)),
    'R_Shoulder': ('Spine3', (.6, 1.4, 0)), 'R_Elbow': ('R_Shoulder', (1.4, 1.4, 0)), 'R_Wrist': ('R_Elbow', (2.2, 1.4, 0)),
    'L_Hip': ('Pelvis', (-.3, -.2, 0)), 'L_Knee': ('L_Hip', (-.3, -1.6, 0)), 'L_Ankle': ('L_Knee', (-.3, -3., 0)),
    'R_Hip': ('Pelvis', (.3, -.2, 0)), 'R_Knee': ('R_Hip', (.3, -1.6, 0)), 'R_Ankle': ('R_Knee', (.3, -3., 0)),
}


def load_importer():
    """blender/motion_assets.py without Blender: only its pure helpers are used."""
    stubs = {'bpy': types.ModuleType('bpy'), 'mathutils': types.ModuleType('mathutils')}
    stubs['mathutils'].Matrix = stubs['mathutils'].Vector = object
    saved = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)
    try:
        spec = importlib.util.spec_from_file_location('animmcp_blender_motion_assets', ROOT/'blender/motion_assets.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old


def smpl_rig(importer):
    joints = {name: dict(parent=parent, pivot=list(pivot)) for name, (parent, pivot) in SMPL_REST.items()}
    convention, chains = importer.known_limb_chains(joints)
    rig = dict(name='src_smpl', root_joint='Pelvis', joints=joints, chains=chains,
               effector_chain={c['effector']: name for name, c in chains.items()},
               parts={}, anchors={}, ground_y=-3.1, units='studs', limb_naming=convention)
    return RigProfile.load(rig)


def standing_clip(rig, floor_y, frames=12, hop=0.):
    """Joint-motion data: the skeleton stands with its soles on floor_y and sways."""
    identity = [0, 0, 0, 1]
    roots, local, world = [], {j: [] for j in rig.order}, {j: [] for j in rig.order}
    for f in range(frames):
        pose = {j: identity for j in rig.order}
        pose['Spine3'] = K.q_from_euler_deg([0, f*2., 0])
        height = floor_y+3.+hop*f
        p, _ = world_transforms(rig, pose, [0, height, -f*.05])
        roots.append(p[rig.root_joint])
        for j in rig.order:
            local[j].append(pose[j]); world[j].append(p[j])
    return dict(schema='animmcp-joint-motion/1', coordinates='right-handed,+Y-up,-Z-forward', name='gen',
                rig=rig.raw, fps=30, root_positions=roots, local_quaternions=local, world_positions=world,
                provenance=dict(provider='test fixture', licence='test'))


class GeneratedMotionTests(unittest.TestCase):
    def setUp(self):
        self.importer = load_importer()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.lib = Library()
        self.target = self.lib.rig('r6_classic')

    def retargeted(self, data, **options):
        file = Path(self.temp.name)/'clip.json'
        file.write_text(json.dumps(data))
        loaded = motion_result(motion_file=str(file))
        source = RigProfile.load(loaded['rig']); plan = Plan.from_dict(loaded['plan'])
        lib = Library(); lib._rigs[source.name] = source
        prog = compile_plan(plan, lib)
        engine = FallbackEngine(); engine.new_scene(source.raw, plan.fps); engine.solve(prog)
        return retarget(plan, engine.bake(), source, self.target, program=prog, **options)

    def test_plan_names_from_exporter_action_names_are_valid(self):
        name = self.importer.safe_plan_name('hymotion_Reference|SMPLH_Animation|Base Layer')
        self.assertEqual(name, 'hymotion_Reference_SMPLH_Animation_Base_Layer')
        self.assertEqual(Plan(name=name, rig='r6_classic', fps=30).validate(), [])
        self.assertEqual(self.importer.safe_plan_name('|||'), 'imported_clip')
        self.assertLessEqual(len(self.importer.safe_plan_name('a'*300)), 120)

    def test_generator_skeletons_get_limb_chains_only_on_a_complete_exact_match(self):
        smpl = {name: {} for name in SMPL_REST}
        convention, chains = self.importer.known_limb_chains(smpl)
        self.assertEqual(convention, 'smpl')
        self.assertEqual(chains['arm_r'], dict(joints=['R_Shoulder', 'R_Elbow'], effector='R_Wrist', pole=[0, 0, 1]))
        self.assertEqual(chains['leg_l'], dict(joints=['L_Hip', 'L_Knee'], effector='L_Ankle', pole=[0, 0, -1]))
        soma = {side+part: {} for side in ('Left', 'Right') for part in ('Arm', 'ForeArm', 'Hand', 'Leg', 'Shin', 'Foot')}
        self.assertEqual(self.importer.known_limb_chains(soma)[0], 'soma')
        mixamo = {'mixamorig:'+side+part: {} for side in ('Left', 'Right')
                  for part in ('Arm', 'ForeArm', 'Hand', 'UpLeg', 'Leg', 'Foot')}
        self.assertEqual(self.importer.known_limb_chains(mixamo)[0], 'mixamo')
        missing_one = dict(smpl); missing_one.pop('R_Wrist')
        self.assertEqual(self.importer.known_limb_chains(missing_one), (None, {}))
        # A rig with only Unreal-named arms still gets those two, as before.
        arms = {n+'_'+s: {} for s in 'lr' for n in ('upperarm', 'lowerarm', 'hand')}
        convention, chains = self.importer.known_limb_chains(arms)
        self.assertEqual((convention, sorted(chains)), ('unreal', ['arm_l', 'arm_r']))

    def test_clip_with_rest_pose_at_the_origin_stands_on_the_floor(self):
        rig = smpl_rig(self.importer)
        data = standing_clip(rig, floor_y=0.)
        floating = self.retargeted(data, source_ground='rest')
        grounded = self.retargeted(data, source_ground='auto')
        self.assertGreater(floating.beats[0].root_offset[1], 1.5)
        self.assertAlmostEqual(grounded.beats[0].root_offset[1], 0., places=6)
        report = grounded.metadata['retarget']['source_ground']
        self.assertEqual((report['mode'], report['used']), ('auto', 'motion'))
        self.assertAlmostEqual(report['shift'], 3., places=6)
        # Forward travel is untouched.
        self.assertLess(grounded.beats[-1].root_offset[2], grounded.beats[0].root_offset[2])

    def test_grounded_and_jumping_clips_keep_their_rest_floor(self):
        rig = smpl_rig(self.importer)
        grounded = self.retargeted(standing_clip(rig, floor_y=-3.), source_ground='auto')
        self.assertEqual(grounded.metadata['retarget']['source_ground']['used'], 'rest')
        self.assertAlmostEqual(grounded.beats[0].root_offset[1], 0., places=6)
        # Leaves the ground and rises a full body height: still the rest floor.
        jump = self.retargeted(standing_clip(rig, floor_y=-3., hop=.4), source_ground='auto')
        self.assertEqual(jump.metadata['retarget']['source_ground']['used'], 'rest')
        self.assertGreater(jump.beats[-1].root_offset[1], 2.)

    def test_floor_choices_are_explicit_and_validated(self):
        rig = smpl_rig(self.importer)
        data = standing_clip(rig, floor_y=0.)
        given = self.retargeted(data, source_ground=0.1)
        self.assertEqual(given.metadata['retarget']['source_ground']['used'], 'given')
        self.assertAlmostEqual(given.metadata['retarget']['source_ground']['shift'], 3.2, places=6)
        forced = self.retargeted(standing_clip(rig, floor_y=-3., hop=.4), source_ground='motion')
        self.assertEqual(forced.metadata['retarget']['source_ground']['used'], 'motion')
        for bad in ('floor', float('nan'), None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.retargeted(data, source_ground=bad)
        # Authored sessions moved between rigs keep the floor they were authored on.
        self.assertEqual(self.retargeted(data).metadata['retarget']['source_ground']['used'], 'rest')

    def test_rigid_legs_swing_out_in_a_crouch_instead_of_lifting_the_body(self):
        rig = smpl_rig(self.importer)
        crouch = standing_clip(rig, floor_y=-3., hop=-.1)   # pelvis sinks 1.1 units over the clip
        ground = dict(ground_mode='prevent_penetration')
        lifted = self.retargeted(crouch, rigid_leg_strategy='endpoint', **ground).metadata['retarget']
        swung = self.retargeted(crouch, rigid_leg_strategy='stance', **ground).metadata['retarget']
        self.assertGreater(lifted['max_ground_lift'], .6)
        self.assertLess(swung['max_ground_lift'], .4)
        self.assertGreater(swung['max_leg_swing_deg'], 20)
        self.assertEqual(lifted['max_leg_swing_deg'], 0)
        # The pelvis really is lower at the end than at the start.
        plan = self.retargeted(crouch, rigid_leg_strategy='stance', **ground)
        self.assertLess(plan.beats[-1].root_offset[1], plan.beats[0].root_offset[1]-.3)

    def test_a_soft_kneed_stance_keeps_its_legs_where_they_were(self):
        rig = smpl_rig(self.importer)
        slightly_low = standing_clip(rig, floor_y=-3., hop=-.02)   # 0.22 units lower by the end
        ground = dict(ground_mode='prevent_penetration')
        before = self.retargeted(slightly_low, rigid_leg_strategy='endpoint', **ground)
        after = self.retargeted(slightly_low, rigid_leg_strategy='stance', **ground)
        self.assertEqual(after.metadata['retarget']['max_leg_swing_deg'], 0)
        for a, b in zip(before.beats, after.beats):
            self.assertEqual(a.joint_quaternions, b.joint_quaternions)
        with self.assertRaises(ValueError):
            self.retargeted(slightly_low, rigid_leg_strategy='splits')

    def test_a_folded_arm_follows_the_elbow_and_a_straight_one_the_hand(self):
        from animation_mcp.retarget import _folded_arm_direction
        shoulder = (0., 0., 0.)
        # Guard: elbow down, fist up in front of the shoulder. The hand line points forward and up.
        guard = _folded_arm_direction(shoulder, (0., -1., -.2), (0., -.2, -.9))
        self.assertLess(K.vnorm(guard)[1], -.9)
        # Punch: the arm is straight, so elbow and hand agree.
        punch = _folded_arm_direction(shoulder, (0., 0., -1.), (0., 0., -2.))
        self.assertAlmostEqual(K.vnorm(punch)[2], -1., places=6)
        # Half extended: between the two, moving toward the hand.
        half = K.vnorm(_folded_arm_direction(shoulder, (0., -.8, -.6), (0., -.5, -1.5)))
        self.assertLess(half[2], K.vnorm((0., -.8, -.6))[2])
        rig = smpl_rig(self.importer)
        clip = standing_clip(rig, floor_y=-3.)
        self.assertEqual(self.retargeted(clip).metadata['retarget']['rigid_arm_strategy'], 'endpoint')
        folded = self.retargeted(clip, rigid_arm_strategy='fold').metadata['retarget']
        self.assertEqual(folded['direction_alignment']['Right Arm']['strategy'], 'fold')
        with self.assertRaises(ValueError):
            self.retargeted(clip, rigid_arm_strategy='elbow')

    def test_reading_a_clip_file_reports_what_is_wrong(self):
        with self.assertRaises(ValueError) as missing:
            read_generated_motion(Path(self.temp.name)/'nothing.fbx')
        self.assertIn('No such file', str(missing.exception))
        file = Path(self.temp.name)/'clip.json'
        file.write_text(json.dumps(standing_clip(smpl_rig(self.importer), floor_y=0.)))
        data, job = read_generated_motion(file)
        self.assertIsNone(job)
        self.assertEqual(data['rig']['limb_naming'], 'smpl')


class ToolResultTests(unittest.TestCase):
    def test_per_frame_clips_report_a_summary_instead_of_every_beat(self):
        from animation_mcp.server import _beat_frame_report
        dense = {f'f{i}': i for i in range(180)}
        report = _beat_frame_report(dense)
        self.assertEqual((report['per_frame_keys'], report['first'], report['last']), (180, 'f0', 'f179'))
        authored = {'ready': 0, 'coil': 7, 'contact': 22}
        self.assertIs(_beat_frame_report(authored), authored)
        # A hit pause moves the later frames: said once, not on every line.
        shifted = {f'f{i}': i+(3 if i > 50 else 0) for i in range(120)}
        report = _beat_frame_report(shifted)
        self.assertEqual(report['shifted'], [{'from': 'f51', 'plays_frames_later': 3}])
        self.assertEqual(report['per_frame_keys'], 120)
        # Many authored beats are still listed in full.
        named = {f'beat{i}': i for i in range(60)}
        self.assertIs(_beat_frame_report(named), named)


if __name__ == '__main__':
    unittest.main()
