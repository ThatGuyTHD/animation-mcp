"""Bounded asynchronous Blender work with editable source and durable receipts."""

from __future__ import annotations
import hashlib
import json
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from .engine_blender import find_blender, _repo_paths
from .sessions import atomic_json, digest

_active = {}
_guard = threading.RLock()


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def job_root():
    from .paths import workspace

    return Path(os.environ.get("ANIMMCP_JOB_DIR", str(workspace() / "exports" / ".jobs")))


def _path(job_id):
    if len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
        raise ValueError("Invalid job_id")
    return job_root() / job_id


def status(job_id):
    p = _path(job_id) / "job.json"
    if not p.is_file():
        raise ValueError("Unknown job")
    data = json.loads(p.read_text(encoding="utf-8"))
    if data["status"] == "running" and job_id not in _active:
        # A server restart cannot establish the ownership/status of a PID that
        # could have been reused. Preserve outputs and report uncertainty.
        data["status"] = "interrupted_unverified"
        data["note"] = (
            "Server restarted. Inspect the saved log/result; no process was killed by guessed PID."
        )
    return data


def submit(
    blend_file, code, description, timeout_seconds=240, operation="animation", reference_bundle=None
):
    if not code.strip() or not description.strip():
        raise ValueError("Provide original bpy code and a description")
    if not 5 <= timeout_seconds <= 3600:
        raise ValueError("timeout_seconds must be 5..3600")
    source = Path(blend_file).resolve() if blend_file else None
    if source and (not source.is_file() or source.suffix.lower() != ".blend"):
        raise ValueError("blend_file must be an existing .blend")
    if operation not in ("animation", "modeling", "inspection", "render", "simulation"):
        raise ValueError("Unknown operation")
    refs = None
    if reference_bundle:
        refs = json.loads(Path(reference_bundle).read_text(encoding="utf-8"))
    if operation == "modeling" and (not refs or not refs.get("images") or not refs.get("review")):
        raise ValueError(
            "Modeling begins with searched, gathered and inspected reference images. Use Blender search_modeling_references, gather_reference_images and review_reference_images first."
        )
    if refs:
        if refs.get("schema") != "modeling-references/1":
            raise ValueError("Unsupported reference bundle schema")
        for ref in refs.get("images", []):
            if file_hash(ref["path"]) != ref["sha256"]:
                raise ValueError("Reference changed after inspection; gather and inspect again")
    blender = find_blender()
    if not blender:
        raise ValueError("No Blender executable found")
    job_id = uuid.uuid4().hex
    directory = _path(job_id)
    directory.mkdir(parents=True)
    (directory / "author.py").write_text(code, encoding="utf-8")
    source_hash = file_hash(source) if source else None
    if refs:
        atomic_json(directory / "references.json", refs)
    server_pkg, daemon = _repo_paths()
    settings = dict(
        source=str(source) if source else None,
        output_dir=str(directory),
        server_pkg=server_pkg,
        blender_tools=str(Path(daemon).parent),
        code_path=str(directory / "author.py"),
        source_hash=source_hash,
    )
    atomic_json(directory / "inputs.json", settings)
    runner = """import bpy, json, sys, traceback
from pathlib import Path
cfg = json.loads(Path(__file__).with_name('inputs.json').read_text(encoding='utf-8'))
sys.path[:0] = [cfg['server_pkg'], cfg['blender_tools']]
from scene_workbench import inspect_scene, animate_tracks, render_views
output_dir = Path(cfg['output_dir'])
try:
    if cfg['source']:
        import hashlib
        with open(cfg['source'], 'rb') as source_stream:
            if hashlib.file_digest(source_stream, 'sha256').hexdigest() != cfg['source_hash']:
                raise RuntimeError('Source .blend changed before the job loaded it')
        bpy.ops.wm.open_mainfile(filepath=cfg['source'], load_ui=False)
    namespace = dict(bpy=bpy, output_dir=output_dir, result={},
        inspect_scene=inspect_scene, animate_tracks=animate_tracks, render_views=render_views)
    exec(compile(Path(cfg['code_path']).read_text(encoding='utf-8'), cfg['code_path'], 'exec'), namespace)
    result = namespace.get('result', {})
    # A strict JSON result catches unreviewable bpy objects before committing.
    payload = json.dumps(result, allow_nan=False)
    bpy.ops.wm.save_as_mainfile(filepath=str(output_dir/'result.blend'))
    (output_dir/'result.json').write_text(payload, encoding='utf-8')
except BaseException:
    (output_dir/'error.txt').write_text(traceback.format_exc(), encoding='utf-8')
    raise
"""
    (directory / "run.py").write_text(runner, encoding="utf-8")
    receipt = dict(
        schema="animmcp-blender-job/1",
        job_id=job_id,
        status="running",
        description=description,
        operation=operation,
        source=str(source) if source else None,
        source_hash=source_hash,
        code_hash=digest(code),
        reference_bundle=reference_bundle,
        reference_hash=digest(refs) if refs else None,
        executable=blender,
        started_at=time.time(),
        timeout_seconds=timeout_seconds,
        output_directory=str(directory),
        log=str(directory / "blender.log"),
        review={"visual": "not_reviewed", "runtime": "not_reviewed"},
    )
    atomic_json(directory / "job.json", receipt)
    try:
        with (directory / "blender.log").open("w", encoding="utf-8") as log:
            proc = subprocess.Popen(
                [
                    blender,
                    "--background",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(directory / "run.py"),
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except Exception as exc:
        receipt.update(status="failed", error=str(exc))
        atomic_json(directory / "job.json", receipt)
        raise
    cancel_event = threading.Event()
    with _guard:
        _active[job_id] = (proc, cancel_event)

    def supervise():
        try:
            try:
                exit_code = proc.wait(timeout=timeout_seconds)
                terminal = (
                    "cancelled"
                    if cancel_event.is_set()
                    else "complete"
                    if exit_code == 0 and (directory / "result.json").is_file()
                    else "failed"
                )
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
                exit_code, terminal = proc.returncode, "timed_out"
            receipt.update(status=terminal, exit_code=exit_code, finished_at=time.time())
            receipt["artifacts"] = [
                dict(
                    path=str(p),
                    bytes=p.stat().st_size,
                    sha256=file_hash(p),
                )
                for p in directory.iterdir()
                if p.is_file() and p.name not in ("job.json", "blender.log")
            ]
            if terminal == "complete":
                receipt["result_file"] = str(directory / "result.json")
                data = json.loads((directory / "result.json").read_text(encoding="utf-8"))
                if len(json.dumps(data)) < 20000:
                    receipt["result"] = data
            elif (directory / "error.txt").is_file():
                receipt["error"] = (directory / "error.txt").read_text(encoding="utf-8")[-6000:]
        except Exception as exc:
            receipt.update(status="failed", error=f"Job finalization failed: {exc}")
        finally:
            atomic_json(directory / "job.json", receipt)
            with _guard:
                _active.pop(job_id, None)

    threading.Thread(target=supervise, daemon=True).start()
    return receipt


def cancel(job_id):
    _path(job_id)
    with _guard:
        entry = _active.get(job_id)
        if entry:
            proc, event = entry
            event.set()
            if proc.poll() is None:
                proc.kill()
            return {"job_id": job_id, "status": "cancelling"}
    return status(job_id)


def register(mcp):
    @mcp.tool()
    def submit_blender_job(
        code: str,
        description: str,
        blend_file: str = "",
        timeout_seconds: int = 240,
        operation: str = "animation",
        reference_bundle: str | None = None,
    ) -> dict:
        """Run original bpy code asynchronously in an ISOLATED Blender process. Animate any
        armature, creature, object, shape key, camera, constraint, modifier or simulation.
        Optional source .blend remains unchanged; result.blend, code, result.json and logs
        are saved in a unique job folder. Code receives bpy, output_dir (Path), inspect_scene,
        animate_tracks and render_views helpers; assign JSON data to result. Read
        animmcp://docs/scene-workbench for signatures. This is trusted local Python with full
        Blender access, not a sandbox. Modeling requires an inspected reference bundle.
        Poll get_blender_job; cancel_blender_job stops an owned process. Offline renders are
        not game performance recordings. No preset, hosted model or extra AI key is required."""
        return submit(blend_file, code, description, timeout_seconds, operation, reference_bundle)

    @mcp.tool()
    def get_blender_job(job_id: str) -> dict:
        """Read asynchronous Blender status, errors, source/code hashes and output artifacts."""
        return status(job_id)

    @mcp.tool()
    def read_blender_job_image(job_id: str, relative_path: str) -> list:
        """Display an actual rendered job image inline, so the agent can visually inspect it.
        relative_path must resolve inside the job folder. For playable video, use the returned
        local mp4 artifact; still images do not establish motion quality."""
        from mcp.server.fastmcp import Image

        base = _path(job_id).resolve()
        path = (base / relative_path).resolve()
        if (
            not path.is_relative_to(base)
            or not path.is_file()
            or path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp")
        ):
            raise ValueError("Choose an existing image within this job")
        return [
            Image(path=str(path)),
            json.dumps({"job_id": job_id, "path": str(path), "evidence_kind": "offline_render"}),
        ]

    @mcp.tool()
    def render_asset_views(
        blend_file: str,
        subjects: list[str] | None = None,
        collection: str | None = None,
        frames: list[int] | None = None,
        views: list[str] | None = None,
        mode: str = "material",
        size: int = 512,
        video: bool = False,
        framing: str = "static",
        forward_axis: str = "negative_y",
    ) -> dict:
        """Render an entire assembly/collection or fitted avatar with equipment in an isolated
        Blender job. Views: front,rear,left,right,top,three_quarter. Modes: material,silhouette,
        wireframe. framing='static' fits the whole route; 'follow' tracks the animated body
        bounds at one scale so travelling motion stays readable. forward_axis is negative_y
        or positive_y in Blender coordinates. video=true requires consecutive frames
        and produces offline MP4 playback via ffmpeg. Source .blend and camera state are preserved."""
        args = json.dumps(
            dict(
                subjects=subjects,
                collection=collection,
                frames=frames,
                views=views,
                mode=mode,
                size=size,
                video=video,
                framing=framing,
                forward_axis=forward_axis,
            ),
            allow_nan=False,
        )
        code = (
            'import json\nresult=render_views(output_dir / "views", **json.loads('
            + repr(args)
            + "))"
        )
        return submit(
            blend_file, code, "Observe assembly and motion from multiple angles", 600, "render"
        )

    @mcp.tool()
    def inspect_mesh_contacts(
        blend_file: str, pairs: list[list[str]], frames: list[float] | None = None,
        tolerance: float = .001, weld_tolerance: float = .000001, regions: dict | None = None,
    ) -> dict:
        """Measure actual evaluated mesh contacts in an isolated Blender job. Supply exact
        object pairs such as [[LeftLowerArm_box,UpperTorso_box],[Hand,Weapon]]. Frames may
        include subframes; omission samples all saved scene frames (maximum 2400).
        Includes modifiers, armatures and shape keys. Reports intersecting triangle pairs,
        sampled vertex penetration depth, per-frame results and topology limitations.
        Containment is checked only for single closed consistently oriented shells. Analysis-only
        seam welding preserves the source geometry. Distances/tolerance use scene units.
        Optional regions: {hand:{object:'Mannequin',vertex_groups:['hand_r'],min_weight:.5},
        torso:{object:'Mannequin',vertex_groups:['spine_01','spine_02','spine_03'],min_weight:.5}}.
        With regions, pairs names region labels, e.g. [['hand','torso']]. Omit vertex_groups
        to select an entire mesh, such as a prop. Selected regions on one object must have
        disjoint surface vertices. Only triangles with all three original vertices above
        the summed weight threshold are tested. Missing groups/empty selections and changed
        evaluated topology reject. Region cuts may be open; containment stays unavailable
        for open surfaces. At most 16 regions and 40 million evaluated vertex timestamps.
        Touching triangles are not automatically defects. Inspect entry/release and full
        playback; this is no automatic whole-character self-collision search, continuous
        collision detection or artistic approval. Poll get_blender_job."""
        from .mesh_regions import normalize_regions
        regions=normalize_regions(regions,pairs)
        args = json.dumps(dict(pairs=pairs,frames=frames,tolerance=tolerance,weld_tolerance=weld_tolerance,regions=regions),allow_nan=False)
        code = 'import json\nfrom contact_inspection import measure_mesh_contacts\nresult=measure_mesh_contacts(**json.loads('+repr(args)+'))'
        return submit(blend_file,code,'Inspect evaluated mesh contacts through motion',600,'inspection')

    @mcp.tool()
    def cancel_blender_job(job_id: str) -> dict:
        """Cancel only this workbench's running job. The original .blend stays intact."""
        return cancel(job_id)

    @mcp.tool()
    def inspect_blender_scene(blend_file: str) -> dict:
        """Inspect a saved scene's objects, armatures, shape keys, constraints and actions
        through an asynchronous isolated Blender job. Use the result to choose actual controls."""
        return submit(
            blend_file, "result = inspect_scene()", "Inspect animation controls", 120, "inspection"
        )

    @mcp.tool()
    def animate_blender_scene(
        blend_file: str,
        tracks: list[dict],
        fps: int = 30,
        frame_start: int = 0,
        frame_end: int = 60,
    ) -> dict:
        """Key arbitrary existing Blender controls in an editable copy. Tracks contain object,
        optional bone or shape_key, data_path (e.g. location, rotation_euler, value,
        constraints[\"IK\"].influence), keys [{frame,value,interpolation}]. Blender Euler
        values are radians, quaternions wxyz, and lengths scene units. No geometry is created.
        For procedural or unusual controls use submit_blender_job with original bpy code."""
        args = json.dumps(
            dict(tracks=tracks, fps=fps, frame_start=frame_start, frame_end=frame_end),
            allow_nan=False,
        )
        code = "import json\nresult = animate_tracks(**json.loads(" + repr(args) + "))"
        return submit(blend_file, code, "Animate authored scene channels", 240, "animation")
