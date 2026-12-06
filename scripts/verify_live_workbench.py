"""Exercise real MCP transport, Blender authoring/rendering and owned-job cancellation."""

from __future__ import annotations
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from datetime import timedelta
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "exports" / "workbench-validation"


def unpack(result):
    if result.isError:
        raise RuntimeError(str(result.content))
    texts = [c.text for c in result.content if hasattr(c, "text")]
    for text in texts:
        try:
            return json.loads(text)
        except ValueError:
            continue
    return texts


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "ANIMMCP_STATE_DIR": str(OUT / "state"),
        "ANIMMCP_EXPORT_DIR": str(OUT / "exports"),
        "ANIMMCP_JOB_DIR": str(OUT / "jobs"),
    }
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "animation_mcp.server"], env=env, cwd=str(ROOT)
    )
    checks = []
    async with stdio_client(params) as (read, write):
        async with ClientSession(
            read, write, read_timeout_seconds=timedelta(seconds=240)
        ) as client:
            await client.initialize()
            names = {t.name for t in (await client.list_tools()).tools}
            assert {
                "author_poses",
                "inspect_rig",
                "animate_blender_scene",
                "submit_blender_job",
                "render_asset_views",
            } <= names
            checks.append(dict(check="real_mcp_handshake", tools=len(names)))
            await client.read_resource("animmcp://docs/client-onboarding")
            await client.read_resource("animmcp://docs/scene-workbench")
            await client.read_resource("animmcp://library/poses")
            await client.read_resource("animmcp://rig/r15_blocky")

            async def call(name, args):
                return unpack(await client.call_tool(name, args))

            async def complete(job):
                deadline = time.monotonic() + 200
                while time.monotonic() < deadline:
                    state = await call("get_blender_job", {"job_id": job["job_id"]})
                    if state["status"] != "running":
                        return state
                    await asyncio.sleep(0.5)
                raise TimeoutError(job)

            session = await call("create_rig_session", {"engine": "blender", "fps": 30})
            assert session["engine"] == "blender" and session["backend"]
            checks.append(
                dict(
                    check="dynamic_blender_startup",
                    executable=session["executable"],
                    backend=session["backend"],
                )
            )
            sid = session["session_id"]
            await client.read_resource(f"animmcp://session/{sid}/rig")
            await call(
                "author_poses",
                dict(
                    session_id=sid,
                    expected_revision=0,
                    name="original_pose_probe",
                    poses=[
                        dict(time=0, joints={"Head": [0, 0, 0]}),
                        dict(time=0.2, joints={"Head": [0, 25, 0]}),
                    ],
                ),
            )
            samples = await call(
                "sample_motion", dict(format="json", session_id=sid, frames=[0, 6], joints=["Head"])
            )
            await client.read_resource(f"animmcp://session/{sid}/plan")
            assert abs(samples["samples"][-1]["joints"]["Head"]["euler_deg"][1] - 25) < 0.01
            preview = await client.call_tool(
                "render_preview", dict(session_id=sid, mode="both", every_n=3)
            )
            if preview.isError:
                raise RuntimeError(str(preview.content))
            assert any(c.type == "image" for c in preview.content)
            checks.append(dict(check="original_pose_native_blender_and_mp4", session_id=sid))
            fixture_code = """import math
from mathutils import Vector
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1, location=(0,0,0))
mesh=bpy.context.object;mesh.name='Mechanism'
mesh.shape_key_add(name='Basis')
shape=mesh.shape_key_add(name='Flex')
for vertex in shape.data:
    if vertex.co.z>0: vertex.co.x+=.35
arm_data=bpy.data.armatures.new('RigData');arm=bpy.data.objects.new('Rig',arm_data)
bpy.context.collection.objects.link(arm);bpy.context.view_layer.objects.active=arm
bpy.ops.object.mode_set(mode='EDIT')
a=arm_data.edit_bones.new('Link');a.head=(0,0,0);a.tail=(0,0,1)
b=arm_data.edit_bones.new('Tip');b.head=(0,0,1);b.tail=(.3,0,1.8);b.parent=a
bpy.ops.object.mode_set(mode='OBJECT')
result=inspect_scene()
"""
            fixture = await complete(
                await call(
                    "submit_blender_job",
                    dict(
                        code=fixture_code,
                        description="Synthetic mechanism test fixture",
                        operation="animation",
                    ),
                )
            )
            assert fixture["status"] == "complete", fixture
            source = str(Path(fixture["output_directory"]) / "result.blend")
            source_hash = hashlib.sha256(Path(source).read_bytes()).hexdigest()
            tracks = [
                dict(
                    object="Mechanism",
                    data_path="location",
                    keys=[
                        dict(frame=0, value=[0, 0, 0], interpolation="LINEAR"),
                        dict(frame=12, value=[1, 0, 0.5], interpolation="LINEAR"),
                    ],
                ),
                dict(
                    object="Mechanism",
                    shape_key="Flex",
                    data_path="value",
                    keys=[dict(frame=0, value=0), dict(frame=12, value=1)],
                ),
                dict(
                    object="Rig",
                    bone="Tip",
                    data_path="rotation_euler",
                    keys=[dict(frame=0, value=[0, 0, 0]), dict(frame=12, value=[0.4, 0.2, 0.1])],
                ),
            ]
            authored = await complete(
                await call(
                    "animate_blender_scene",
                    dict(blend_file=source, tracks=tracks, fps=24, frame_end=12),
                )
            )
            assert authored["status"] == "complete", authored
            assert hashlib.sha256(Path(source).read_bytes()).hexdigest() == source_hash
            destination = str(Path(authored["output_directory"]) / "result.blend")
            verify_code = """bpy.context.scene.frame_set(12)
obj=bpy.data.objects['Mechanism'];bone=bpy.data.objects['Rig'].pose.bones['Tip']
assert abs(obj.location.x-1)<1e-5
assert abs(obj.data.shape_keys.key_blocks['Flex'].value-1)<1e-5
assert abs(bone.rotation_euler.x-.4)<1e-5
before=bpy.context.scene.camera
before_objects=set(bpy.data.objects)
before_film=bpy.context.scene.render.film_transparent
before_mode=bpy.context.scene.render.image_settings.color_mode
result=render_views(output_dir/'views',subjects=['Mechanism'],frames=[0,6,12],views=['front','rear','right'],size=256)
result['playback']=render_views(output_dir/'playback',subjects=['Mechanism'],frames=list(range(13)),views=['three_quarter'],size=256,video=True)
result['inspection_modes']={mode:render_views(output_dir/mode,subjects=['Mechanism'],frames=[0],views=['three_quarter'],size=256,mode=mode) for mode in ['material','silhouette','wireframe']}
assert bpy.context.scene.camera==before
assert bpy.context.scene.frame_current==12
assert set(bpy.data.objects)==before_objects
assert bpy.context.scene.render.film_transparent==before_film
assert bpy.context.scene.render.image_settings.color_mode==before_mode
result['native_controls_verified']=True
"""
            rendered = await complete(
                await call(
                    "submit_blender_job",
                    dict(
                        blend_file=destination,
                        code=verify_code,
                        description="Verify native controls and render assembly playback",
                        operation="render",
                    ),
                )
            )
            assert rendered["status"] == "complete", rendered
            movie = Path(rendered["output_directory"]) / "playback" / "three_quarter.mp4"
            assert movie.is_file() and movie.stat().st_size > 1000
            from PIL import Image as PILImage

            counts = {}
            for mode in ["material", "silhouette", "wireframe"]:
                path = Path(rendered["output_directory"]) / mode / "three_quarter/frame_000000.png"
                with PILImage.open(path) as frame:
                    counts[mode] = sum(p < 80 for p in frame.convert("L").tobytes())
            assert counts["silhouette"] > 10000, counts
            assert 100 < counts["wireframe"] < counts["silhouette"] / 4, counts
            img = await client.call_tool(
                "read_blender_job_image",
                dict(job_id=rendered["job_id"], relative_path="views/rear/frame_000001.png"),
            )
            assert any(c.type == "image" for c in img.content)
            checks.append(
                dict(
                    check="native_object_bone_shape_key_animation",
                    source_preserved=True,
                    job=authored["job_id"],
                )
            )
            checks.append(
                dict(
                    check="assembly_views_playback_camera_restore",
                    job=rendered["job_id"],
                    video=str(movie),
                    inspection_modes=counts,
                )
            )
            cancellation = await call(
                "submit_blender_job",
                dict(
                    code="import time\ntime.sleep(60)\nresult={}",
                    description="Cancellation regression fixture",
                ),
            )
            await call("cancel_blender_job", dict(job_id=cancellation["job_id"]))
            cancelled = await complete(cancellation)
            assert cancelled["status"] == "cancelled", cancelled
            checks.append(dict(check="owned_job_cancelled", job=cancelled["job_id"]))
            timeout = await complete(
                await call(
                    "submit_blender_job",
                    dict(
                        code="import time\ntime.sleep(30)\nresult={}",
                        description="Timeout regression fixture",
                        timeout_seconds=5,
                    ),
                )
            )
            assert timeout["status"] == "timed_out", timeout
            checks.append(dict(check="owned_job_timeout", job=timeout["job_id"]))
            failure = await complete(
                await call(
                    "submit_blender_job",
                    dict(
                        code='raise ValueError("expected test failure")',
                        description="Failure evidence regression fixture",
                    ),
                )
            )
            assert failure["status"] == "failed" and "expected test failure" in failure["error"], (
                failure
            )
            checks.append(dict(check="job_failure_preserves_diagnostics", job=failure["job_id"]))
    report = dict(
        status="passed",
        checks=checks,
        evidence_scope="Functional fixtures and offline playback; not artistic or in-game acceptance",
    )
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
