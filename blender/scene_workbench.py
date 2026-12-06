"""Reusable scene animation and assembly observation helpers, executed in Blender."""

from __future__ import annotations
import math
import os
import shutil
import subprocess
from pathlib import Path
import bpy
from mathutils import Vector


def inspect_scene():
    objects = []
    for obj in bpy.context.scene.objects:
        row = dict(
            name=obj.name,
            type=obj.type,
            parent=obj.parent.name if obj.parent else None,
            dimensions=list(obj.dimensions),
            matrix_world=[list(r) for r in obj.matrix_world],
            rotation_mode=obj.rotation_mode,
            modifiers=[dict(name=m.name, type=m.type) for m in obj.modifiers],
            constraints=[
                dict(name=c.name, type=c.type, influence=c.influence) for c in obj.constraints
            ],
        )
        if obj.type == "ARMATURE":
            row["bones"] = [
                dict(
                    name=b.name,
                    parent=b.parent.name if b.parent else None,
                    head=list(b.head_local),
                    tail=list(b.tail_local),
                    matrix_local=[list(r) for r in b.matrix_local],
                )
                for b in obj.data.bones
            ]
        shape = getattr(obj.data, "shape_keys", None)
        if shape:
            row["shape_keys"] = [
                dict(name=k.name, value=k.value, min=k.slider_min, max=k.slider_max)
                for k in shape.key_blocks
            ]
        if obj.animation_data:
            row["animation"] = dict(
                action=obj.animation_data.action.name if obj.animation_data.action else None,
                nla_tracks=[t.name for t in obj.animation_data.nla_tracks],
                drivers=len(obj.animation_data.drivers),
            )
        objects.append(row)
    scene = bpy.context.scene
    return dict(
        blender_version=bpy.app.version_string,
        fps=scene.render.fps / scene.render.fps_base,
        frames=[scene.frame_start, scene.frame_end],
        units=scene.unit_settings.system,
        unit_scale=scene.unit_settings.scale_length,
        objects=objects,
        actions=[dict(name=a.name, frames=list(a.frame_range)) for a in bpy.data.actions],
    )


def animate_tracks(tracks, fps=30, frame_start=0, frame_end=60):
    if type(fps) is not int or not 1 <= fps <= 240 or frame_start > frame_end:
        raise ValueError("Invalid fps or frame range")
    prepared = []
    for track in tracks:
        obj = bpy.data.objects.get(track["object"])
        if obj is None:
            raise ValueError(f"Missing object {track['object']}")
        if track.get("bone"):
            host = obj.pose.bones.get(track["bone"]) if obj.pose else None
        elif track.get("shape_key"):
            shape = getattr(obj.data, "shape_keys", None)
            host = shape.key_blocks.get(track["shape_key"]) if shape else None
        else:
            host = obj
        if host is None:
            raise ValueError("Bone or shape key does not exist")
        path = track["data_path"]
        owner_path, sep, attr = path.rpartition(".")
        owner = host.path_resolve(owner_path) if sep else host
        attr = attr if sep else path
        if not hasattr(owner, attr):
            raise ValueError(f"Unknown animatable property {path}")
        for key in track["keys"]:
            frame, value = key["frame"], key["value"]
            if (
                not isinstance(frame, (int, float))
                or not math.isfinite(frame)
                or not frame_start <= frame <= frame_end
            ):
                raise ValueError("Key is outside the frame range")
            values = value if isinstance(value, list) else [value]
            if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
                raise ValueError("Key values must be finite numbers")
            if key.get("interpolation", "BEZIER") not in ("CONSTANT", "LINEAR", "BEZIER"):
                raise ValueError("Interpolation must be CONSTANT, LINEAR or BEZIER")
        prepared.append((host, owner, attr, track))
    count = 0
    for host, owner, attr, track in prepared:
        if attr == "rotation_quaternion":
            owner.rotation_mode = "QUATERNION"
        elif attr == "rotation_euler":
            owner.rotation_mode = track.get("rotation_mode", "XYZ")
        for key in track["keys"]:
            setattr(owner, attr, key["value"])
            owner.keyframe_insert(data_path=attr, frame=key["frame"])
            animation = owner.id_data.animation_data
            action = animation.action if animation else None
            curves = []
            if action:
                if hasattr(action, "fcurves"):
                    curves = list(action.fcurves)
                else:
                    for layer in action.layers:
                        for strip in layer.strips:
                            for bag in getattr(strip, "channelbags", []):
                                curves.extend(bag.fcurves)
            full_path = owner.path_from_id(attr)
            for curve in curves:
                if curve.data_path == full_path:
                    for point in curve.keyframe_points:
                        if abs(point.co.x - key["frame"]) < 1e-5:
                            point.interpolation = key.get("interpolation", "BEZIER")
                            if point.interpolation == "BEZIER":
                                point.handle_left_type = point.handle_right_type = "AUTO_CLAMPED"
            count += 1
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = fps, 1.0
    scene.frame_start, scene.frame_end = frame_start, frame_end
    scene.frame_set(frame_start)
    return dict(
        keyed_values=count,
        tracks=len(tracks),
        frames=[frame_start, frame_end],
        fps=fps,
        scene=inspect_scene(),
    )


