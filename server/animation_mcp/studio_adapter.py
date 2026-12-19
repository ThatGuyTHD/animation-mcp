"""Native Studio MCP discovery, rest-rig measurement and KeyframeSequence import."""

from __future__ import annotations
import asyncio
import json
import os
import re
import uuid
from pathlib import Path
from datetime import timedelta
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from .sessions import atomic_json, digest, file_lock, state_dir
from .rigging import validate_rig
from .roblox_export import build_anim_json


def prepare_landmarks(profile, landmarks):
    """Convert canonical joint offsets into native part/bone local coordinates."""
    import math
    from . import kinematics as K
    if not isinstance(landmarks, dict) or len(landmarks) > 16:
        raise ValueError('Choose at most 16 named observed landmarks')
    result = {}
    for name, point in landmarks.items():
        if not isinstance(name, str) or not name or not isinstance(point, dict):
            raise ValueError('Observed landmarks map names to joint and offset')
        joint, offset = point.get('joint'), point.get('offset')
        if joint not in profile['joints'] or not isinstance(offset, (list, tuple)) or len(offset) != 3:
            raise ValueError('Observed landmark needs an existing joint and a three-number offset')
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in offset):
            raise ValueError('Observed landmark offsets must be finite')
        info = profile['joints'][joint]
        part = profile.get('parts', {}).get(joint)
        if part:
            rest = part.get('rest_cframe')
            q = K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]]) if rest else K.IDENTITY
            local = K.qrot(K.qconj(q), K.vsub(K.vadd(info['pivot'],offset),part['center']))
        elif info.get('joint_type') == 'Bone':
            local = K.qrot(K.qconj(info['basis_quaternion']), offset)
        else:
            raise ValueError('Observed landmark requires a measured BasePart or Bone rest transform')
        result[name] = dict(joint=joint, local_offset=list(local))
    return result


def discover_studio():
    explicit = os.environ.get("ANIMMCP_STUDIO_PATH")
    if explicit:
        if not Path(explicit).is_file():
            raise ValueError("ANIMMCP_STUDIO_PATH does not exist")
        return explicit
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Roblox"
    launcher = base / "mcp.bat"
    if launcher.is_file():
        for candidate in re.findall(
            r'"([^"\r\n]*StudioMCP\.exe)"', launcher.read_text(encoding="utf-8")
        ):
            if Path(candidate).is_file():
                return candidate
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Roblox\RobloxStudio") as key:
                folder, _ = winreg.QueryValueEx(key, "ContentFolder")
                path = Path(folder).parent / "StudioMCP.exe"
                if path.is_file():
                    return str(path)
        except OSError:
            pass
    raise RuntimeError(
        "Official StudioMCP.exe not found; install Studio or set ANIMMCP_STUDIO_PATH"
    )


def unpack(result):
    text = "\n".join(getattr(c, "text", "") for c in result.content)
    if result.isError:
        raise RuntimeError("Studio MCP: " + text)
    data = result.structuredContent or text
    for _ in range(3):
        if not isinstance(data, str):
            break
        try:
            data = json.loads(data)
        except ValueError:
            return {"text": data}
    return data


def _studio_ids(raw) -> set:
    try:
        data = unpack(raw)
    except RuntimeError:
        return set()
    return {s.get("id") for s in data.get("studios", [])} if isinstance(data, dict) else set()


async def studio_call(tool, args, studio_id=None):
    """Call one official Studio MCP tool. A refusal from Studio (a Luau error, a stale target) is raised as
    itself, outside the client's task groups, which would otherwise wrap it as 'unhandled errors in a
    TaskGroup' and hide the reason."""
    params = StdioServerParameters(command=discover_studio(), args=[])
    tools, listing, result = set(), None, None
    try:
        async with asyncio.timeout(90):
            async with stdio_client(params) as (read, write):
                async with ClientSession(
                    read, write, read_timeout_seconds=timedelta(seconds=85)
                ) as client:
                    await client.initialize()
                    tools = {t.name for t in (await client.list_tools()).tools}
                    if tool in tools:
                        if studio_id:
                            listing = await client.call_tool("list_roblox_studios", {})
                        if not studio_id or studio_id in _studio_ids(listing):
                            result = await client.call_tool(tool, args)
    except BaseExceptionGroup as group:  # a transport failure: raise the error itself
        error = group
        while isinstance(error, BaseExceptionGroup) and error.exceptions:
            error = error.exceptions[0]
        raise error from None
    if tool not in tools:
        raise RuntimeError(
            "Studio tool unavailable; enable Studio as MCP server in Assistant settings"
        )
    if result is None:
        raise ValueError("Studio target is stale; discover again")
    return unpack(result)


