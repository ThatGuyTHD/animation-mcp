"""bpy-side implementation of the engine protocol. Imported by animmcp_daemon
inside Blender. Shares pure-python math with the server package (kinematics,
easing, schemas) so both engines agree on interpolation and arcs.

Axis bridge (Roblox/character space <-> Blender):
    rbx (x, y, z)  ->  bl (x, -z, y)        bl (X, Y, Z) -> rbx (X, Z, -Y)
Rotation quats transform by the same vector-part mapping (proper rotation).

Key application math: Blender accumulates  W_b = W_p @ R_rel @ basis  where
R_rel = rot(L_p)^-1 @ rot(L_b) from the rest armature. We want W_b = W_p @ A
with A = the joint's character-space local rotation converted to Blender axes,
so basis = R_rel^-1 @ A. Sampling back reads evaluated pose matrices directly
(constraints included), which avoids the inverse path entirely.
"""

from __future__ import annotations

import math
import os
from typing import Any, Optional

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from animation_mcp import easing as E
from animation_mcp import kinematics as K
from animation_mcp.schemas import Program

G: dict[str, Any] = {}


# ----------------------------------------------------------- axis bridge
def to_bl_v(v) -> Vector:
    return Vector((v[0], -v[2], v[1]))


def from_bl_v(v: Vector) -> tuple[float, float, float]:
    return (v.x, v.z, -v.y)


def to_bl_q(q) -> Quaternion:
    # rbx (x,y,z,w) -> mathutils (w,x,y,z) with vector part axis-mapped
    return Quaternion((q[3], q[0], -q[2], q[1]))


def from_bl_q(q: Quaternion) -> tuple[float, float, float, float]:
    return (q.x, q.z, -q.y, q.w)


# ----------------------------------------------------------- scene build
def ping() -> dict[str, Any]:
    return {"blender": bpy.app.version_string}


def _add_material(name: str, color: tuple[float, float, float]) -> Any:
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1.0)
    return m


def _dress_box(mesh, part: str, spec: dict[str, Any], atlas: str) -> None:
    """UVs for a part box's six faces on its appearance atlas (appearance.face_uv)."""
    from animation_mcp.appearance import face_uv

    names = ("-X", "+X", "-Y", "+Y", "+Z", "-Z")  # the box faces in creation order
    uv = mesh.uv_layers.new(name="avatar")
    size = tuple(spec["size"])
    for poly, name in zip(mesh.polygons, names):
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            uv.data[li].uv = face_uv(name, (co.x, co.z, -co.y), size)


def _atlas_material(part: str, atlas: str):
    m = bpy.data.materials.new("avatar_" + part)
    m.use_nodes = True
    nodes = m.node_tree.nodes
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(atlas)
    tex.interpolation = "Closest"  # crisp pixel art, as Roblox shows classic clothing
    bsdf = nodes.get("Principled BSDF")
    if bsdf is not None:
        m.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nodes.active = tex
    return m