def render_views(
    output_dir,
    subjects=None,
    collection=None,
    frames=None,
    views=None,
    size=512,
    mode="material",
    video=False,
    fps=None,
    forward_axis="negative_y",
    environment_subjects=None,
    camera_elevation=0.65,
    framing="static",
):
    """Assembly views over explicit frames. Coordinates are Blender (+Z up).
    Includes fitted equipment if passed with its avatar. Never removes meshes.
    mode: material/silhouette/wireframe; video renders every specified frame,
    then uses ffmpeg. These are offline animation samples, not runtime telemetry.
    """
    scene = bpy.context.scene
    if size < 64 or size > 2048 or mode not in ("material", "silhouette", "wireframe"):
        raise ValueError("size 64..2048; mode material/silhouette/wireframe")
    if not math.isfinite(camera_elevation) or not -2 <= camera_elevation <= 2:
        raise ValueError("camera_elevation must be between -2 and 2")
    if framing not in ('static', 'follow'):
        raise ValueError('framing must be static or follow')
    environment = [bpy.data.objects[n] for n in (environment_subjects or [])]
    selected = (
        [bpy.data.objects[n] for n in subjects]
        if subjects
        else list(bpy.data.collections[collection].all_objects)
        if collection
        else [o for o in scene.objects if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT")]
    )
    meshes = [o for o in selected if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT")]
    if not meshes:
        raise ValueError("No renderable subjects; include fitted meshes with the rig")
    frames = list(frames if frames is not None else [scene.frame_current])
    if not frames or any(type(f) is not int for f in frames):
        raise ValueError("Provide one or more integer frames")
    if video and any(b - a != 1 for a, b in zip(frames, frames[1:])):
        raise ValueError(
            "Video requires consecutive frames; sparse frames are contact-sheet evidence only"
        )
    if len(frames) > int(os.environ.get("ANIMMCP_MAX_RENDER_FRAMES", "1800")):
        raise ValueError("Render budget exceeded; split shots or set ANIMMCP_MAX_RENDER_FRAMES")
    directions = dict(
        front=(0, -1, 0),
        rear=(0, 1, 0),
        left=(-1, 0, 0),
        right=(1, 0, 0),
        top=(0, 0, 1),
        three_quarter=(1, -1, camera_elevation),
    )
    if forward_axis not in ("negative_y","positive_y"):
        raise ValueError("forward_axis must be negative_y or positive_y")
    if forward_axis=="positive_y":
        directions["front"],directions["rear"]=(0,1,0),(0,-1,0)
        directions["three_quarter"]=(1,1,camera_elevation)
    views = views or ["front", "rear", "right", "three_quarter"]
    if any(v not in directions for v in views):
        raise ValueError(f"Views must be in {list(directions)}")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    backup = dict(
        camera=scene.camera,
        frame=scene.frame_current,
        engine=scene.render.engine,
        x=scene.render.resolution_x,
        y=scene.render.resolution_y,
        percentage=scene.render.resolution_percentage,
        filepath=scene.render.filepath,
        format=scene.render.image_settings.file_format,
        color_mode=scene.render.image_settings.color_mode,
        transparent=scene.render.film_transparent,
        shading=scene.display.shading.color_type,
        light=scene.display.shading.light,
        show_shadows=scene.display.shading.show_shadows,
        show_cavity=scene.display.shading.show_cavity,
        single_color=tuple(scene.display.shading.single_color),
        background_type=scene.display.shading.background_type,
        background_color=tuple(scene.display.shading.background_color),
    )
    object_backup = [(o, o.hide_render, o.display_type) for o in scene.objects]
    camera_data = bpy.data.cameras.new("AnimMCP_ReviewCamera")
    camera = bpy.data.objects.new("AnimMCP_ReviewCamera", camera_data)
    scene.collection.objects.link(camera)
    files, video_files = {}, []
    wire_objects = []

    def clear_wire_objects():
        for obj, mesh in wire_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
        wire_objects.clear()

    try:
        bounds, frame_bounds = [], {}
        for frame in frames:
            scene.frame_set(frame)
            dg = bpy.context.evaluated_depsgraph_get()
            points = []
            for o in meshes:
                evaluated = o.evaluated_get(dg)
                points.extend(evaluated.matrix_world @ Vector(p) for p in evaluated.bound_box)
            bounds.extend(points)
            frame_bounds[frame] = (Vector([min(p[i] for p in points) for i in range(3)]),
                                   Vector([max(p[i] for p in points) for i in range(3)]))
        low = Vector([min(p[i] for p in bounds) for i in range(3)])
        high = Vector([max(p[i] for p in bounds) for i in range(3)])
        center = (low + high) / 2
        diameter = max((high - low).length, 0.01)
        if framing == 'follow':
            # A travelling walk should remain readable instead of shrinking to
            # fit its entire route. Keep one scale/orientation across all frames.
            diameter = max(.01, max((b-a).length for a,b in frame_bounds.values()))
        scene.camera = camera
        camera_data.type = "ORTHO"
        camera_data.ortho_scale = diameter * 1.1
        camera_data.clip_end = max(1000, diameter * 20)
        camera_data.clip_start = max(0.0001, diameter / 10000)
        scene.render.engine = "BLENDER_WORKBENCH"
        scene.render.resolution_x = scene.render.resolution_y = size
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGB"
        scene.render.film_transparent = False
        shading = scene.display.shading
        shading.color_type = "MATERIAL" if mode == "material" else "SINGLE"
        shading.single_color = (
            (0.003, 0.003, 0.003) if mode in ("silhouette", "wireframe") else (0.65, 0.65, 0.65)
        )
        shading.light = "STUDIO" if mode == "material" else "FLAT"
        shading.show_shadows = mode == "material"
        shading.show_cavity = mode == "material"
        shading.background_type = "VIEWPORT"
        shading.background_color = (0.8, 0.8, 0.8)
        for o, _, _ in object_backup:
            if o.type in ("MESH", "CURVE", "SURFACE", "META", "FONT"):
                o.hide_render = o not in meshes + environment or mode == "wireframe"
        for view in views:
            direction = Vector(directions[view]).normalized()
            camera.location = center + direction * diameter * 2
            camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()
            folder = out / view
            folder.mkdir(exist_ok=True)
            paths = []
            for index, frame in enumerate(frames):
                scene.frame_set(frame)
                if framing == 'follow':
                    a, b = frame_bounds[frame]
                    aim = (a+b)/2
                    camera.location = aim + direction * diameter * 2
                if mode == "wireframe":
                    clear_wire_objects()
                    dg = bpy.context.evaluated_depsgraph_get()
                    for subject in meshes:
                        evaluated = subject.evaluated_get(dg)
                        mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=dg)
                        proxy = bpy.data.objects.new("AnimMCP_WireReview", mesh)
                        wire_objects.append((proxy, mesh))
                        scene.collection.objects.link(proxy)
                        # Apply world scale to the disposable evaluated copy so all subjects
                        # have the same visible edge width, including animated equipment.
                        mesh.transform(evaluated.matrix_world)
                        wire = proxy.modifiers.new("ReviewEdges", "WIREFRAME")
                        wire.thickness = max(diameter * 2 / size, 0.00001)
                        wire.use_replace = True
                        wire.use_boundary = True
                scene.render.filepath = str(folder / f"frame_{index:06d}.png")
                bpy.ops.render.render(write_still=True)
                paths.append(scene.render.filepath)
            files[view] = paths
            if video:
                ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg:
                    raise RuntimeError("ffmpeg required for video; rendered PNGs remain available")
                movie = out / (view + ".mp4")
                proc = subprocess.run(
                    [
                        ffmpeg,
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-framerate",
                        str(fps or scene.render.fps / scene.render.fps_base),
                        "-i",
                        str(folder / "frame_%06d.png"),
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        "-vf",
                        "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                        "-movflags",
                        "+faststart",
                        str(movie),
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=120,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if proc.returncode:
                    raise RuntimeError(proc.stderr.decode(errors="replace")[-3000:])
                video_files.append(str(movie))
        return dict(
            evidence_kind="offline_render",
            forward_axis=forward_axis,
            frames=frames,
            views=files,
            videos=video_files,
            bounds=[list(low), list(high)],
            subjects=[o.name for o in meshes],
            mode=mode,
            framing=framing,
            camera_ortho_scale=camera_data.ortho_scale,
            tracking_centers={str(f):list((a+b)/2) for f,(a,b) in frame_bounds.items()} if framing=='follow' else {},
        )
    finally:
        clear_wire_objects()
        for o, hidden, display in object_backup:
            o.hide_render, o.display_type = hidden, display
        scene.camera = backup["camera"]
        scene.frame_set(backup["frame"])
        scene.render.engine = backup["engine"]
        scene.render.resolution_x, scene.render.resolution_y = backup["x"], backup["y"]
        scene.render.resolution_percentage = backup["percentage"]
        scene.render.filepath = backup["filepath"]
        scene.render.image_settings.file_format = backup["format"]
        scene.render.image_settings.color_mode = backup["color_mode"]
        scene.render.film_transparent = backup["transparent"]
        for key in (
            "light",
            "show_shadows",
            "show_cavity",
            "single_color",
            "background_type",
            "background_color",
        ):
            setattr(scene.display.shading, key, backup[key])
        scene.display.shading.color_type = backup["shading"]
        bpy.data.objects.remove(camera, do_unlink=True)
        bpy.data.cameras.remove(camera_data)
