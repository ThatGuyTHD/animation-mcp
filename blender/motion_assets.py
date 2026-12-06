"""Import existing rigged assets and sample evaluated motion; runs inside Blender.

No model generation. The original skin, vertex weights and materials are reused
by the workbench preview. All coordinates are measured, never guessed by name.
"""
from __future__ import annotations
import hashlib
import math
from pathlib import Path
import bpy
from mathutils import Matrix, Vector
from animation_mcp import kinematics as K
from animation_mcp.library import RigProfile
from animation_mcp.schemas import Plan, Beat
from animation_mcp.geometry import world_transforms


def safe_plan_name(text):
    """A plan name the schema accepts. Exported action names often carry
    separators ('Armature|Take 001|Base Layer'); the exact source name stays in
    the clip's source_action metadata."""
    import re
    name = re.sub(r'[^A-Za-z0-9_.-]+', '_', text).strip('_.-')[:120].rstrip('.')
    return name or 'imported_clip'


# Exact limb names of skeletons this importer meets often: (left/right arm
# upper, lower, hand), (left/right leg upper, lower, foot). A convention only
# applies when all twelve names exist, so nothing is guessed from a partial or
# similar-looking name. {S} is the side token.
LIMB_NAMING = {
    'unreal': (('l', 'r'), ('upperarm_{S}', 'lowerarm_{S}', 'hand_{S}'), ('thigh_{S}', 'calf_{S}', 'foot_{S}')),
    # SMPL / SMPL-H / SMPL-X exports (HY-Motion writes these).
    'smpl': (('L', 'R'), ('{S}_Shoulder', '{S}_Elbow', '{S}_Wrist'), ('{S}_Hip', '{S}_Knee', '{S}_Ankle')),
    # NVIDIA SOMA (Kimodo, ARDY, MotionBricks).
    'soma': (('Left', 'Right'), ('{S}Arm', '{S}ForeArm', '{S}Hand'), ('{S}Leg', '{S}Shin', '{S}Foot')),
    'mixamo': (('Left', 'Right'), ('mixamorig:{S}Arm', 'mixamorig:{S}ForeArm', 'mixamorig:{S}Hand'),
               ('mixamorig:{S}UpLeg', 'mixamorig:{S}Leg', 'mixamorig:{S}Foot')),
}


def known_limb_chains(joints):
    """(convention name, chains) for the first convention whose twelve limb
    joints all exist. Failing that, the limbs that do carry Unreal names (a
    rig with only arms, say), as this importer always offered."""
    partial = {}
    for convention, (sides, arm, leg) in LIMB_NAMING.items():
        chains = {}
        for key, token in zip(('l', 'r'), sides):
            for kind, trio in (('arm', arm), ('leg', leg)):
                upper, lower, end = (n.replace('{S}', token) for n in trio)
                if all(j in joints for j in (upper, lower, end)):
                    chains[kind+'_'+key] = dict(joints=[upper, lower], effector=end,
                                                pole=[0, 0, 1 if kind == 'arm' else -1])
        if len(chains) == 4:
            return convention, chains
        if convention == 'unreal':
            partial = chains
    return ('unreal' if partial else None), partial