def new_scene(rig_profile: dict[str, Any], fps: int) -> dict[str, Any]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = fps
    G.clear()
    G["rig"] = rig_profile
    G["fps"] = fps

    # armature
    arm_data = bpy.data.armatures.new("AnimMCP_RigData")
    arm = bpy.data.objects.new("AnimMCP_Rig", arm_data)
    bpy.context.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")

    joints = rig_profile["joints"]
    children: dict[str, list[str]] = {j: [] for j in joints}
    order: list[str] = []
    for j, info in joints.items():
        if info.get("parent"):
            children[info["parent"]].append(j)
    stack = [j for j, i in joints.items() if not i.get("parent")]
    while stack:
        j = stack.pop(0)
        order.append(j)
        stack = children[j] + stack
    G["order"] = order
    G["children"] = children

    eb = arm_data.edit_bones
    for j in order:
        info = joints[j]
        b = eb.new(j)
        head = to_bl_v(info["pivot"])
        b.head = head
        if info.get("leaf_tail"):
            b.tail = head + to_bl_v(info["leaf_tail"])
        elif children[j]:
            b.tail = to_bl_v(joints[children[j][0]]["pivot"])
        else:
            b.tail = head + Vector((0, 0, -0.4))
        if (b.tail - b.head).length < 1e-4:
            b.tail = head + Vector((0, 0, 0.3))
        # deterministic roll: bone local X == character X (the anatomical hinge
        # axis), so IK axis locks/limits below mean what the rig profile means
        bone_dir = (b.tail - b.head).normalized()
        z_hint = Vector((1, 0, 0)).cross(bone_dir)
        if z_hint.length > 1e-4:
            b.align_roll(z_hint.normalized())
        if info.get("parent"):
            b.parent = eb[info["parent"]]
            b.use_connect = False
    bpy.ops.object.mode_set(mode="POSE")
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
    # hinge joints: lock IK twist/sideways and limit flexion so Blender's IK
    # bends elbows/knees anatomically (matches the analytic solver's hinge_sign)
    for cname, c in rig_profile.get("chains", {}).items():
        hinge = c.get("hinge", 0)
        if not hinge or len(c["joints"]) < 2:
            continue
        pb = arm.pose.bones[c["joints"][1]]
        pb.lock_ik_y = True
        pb.lock_ik_z = True
        pb.use_ik_limit_x = True
        if hinge > 0:
            pb.ik_min_x, pb.ik_max_x = -0.05, 2.70  # elbow: 0..~155 deg
        else:
            pb.ik_min_x, pb.ik_max_x = -2.70, 0.05  # knee: ~-155..0 deg
    bpy.ops.object.mode_set(mode="OBJECT")

    # rest rotation cache for key application
    rest_rot: dict[str, Quaternion] = {}
    rel_rot: dict[str, Quaternion] = {}
    for j in order:
        bone = arm_data.bones[j]
        rest_rot[j] = bone.matrix_local.to_quaternion()
        par = joints[j].get("parent")
        rel_rot[j] = (rest_rot[par].inverted() @ rest_rot[j]) if par else rest_rot[j]
    G["arm"] = arm
    G["rest_rot"] = rest_rot
    G["rel_rot"] = rel_rot

    # Reuse an externally sourced skin when the rig was measured from an asset.
    # Primitive bodies remain compatibility fixtures for native Roblox part rigs.
    if rig_profile.get("mesh_source"):
        from motion_assets import attach_source_meshes
        G["source_meshes"] = attach_source_meshes(rig_profile["mesh_source"], arm, joints)
    # body boxes for silhouette renders
    mat_c = _add_material("animmcp_center", (0.75, 0.75, 0.78))
    mat_l = _add_material("animmcp_left", (0.35, 0.55, 0.95))
    mat_r = _add_material("animmcp_right", (0.95, 0.45, 0.35))
    for part, spec in ({} if rig_profile.get("mesh_source") else rig_profile.get("parts", {})).items():
        if part not in joints:
            continue
        mesh = bpy.data.meshes.new(part + "_mesh")
        sx, sy, sz = spec["size"]
        bx, by, bz = sx, sz, sy  # rbx size -> blender (x, z, y)
        verts = [
            (x * bx / 2, y * by / 2, z * bz / 2) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)
        ]
        faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 2, 6, 4), (1, 5, 7, 3), (0, 4, 5, 1), (2, 3, 7, 6)]
        mesh.from_pydata(verts, [], faces)
        obj = bpy.data.objects.new(part + "_box", mesh)
        bpy.context.collection.objects.link(obj)
        obj.parent = arm
        obj.parent_type = "BONE"
        obj.parent_bone = part
        part_rest=spec.get('rest_cframe')
        rest_q=K.quat_from_mat([part_rest[3:6],part_rest[6:9],part_rest[9:12]]) if part_rest else K.IDENTITY
        obj.matrix_world = Matrix.Translation(to_bl_v(spec["center"])) @ to_bl_q(rest_q).to_matrix().to_4x4()
        look = rig_profile.get("appearance") or {}
        atlas = (look.get("atlases") or {}).get(part)
        colour = (look.get("body_colors") or {}).get(part)
        if atlas and os.path.isfile(atlas):
            _dress_box(mesh, part, spec, atlas)
            obj.data.materials.append(_atlas_material(part, atlas))
        elif isinstance(colour, (list, tuple)) and len(colour) == 3:
            scale = 255.0 if max(colour) > 1.0 else 1.0
            obj.data.materials.append(_add_material("avatar_" + part, tuple(c / scale for c in colour)))
        else:
            obj.data.materials.append(mat_r if "Right" in part else mat_l if "Left" in part else mat_c)

    # floor, light, camera
    floor_mesh = bpy.data.meshes.new("floor")
    s = 100
    ground_y=rig_profile.get("ground_y",0)
    floor_mesh.from_pydata([(-s, -s, ground_y), (s, -s, ground_y), (s, s, ground_y), (-s, s, ground_y)], [], [(0, 1, 2, 3)])
    floor = bpy.data.objects.new("Floor", floor_mesh)
    bpy.context.collection.objects.link(floor)
    floor.data.materials.append(_add_material("animmcp_floor", (0.18, 0.18, 0.2)))

    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    bpy.context.collection.objects.link(sun)
    sun.rotation_euler = Euler((math.radians(50), math.radians(15), math.radians(30)))

    aim = bpy.data.objects.new("CamAim", None)
    bpy.context.collection.objects.link(aim)
    aim.location = to_bl_v((0, 2.7, 0))
    cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    bpy.context.collection.objects.link(cam)
    cam.location = to_bl_v((5.5, 4.2, -7.5))
    tr = cam.constraints.new("TRACK_TO")
    tr.target = aim
    scene.camera = cam

    scene.render.engine = "BLENDER_WORKBENCH"
    dressed = bool((rig_profile.get("appearance") or {}).get("atlases"))  # textures; body colours alone are materials
    # The avatar's own look (body colours, shirt, pants, face) when it was given; else role colours.
    scene.display.shading.color_type = "TEXTURE" if dressed else "MATERIAL"
    scene.display.shading.light = "STUDIO"
    scene.render.resolution_x = 600
    scene.render.resolution_y = 520
    return {"rig": rig_profile["name"], "bones": len(order)}