async def studio_name(studio_id) -> str:
    """The place name the Studio instance shows (its MCP listing, without a '(placeId: N)' suffix)."""
    listing = await studio_call("list_roblox_studios", {})
    for studio in listing.get("studios", []) if isinstance(listing, dict) else []:
        if studio.get("id") == studio_id:
            return re.sub(r"\s*\(placeId:\s*\d+\)\s*$", "", str(studio.get("name", "")))
    raise ValueError("Studio target is stale; discover again")


def literal(value):
    data = json.dumps(value, ensure_ascii=True, allow_nan=False)
    eq = "="
    while "]" + eq + "]" in data:
        eq += "="
    return "[" + eq + "[" + data + "]" + eq + "]"


def io_source():
    from .paths import resource_dir

    return (resource_dir("roblox") / "AnimationIO.luau").read_text(encoding="utf-8")


def operation_code(payload, operation):
    return (
        "local IO=(function()\n"
        + io_source()
        + "\nend)()\nlocal DATA=game:GetService('HttpService'):JSONDecode("
        + literal(payload)
        + ")\n"
        + operation
    )


async def inspect(studio_id, model_path, name, datamodel_type="Edit"):
    if datamodel_type not in ("Edit","Server","Client"):
        raise ValueError("Choose Edit, Server or Client datamodel_type")
    result = await studio_call(
        "execute_luau",
        dict(
            studio_id=studio_id,
            datamodel_type=datamodel_type,
            code=operation_code(
                dict(path=model_path, name=name),
                "return game:GetService('HttpService'):JSONEncode(IO.inspectRig(IO.resolve(DATA.path),DATA.name))",
            ),
        ),
        studio_id,
    )
    # The official tool may return output text nested under a result key.
    if not isinstance(result, dict) or "joints" not in result:
        raise RuntimeError(f"No rig snapshot returned: {result}")
    return validate_rig(result)


async def read_preview_report(studio_id,job_id,cancel=False):
    """Fetch compact status, then a completed report in bounded native chunks."""
    if not re.fullmatch(r'[a-f0-9]{32}',job_id):
        raise ValueError('Invalid job_id')
    async def operation(payload,code):
        return await studio_call('execute_luau',dict(studio_id=studio_id,datamodel_type='Server',
            code=operation_code(payload,code)),studio_id)
    header=await operation(dict(job_id=job_id,cancel=cancel),
        "return game:GetService('HttpService'):JSONEncode(IO.previewStatus(DATA.job_id,DATA.cancel))")
    if not isinstance(header,dict) or header.get('job_id')!=job_id or 'status' not in header:
        raise RuntimeError('Native preview status was missing or truncated; inspect Studio before retrying')
    if header['status'] not in ('complete','failed','cancelled'):
        return header
    count=header.get('report_chunks')
    if type(count) is not int or not 1<=count<=2048:
        raise RuntimeError('Invalid native report chunk count')
    chunks=[]
    for start in range(1,count+1,2):
        indices=list(range(start,min(start+2,count+1)))
        page=await operation(dict(job_id=job_id,indices=indices),
            "return game:GetService('HttpService'):JSONEncode(IO.previewReportChunks(DATA.job_id,DATA.indices))")
        if not isinstance(page,dict) or any(page.get(k)!=header.get(k) for k in ('job_id','source_hash','revision','finished_at')):
            raise RuntimeError('Native report binding changed or a reply was truncated')
        rows=page.get('chunks',[])
        if [r.get('index') for r in rows]!=indices or any(not isinstance(r.get('payload'),str) for r in rows):
            raise RuntimeError('Native report chunk is missing or out of order')
        chunks.extend(r['payload'] for r in rows)
    encoded=''.join(chunks)
    if len(encoded.encode('utf-8'))!=header.get('report_bytes'):
        raise RuntimeError('Native report byte count differs from its header')
    try:
        report=json.loads(encoded)
    except ValueError as exc:
        raise RuntimeError('Native report is incomplete JSON') from exc
    if any(report.get(k)!=header.get(k) for k in ('job_id','source_hash','revision','finished_at','status')):
        raise RuntimeError('Completed native report does not match its status header')
    return report