def asset_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def import_file(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError('Asset file does not exist')
    previous = set(bpy.data.objects)
    if path.suffix.lower() in ('.glb', '.gltf'):
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif path.suffix.lower() == '.fbx':
        bpy.ops.import_scene.fbx(filepath=str(path), automatic_bone_orientation=False)
    elif path.suffix.lower() == '.bvh':
        bpy.ops.import_anim.bvh(filepath=str(path), update_scene_fps=True)
    else:
        raise ValueError('Use GLB, glTF, FBX or BVH; .blend scenes use the scene workbench')
    return [o for o in bpy.data.objects if o not in previous]


def conversion(scale, source_forward):
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('units_scale must be a positive finite number')
    if source_forward not in ('negative_y', 'positive_y'):
        raise ValueError('source_forward is the facing direction AFTER Blender import: negative_y or positive_y')
    # Source Blender Z-up -> canonical Y-up. Canonical forward is -Z.
    bridge = Matrix(((1,0,0,0),(0,0,1,0),(0,-1,0,0),(0,0,0,1)))
    turn = Matrix.Rotation(math.pi if source_forward == 'negative_y' else 0, 4, 'Z')
    return bridge @ turn @ Matrix.Scale(scale, 4)


def qxyzw(q):
    return [q.x, q.y, q.z, q.w]


def skin_meshes(arm, objects):
    return [o for o in objects if o.type == 'MESH' and any(
        m.type == 'ARMATURE' and m.object == arm for m in o.modifiers)]


def select_action(arm, action):
    arm.animation_data_create()
    for track in arm.animation_data.nla_tracks:
        track.mute = True
    arm.animation_data.action = action
    if hasattr(action, 'slots'):
        slots = [s for s in action.slots if s.target_id_type == 'OBJECT']
        matches = [s for s in slots if s.name_display == arm.name]
        if len(matches) == 1:
            arm.animation_data.action_slot = matches[0]
        elif len(slots) == 1:
            arm.animation_data.action_slot = slots[0]
        else:
            raise ValueError('Action has ambiguous object slots; separate the source action first')


def catalog(path, armature=None):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = import_file(path)
    arms = [o for o in objects if o.type == 'ARMATURE']
    rows = [dict(name=o.name, bones=[b.name for b in o.data.bones],
                 roots=[b.name for b in o.data.bones if not b.parent],
                 meshes=[m.name for m in skin_meshes(o, objects)]) for o in arms]
    fps = bpy.context.scene.render.fps / bpy.context.scene.render.fps_base
    return dict(schema='animmcp-motion-asset-catalog/1', path=str(Path(path).resolve()),
                sha256=asset_hash(path), imported_scene_fps=fps, armatures=rows,
                actions=[dict(name=a.name, frames=list(a.frame_range),
                              duration_seconds=(a.frame_range[1]-a.frame_range[0])/fps)
                         for a in bpy.data.actions])


def extract(path, action_name, rig_name, fps=60, armature=None, root_bone=None,
            units_scale=1., source_forward='negative_y', loop=False,
            translation_tolerance=.005, provenance=None, chains=None):
    info = catalog(path)
    arms = [o for o in bpy.context.scene.objects if o.type == 'ARMATURE'
            and (armature is None or o.name == armature)]
    if len(arms) != 1:
        raise ValueError('Choose one exact armature from the asset catalog')
    arm = arms[0]
    action = bpy.data.actions.get(action_name)
    if action is None:
        raise ValueError('Action does not exist; inspect the asset catalog')
    if type(fps) is not int or not 1 <= fps <= 240:
        raise ValueError('fps must be an integer from 1 to 240')
    if not math.isfinite(translation_tolerance) or translation_tolerance < 0:
        raise ValueError('translation_tolerance must be finite and nonnegative')
    roots = [b.name for b in arm.data.bones if not b.parent]
    root_bone = root_bone or (roots[0] if len(roots) == 1 else None)
    if root_bone not in arm.data.bones:
        raise ValueError('Choose a single root_bone; its descendants form the character')
    bones = [arm.data.bones[root_bone]] + list(arm.data.bones[root_bone].children_recursive)
    names = {b.name for b in bones}
    C = conversion(units_scale, source_forward)
    rest = {b.name: C @ arm.matrix_world @ b.matrix_local for b in bones}
    joints = {}
    for b in bones:
        j = b.name
        tail = C @ arm.matrix_world @ b.tail_local
        joints[j] = dict(parent=b.parent.name if b.parent and b.parent.name in names else None,
                         pivot=list(rest[j].translation),
                         leaf_tail=list(tail-rest[j].translation),
                         basis_quaternion=qxyzw(rest[j].to_quaternion()))
    meshes = skin_meshes(arm, bpy.context.scene.objects)
    ground = min((C @ m.matrix_world @ v.co).y for m in meshes for v in m.data.vertices) if meshes else 0.
    rig = dict(name=rig_name, root_joint=root_bone, joints=joints, chains={}, effector_chain={},
               parts={}, anchors={}, ground_y=ground, units='source_units_scaled',
               mesh_source=dict(path=str(Path(path).resolve()), sha256=info['sha256'],
                                armature=arm.name, units_scale=units_scale, source_forward=source_forward),
               provenance=provenance or {}, source_action=action_name)
    # Names are only used to offer semantic helpers after the topology was measured.
    convention, found = known_limb_chains(joints)
    rig['chains'].update(found)
    rig['effector_chain'] = {c['effector']:name for name,c in found.items()}
    if convention:
        rig['limb_naming'] = convention
    if chains is not None:
        if not isinstance(chains, dict):
            raise ValueError('chains must map helper names to exact measured joint chains')
        rig['chains'].update(chains)
        rig['effector_chain'] = {c['effector']:name for name,c in rig['chains'].items()}
    profile = RigProfile.load(rig)
    if not meshes:
        rig.pop('mesh_source')
    start, stop = action.frame_range
    seconds = (stop-start)/info['imported_scene_fps']
    count = round(seconds*fps)+1
    import os
    if not 2 <= count <= int(os.environ.get('ANIMMCP_MAX_FRAMES','18000')):
        raise ValueError('Clip is empty or exceeds ANIMMCP_MAX_FRAMES')
    select_action(arm, action)
    plan = Plan(name=safe_plan_name(rig_name+'_'+action_name), rig=rig_name, fps=fps, loop=loop)
    max_error = 0.
    worst = None
    max_scale_error = 0.
    source_positions = {j:[] for j in profile.order}
    mesh_samples = {m.name:dict(vertex_count=len(m.data.vertices),frames={}) for m in meshes}
    for f in range(count):
        source_frame = start + f/(count-1)*(stop-start)
        bpy.context.scene.frame_set(math.floor(source_frame), subframe=source_frame%1)
        deps = bpy.context.evaluated_depsgraph_get()
        evaluated = arm.evaluated_get(deps)
        if f in (0,count//2,count-1):
            for mesh in meshes:
                evaluated_mesh=mesh.evaluated_get(deps)
                data=evaluated_mesh.to_mesh()
                try:
                    selected=range(0,len(data.vertices),max(1,len(data.vertices)//128))
                    mesh_samples[mesh.name]['frames'][str(f)]=[
                        dict(index=i,position=list(C @ evaluated_mesh.matrix_world @ data.vertices[i].co)) for i in selected]
                finally:
                    evaluated_mesh.to_mesh_clear()
        matrices = {j:C @ evaluated.matrix_world @ evaluated.pose.bones[j].matrix for j in profile.order}
        deform = {j:matrices[j].to_quaternion() @ rest[j].to_quaternion().inverted() for j in profile.order}
        pose = {j:qxyzw(deform[profile.parent(j)].inverted() @ deform[j]) if profile.parent(j)
                else qxyzw(deform[j]) for j in profile.order}
        root = list(matrices[root_bone].translation-rest[root_bone].translation)
        predicted, _ = world_transforms(profile, pose, root)
        for j in profile.order:
            measured = list(matrices[j].translation)
            source_positions[j].append(measured)
            error = K.vdist(measured,predicted[j])
            if error > max_error:
                max_error, worst = error, dict(frame=f,joint=j)
            scale = matrices[j].to_scale()
            rest_scale = rest[j].to_scale()
            max_scale_error = max(max_scale_error, *(abs(scale[i]/rest_scale[i]-1) for i in range(3)))
        plan.beats.append(Beat(id=f'f{f}',t=f/fps,dur=0,ease='linear',joint_quaternions=pose,root_offset=root))
    if max_error > translation_tolerance or max_scale_error > .0001:
        raise ValueError(f'Clip needs non-root translation or animated scale, unsupported by character plans: '
                         f'position residual {max_error:.6f} at {worst}; scale residual {max_scale_error:.6f}. '
                         'Use the scene workbench to preserve that motion, or choose the pelvis as root_bone.')
    plan.metadata = dict(source_asset=dict(path=str(Path(path).resolve()),sha256=info['sha256']), provenance=provenance or {},
                         source_action=action_name, source_duration_seconds=seconds,
                         sampled_duration_seconds=(count-1)/fps,
                         import_fidelity=dict(max_joint_position_error=max_error,worst_sample=worst,
                                              max_scale_error=max_scale_error),
                         authorship='Imported authored motion; AI edits are derivatives')
    return dict(schema='animmcp-motion-asset/1', rig=rig, plan=plan.to_dict(),
                source_positions=source_positions, source_mesh_samples=mesh_samples,
                catalog=info, fidelity=plan.metadata['import_fidelity'])


def attach_source_meshes(source, target_arm, joint_names):
    path = source['path']
    if asset_hash(path) != source['sha256']:
        raise ValueError('Source model changed since measurement; import and review it again')
    objects = import_file(path)
    arms = [o for o in objects if o.type == 'ARMATURE' and o.name == source['armature']]
    if len(arms) != 1:
        raise ValueError('Source armature name is missing or ambiguous')
    original = arms[0]
    original.data.pose_position = 'REST'
    meshes = skin_meshes(original, objects)
    if not meshes:
        raise ValueError('Source asset has no skinned meshes; use a skeleton preview')
    # Canonical Y-up back to the workbench Blender Z-up coordinate system.
    bridge = Matrix(((1,0,0,0),(0,0,-1,0),(0,1,0,0),(0,0,0,1)))
    C = bridge @ conversion(source['units_scale'], source['source_forward'])
    for obj in meshes:
        used = {g.group for v in obj.data.vertices for g in v.groups if g.weight > 1e-5}
        missing = {obj.vertex_groups[i].name for i in used} - set(joint_names)
        if missing:
            raise ValueError(f'Skin uses bones outside the imported root: {sorted(missing)}')
        world = C @ obj.matrix_world
        obj.parent = None
        obj.matrix_world = world
        for mod in obj.modifiers:
            if mod.type == 'ARMATURE' and mod.object == original:
                mod.object = target_arm
        obj.hide_render = False
    for obj in objects:
        if obj not in meshes:
            bpy.data.objects.remove(obj, do_unlink=True)
    return [o.name for o in meshes]