# ----------------------------------------------------------- solve
def _fcurves(obj) -> list:
    """Version-portable fcurve access. Blender <=4.x: Action.fcurves.
    Blender 4.4+/5.x slotted actions: the channelbag for this object's slot."""
    ad = obj.animation_data
    if ad is None or ad.action is None:
        return []
    act = ad.action
    if hasattr(act, "fcurves"):
        return act.fcurves
    slot = ad.action_slot
    for layer in act.layers:
        for strip in layer.strips:
            cb = strip.channelbag(slot)
            if cb is not None:
                return cb.fcurves
    return []


def solve(program: dict[str, Any]) -> dict[str, Any]:
    prog = Program.from_dict(program)
    if prog.pose_layers or prog.constraints or prog.world_plants or prog.context or prog.sheet:
        # Direct job callers receive the same layer/contact order as the public
        # engine. Generic object constraints (including aim) have no equivalent
        # in the native legacy IK path below; never silently ignore them.
        from animation_mcp.engine_fallback import FallbackEngine
        from animation_mcp.schemas import FKKey
        solver=FallbackEngine();solver.new_scene(G['rig'],prog.fps);solver.solve(prog)
        solved=solver.bake();root=G['rig']['root_joint']
        prog.fk_keys=[FKKey(joint=j,frame=f,quat=solved.local_quats[j][f],
            pos=solved.root_pos[f] if j==root else solved.local_pos[j][f] if j in solved.local_pos else None,ease='linear',overshoot=0)
            for j in solved.joints for f in range(solved.frames)]
        prog.pose_layers=[];prog.constraints=[];prog.ik_tasks=[];prog.locks=[]
        prog.world_plants=[];prog.context={};prog.polish={};prog.sheet={}
    G["program"] = prog
    arm = G["arm"]
    rest_rot = G["rest_rot"]
    scene = bpy.context.scene
    scene.frame_start = 0
    scene.frame_end = prog.frames - 1

    # wipe previous animation + helper empties
    arm.animation_data_clear()
    for pb in arm.pose.bones:
        pb.rotation_quaternion = Quaternion()
        pb.location = Vector()
        for c in list(pb.constraints):
            pb.constraints.remove(c)
    for o in [o for o in bpy.data.objects if o.name.startswith("animmcp_helper_")]:
        bpy.data.objects.remove(o, do_unlink=True)

    eases: dict[tuple[str, int], tuple[str, float]] = {}
    root_j = G["rig"]["root_joint"]

    # ---- FK keys.
    # Character-space local rotation A relates to Blender's pose basis by
    # conjugation with the bone's rest orientation: basis = L_b^-1 @ A @ L_b
    # (Blender pose matrices include each bone's rest orientation; character
    # joints are axis-aligned at rest). Keys are applied per joint in frame
    # order so quaternion sign continuity can be enforced - Blender lerps raw
    # components and would take the long way around on a double-cover flip.
    by_joint: dict[str, list] = {}
    for k in prog.fk_keys:
        by_joint.setdefault(k.joint, []).append(k)
    for j, ks in by_joint.items():
        pb = arm.pose.bones.get(j)
        if pb is None:
            continue
        ks.sort(key=lambda k: k.frame)
        L = rest_rot[j]
        L_inv = L.inverted()
        prev = None
        for k in ks:
            if k.quat is not None:
                basis = L_inv @ to_bl_q(k.quat) @ L
                if prev is not None and prev.dot(basis) < 0:
                    basis = -basis
                prev = basis.copy()
                pb.rotation_quaternion = basis
                pb.keyframe_insert("rotation_quaternion", frame=k.frame)
                eases[(j, k.frame)] = (k.ease, k.overshoot)
            if k.pos is not None:  # the root's offset, or how far a limb has slid in its socket
                pb.location = L_inv @ to_bl_v(k.pos)
                pb.keyframe_insert("location", frame=k.frame)
                eases.setdefault((j, k.frame), (k.ease, k.overshoot))

    # apply easing to segments (Blender easing lives on the segment-START key)
    for fc in _fcurves(arm):
        if not fc.data_path.startswith('pose.bones["'):
            continue
        joint = fc.data_path.split('"')[1]
        pts = sorted(fc.keyframe_points, key=lambda p: p.co.x)
        for p0, p1 in zip(pts, pts[1:]):
            ease, osh = eases.get((joint, int(round(p1.co.x))), ("cubic_in_out", 0.2))
            interp, edir = E.BLENDER_MAP.get(ease, ("BEZIER", "EASE_IN_OUT"))
            p0.interpolation = interp
            p0.easing = edir
            if interp == "BACK":
                p0.back = 1.70158 * max(0.05, osh) / 0.10
        if pts:
            pts[-1].interpolation = "LINEAR"

    # ---- helper for chain data
    rig = G["rig"]

    def chain_info(cname: str):
        c = rig["chains"][cname]
        return c["joints"][0], c["joints"][1], c["effector"]

    def effector_head_world(frame: int, joint: str) -> tuple[float, float, float]:
        scene.frame_set(frame)
        dg = bpy.context.evaluated_depsgraph_get()
        pb = arm.evaluated_get(dg).pose.bones[joint]
        return from_bl_v(pb.matrix.translation)

    def step_influence(
        con, pb_owner, start: int, hold_until: int, ramp_out_to: Optional[int] = None
    ) -> None:
        path = pb_owner.path_from_id() + f'.constraints["{con.name}"].influence'
        keys = [(start - 1, 0.0), (start, 1.0), (hold_until, 1.0)]
        if ramp_out_to is not None and ramp_out_to > hold_until:
            keys.append((ramp_out_to, 0.0))  # smooth IK->FK handoff
        else:
            keys.append((hold_until + 1, 0.0))
        for fr, val in keys:
            con.influence = val
            arm.keyframe_insert(path, frame=max(0, fr))
        fc = next((f for f in _fcurves(arm) if f.data_path == path), None)
        if fc:
            pts = sorted(fc.keyframe_points, key=lambda p: p.co.x)
            for p in pts:
                p.interpolation = (
                    "LINEAR" if (ramp_out_to and int(p.co.x) == hold_until) else "CONSTANT"
                )

    # rotation-key map per joint for "hold until pose changes" logic
    rot_keys: dict[str, list] = {}
    for k in prog.fk_keys:
        if k.quat is not None:
            rot_keys.setdefault(k.joint, []).append((k.frame, tuple(k.quat)))
    for j in rot_keys:
        rot_keys[j].sort()

    def effective_end(cname: str, end: int) -> tuple[int, int]:
        """(blend_start, eff_end): IK holds full influence through same-pose
        hold keys after `end`, then ramps to zero by the next differing key."""
        upper = rig["chains"][cname]["joints"][0]
        keys = rot_keys.get(upper, [])
        kend = next((q for f, q in reversed(keys) if f <= end), None)
        if kend is None:
            return end, end
        blend_start = end
        for f, q in keys:
            if f <= end:
                continue
            if K.q_angle_deg(q, kend) > 3.0:
                return blend_start, f
            blend_start = f
        return blend_start, prog.frames - 1

    # ---- IK tasks: animated target empty + IK constraint (chain of 2)
    helper_i = 0
    for task in prog.ik_tasks:
        upper, lower, effector = chain_info(task.chain)
        start_pos = effector_head_world(task.start, effector)
        helper_i += 1
        emp = bpy.data.objects.new(f"animmcp_helper_ik{helper_i}", None)
        bpy.context.collection.objects.link(emp)
        fn = E.get(task.ease, task.overshoot)
        blend_start, e_end = effective_end(task.chain, task.end)
        for f in range(task.start, min(e_end, prog.frames - 1) + 1):
            tt = min(1.0, (f - task.start) / max(1, task.end - task.start))
            v = min(1.25, fn(tt)) if f <= task.end else 1.0
            p = K.arc_point(start_pos, task.target, task.shape, task.bow, v)
            emp.location = to_bl_v(p)
            emp.keyframe_insert("location", frame=f)
        if task.keep_orientation:
            # hold the effector's pre-IK (FK) world orientation: sample it per
            # frame BEFORE this task's constraint exists, then copy it back
            helper_i += 1
            emp_r = bpy.data.objects.new(f"animmcp_helper_ikrot{helper_i}", None)
            bpy.context.collection.objects.link(emp_r)
            emp_r.rotation_mode = "QUATERNION"
            prev_q = None
            for f in range(task.start, min(e_end, prog.frames - 1) + 1):
                scene.frame_set(f)
                dg = bpy.context.evaluated_depsgraph_get()
                q = arm.evaluated_get(dg).pose.bones[effector].matrix.to_quaternion()
                if prev_q is not None and prev_q.dot(q) < 0:
                    q = -q
                prev_q = q.copy()
                emp_r.rotation_quaternion = q
                emp_r.keyframe_insert("rotation_quaternion", frame=f)
            pb_eff = arm.pose.bones[effector]
            con_r = pb_eff.constraints.new("COPY_ROTATION")
            con_r.target = emp_r
            step_influence(
                con_r,
                pb_eff,
                task.start,
                min(blend_start, prog.frames - 1),
                ramp_out_to=min(e_end, prog.frames - 1),
            )
        pb_lower = arm.pose.bones[lower]
        con = pb_lower.constraints.new("IK")
        con.target = emp
        con.chain_count = 2
        con.use_tail = True
        step_influence(
            con,
            pb_lower,
            task.start,
            min(blend_start, prog.frames - 1),
            ramp_out_to=min(e_end, prog.frames - 1),
        )

    # ---- foot locks: static target + yaw-flattened foot
    for lock in prog.locks:
        upper, lower, foot = chain_info(lock.chain)
        anchor = effector_head_world(lock.start, foot)
        scene.frame_set(lock.start)
        dg = bpy.context.evaluated_depsgraph_get()
        foot_q = arm.evaluated_get(dg).pose.bones[foot].matrix.to_quaternion()
        fwd = from_bl_v(foot_q @ Vector((0, 1, 0)))  # foot bone Y points along leaf_tail (forward)
        yaw = math.atan2(-fwd[0], -fwd[2])

        helper_i += 1
        emp = bpy.data.objects.new(f"animmcp_helper_lock{helper_i}", None)
        bpy.context.collection.objects.link(emp)
        end = min(lock.end, prog.frames - 1)
        # animate the target: keep XZ planted; if the hip rises out of reach,
        # lift the heel vertically instead of letting IK clamp drag the foot
        c = rig["chains"][lock.chain]
        max_r = (c["lengths"][0] + c["lengths"][1]) * 0.999
        for f in range(lock.start, end + 1):
            hip = effector_head_world(f, upper)
            target = anchor
            if math.dist(hip, anchor) > max_r:
                dxz = math.hypot(anchor[0] - hip[0], anchor[2] - hip[2])
                if dxz < max_r * 0.98:
                    target = (anchor[0], hip[1] - math.sqrt(max_r * max_r - dxz * dxz), anchor[2])
            emp.location = to_bl_v(target)
            emp.keyframe_insert("location", frame=f)
        pb_lower = arm.pose.bones[lower]
        con = pb_lower.constraints.new("IK")
        con.target = emp
        con.chain_count = 2
        con.use_tail = True
        step_influence(con, pb_lower, lock.start, end)

        # flatten the foot: copy a yaw-only world rotation
        helper_i += 1
        emp_r = bpy.data.objects.new(f"animmcp_helper_lockrot{helper_i}", None)
        bpy.context.collection.objects.link(emp_r)
        # rbx yaw about +Y == blender yaw about +Z; foot bone Y maps to forward at rest
        rest_q = G["rest_rot"][foot]
        emp_r.rotation_mode = "QUATERNION"
        emp_r.rotation_quaternion = Quaternion((0, 0, 1), yaw) @ rest_q
        pb_foot = arm.pose.bones[foot]
        con_r = pb_foot.constraints.new("COPY_ROTATION")
        con_r.target = emp_r
        step_influence(con_r, pb_foot, lock.start, end)

    return {
        "engine": "blender",
        "frames": prog.frames,
        "fk_keys": len(prog.fk_keys),
        "ik_tasks": len(prog.ik_tasks),
        "locks": len(prog.locks),
    }