def register(mcp, registry):
    def prepare_data(session_id, expected_revision):
        session = registry.resolve(session_id)
        with session.lock, file_lock(session_id):
            saved = state_dir() / (session_id + ".json")
            if saved.is_file():
                latest = json.loads(saved.read_text(encoding="utf-8"))
                if latest.get("storage_generation", 0) != session.storage_generation:
                    if session.engine:
                        session.engine.close()
                        session.engine = None
                    session.restore(latest)
            if session.revision != expected_revision:
                raise ValueError("Revision conflict; read the current plan")
            prog, bake = session.ensure_solved()
            rig = session.lib.rig(session.plan.rig)
            from .critique import critique

            report = critique(bake, prog, session.plan, rig)
            if report["fails"]:
                raise ValueError("Resolve mechanical failures before native preview")
            animation = build_anim_json(bake, prog, session.plan, rig)
            animation["provenance"] = session.provenance()
            registry.persist(session)
            return dict(animation=animation, profile=rig.raw)

    @mcp.tool()
    async def install_performance(studio_id: str, session_id: str, expected_revision: int, expected_place: str,
                                  folder: str = "Performances", replace: bool = False, dry_run: bool = False) -> dict:
        """Install a native sequence, spatial event data and reusable Luau players together in Studio Edit.
        Target ReplicatedStorage/<folder>/<clip name>. Dry run writes the full bundle to disk. Only a previous
        install owned by this session may be replaced. No asset is published. See performance_guide()."""
        from .stage import score
        if not expected_place or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,60}", folder):
            raise ValueError("Specify the Studio place and a simple folder name")
        def prepare():
            prepared = prepare_data(session_id, expected_revision)
            owner = registry.resolve(session_id)
            with owner.lock:
                prog, bake = owner.ensure_solved()
                if not prog.sheet or owner.revision != expected_revision:
                    raise ValueError("Expected a current animate chart")
                body = score.manifest(owner.lib.rig(prog.rig), prog, bake)
                anim = prepared["animation"]
                body["provenance"] = anim["provenance"]
                return dict(animation=anim, score=body, sources=score.runtime_sources(), folder=folder,
                            replace=replace, place=expected_place)
        packet = await asyncio.to_thread(prepare)
        if dry_run:
            out = state_dir() / (session_id + f"-r{expected_revision}-performance.json")
            atomic_json(out, packet)
            return dict(path=str(out), status="dry_run", events=len(packet["score"]["events"]))
        if await studio_name(studio_id) != expected_place or await play_running(studio_id):
            raise ValueError("Select the named place in Edit before installing a performance")
        code = operation_code(packet, """
assert(game.Name == DATA.place, "The Studio place changed")
local root = game:GetService("ReplicatedStorage")
local library = root:FindFirstChild(DATA.folder)
assert(not library or library:IsA("Folder"), "Expected a Folder")
local name = DATA.animation.name
local old = library and library:FindFirstChild(name)
local provenance = DATA.animation.provenance
assert(not old or (DATA.replace and old:IsA("Folder") and old:GetAttribute("PerformanceOwner")==provenance.session_id),
       "Refusing to replace an unowned performance")
local pack = Instance.new("Folder")
pack.Name = name
pack:SetAttribute("PerformanceOwner",provenance.session_id)
pack:SetAttribute("Revision",provenance.revision)
pack:SetAttribute("SourceHash",provenance.source_hash)
local sequence = IO.buildSequence(DATA.animation)
sequence.Name="Sequence"
sequence:SetAttribute("AnimMCPSession",provenance.session_id)
sequence:SetAttribute("AnimMCPRevision",provenance.revision)
sequence:SetAttribute("AnimMCPSourceHash",provenance.source_hash)
sequence.Parent=pack
local value = Instance.new("StringValue")
value.Name="Score"
local encoded=game:GetService("HttpService"):JSONEncode(DATA.score)
if #encoded < 200000 then
    value.Value=encoded
else
    -- StringValue is limited to <200000 bytes. Keep each piece valid UTF-8.
    local first,count=1,0
    while first<=#encoded do
        local after=math.min(first+180000,#encoded+1)
        while after<=#encoded and bit32.band(string.byte(encoded,after),192)==128 do
            after-=1
        end
        count+=1
        local chunk=Instance.new("StringValue")
        chunk.Name="Part"..count
        chunk.Value=string.sub(encoded,first,after-1)
        chunk.Parent=value
        first=after
    end
    value:SetAttribute("Parts",count)
    value:SetAttribute("Bytes",#encoded)
end
value.Parent=pack
for key,source in pairs(DATA.sources) do
    local m = Instance.new("ModuleScript")
    m.Name=key
    m.Source=source
    m.Parent=pack
end
if not library then library=Instance.new("Folder") library.Name=DATA.folder library.Parent=root end
if old then old.Parent=nil end
pack.Parent=library
if old then old:Destroy() end
return {path=pack:GetFullName(),events=#DATA.score.events,frames=DATA.score.last+1,
        hash=provenance.source_hash,revision=provenance.revision,keyframes=#sequence:GetKeyframes()}
""")
        result = await studio_call("execute_luau", dict(studio_id=studio_id, datamodel_type="Edit", code=code), studio_id)
        if not isinstance(result, dict) or result.get("hash") != packet["animation"]["provenance"]["source_hash"]:
            raise RuntimeError("Performance install was not confirmed. Inspect the target before retrying.")
        return result

    @mcp.tool()
    async def preview_motion_in_studio(
        studio_id: str,
        model_path: list[str],
        session_id: str,
        expected_revision: int,
        animation_asset_id: str = "",
        observed_joints: list[str] | None = None,
        observed_landmarks: dict | None = None,
    ) -> dict:
        """Play a native AnimationTrack on an owned clone of the
        measured rig with its equipment, in Play mode's Server datamodel. Confirm the named
        Studio/target before using it. The clone is offset seven studs and cleaned up on
        completion/cancellation/error. Reads actual marker times, joint landmarks and server
        Heartbeat timing. This is runtime telemetry, NOT a video/audio/gameplay-trigger capture.
        Requires a measured session from create_session_from_studio. By default builds a temporary
        Studio-only animation from the exact current revision. An optional published asset ID is
        labeled an unverified association with this source; its contents are not downloaded or compared.
        Poll the returned
        job with get_studio_motion_preview; cancel via that tool. observed_landmarks maps up to
        16 names to {joint,offset:[x,y,z]} in canonical rest axes, e.g. a measured sole or palm.
        Actual native landmark_positions are recorded, including between baked frames.
        Existing camera is not changed."""
        if observed_joints is not None and len(observed_joints) > 16:
            raise ValueError("Choose at most 16 observed joints")
        data = await asyncio.to_thread(prepare_data, session_id, expected_revision)
        if data["profile"].get("schema") != "animmcp-rig/2":
            raise ValueError(
                "Native fitted preview requires a measured rig; use create_session_from_studio"
            )
        if animation_asset_id and not re.fullmatch(r"rbxassetid://\d+", animation_asset_id):
            raise ValueError("Use an rbxassetid://... published animation ID")
        selected = observed_joints or list(data["profile"]["joints"])[:16]
        if set(selected) - set(data["profile"]["joints"]):
            raise ValueError("Unknown observed joint")
        job_id = uuid.uuid4().hex
        data.update(
            path=model_path, job_id=job_id, asset_id=animation_asset_id, observed_joints=selected,
            observed_landmarks=prepare_landmarks(data['profile'], observed_landmarks or {}),
        )
        code = operation_code(
            data,
            "return game:GetService('HttpService'):JSONEncode(IO.preview(DATA,IO.resolve(DATA.path),DATA.job_id,DATA.asset_id))",
        )
        result = await studio_call(
            "execute_luau", dict(studio_id=studio_id, datamodel_type="Server", code=code), studio_id
        )
        return {"studio_id": studio_id, **result}

    @mcp.tool()
    async def get_studio_motion_preview(studio_id: str, job_id: str, cancel: bool = False) -> dict:
        """Read a native clone preview or request cancellation and cleanup. Completed telemetry
        is saved locally with its exact source revision. No video/audio or visual acceptance
        is implied; these still require actual capture/review of the target experience."""
        result = await read_preview_report(studio_id,job_id,cancel)
        if result.get("status") in ("complete", "failed", "cancelled"):
            from .paths import workspace

            path = workspace() / "exports" / ".runtime-reviews" / (job_id + ".json")
            atomic_json(path, {"studio_id": studio_id, **result})
            summary={k:v for k,v in result.items() if k not in ('samples','markers','frame_dt')}
            summary.update(receipt=str(path),sample_count=len(result.get('samples',[])),
                           marker_count=len(result.get('markers',[])))
            return summary
        return result

    @mcp.tool()
    async def list_animation_studios() -> dict:
        """Discover live official Studio MCP targets. Choose the intended named Studio before editing it."""
        return await studio_call("list_roblox_studios", {})

    @mcp.tool()
    async def inspect_rig(
        studio_id: str, model_path: list[str], name: str = "measured_rig", datamodel_type: str = "Edit"
    ) -> dict:
        """Read the actual rig in Edit, Server or Client mode. Use Server after avatar
        scaling has settled in Play mode when validating native playback.
        Supports Motor6D, AnimationConstraint and Bone
        hierarchies, captures both attachment/rest bases, parts and dimensions, rejects duplicate
        names/cycles/unsupported joints, and derives humanoid chains when present. model_path
        is exact segments, e.g. [Workspace,Character]. Custom chains can be added to the profile.
        Measured feet supply a default ground_y from their rest bounds in model-pivot
        coordinates, not a scene raycast. Override profile.ground_y for another surface.
        Does not modify the place. Use create_session_from_studio to measure and start in one call."""
        raw = await inspect(studio_id, model_path, name, datamodel_type)
        return {"profile": raw, "rig_hash": digest(raw), "studio_id": studio_id}

    @mcp.tool()
    async def create_session_from_studio(
        studio_id: str,
        model_path: list[str],
        name: str = "measured_rig",
        fps: int = 60,
        engine: str = "auto",
        datamodel_type: str = "Edit",
    ) -> dict:
        """Measure a live Motor6D/AnimationConstraint/Bone rig and create its durable animation
        session automatically. No profile pasting, joint guessing or place modification."""
        raw = await inspect(studio_id, model_path, name, datamodel_type)
        from .server import create_rig_session

        result = await asyncio.to_thread(
            create_rig_session, rig=name, fps=fps, engine=engine, rig_profile=raw
        )
        return json.loads(result)

    @mcp.tool()
    async def import_animation_to_studio(
        studio_id: str, session_id: str, expected_revision: int, register_temporary: bool = True,
        target_path: str | list[str] = "", name: str = "", replace: bool = False, dry_run: bool = False,
        expected_place: str = "", live: bool = False,
    ) -> dict:
        """Build a native KeyframeSequence with markers in the chosen Studio's ServerStorage/AnimMCP,
        using measured joint bases. Optionally register a temporary playtest ID. Repeated calls
        reuse the owned exact revision; earlier revisions remain available. Confirm the intended
        named Studio first unless it is already specified. This does not publish an asset or
        establish runtime/visual acceptance. Production playback uses published AnimationTracks.
        Stable path: target_path (the parent the game references, e.g.
        'ReplicatedStorage.Moonshot.Clips') and name (default: the clip name) write there instead;
        replace=true rebuilds an existing KeyframeSequence in place, so references survive, and it
        is stamped AnimMCPSession, AnimMCPRevision, AnimMCPSourceHash, AnimMCPImportedAt.
        expected_place refuses any other place (checked in Studio before any change; during Play,
        against the place name the Studio shows, since the running game's datamodel is named Game).
        dry_run=true touches nothing in Studio: it writes the exact payload (about 0.2 MB for a
        long clip) to a file named after its target and returns that file with a summary (target,
        attributes, key and marker counts).
        live=true during Play also swaps the sequence in the running Server datamodel and queues the
        Edit write (Edit is not reachable during Play); apply_pending_studio_imports writes it once
        Play stops."""
        if (target_path == "" or target_path == []) and (name or replace or live):
            raise ValueError("name, replace and live apply to a stable-path import; pass target_path")
        segments = target_path.split(".") if isinstance(target_path, str) else list(target_path)
        segments = [seg for seg in segments if seg and seg != "game"]
        if segments and any(not isinstance(seg, str) or not re.fullmatch(r"[^\x00-\x1f]{1,100}", seg) for seg in segments):
            raise ValueError("target_path is a dotted path or a list of instance names")
        session = registry.resolve(session_id)

        def payload():
            with session.lock, file_lock(session_id):
                saved = state_dir() / (session_id + ".json")
                if saved.is_file():
                    latest = json.loads(saved.read_text(encoding="utf-8"))
                    if latest.get("storage_generation", 0) != session.storage_generation:
                        if session.engine:
                            session.engine.close()
                            session.engine = None
                        session.restore(latest)
                if session.revision != expected_revision:
                    raise ValueError("Revision conflict; read the current plan")
                prog, bake = session.ensure_solved()
                rig = session.lib.rig(session.plan.rig)
                from .critique import critique

                report = critique(bake, prog, session.plan, rig)
                if report["fails"]:
                    raise ValueError("Mechanical failures must be resolved before Studio import")
                data = build_anim_json(bake, prog, session.plan, rig)
                data["provenance"] = session.provenance()
                registry.persist(session)
                return data

        data = await asyncio.to_thread(payload)
        if not segments:
            if dry_run:
                return dry_run_receipt(session_id, expected_revision, data, None)
            code = operation_code(
                {"animation": data, "temporary": register_temporary},
                "return IO.importSequence(DATA.animation,DATA.temporary)",
            )
            result = await studio_call(
                "execute_luau", dict(studio_id=studio_id, datamodel_type="Edit", code=code), studio_id
            )
            if (
                not isinstance(result, dict)
                or result.get("source_hash") != data["provenance"]["source_hash"]
            ):
                raise RuntimeError(
                    f"Import result unconfirmed; inspect Studio before retrying: {result}"
                )
            path = state_dir() / f"{session_id}-r{expected_revision}-studio.json"
            atomic_json(path, {"studio_id": studio_id, **result})
            return {**result, "receipt": str(path)}
        from datetime import datetime, timezone

        options = dict(path=segments, name=name or data["name"], replace=bool(replace),
                       expected_place=expected_place or None,
                       imported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       register_temporary=bool(register_temporary))
        if dry_run:
            return dry_run_receipt(session_id, expected_revision, data, options)
        code = operation_code({"animation": data, "options": options},
                              "return IO.importSequenceAt(DATA.animation,DATA.options)")
        live_result = None
        if live and await play_running(studio_id):
            # Play is running: Edit is out of reach. Swap the running game's copy now and queue
            # the Edit write for when Play stops. The running game's datamodel is named "Game", not the
            # place, so the place guard checks the name the Studio shows; the queued Edit write checks
            # game.Name again once Play stops.
            if options["expected_place"] is not None:
                shown = await studio_name(studio_id)
                if shown != options["expected_place"]:
                    raise ValueError(f'Refused: this Studio shows "{shown}", not "{options["expected_place"]}"; '
                                     "nothing was changed")
            server_options = dict(options, register_temporary=False, replace=True, expected_place=None)
            server_code = operation_code({"animation": data, "options": server_options},
                                         "return IO.importSequenceAt(DATA.animation,DATA.options)")
            live_result = await studio_call(
                "execute_luau", dict(studio_id=studio_id, datamodel_type="Server", code=server_code), studio_id)
            confirm(live_result, data)
            queue = pending_path()
            pending = json.loads(queue.read_text(encoding="utf-8")) if queue.is_file() else []
            pending.append(dict(studio_id=studio_id, session_id=session_id, revision=expected_revision,
                                source_hash=data["provenance"]["source_hash"], code=code,
                                target=".".join(segments + [options["name"]]), queued_at=options["imported_at"]))
            atomic_json(queue, pending)
            return dict(status="live_swapped_edit_pending", live=live_result, pending=len(pending),
                        next="stop Play, then apply_pending_studio_imports(studio_id) writes the Edit copy")
        result = await studio_call(
            "execute_luau", dict(studio_id=studio_id, datamodel_type="Edit", code=code), studio_id)
        confirm(result, data)
        path = state_dir() / f"{session_id}-r{expected_revision}-studio.json"
        atomic_json(path, {"studio_id": studio_id, **result})
        return {**result, "receipt": str(path)}

    def confirm(result, data):
        if (not isinstance(result, dict) or result.get("source_hash") != data["provenance"]["source_hash"]
                or result.get("status") not in ("created", "replaced")):
            raise RuntimeError(f"Import result unconfirmed; inspect Studio before retrying: {result}")

    def pending_path():
        return state_dir() / "studio_pending_imports.json"

    def dry_run_receipt(session_id, revision, data, options):
        from .paths import workspace

        provenance = data["provenance"]
        target = (".".join(options["path"] + [options["name"]]) if options else
                  f"ServerStorage.AnimMCP.{session_id}.{data['name']}_r{provenance['revision']}_"
                  f"{provenance['source_hash'][:12]}")  # the name IO.importSequence gives it
        payload = dict(animation=data, options=options)
        out = Path(os.environ.get("ANIMMCP_EXPORT_DIR", str(workspace() / "exports"))) / session_id / f"r{revision}"
        # one receipt per target, so dry runs of the same revision to different places all stay
        file = out / f"studio_import_dry_run-{re.sub(r'[^A-Za-z0-9_.-]', '_', target)[:120]}.json"
        atomic_json(file, payload)
        keys = sum(len(v) for v in data.get("keys", {}).values())
        return dict(status="dry_run", studio_touched=False, target=target, replace=bool(options and options["replace"]),
                    expected_place=options.get("expected_place") if options else None,
                    sequence=dict(name=data["name"], joints=len(data.get("joints", [])), keys=keys,
                                  markers=len(data.get("markers", [])), loop=data.get("loop"),
                                  priority=data.get("priority")),
                    attributes=dict(AnimMCPSession=data["provenance"]["session_id"],
                                    AnimMCPRevision=data["provenance"]["revision"],
                                    AnimMCPSourceHash=data["provenance"]["source_hash"],
                                    AnimMCPImportedAt=options["imported_at"] if options else None),
                    payload_file=str(file), payload_bytes=file.stat().st_size)

    async def play_running(studio_id):
        """Whether Studio is in Play: its Server datamodel answers and RunService is running."""
        try:
            state = await studio_call("execute_luau", dict(
                studio_id=studio_id, datamodel_type="Server",
                code="return game:GetService('HttpService'):JSONEncode({running=game:GetService('RunService'):IsRunning()})"),
                studio_id)
        except (RuntimeError, OSError, ValueError, TimeoutError):
            return False
        return isinstance(state, dict) and state.get("running") is True

    @mcp.tool()
    async def apply_pending_studio_imports(studio_id: str) -> dict:
        """Write the Edit copies that live imports queued during Play (Edit is reachable again once
        Play stops). Each write is the same checked stable-path import, place guard included."""
        queue = pending_path()
        pending = json.loads(queue.read_text(encoding="utf-8")) if queue.is_file() else []
        mine = [p for p in pending if p["studio_id"] == studio_id]
        if not mine:
            return dict(applied=[], pending=len(pending))
        if await play_running(studio_id):
            raise RuntimeError("Studio is still in Play; stop Play first (Edit is not reachable during Play)")
        others = [p for p in pending if p["studio_id"] != studio_id]
        applied = []
        for index, item in enumerate(mine):
            result = await studio_call("execute_luau", dict(studio_id=studio_id, datamodel_type="Edit",
                                                            code=item["code"]), studio_id)
            if not isinstance(result, dict) or result.get("source_hash") != item["source_hash"]:
                atomic_json(queue, others + mine[index:])  # this one and the rest stay queued
                raise RuntimeError(f"Pending import of {item['target']} unconfirmed: {result}")
            applied.append(dict(target=item["target"], status=result.get("status"), revision=item["revision"]))
            atomic_json(state_dir() / f"{item['session_id']}-r{item['revision']}-studio.json", {"studio_id": studio_id, **result})
            atomic_json(queue, others + mine[index + 1:])
        return dict(applied=applied, pending=len(others))