# ----------------------------------------------------------- bake (sample)
def bake() -> dict[str, Any]:
    prog: Program = G["program"]
    arm = G["arm"]
    rig = G["rig"]
    scene = bpy.context.scene
    order: list[str] = G["order"]
    joints_info = rig["joints"]
    root_j = rig["root_joint"]
    rest_head = {j: to_bl_v(joints_info[j]["pivot"]) for j in order}
    from animation_mcp.library import RigProfile
    landmarks = RigProfile.load(rig).landmarks()

    local_quats: dict[str, list] = {j: [] for j in order}
    root_pos: list = []
    world_pos: dict[str, list] = {j: [] for j in order}
    for t in landmarks:
        world_pos[t] = []

    rest_rot = G["rest_rot"]
    F = prog.frames
    for f in range(F):
        scene.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        pose = arm.evaluated_get(dg).pose
        wq: dict[str, Quaternion] = {}
        for j in order:
            pb = pose.bones[j]
            M = pb.matrix
            q = M.to_quaternion()
            wq[j] = q
            par = joints_info[j].get("parent")
            # character local = strip rest orientations from the pose chain:
            # A = L_p @ Wp^-1 @ Wb @ L_b^-1   (root: A = W @ L^-1)
            if par:
                A = rest_rot[par] @ wq[par].inverted() @ q @ rest_rot[j].inverted()
            else:
                A = q @ rest_rot[j].inverted()
            local_quats[j].append([round(c, 6) for c in from_bl_q(A.normalized())])
            world_pos[j].append([round(c, 5) for c in from_bl_v(M.translation)])
            if j == root_j:
                root_pos.append([round(c, 5) for c in from_bl_v(M.translation - rest_head[j])])
        for tname, point in landmarks.items():
            j = point["joint"]
            pb = pose.bones[j]
            deformation = pb.matrix.to_quaternion() @ rest_rot[j].inverted()
            tail = pb.matrix.translation + deformation @ to_bl_v(point["offset"])
            world_pos[tname].append([round(c, 5) for c in from_bl_v(tail)])

    return {
        "fps": G["fps"],
        "frames": F,
        "joints": order,
        "local_quats": local_quats,
        "root_pos": root_pos,
        "world_pos": world_pos,
        "engine": "blender",
    }


# ----------------------------------------------------------- preview / export
def measure_surface_ground(subsamples: int = 2) -> dict[str, Any]:
    """Measure actual evaluated skin vertices, including inter-frame samples."""
    if type(subsamples) is not int or not 1 <= subsamples <= 8:
        raise ValueError('subsamples must be 1..8')
    prog = G['program']
    scene = bpy.context.scene
    names = G.get('source_meshes') or []
    if not names:
        raise ValueError('Surface measurement needs a sourced skin; use part bounds for native fixtures')
    meshes = [bpy.data.objects[n] for n in names]
    if ((prog.frames-1)*subsamples+1) * sum(len(obj.data.vertices) for obj in meshes) > 40000000:
        raise ValueError('Ground measurement exceeds 40000000 evaluated vertex timestamps; split into shots or reduce subsamples')
    previous_frame, previous_subframe = scene.frame_current, scene.frame_subframe
    samples = []
    try:
        for k in range((prog.frames-1)*subsamples+1):
            frame = k/subsamples
            scene.frame_set(math.floor(frame), subframe=frame%1)
            deps = bpy.context.evaluated_depsgraph_get()
            minimum, point, vertex_count = float('inf'), None, 0
            for mesh in meshes:
                evaluated = mesh.evaluated_get(deps)
                data = evaluated.to_mesh()
                try:
                    vertex_count += len(data.vertices)
                    for v in data.vertices:
                        p = evaluated.matrix_world @ v.co
                        if p.z < minimum:
                            minimum, point = p.z, dict(mesh=mesh.name, vertex=v.index,
                                                      position=list(from_bl_v(p)))
                finally:
                    evaluated.to_mesh_clear()
            if not math.isfinite(minimum):
                raise ValueError('The source skin has no evaluated vertices')
            samples.append(dict(frame=frame, minimum_y=minimum, lowest_point=point))
        return dict(frames=prog.frames, fps=prog.fps, subsamples=subsamples,
                    samples=samples, vertex_count=vertex_count, meshes=names,
                    ground_y=G['rig'].get('ground_y', 0.))
    finally:
        scene.frame_set(previous_frame, subframe=previous_subframe)


def preview(
    out_dir: str, mode: str = "frames", every_n: int = 0, size: int = 600
) -> dict[str, Any]:
    prog: Program = G["program"]
    scene = bpy.context.scene
    os.makedirs(out_dir, exist_ok=True)
    F = prog.frames
    files: dict[str, Any] = {}
    scene.render.resolution_x = size
    scene.render.resolution_y = int(size * 0.85)
    # Fit one stable camera to the whole animated body; fixed R15 coordinates
    # cropped prone, flying, large boss and translated/custom-origin rigs.
    subjects=[o for o in scene.objects if o.type=="MESH" and o.name!="Floor"]
    bounds=[]
    for f in range(F):
        scene.frame_set(f)
        dg=bpy.context.evaluated_depsgraph_get()
        for obj in subjects:
            evaluated=obj.evaluated_get(dg)
            bounds.extend(evaluated.matrix_world @ Vector(p) for p in evaluated.bound_box)
    if bounds:
        low=Vector([min(p[i] for p in bounds) for i in range(3)])
        high=Vector([max(p[i] for p in bounds) for i in range(3)])
        center=(low+high)/2
        extent=max((high-low).length,1)
        scene.camera.data.type="ORTHO"
        scene.camera.data.ortho_scale=extent*1.35
        bpy.data.objects["CamAim"].location=center
        scene.camera.location=center+Vector((1,1,.20)).normalized()*extent*2

    if mode in ("frames", "both"):
        step = every_n or max(1, F // 12)
        targets = list(range(0, F, step))
        if (F - 1) not in targets:
            targets.append(F - 1)
        scene.render.image_settings.file_format = "PNG"
        rendered = []
        for f in targets:
            scene.frame_set(f)
            scene.render.filepath = os.path.join(out_dir, f"frame_{f:04d}.png")
            bpy.ops.render.render(write_still=True)
            rendered.append(scene.render.filepath)
        files["frames"] = rendered

    if mode in ("mp4", "both"):
        from scene_workbench import render_views

        rendered = render_views(
            os.path.join(out_dir, "playback"),
            subjects=[o.name for o in scene.objects if o.type == "MESH" and o.name != "Floor"],
            frames=list(range(F)),
            views=["three_quarter"],
            size=size,
            video=True,
            fps=prog.fps,
            forward_axis="positive_y",
            environment_subjects=["Floor"],
            camera_elevation=.20,
        )
        files["mp4"] = rendered["videos"][0]
    return files


def export_fbx(path: str) -> dict[str, Any]:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for o in bpy.data.objects:
        o.select_set(o.type in ("ARMATURE", "MESH") and not o.name.startswith("Floor"))
    bpy.context.view_layer.objects.active = G["arm"]
    bpy.ops.export_scene.fbx(
        filepath=path,
        use_selection=True,
        object_types={"ARMATURE", "MESH"},
        add_leaf_bones=False,
        bake_anim=True,
        bake_anim_use_nla_strips=False,
        bake_anim_use_all_actions=False,
        bake_anim_simplify_factor=0.0,
    )
    return {"fbx": path}


def save_blend(path: str) -> dict[str, Any]:
    bpy.ops.wm.save_as_mainfile(filepath=path)
    return {"blend": path}
