"""Original AI animation authoring through measured rigs and arbitrary Blender scenes.

Sparse authored poses and object constraints compile into engine-owned samples.
The scene workbench also exposes unrestricted original bpy authoring in isolated jobs.

Run:  animation-mcp            (stdio transport)
Env:  ANIMMCP_ENGINE=auto|blender|fallback   ANIMMCP_BLENDER_PATH=...
      ANIMMCP_EXPORT_DIR=...                 ANIMMCP_ASSETS=...
"""

from __future__ import annotations

import json
import re
import math
import os
import random
import copy
import threading
import asyncio
import functools
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from mcp.server.fastmcp import FastMCP, Image

from . import critique as critique_mod
from . import http_serve, repair
from .compiler import check_timing, compile_plan
from .composer import compose_move as _compose_move
from .engine_base import EngineUnavailable
from .engine_fallback import FallbackEngine
from .kinematics import euler_deg_from_q, q_angle_deg
from .library import Library
from .library import RigProfile
from .sessions import Plain, Registry, SessionProxy, dense, digest, IMPLEMENTATION_HASH
from .workbench import register as register_workbench
from .blender_jobs import register as register_blender_jobs
from .studio_adapter import register as register_studio
from .reference_import import analyze_bvh
from .roblox_export import (
    build_combat_config,
    build_marker_sidecar,
    emit_combat_config_luau,
    export_all,
)
from .schemas import (
    BakeResult,
    Beat,
    FootLock,
    FragmentRef,
    HitPause,
    IKDirective,
    MarkerSpec,
    Overlay,
    Plan,
    Program,
    RootMotionSeg,
)

mcp = FastMCP(
    "animation-mcp",
    instructions=(
        "Animates Roblox characters (R6, R15, measured rigs). You write a clip as a timing chart of poses in plain words; it is performed "
        "with follow-through, hit-stop, weight and effects, and you get a picture back.\n"
        "1. ideas(concept) deals unlike ways to stage the move, and what this user likes. Skip it only when they said exactly what they want.\n"
        "2. animate(name, poses) makes the clip and shows it. Its description is the whole language; vocabulary() lists every word.\n"
        "3. LOOK at the picture as a director: can you tell what it is? Does the hit land hard, is every key pose a different shape, does anything look "
        "broken? Then edit(set={\"hit.body.lean\": 30}) and look again; look(what='action') goes frame by frame through the hit. Two or three rounds "
        "make a clip good. vary() makes other takes to choose from; react() makes the victim's side of an attack. To do an older clip again, "
        "look(what='chart') on its session reads it as a chart.\n"
        "4. Give it to the user: look(what='viewer') is a page they can turn and slow down; import_animation_to_studio puts it in Roblox Studio; "
        "export_game_pack makes a model with every clip and the code that plays them. Before writing a move's effects, hitboxes or knockback, "
        "look(what='hits'): it gives each as a CFrame, so they go the way the animation does.\n"
        "When the user says what they like or hate about an animation, house_style(add=...) so it is remembered. "
        "A move people know (from an anime or a game) is made from its real key poses: say them to yourself first. "
        "guide(topic) is the manual: animate, examples, fixing, then the older tools. more_tools() reaches everything else: captured or generated motion, "
        "cutscenes through the game's cameras, Blender creatures and scenes, and posing rigs that are not people. "
        "session_id may be the first 6 characters of an id."
    ),
)


def _default_engine() -> str:
    """ANIMMCP_ENGINE=auto|blender|fallback chooses the engine for new sessions."""
    value = os.environ.get("ANIMMCP_ENGINE", "auto").strip().lower() or "auto"
    return value if value in ("auto", "blender", "fallback") else "auto"


def _export_base() -> str:
    if os.environ.get("ANIMMCP_EXPORT_DIR"):
        base = os.environ["ANIMMCP_EXPORT_DIR"]
    else:
        from .paths import workspace

        base = str(workspace() / "exports")
    return base


def _export_root() -> str:
    return str(Path(_export_base()) / S.session_id / f"r{S.revision}")


@dataclass
class Session:
    session_id: str = ""
    revision: int = 0
    storage_generation: int = 0
    lock: Any = field(default_factory=threading.RLock, repr=False)
    engine_preference: str = field(default_factory=lambda: _default_engine())
    backend_note: str = ""
    visual_review: dict = field(default_factory=lambda: {"status": "not_reviewed"})
    runtime_review: dict = field(default_factory=lambda: {"status": "not_reviewed"})
    lib: Library = field(default_factory=Library)
    engine: Any = None
    engine_name: str = "none"
    rig_name: str = "r15_blocky"
    fps: int = 60
    plan: Optional[Plan] = None
    program: Optional[Program] = None
    bake: Optional[BakeResult] = None
    last_critique: Optional[dict[str, Any]] = None
    dirty: bool = True
    compose_warnings: list[str] = field(default_factory=list)
    # Keyed warnings, findings and craft notes per revision:
    # {revision: {impl: implementation hash, compile|critique: [items]}}.
    ledger: dict = field(default_factory=dict)
    # The saved revision this one was opened from when a code change bumped it on opening (same
    # plan): an edit may still name it as expected_revision until the plan changes.
    restored_revision: Optional[int] = None
    # The clip (plan name and rig) the last critique_motion was shown for: the first critique of a
    # clip lists everything instead of diffing against a revision the author never saw critiqued.
    shown_critique: Optional[str] = None

    def record(self):
        return copy.deepcopy(
            dict(
                schema_version=2,
                implementation_hash=IMPLEMENTATION_HASH,
                session_id=self.session_id,
                revision=self.revision,
                storage_generation=self.storage_generation,
                rig_name=self.rig_name,
                fps=self.fps,
                engine_preference=self.engine_preference,
                plan=self.plan.to_dict() if self.plan else None,
                program=self.program.to_dict() if self.program else None,
                bake=self.bake.to_dict() if self.bake else None,
                last_critique=self.last_critique,
                compose_warnings=self.compose_warnings,
                ledger=self.ledger,
                restored_revision=self.restored_revision,
                shown_critique=self.shown_critique,
                visual_review=self.visual_review,
                runtime_review=self.runtime_review,
                rigs={k: v.raw for k, v in self.lib._rigs.items()},
                library={
                    k: getattr(self.lib, k)
                    for k in ("poses", "fragments", "styles", "timing", "grammar")
                },
            )
        )

    def restore(self, data):
        if data.get("schema_version") != 2:
            raise ValueError("Unsupported saved session schema")
        self.storage_generation = data.get("storage_generation", 0)
        for k in (
            "session_id",
            "revision",
            "rig_name",
            "fps",
            "engine_preference",
            "compose_warnings",
            "visual_review",
            "runtime_review",
            "last_critique",
        ):
            setattr(self, k, copy.deepcopy(data[k]))
        self.ledger = copy.deepcopy(data.get("ledger") or {})
        self.restored_revision = data.get("restored_revision")
        self.shown_critique = data.get("shown_critique")
        self.plan = Plan.from_dict(data["plan"]) if data["plan"] else None
        self.program = Program.from_dict(data["program"]) if data["program"] else None
        self.bake = BakeResult.from_dict(data["bake"]) if data["bake"] else None
        self.dirty = self.bake is None
        self.lib._rigs = {k: RigProfile.load(v) for k, v in data["rigs"].items()}
        for k, v in data["library"].items():
            setattr(self.lib, k, copy.deepcopy(v))
        # Poses added to the library since this session was saved (the R6 library) join it; the
        # saved ones stay as they were, so the session's own poses never change under it.
        for name, pose in Library(self.lib.assets_dir).poses.items():
            self.lib.poses.setdefault(name, copy.deepcopy(pose))
        if data.get("implementation_hash") != IMPLEMENTATION_HASH:
            self.mark_dirty()
            self.restored_revision = data["revision"]

    def provenance(self):
        source = dict(
            implementation_hash=IMPLEMENTATION_HASH,
            engine_preference=self.engine_preference,
            plan=self.plan.to_dict() if self.plan else None,
            rig=self.lib.rig(self.plan.rig if self.plan else self.rig_name).raw,
            library={
                k: getattr(self.lib, k)
                for k in ("poses", "fragments", "styles", "timing", "grammar")
            },
        )
        return dict(
            session_id=self.session_id,
            revision=self.revision,
            source_hash=digest(source),
            visual_review=self.visual_review,
            runtime_review=self.runtime_review,
        )

    def result_notes(self) -> dict[str, Any]:
        """Extra facts every tool result carries: whether this session's scene context (or a partner
        target) went stale because the scene or a partner session moved on."""
        if self.plan is None or not self.plan.context:
            return {}
        from .scene_context import context_status

        try:
            roots = own_plan = None  # a pinned actor's own root, measured on a fresh bake only
            if any((o.get("partner") or {}).get("own_root") for o in (self.plan.objects or {}).values()):
                if not self.dirty and self.bake is not None and self.program is not None:
                    from .scene_context import bake_world_roots

                    roots = bake_world_roots(self.program, self.lib.rig(self.plan.rig), self.bake)
                else:  # until a solve measures it: has the pose the target was taken against changed?
                    from .scene_context import pose_digest

                    own_plan = pose_digest(self.plan)
            return {"scene_context": context_status(self.plan.context, self.session_id, self.plan.objects, roots,
                                                    own_plan)}
        except (OSError, ValueError, KeyError) as error:
            return {"scene_context": {"stale": None, "error": str(error)}}

    def ledger_items(self, revision: int, kind: str) -> tuple[list[dict[str, Any]], Optional[str]]:
        """Keyed items of a revision ('compile' or 'critique') and why they are unavailable (None
        when they are): stored ones from this code, else computed from that revision's saved
        snapshot on first use (and kept). A session's first revision has no parent: no items."""
        row = self.ledger.get(str(revision), {})
        if row.get("impl") == IMPLEMENTATION_HASH and kind in row:
            return row[kind], None
        if revision < 1:
            return [], None
        path = Path(_state_dir()) / self.session_id / f"r{revision}.json"
        if not path.is_file():
            return [], f"r{revision} has no saved snapshot to compare with"
        try:
            items = _snapshot_items(path, kind, self.session_id, revision)
        except (ValueError, KeyError, RuntimeError, OSError) as error:
            return [], f"r{revision} could not be measured ({error})"
        self.ledger_put(revision, kind, items)
        return items, None

    def ledger_put(self, revision: int, kind: str, items: list[dict[str, Any]]) -> None:
        row = self.ledger.get(str(revision), {})
        if row.get("impl") != IMPLEMENTATION_HASH:
            row = self.ledger[str(revision)] = {"impl": IMPLEMENTATION_HASH}
        row[kind] = items
        for old in sorted(self.ledger, key=int)[:-4]:
            del self.ledger[old]

    def change_report(self, prog: Program, verbose: bool = False) -> dict[str, Any]:
        """Compiler warnings against the parent revision: new ones (all with verbose), worsened,
        resolved and how many are unchanged; plus the R6 support moves that are new or grew."""
        from . import warning_ledger as W

        current = W.compile_items(prog)
        self.ledger_put(self.revision, "compile", current)
        baseline, missing = self.ledger_items(self.revision - 1, "compile")
        if missing:
            verbose = True  # nothing to compare with: every warning is spelled out
        warn = W.diff([i for i in current if i["severity"] != "info"], [i for i in baseline if i["severity"] != "info"])
        moves = W.diff([i for i in current if i["severity"] == "info"], [i for i in baseline if i["severity"] == "info"])
        shown = [i for i in current if i["severity"] != "info"] if verbose else \
            warn["new"] + [i for i in current if any(m["key"] == i["key"] and m["worse"] for m in warn["moved"])]
        out: dict[str, Any] = dict(warnings=[i["text"] for i in shown], warnings_worsened=warn["worsened"],
                                   warnings_resolved=warn["resolved"], warnings_unchanged=len(warn["unchanged"]))
        if warn["moved"]:  # the same warning at another beat: neither new nor resolved
            out["warnings_moved"] = warn["moved"]
        if missing:
            out["warnings_baseline"] = f"unavailable: {missing}; every warning is listed"

        moved = ([i for i in current if i["severity"] == "info"] if verbose
                 else moves["new"] + [i for i in current if i["key"] in {w["key"] for w in moves["worsened"]}])
        if moved:
            out["support_moves"] = [dict(beat=i["key"].split("@", 1)[1], moved=i["measure"]) for i in moved]
        return out

    def require_plan(self) -> Plan:
        if self.plan is None:
            raise RuntimeError(
                "No plan yet. Call set_plan or author_poses; compose_move is an optional preset helper."
            )
        return self.plan

    def mark_dirty(self) -> None:
        self.revision += 1
        self.restored_revision = None
        self.dirty = True
        self.program = None
        self.bake = None
        self.last_critique = None
        self.compose_warnings = []
        self.visual_review = {"status": "not_reviewed"}
        self.runtime_review = {"status": "not_reviewed"}

    def ensure_engine(self, prefer: str = "") -> str:
        want = prefer or self.engine_preference
        if want not in ("auto", "blender", "fallback"):
            raise ValueError("engine must be auto, blender or fallback")
        self.engine_preference = want
        if self.engine is not None and (want in ("auto", self.engine_name)):
            return self.engine_name
        if self.engine is not None:
            try:
                self.engine.close()
            except Exception:
                pass
            self.engine = None
        note = ""
        if want in ("auto", "blender"):
            try:
                from .engine_blender import BlenderEngine

                self.engine = BlenderEngine()
                self.engine._start()
                self.engine_name = "blender"
                return self.engine_name
            except (EngineUnavailable, OSError) as e:
                if self.engine is not None:
                    self.engine.close()
                    self.engine = None
                if want == "blender":
                    raise
                note = f" (blender unavailable: {e})"
        self.engine = FallbackEngine()
        self.engine_name = "fallback"
        self.backend_note = note
        return self.engine_name

    def ensure_solved(self) -> tuple[Program, BakeResult]:
        plan = self.require_plan()
        if self.dirty or self.program is None or self.bake is None:
            prog = compile_plan(plan, self.lib)
            rig = self.lib.rig(plan.rig)
            if prog.sheet:  # a pose chart is performed right here, in milliseconds; no engine to start
                from .stage.bridge import bake as perform

                self.bake, self.program, self.dirty = perform(rig, prog), prog, False
                return self.program, self.bake
            self.ensure_engine()
            self.engine.new_scene(rig.raw, plan.fps)
            self.engine.solve(prog)
            self.bake = self.engine.bake()
            self.program = prog
            self.dirty = False
        return self.program, self.bake


    def load_engine(self, prog: Program) -> None:
        """Have the engine's own scene hold this clip, to render or export from. It has not seen a pose chart, which is
        performed without it (what it last solved is an earlier clip, if anything)."""
        if prog.sheet or getattr(self.engine, "_last_program", getattr(self.engine, "program", None)) is None:
            self.engine.new_scene(self.lib.rig(self.require_plan().rig).raw, prog.fps)
            self.engine.solve(prog)


registry = Registry(Session)
S = SessionProxy(registry)


def session_tool():
    return lambda fn: _register_session_tool(fn)


def new_session_tool():
    return lambda fn: _register_session_tool(fn, create=True)


def auto_session_tool():
    """On the session named, or a new one when none is."""
    return lambda fn: _register_session_tool(fn, create="auto")


def _register_session_tool(fn, create=False):
    wrapped = registry.wrap(fn, create=create)

    @functools.wraps(wrapped)
    async def dispatch(*args, **kwargs):
        result = await asyncio.to_thread(wrapped, *args, **kwargs)
        return dense(result) if isinstance(result, dict) else result

    # Results are JSON text already; a structured copy would send every payload twice.
    mcp.tool(structured_output=False)(dispatch)
    return wrapped


def _j(data: Any) -> str:
    return json.dumps(data, default=str)


# ============================================================== resources
def _doc(fname: str) -> str:
    p = os.path.join(Library().assets_dir, "docs", fname)
    with open(p, "r", encoding="utf-8") as f:
        return f.read()


@mcp.resource("animmcp://docs/style-bible")
def res_style_bible() -> str:
    """How combat animation should feel and which knobs produce which feeling."""
    return _doc("style_bible.md")


@mcp.resource("animmcp://docs/animation-principles")
def res_principles() -> str:
    """Classic animation principles mapped to this system's controls."""
    return _doc("animation_principles.md")


@mcp.resource("animmcp://docs/combat-timing")
def res_combat_timing() -> str:
    """Roblox-calibrated frame counts: cadence, hitboxes, hit pause, endlag."""
    return _doc("combat_timing.md")


@mcp.resource("animmcp://docs/marker-vocabulary")
def res_markers() -> str:
    """Standard AnimationEvent marker names/values and placement rules."""
    return _doc("marker_vocabulary.md")


@mcp.resource("animmcp://docs/roblox-export-rules")
def res_export_rules() -> str:
    """Export constraints: priority, lengths, the plugin path vs FBX path."""
    return _doc("roblox_export_rules.md")


@mcp.resource("animmcp://docs/quality-gates")
def res_quality_gates() -> str:
    """Every critique gate, its thresholds, and its auto-fix."""
    return _doc("quality_gates.md")


@mcp.resource("animmcp://docs/animate")
def res_animate() -> str:
    """Start here: making clips with animate and edit."""
    return _doc("animate.md")


@mcp.resource("animmcp://docs/quickstart")
def res_quickstart() -> str:
    """Start here: body controls (pose by intent), signs and axes, timing, tested
    R15/R6 recipes, polish, and how to read review images and craft notes."""
    return _doc("quickstart.md")


@mcp.resource("animmcp://docs/client-onboarding")
def res_client_onboarding() -> str:
    """Beginner-friendly workflow instructions for MCP clients and AI agents."""
    return _doc("client_onboarding.md")


@mcp.resource("animmcp://rig/{name}")
def res_rig(name: str) -> str:
    """Library rig profile. For measured session rigs use the session rig resource."""
    return _j(Library().rig(name).raw)


@mcp.resource("animmcp://library/poses")
def res_poses() -> str:
    """Pose library index."""
    return _j(Library().list_poses())


@mcp.resource("animmcp://library/fragments")
def res_fragments() -> str:
    """Pose fragment library index."""
    return _j(Library().list_fragments())


@mcp.resource("animmcp://grammar")
def res_grammar() -> str:
    """Motion grammar: strikes, templates, composition rules."""
    return _j(Library().grammar)


@mcp.resource("animmcp://references")
def res_references() -> str:
    """Reference animation database (timing signatures + observations)."""
    return _j(Library().references)


@mcp.resource("animmcp://bad-examples")
def res_bad_examples() -> str:
    """Known failure modes and which gate catches each."""
    return _j(Library().bad_examples)


@mcp.resource("animmcp://session/plan")
def res_plan() -> str:
    """The current semantic animation plan (Level 1/2)."""
    return _j(S.plan.to_dict()) if S.plan else "{}"


@mcp.resource("animmcp://session/{session_id}/plan")
async def res_session_plan(session_id: str) -> str:
    """Read an explicit durable session plan and current provenance."""
    return await asyncio.to_thread(get_plan, session_id=session_id)


@mcp.resource("animmcp://session/{session_id}/rig")
async def res_session_rig(session_id: str) -> str:
    """Read this session's measured rig, including complete attachment bases."""

    def read_rig():
        return _j(S.lib.rig(S.plan.rig if S.plan else S.rig_name).raw)

    return await asyncio.to_thread(registry.wrap(read_rig), session_id=session_id)


# ============================================================== session tools
@new_session_tool()
def create_rig_session(
    rig: str = "r15_blocky",
    fps: int = 60,
    engine: str = "",
    rig_profile: Optional[dict[str, Any]] = None,
) -> str:
    """Create a NEW independent session: loads the rig profile and boots the
    solver engine. Resume existing work by passing session_id to another tool.
    rig: r6_classic, r15_native (measured Roblox proportions), legacy r15_blocky,
    or a measured rig_profile. engine: 'auto' (Blender if installed, else the
    built-in solver), 'blender' or 'fallback'; empty uses ANIMMCP_ENGINE (default auto).
    Returns joints, limbs and body_reference: floor-relative rest landmarks
    (pelvis, chest, head, shoulders, hips, hands, feet) and limb lengths for
    choosing body-control targets in author_poses."""
    if type(fps) is not int or not 1 <= fps <= 240:
        raise ValueError("fps must be an integer from 1 to 240")
    if rig_profile is not None:
        rp = RigProfile.load(rig_profile)
        rig = rp.name
        S.lib._rigs[rig] = rp
    S.lib.rig(rig)
    S.plan = None
    S.program = None
    S.bake = None
    S.dirty = True
    S.rig_name = rig
    S.fps = fps
    name = S.ensure_engine(engine)
    rp = S.lib.rig(rig)
    from .body_pose import anatomy, body_reference

    limbs = anatomy(rp).limbs
    out = {"engine": name, "rig": rig, "fps": fps, "joints": rp.order,
           "ik_effectors": sorted(rp.raw["effector_chain"].keys())}
    # what the engine says about itself, only where there is something to say (Blender, or a fallback note)
    for key, value in (("backend_note", S.backend_note), ("backend", getattr(S.engine, "backend_info", {})),
                       ("executable", getattr(S.engine, "blender_path", None)),
                       ("log", getattr(S.engine, "log_path", None))):
        if value:
            out[key] = value
    if limbs:
        out["body_reference"] = body_reference(rp)
        out["body_controls"] = sorted(("pelvis", "spine", "head", "feet", *limbs))
        rigid = any(limb.rigid for limb in limbs.values())
        # The manual was opened in 14 of 83 recorded sessions: what a first clip needs is said here.
        out["how"] = [
            "animate(name, poses, session_id=...) makes a clip on this rig from poses in plain words and shows it; edit changes it. "
            "The rest of these lines are for exact posing with the older tools (more_tools).",
            "author_poses(name, poses, review=true, look='keys') poses the clip, solves it and returns its review "
            "and key-pose picture in one reply; edit_poses(beats, set/add, review=true) changes it, "
            "author_poses(merge=true, poses=[...]) inserts or replaces single poses, restore_revision() undoes the "
            "last change. solve_animation is never needed.",
            "sample_motion() shows the solved clip as a table, a row per frame: body, hands, feet, head, speed.",
            ("This rig's limbs are rigid: aim an arm with direction (from: 'ground' for a strike, so the torso's turn "
             "does not swing it), turn the pelvis 30-45 degrees into a punch, and get low by splitting the stance. "
             "list_pose_library has poses made for straight limbs." if rigid else
             "Hands and feet are placed with at: [x, y, z] (from: 'ground' | 'chest' | 'pelvis') and solved by IK; "
             "a lower pelvis.offset bends the knees over planted feet."),
            "guide('loop' | 'controls' | 'timing' | 'r6' | 'recipes' | 'review' | 'game') returns that part of the manual.",
        ]
    else:
        out["how"] = ["author_poses with explicit joints, or set_plan; this rig has no humanoid limb chains"]
    out["anchors"] = sorted(rp.anchors.keys())
    return _j(out)


def _state_dir():
    from .sessions import state_dir

    return state_dir()


def _critique_report(plan, prog, bake, rig, session_id, revision, source_hash, thresholds=None):
    """Mechanical review, craft notes, span tags and (with a scene context) the held frames."""
    report = critique_mod.critique(bake, prog, plan, rig, thresholds)
    from .craft import craft_review

    from .scene_context import scene_anchors

    # what the limbs hold: the scene context's pins, and those of every saved scene playing this clip
    held = scene_anchors(session_id, prog.fps, prog.frames)
    cameras = None
    if plan.context:  # held poses are also read through the game's own shot cameras
        from .context_checks import game_cameras
        from .pose_reads import held_frames

        try:
            cameras = game_cameras(plan, prog, rig, bake, session_id, revision, source_hash, held_frames(prog, bake))
        except (KeyError, ValueError, OSError):
            cameras = None
    report["craft"] = craft_review(bake, prog, plan, rig, limit=None, held=held,
                                   cameras=cameras)  # every note: results cap what they show
    for note in report["craft"].get("notes", []):  # a fix belongs to the solve it was worked out on
        if (note.get("fix") or {}).get("id") == "clear_self_collision":
            note["fix"]["args"]["source_hash"] = source_hash
    craft_fixes = {n["fix"]["id"] for n in report["craft"].get("notes", []) if n.get("fix")}
    if craft_fixes:
        report["available_fixes"] = sorted(set(report.get("available_fixes", [])) | craft_fixes)
    if prog.tags:
        from .span_tags import summary

        report["span_tags"] = summary(prog.tags, prog.fps)
    if plan.context:
        from .context_checks import hold_checks

        holds = hold_checks(plan, prog, rig, bake, session_id, revision, source_hash)
        if holds is not None:
            report["scene_holds"] = holds
            report["applicable_checks"].append("scene_readability")
            for item, severity in [(f, "warn") for f in holds.get("flags", [])] + [(n, "info") for n in holds.get("notes", [])]:
                report["findings"].append(dict(
                    gate="scene_readability", severity=severity, frames=[int(round(item["frame"]))], metric=None,
                    fix=None, key=f"{item['window']}:{item['key']}",
                    message=f"{item['window']} hold, clip f{item['frame']:g} (real {item['r']:g}s): {item['message']}"))
            fails = sum(f["severity"] == "fail" for f in report["findings"])
            warns = sum(f["severity"] == "warn" for f in report["findings"])
            report.update(fails=fails, warns=warns, infos=sum(f["severity"] == "info" for f in report["findings"]),
                          mechanical_status="failed" if fails else "warning" if warns else "passed")
    return report


def _snapshot_items(path: Path, kind: str, session_id: str, revision: int) -> list[dict[str, Any]]:
    """Keyed items of a saved revision, computed from its plan (and bake, solving it when needed)."""
    from . import warning_ledger as W

    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("plan"):
        return []
    lib = Library()
    lib._rigs = {k: RigProfile.load(v) for k, v in data["rigs"].items()}
    for k, v in data["library"].items():
        setattr(lib, k, copy.deepcopy(v))
    plan = Plan.from_dict(data["plan"])
    prog = compile_plan(plan, lib)
    if kind == "compile":
        return W.compile_items(prog)
    rig = lib.rig(plan.rig)
    if data.get("bake"):
        bake = BakeResult.from_dict(data["bake"])
    else:
        engine = FallbackEngine()
        engine.new_scene(rig.raw, plan.fps)
        engine.solve(prog)
        bake = engine.bake()
    report = _critique_report(plan, prog, bake, rig, session_id, revision, data.get("source_hash", ""))
    return W.finding_items(report, prog)


CRAFT_NOTES_SHOWN = 10


def _critique_changes(report: dict[str, Any], prog: Program, verbose: bool, first: bool = False) -> dict[str, Any]:
    """Every fail and the mechanical status in full; other findings and craft notes in full only
    when new or worsened since the parent revision (at most CRAFT_NOTES_SHOWN notes, the rest
    counted in craft.more), the unchanged ones by key. Keys cover every note, shown or not.
    ``first``: the first critique shown for this clip, which has no baseline: everything is new."""
    from . import warning_ledger as W

    items = W.finding_items(report, prog)
    S.ledger_put(S.revision, "critique", items)
    baseline, missing = ([], None) if first else S.ledger_items(S.revision - 1, "critique")
    d = W.diff(items, baseline)
    out = dict(report)
    out["changes"] = dict(baseline_revision=None if first else S.revision - 1, new=len(d["new"]),
                          worsened=d["worsened"], resolved=d["resolved"], unchanged=len(d["unchanged"]))
    if d["moved"]:  # the same finding or note at another beat: neither new nor resolved
        out["changes"]["moved"] = d["moved"]
    if first:
        out["changes"]["baseline"] = "first critique of this clip: everything is listed"
    elif missing:
        out["changes"]["baseline"] = f"unavailable: {missing}; everything counts as new"
    craft = dict(report.get("craft") or {})
    notes = craft.get("notes", [])
    if verbose:
        return out
    keep = {i["key"] for i in d["new"]} | {w["key"] for w in d["worsened"]} | {m["key"] for m in d["moved"] if m["worse"]}
    keyed = [(fd, W.finding_item(fd, prog)["key"]) for fd in report.get("findings", [])]
    out["findings"] = [fd for fd, key in keyed if fd["severity"] == "fail" or key in keep]
    out["findings_unchanged"] = sorted({key for fd, key in keyed if fd["severity"] != "fail" and key not in keep})
    if notes:
        keyed_notes = [(n, [i["key"] for i in W.note_items(n, prog)]) for n in notes]
        changed = [n for n, keys in keyed_notes if any(key in keep for key in keys)]
        craft["notes"] = changed[:CRAFT_NOTES_SHOWN]
        craft["more"] = max(0, len(changed) - CRAFT_NOTES_SHOWN)
        craft["unchanged"] = sorted({key for n, keys in keyed_notes for key in keys if key not in keep})
        out["craft"] = craft
    return out


@session_tool()
def get_session_status() -> str:
    """Current session state: plan summary, solve/bake freshness, last critique score."""
    out: dict[str, Any] = {
        "engine": S.engine_name,
        "has_plan": S.plan is not None,
        "solved": not S.dirty and S.bake is not None,
    }
    if S.plan:
        out["plan"] = {
            "name": S.plan.name,
            "beats": [b.id for b in S.plan.beats],
            "style": S.plan.style.base,
            "style_overrides": S.plan.style.overrides,
            "timing_profile": S.plan.timing_profile,
            "ik_directives": len(S.plan.ik),
            "markers": len(S.plan.markers),
            "hit_pauses": len(S.plan.hit_pauses),
        }
    if S.last_critique:
        out["mechanical_status"] = S.last_critique["mechanical_status"]
    if S.compose_warnings:
        out["compose_warnings"] = S.compose_warnings
    return _j(out)


# ============================================================== discovery tools
@session_tool()
def list_pose_library(tags: Optional[list[str]] = None, search: str = "") -> str:
    """Browse the pose library (names, tags, descriptions - never raw angles).
    Filter by tags like ['punch','windup','sword'] or free-text search. Poses ending
    _l/_r mirror automatically: requesting 'hook_extend_l' works even if only the _r
    version is authored."""
    rig = S.lib.rig(S.rig_name) if getattr(S, "rig_name", None) else None
    return _j(S.lib.list_poses(tags, search, rig=rig))


@session_tool()
def list_pose_fragments(tags: Optional[list[str]] = None) -> str:
    """Browse pose fragments: masked partial poses (arms-only guard, torso twist,
    crouch...) you layer onto beats with apply_pose_fragments or across spans with
    add_overlay. Weight >1.0 exaggerates a fragment."""
    return _j(S.lib.list_fragments(tags))


@session_tool()
def list_styles_and_timing() -> str:
    """List style presets (continuous sliders: exaggeration, overshoot, drag,
    contact holds, arc bias...) and timing profiles (per-role beat durations).
    Style = how it moves; timing profile = the rhythm."""
    return _j({"styles": S.lib.styles, "timing_profiles": S.lib.timing})


@session_tool()
def get_motion_grammar(section: str = "") -> str:
    """The combat grammar: strike catalog (windup/extend pose pairs + IK anchors +
    arcs per strike), move templates (m1_combo, single_heavy, dash_attack,
    aerial_attack), and composition rules. section: 'strikes'|'templates'|'rules'
    or empty for everything."""
    g = S.lib.grammar
    return _j(g.get(section, g) if section else g)


@session_tool()
def search_motion_reference(query: str) -> str:
    """Search the reference database for timing signatures and frame-counted
    observations from real/curated combat animation (boxing, anime rush chains,
    greatsword timing...). Use the beat_times and observations to inform timing
    profiles, holds and cadence - this is how you ground choices in reference
    instead of guessing."""
    return _j(S.lib.search_references(query))


@session_tool()
def list_bad_examples() -> str:
    """The anti-pattern database: known failure modes (vacuum punch, foot skate,
    mushy contact...), their causes in this system, and which quality gate catches
    each. Read before composing - cheaper than discovering them by iteration."""
    return _j(S.lib.bad_examples)


# ============================================================== plan authoring
@session_tool()
def compose_move(
    name: str,
    template: str,
    strikes: list[str],
    style: Optional[str] = None,
    timing_profile: str = "snappy_m1",
    loop: bool = False,
    target_duration: Optional[float] = None,
) -> str:
    """Create a full semantic plan from choreography. Two template kinds:

    STRIKE templates ('m1_combo', 'single_heavy', 'dash_attack', 'aerial_attack'):
    pass an ordered strike list from the grammar catalog (e.g.
    ['jab_l','cross_r','hook_l','uppercut_r']). Auto-generates beats
    (windup/strike/contact per hit), IK directives to each strike's anchor, foot
    locks, SFX/Hit/Hitbox/CameraShake markers, finisher hit pause and guard
    overlays. style defaults to 'anime_shonen'.

    CYCLE templates ('walk_cycle', 'run_cycle', 'idle_cycle'): in-place looping
    locomotion from the movement pose library - pass strikes=[] (ignored).
    Auto-generates the pose keys (right half mirrored), a seam-closing repeat of
    key 1, FootL/FootR footstep markers, loop=true and Movement/Idle priority;
    deliberately NO foot locks (treadmill feet are correct - the Humanoid drives
    travel, so ignore foot_sliding warnings on cycles). target_duration retimes
    the whole cycle; style defaults to the template's (grounded_realistic).

    Returns the beat list + grammar lint warnings. REPLACES the current plan;
    refine with the other tools afterwards."""
    plan, warnings = _compose_move(
        S.lib,
        name,
        template,
        strikes,
        style,
        timing_profile,
        fps=S.fps,
        loop=loop,
        target_duration=target_duration,
        rig=S.rig_name,
    )
    S.plan = plan
    S.mark_dirty()
    S.compose_warnings = warnings
    if any(m.name == "Hit" for m in plan.markers):
        plan.intent = "combat"
    return _j(
        {
            "plan": plan.name,
            "beats": [
                {"id": b.id, "role": b.role, "pose": b.pose, "tags": b.tags} for b in plan.beats
            ],
            "ik": [f"{d.effector} -> {d.anchor} ({d.shape})" for d in plan.ik],
            "markers": [
                f"{m.name}@{m.at_beat}" + (f"={m.value}" if m.value else "") for m in plan.markers
            ],
            "hit_pauses": [f"{h.frames}f @ {h.at_beat}" for h in plan.hit_pauses],
            "grammar_warnings": warnings,
            "next": "solve_animation (then critique), or refine beats/ik/style first",
        }
    )


@session_tool()
def get_plan() -> str:
    """Return the full current plan JSON (Level 1/2 semantic document)."""
    return _j(S.require_plan().to_dict()) if S.plan else _j({"error": "no plan"})


@session_tool()
def set_plan(plan_json: str) -> str:
    """Power tool: replace the whole plan with edited JSON (as returned by get_plan).
    Prefer the granular tools; use this for bulk restructuring or loading a saved/
    variant plan. Validates before accepting."""
    payload = json.loads(plan_json)
    plan = Plan.from_dict(payload.get("plan", payload))
    problems = plan.validate()
    if problems:
        return _j({"accepted": False, "problems": problems})
    compile_plan(plan, S.lib)  # validate joints, references and compilation before committing
    S.plan = plan
    S.rig_name, S.fps = plan.rig, plan.fps
    S.mark_dirty()
    return _j({"accepted": True, "beats": [b.id for b in plan.beats]})


@session_tool()
def update_beat(
    beat_id: str,
    pose: Optional[str] = None,
    dur: Optional[float] = None,
    hold: Optional[float] = None,
    ease: Optional[str] = None,
    role: Optional[str] = None,
    note: Optional[str] = None,
) -> str:
    """Edit one beat: swap its pose, retime it (dur seconds to REACH the pose),
    extend its hold, or change its easing (e.g. 'snap', 'back_out', 'cubic_out').
    Only provided fields change."""
    b = S.require_plan().beat(beat_id)
    if pose is not None:
        S.lib.pose(pose)  # unknown names fail here, with the closest matches
        b.pose = pose
    if dur is not None:
        b.dur = dur
    if hold is not None:
        b.hold = hold
    if ease is not None:
        b.ease = ease
    if role is not None:
        b.role = role
    if note is not None:
        b.note = note
    check_timing(S.require_plan(), S.lib)
    S.mark_dirty()
    return _j(
        {
            "beat": beat_id,
            "now": {"pose": b.pose, "dur": b.dur, "hold": b.hold, "ease": b.ease, "role": b.role},
        }
    )


@session_tool()
def add_beat(
    beat_id: str,
    after_beat: str,
    role: str,
    pose: Optional[str] = None,
    dur: Optional[float] = None,
    hold: float = 0.0,
    ease: Optional[str] = None,
    tags: Optional[list[str]] = None,
    note: str = "",
) -> str:
    """Insert a new beat after an existing one. Use for extra flourishes a template
    didn't generate (a taunt hold, an extra shuffle step, a weapon twirl windup)."""
    plan = S.require_plan()
    idx = plan.beat_index(after_beat)
    plan.beats.insert(
        idx + 1,
        Beat(
            id=beat_id,
            role=role,
            pose=pose,
            dur=dur,
            hold=hold,
            ease=ease,
            tags=tags or [],
            note=note,
        ),
    )
    check_timing(plan, S.lib)
    S.mark_dirty()
    return _j({"inserted": beat_id, "order": [b.id for b in plan.beats]})


@session_tool()
def restore_revision(revision: Optional[int] = None) -> str:
    """Undo: make the clip what it was at an earlier revision of this session. With no argument,
    the state before the last change (the latest earlier revision whose clip differs from the
    current one); or name any earlier revision (every reply prints the revision it left the session
    at). The restored plan becomes a
    new revision, so nothing in between is lost and a restore can itself be undone. The rig and
    session stay; markers, polish and everything else in the plan come back as they were then.
    review=true returns the review of the restored clip."""
    folder = Path(_state_dir()) / S.session_id

    def plan_at(number):
        path = folder / f"r{number}.json"
        return json.loads(path.read_text(encoding="utf-8")).get("plan") if path.is_file() else None

    if revision is None:
        # the last revision that held a different clip: one saved again unchanged (a session opened
        # under changed code, a setting set to what it was) is not what "before the last change" means
        now = S.require_plan().to_dict()
        target = next((n for n in range(S.revision - 1, -1, -1) if plan_at(n) not in (None, now)), None)
        if target is None:
            raise ValueError(f"no earlier revision of this session holds a different clip (it is at r{S.revision})")
    else:
        target = revision
    if type(target) is not int or target < 0 or target >= S.revision:
        raise ValueError(f"revision must be an earlier one: 0 to {S.revision - 1} (the session is at r{S.revision})")
    if not (folder / f"r{target}.json").is_file():
        raise ValueError(f"r{target} was not saved; saved revisions: "
                         f"{sorted(int(p.stem[1:]) for p in folder.glob('r*.json') if p.stem[1:].isdigit())}")
    saved = plan_at(target)
    if not saved:
        raise ValueError(f"r{target} had no clip yet")
    plan = Plan.from_dict(saved)
    compile_plan(plan, S.lib)
    was = S.revision
    S.plan = plan
    S.mark_dirty()
    return _j({"restored": f"r{target}", "undone": f"r{target + 1}..r{was}" if was > target + 1 else f"r{was}",
               "name": plan.name, "poses": len(plan.sheet["poses"]) if plan.sheet else len(plan.beats), "markers": len(plan.markers)})


@session_tool()
def remove_beat(beat_id: str) -> str:
    """Delete a beat. Anything referencing it (IK, locks, markers) must be re-pointed
    first or validation will reject the plan at solve time."""
    plan = S.require_plan()
    plan.beats.pop(plan.beat_index(beat_id))
    S.mark_dirty()
    return _j({"removed": beat_id, "order": [b.id for b in plan.beats]})


@session_tool()
def apply_pose_sequence(assignments: list[dict[str, str]]) -> str:
    """Assign poses to multiple beats at once: [{'beat_id':'h2_windup','pose':'hook_windup_l'}, ...].
    Use after compose_move to swap which poses a template uses, or to build custom
    sequences beat by beat."""
    plan = S.require_plan()
    for a in assignments:
        S.lib.pose(a["pose"])  # validate early with helpful error
        plan.beat(a["beat_id"]).pose = a["pose"]
    S.mark_dirty()
    return _j({"updated": [a["beat_id"] for a in assignments]})


@session_tool()
def apply_pose_fragments(beat_id: str, fragments: list[dict[str, Any]]) -> str:
    """Layer fragments onto ONE beat: [{'name':'crouch_deep','weight':1.0},
    {'name':'twist_right_side_fwd','weight':1.3}]. Weights >1 exaggerate.
    This is the main tool for customizing template poses without touching angles."""
    plan = S.require_plan()
    b = plan.beat(beat_id)
    for fr in fragments:
        S.lib.fragment(fr["name"])
        b.fragments.append(FragmentRef(name=fr["name"], weight=float(fr.get("weight", 1.0))))
    S.mark_dirty()
    return _j({"beat": beat_id, "fragments": [f"{f.name}x{f.weight}" for f in b.fragments]})


@session_tool()
def add_overlay(fragment: str, from_beat: str, to_beat: str, weight: float = 1.0) -> str:
    """Layer a fragment across a SPAN of beats - the upper/lower body layering tool.
    Examples: guard_arms_tight across recovery so the guard never drops; lean_forward
    across a whole rush; head_snap_right during a dodge."""
    plan = S.require_plan()
    S.lib.fragment(fragment)
    plan.overlays.append(
        Overlay(fragment=fragment, from_beat=from_beat, to_beat=to_beat, weight=weight)
    )
    S.mark_dirty()
    return _j(
        {"overlays": [f"{o.fragment}x{o.weight} {o.from_beat}->{o.to_beat}" for o in plan.overlays]}
    )


@session_tool()
def set_ik_targets(directives: list[dict[str, Any]]) -> str:
    """Drive effectors to semantic anchors over beat spans (REPLACES all current IK).
    Each: {'effector':'right_hand','from_beat':'h2_windup','to_beat':'h2_strike',
    'anchor':'enemy_head','offset':[0,0.2,0],'shape':'arc_right','bow':0.4}.
    Anchors are named points from the rig profile (enemy_chest, uppercut_exit,
    ground_front...; see create_rig_session output). The engine solves all joint
    rotations - you never specify angles. Use offset for fine placement in studs
    (character space: +X right, +Y up, -Z forward)."""
    plan = S.require_plan()
    rig = S.lib.rig(plan.rig)
    new = []
    for d in directives:
        rig.anchor(d["anchor"])
        rig.chain_for_effector(d["effector"])
        new.append(
            IKDirective(
                effector=d["effector"],
                from_beat=d["from_beat"],
                to_beat=d["to_beat"],
                anchor=d["anchor"],
                offset=tuple(d.get("offset", (0, 0, 0))),
                shape=d.get("shape", "straight"),
                bow=float(d.get("bow", 0.0)),
                keep_orientation=bool(d.get("keep_orientation", False)),
            )
        )
    plan.ik = new
    S.mark_dirty()
    return _j({"ik": [f"{d.effector} -> {d.anchor} {d.shape} bow={d.bow}" for d in plan.ik]})


@session_tool()
def apply_motion_path(
    effector: str,
    from_beat: str,
    to_beat: str,
    shape: str = "arc_up",
    bow: float = 0.4,
    anchor: Optional[str] = None,
) -> str:
    """Reshape (or create) an effector's travel path: shape in
    straight|arc_up|arc_down|arc_left|arc_right|arc_out, bow = bulge as a fraction
    of travel distance. Hooks/slashes want arcs; jabs/thrusts want straight.
    If an IK directive already covers this effector+span its arc is updated;
    otherwise provide 'anchor' to create one."""
    plan = S.require_plan()
    for d in plan.ik:
        if d.effector == effector and d.from_beat == from_beat and d.to_beat == to_beat:
            d.shape, d.bow = shape, bow
            S.mark_dirty()
            return _j({"updated": f"{effector} {from_beat}->{to_beat} {shape} bow={bow}"})
    if not anchor:
        return _j(
            {
                "error": "no existing IK directive for that span; pass 'anchor' to create one",
                "existing": [f"{d.effector} {d.from_beat}->{d.to_beat}" for d in plan.ik],
            }
        )
    S.lib.rig(plan.rig).anchor(anchor)
    plan.ik.append(
        IKDirective(
            effector=effector,
            from_beat=from_beat,
            to_beat=to_beat,
            anchor=anchor,
            shape=shape,
            bow=bow,
        )
    )
    S.mark_dirty()
    return _j({"created": f"{effector} -> {anchor} {shape} bow={bow}"})


@session_tool()
def lock_feet(spans: list[dict]) -> str:
    """Fit planted foot contacts over beat spans (REPLACES current locks):
    [{'foot':'left','from_beat':'ready','to_beat':'settle'}, ...].
    Optional fade_in/fade_out seconds blend acquisition/release. The measured sole
    anchor is captured at the end of acquisition; explicit anchor [x,y,z] and
    effector_offset override it. ground_y explicitly projects onto a surface.
    fade_placement='inside' (default) puts fades within the named span.
    fade_placement='outside' keeps the entire named span fully planted and uses
    adjacent frames for acquisition/release. The full plant starts at from_beat's
    start and ends at to_beat's end. Requested fades round outward to whole frames;
    their resolved durations keep those plant boundaries exact. They must fit in
    the existing clip; no clipping, loop wrapping or new frames are inferred.
    This lets longer transitions retain the plant window and capture pose.
    The result reports resolved frame windows and durations for every lock.
    orientation: auto (flat R15, free R6), flat, preserve, free. Optional
    root_adjustment='vertical', max_root_adjustment=.5 adjusts pelvis height
    within that stud limit. For rigid legs, contact_point='support' captures the
    lowest measured face/edge/corner and root_adjustment='translate' fits simultaneous
    contacts with a bounded visual root translation. root_adjustment='pose' instead
    prefers the authored leg orientations and plans free-leg clearance across the
    span; swing_clearance=.01 sets its additional floor margin in studs.
    Pose-mode root_smooth_seconds=.08 smooths added velocity and acceleration across
    the support span while preserving
    feasible reach, clearance and the cap; 0 disables it and 0.5 is the maximum.
    Open spans retain boundary poses; fades include fixed zero-strength endpoints
    and adjacent unchanged samples, without extending root edits outside the span.
    Matching loops use periodic smoothing.
    R6 clearance preserves a clear acquiring/releasing contact blend; only free
    feet receive swing_clearance above the floor. Intruding blends are still corrected.
    Both modes
    retain max_root_adjustment as a full XYZ cap and require rigid supports. They
    can change horizontal pose placement; gameplay travel stays authored. Large pose corrections, unreachable
    contacts and corner penetration are reported without stretching. Correction
    speed and acceleration are measured separately from the authored action. Review the
    whole motion, especially release and the free foot."""
    plan = S.require_plan()
    candidate = Plan.from_dict(plan.to_dict())
    candidate.foot_locks = [FootLock(**s) for s in spans]
    program=compile_plan(candidate, S.lib)
    windows=[]
    for i,(spec,lock) in enumerate(zip(candidate.foot_locks,program.locks)):
        duration=(lock.end-lock.start)/program.fps
        full_start,full_end=(1,0) if lock.fade_in>duration or lock.fade_out>duration else (
            lock.start+math.ceil(lock.fade_in*program.fps-1e-9),
            lock.end-math.ceil(lock.fade_out*program.fps-1e-9))
        windows.append(dict(index=i,foot=spec.foot,fade_placement=spec.fade_placement,
            start_frame=lock.start,end_frame=lock.end,
            full_strength_start_frame=full_start if full_start<=full_end else None,
            full_strength_end_frame=full_end if full_start<=full_end else None,
            fade_in_seconds=lock.fade_in,fade_out_seconds=lock.fade_out,fps=program.fps))
    S.plan = candidate
    S.mark_dirty()
    return _j({"locks": candidate.to_dict()['foot_locks'],
               "resolved_windows":windows,
               "next": "solve_animation then critique_motion and render_preview; inspect contact residuals and support"})


@session_tool()
def set_root_motion(
    kind: str,
    from_beat: str,
    to_beat: str,
    vector: list[float],
    mode: str = "both",
    ease: str = "expo_out",
) -> str:
    """Add whole-character travel: kind in lunge|dash|step|hop|recoil|drift, vector in
    canonical world units (+Y up; -Z is canonical forward). The vector does not
    rotate with the actor. For a turned or rolling character, measure its heading
    at a chosen upright pose and express the intended travel in fixed world axes.
    One-way kinds lunge/dash/step/drift finish at vector and remain there; hop and
    recoil return to zero. ease shapes the displacement, and declared hit-stop
    intervals freeze new travel without adding a second hold to baked clips.
    mode='visual' adds to the animated root; 'gameplay' emits a separate movement
    curve; 'both' writes the same displacement into both outputs. A game consumer
    must choose how these outputs drive movement to avoid applying travel twice.
    Contacts solve after visual travel, so review or refit affected plants/grips.
    ADDS a segment; edit the plan's root_motion list to replace/remove one."""
    plan = Plan.from_dict(S.require_plan().to_dict())
    plan.root_motion.append(
        RootMotionSeg(
            kind=kind,
            from_beat=from_beat,
            to_beat=to_beat,
            vector=tuple(vector),
            mode=mode,
            ease=ease,
        )
    )
    compile_plan(plan,S.lib)
    S.plan=plan
    S.mark_dirty()
    return _j(
        {
            "root_motion": [
                f"{r.kind} {r.vector} {r.from_beat}->{r.to_beat} ({r.mode})"
                for r in plan.root_motion
            ]
        }
    )


@session_tool()
def add_hit_pause(at_beat: str, frames: int = 3, decay: float = 0.5) -> str:
    """Insert hit-stop at a beat (usually a strike/contact): the timeline freezes for
    N frames with a decaying torso vibration, and everything after (including markers)
    shifts automatically. Light hits 2f, mediums 3f, finishers 4-6f."""
    plan = S.require_plan()
    plan.hit_pauses.append(HitPause(at_beat=at_beat, frames=frames, decay=decay))
    S.mark_dirty()
    return _j({"hit_pauses": [f"{h.frames}f @ {h.at_beat}" for h in plan.hit_pauses]})


@session_tool()
def add_markers(markers: list[dict[str, Any]]) -> str:
    """Attach Roblox animation-event markers to beats (ADDS):
    [{'at_beat':'h2_strike','name':'VFX','value':'speed_lines','offset':0.0}, ...].
    offset is seconds relative to the beat's pose-reached moment. Markers ride beats,
    so retimes and hit pauses keep them in sync. See animmcp://docs/marker-vocabulary
    for the standard names (SFX, VFX, Hit, HitboxOn/Off, CameraShake, CancelOpen...).
    A Hit makes its pose a strike: a straight (R6) arm reaching into it may then take
    another path there (over the top); the result lists any limb paths that changed.
    effector ('right_hand', 'left_hand', 'right_foot', 'left_foot') names the striking limb
    of the marker's pose; without one a Hit is measured on the limb that drove furthest into
    it, and the result's hits say which limb each Hit is on and whether it was inferred."""
    plan = copy.deepcopy(S.require_plan())
    hits = any(m.get("name") == "Hit" for m in markers)
    before = compile_plan(plan, S.lib) if hits else None
    for m in markers:
        beat = plan.beat(m["at_beat"])
        if "effector" in m:
            from .workbench import effector_tags

            beat.tags = effector_tags(beat.tags, m["effector"], S.lib.rig(plan.rig))
        plan.markers.append(
            MarkerSpec(
                at_beat=m["at_beat"],
                name=m["name"],
                value=str(m.get("value", "")),
                offset=float(m.get("offset", 0.0)),
            )
        )
    after = compile_plan(plan, S.lib)
    S.plan = plan
    S.mark_dirty()
    out = {"markers": [_marker_label(m) for m in plan.markers], **_route_changes(before, after)}
    if after.hits:
        out["hits"] = [dict(beat=h["beat"], value=h["index"], effector=h["effector"],
                            **({"inferred": True} if h.get("inferred") else {})) for h in after.hits]
    return _j(out)


def _route_changes(before: Optional[Program], after: Program) -> dict:
    """The limb paths a marker edit changed (a Hit makes its pose a strike, and a straight arm
    striking from low goes over the top), as {"limb_paths_changed": [...]} or {}."""
    if before is None:
        return {}
    old = {(r["beat"], r["control"]): r for r in before.routes}
    new = {(r["beat"], r["control"]): r for r in after.routes}
    changed = []
    for key in sorted(set(old) | set(new)):
        was, now = old.get(key), new.get(key)
        if was is not None and now is not None and was["path"] == now["path"]:
            continue
        row = dict(beat=key[0], control=key[1], path=now["path"] if now else "direct",
                   was=was["path"] if was else "direct")
        if now is not None and now.get("reason"):
            row["why"] = now["reason"]
        changed.append(row)
    return {"limb_paths_changed": changed} if changed else {}


def _marker_label(m: MarkerSpec) -> str:
    return f"{m.name}@{m.at_beat}+{m.offset}s" + (f"={m.value}" if m.value else "")


def _find_markers(plan: Plan, at_beat: str, name: str, value: Optional[str]) -> list[int]:
    return [i for i, m in enumerate(plan.markers)
            if m.at_beat == at_beat and m.name == name and (value is None or m.value == str(value))]


@session_tool()
def update_marker(
    at_beat: str,
    name: str,
    value: Optional[str | float] = None,
    occurrence: int = 0,
    new_at_beat: Optional[str] = None,
    new_name: Optional[str] = None,
    new_value: Optional[str | float] = None,
    new_offset: Optional[float] = None,
) -> str:
    """Change one existing marker in place. It is found by at_beat and name (and value, when
    given); occurrence picks among several matches (0 = first). new_at_beat / new_name /
    new_value / new_offset (seconds from the beat's pose-reached moment) set those fields;
    omitted ones keep their values. Markers stay attached to beats, so retimes keep them in sync."""
    plan = copy.deepcopy(S.require_plan())
    # a marker's value is text in the file; a number (an intensity, a hit index) is written as it reads
    value, new_value = (None if v is None else v if isinstance(v, str) else f"{v:g}" for v in (value, new_value))
    found = _find_markers(plan, at_beat, name, value)
    if not found:
        raise ValueError(f"no marker {name!r} at beat {at_beat!r}" + (f" with value {value!r}" if value is not None else "")
                         + f"; markers: {[_marker_label(m) for m in plan.markers]}")
    if type(occurrence) is not int or not 0 <= occurrence < len(found):
        raise ValueError(f"occurrence must be 0..{len(found) - 1} ({len(found)} matching markers)")
    marker = plan.markers[found[occurrence]]
    before = compile_plan(plan, S.lib) if "Hit" in (marker.name, new_name) else None
    if new_at_beat is not None:
        plan.beat(new_at_beat)
        marker.at_beat = new_at_beat
    if new_name is not None:
        if not str(new_name).strip():
            raise ValueError("new_name must not be empty")
        marker.name = str(new_name)
    if new_value is not None:
        marker.value = str(new_value)
    if new_offset is not None:
        if not isinstance(new_offset, (int, float)) or isinstance(new_offset, bool) or not math.isfinite(new_offset):
            raise ValueError("new_offset must be finite seconds")
        marker.offset = float(new_offset)
    after = compile_plan(plan, S.lib)
    S.plan = plan
    S.mark_dirty()
    return _j({"updated": _marker_label(marker), "markers": [_marker_label(m) for m in plan.markers],
               **_route_changes(before, after)})


@session_tool()
def remove_markers(markers: list[dict[str, Any]]) -> str:
    """Remove markers: [{at_beat, name, value (optional)}]. Each entry removes every marker that
    matches it; an entry that matches nothing is an error and nothing is removed."""
    plan = copy.deepcopy(S.require_plan())
    doomed: set[int] = set()
    for entry in markers:
        if not isinstance(entry, dict) or "at_beat" not in entry or "name" not in entry:
            raise ValueError("each entry is {at_beat, name, value?}")
        found = _find_markers(plan, entry["at_beat"], entry["name"], entry.get("value"))
        if not found:
            raise ValueError(f"no marker {entry['name']!r} at beat {entry['at_beat']!r}; "
                             f"markers: {[_marker_label(m) for m in plan.markers]}")
        doomed.update(found)
    removed = [_marker_label(plan.markers[i]) for i in sorted(doomed)]
    before = compile_plan(plan, S.lib) if any(plan.markers[i].name == "Hit" for i in doomed) else None
    plan.markers = [m for i, m in enumerate(plan.markers) if i not in doomed]
    after = compile_plan(plan, S.lib)
    S.plan = plan
    S.mark_dirty()
    return _j({"removed": removed, "markers": [_marker_label(m) for m in plan.markers],
               **_route_changes(before, after)})


@session_tool()
def apply_timing_profile(profile: str, time_scale: float = 1.0) -> str:
    """Switch the rhythm: profile from list_styles_and_timing (snappy_m1, anime_rush,
    heavy_single, weighty_realistic). time_scale globally stretches profile durations
    (0.8 = 20% faster). Beats with explicit dur keep it."""
    S.lib.timing_profile(profile)
    plan = S.require_plan()
    plan.timing_profile = profile
    plan.time_scale = time_scale
    S.mark_dirty()
    return _j({"timing_profile": profile, "time_scale": time_scale})


@session_tool()
def apply_style_modifiers(
    base: Optional[str] = None, overrides: Optional[dict[str, float]] = None
) -> str:
    """Tune the feel: optionally switch the base style preset and/or override
    individual sliders, e.g. {'exaggeration':0.8,'overshoot':0.5,'drag_frames':2.0,
    'contact_hold_extra':0.06,'arc_bias':0.4,'vibration':0.7}. Overrides MERGE into
    existing ones. See list_styles_and_timing for parameter docs."""
    plan = S.require_plan()
    if base:
        S.lib.style(base)
        plan.style.base = base
    if overrides:
        plan.style.overrides.update(overrides)
    S.mark_dirty()
    return _j({"style": plan.style.base, "overrides": plan.style.overrides})


# ============================================================== solve & iterate
def _beat_frame_report(beat_frames: dict) -> Any:
    """The beat -> frame map, or a summary when the clip has a key on every frame
    (imported or generated motion): hundreds of "f12": 12 lines tell nothing.
    Hit pauses move later frames; each move is listed once."""
    if len(beat_frames) <= 48 or not all(re.fullmatch(r"f\d+", beat) for beat in beat_frames):
        return beat_frames
    ordered = sorted(beat_frames.items(), key=lambda item: int(item[0][1:]))
    shifts, offset = [], 0
    for beat, frame in ordered:
        if frame - int(beat[1:]) != offset:
            offset = frame - int(beat[1:])
            shifts.append({"from": beat, "plays_frames_later": offset})
    if len(shifts) > 12:
        return beat_frames
    report = {"per_frame_keys": len(ordered), "first": ordered[0][0], "last": ordered[-1][0],
              "note": "one beat per frame, named f<source frame>"}
    if shifts:
        report["shifted"] = shifts
    return report


@session_tool()
def solve_animation(verbose: bool = False) -> str:
    """Compile the plan and solve it in the engine: timing resolution, pose
    composition, easing curves, IK to anchors, foot locking, hit-pause expansion,
    follow-through drag - then bake to per-frame samples. Returns solve stats,
    compiler warnings and the resolved beat->frame map. Optional: every tool that reads the
    motion solves a changed plan itself, and an edit with review=true returns the review too;
    call this only for the solve report. Warnings are those new since the parent
    revision (warnings_worsened, warnings_resolved and warnings_unchanged say the rest);
    verbose=true lists every one."""
    prog, bake = S.ensure_solved()
    changes = S.change_report(prog, verbose)
    changes["warnings"] = changes["warnings"] + S.compose_warnings
    plants = [{k: d[k] for k in WORLD_PLANT_KEYS if k in d} for d in bake.diagnostics if d.get("kind") == "world_plant"]
    return _j(
        {
            "engine": bake.engine,
            "frames": bake.frames,
            "seconds": round((bake.frames - 1) / bake.fps, 3),
            "fps": bake.fps,
            "beat_frames": _beat_frame_report(prog.beat_frames),
            "hits": prog.hits,
            **changes,
            **({"world_plants": plants} if plants else {}),
        }
    )


@session_tool()
def render_preview(
    mode: str = "review",
    views: Optional[list[str]] = None,
    frames: Optional[list[int]] = None,
    every_n: int = 0,
    window: Optional[list[float]] = None,
    reach_envelope: Optional[list[str]] = None,
) -> list:
    """Look at the solved motion. mode 'review' (default, fast, any engine) returns
    two images: (1) key poses in side and front views, labelled with frame, time,
    beat, markers and hit-stops; (2) a motion summary: onion-skinned key poses with
    hand/foot/head/pelvis trails (one dot per frame shows spacing; large dots are
    beat keys) and a speed graph (flat = hold, spike = snap/pop, ramp = ease).
    views: any of side, front, back, left, top, three_quarter, three_quarter_left, low_side (low, 50 deg off
    the front, where straight arms can read as a T-pose) (default side+front);
    frames: explicit frames to show (default: beat keys, Hit frames, first/last).
    window: [start_s, end_s] reviews one section of a long clip (frames, trails and
    the speed graph). Orange = character's right, blue = left. Part boxes are
    measured bounds, not the final skin. mode 'strip' (fast, any engine) is an evenly timed
    filmstrip (every_n = how many columns, default 12; or frames) with a square per foot under each
    column, filled while that foot stands: holds, snaps and foot contacts read directly. mode
    'loop' is for a looping clip: the strip, the frames either side of the seam in play order (a pop
    shows as a jump between two neighbouring columns), seam numbers, and a video of three times
    round. mode 'playback' writes a multi-view video of the clip (views side by side, any engine)
    for a person to watch. mode 'contact_sheet' renders the engine scene (Blender shows
    sourced skins), 'gif' animates, 'mp4' (Blender) gives real-time playback.
    every_n applies to those engine modes. reach_envelope ['right_hand', ...] draws each
    hand's reach around its shoulder in the review views (a rigid arm's hand lands only on that
    circle). Always look before exporting."""
    prog, bake = S.ensure_solved()
    plan = S.require_plan()
    out_dir = os.path.join(_export_root(), plan.name, "preview")
    if mode == "review":
        from .review_render import render_review

        rig = S.lib.rig(plan.rig)
        span = None
        if window is not None:
            if len(window) != 2 or not all(isinstance(t, (int, float)) and not isinstance(t, bool)
                                           and math.isfinite(t) for t in window):
                raise ValueError("window must be [start_seconds, end_seconds] with finite numbers")
            span = (round(window[0] * bake.fps), round(window[1] * bake.fps))
        files = render_review(rig, prog, bake, out_dir, plan.name,
                              views=views or ["side", "front"], frames=frames, window=span,
                              reach_envelope=reach_envelope)
        info = {
            "files": {k: files[k] for k in ("review_sheet", "motion_overview")},
            "frames_shown": files["frames"],
            "window_frames": files["window"],
            "beat_frames": _beat_frame_report(prog.beat_frames),
            "evidence_kind": "schematic_review",
            "tip": "Check silhouettes and arcs in the side view, spacing dots and the speed graph; "
                   "then critique_motion. Playback on the real model is still unverified.",
        }
        if rig.raw.get("mesh_source"):
            info["skin"] = ("this rig has an imported skin; the review draws its skeleton - use "
                            "mode='contact_sheet' or 'mp4' (Blender) to see the actual mesh")
        return [Image(path=files["review_sheet"]), Image(path=files["motion_overview"]), _j(info)]
    if mode in ("strip", "loop", "playback"):
        from . import playback_render

        rig = S.lib.rig(plan.rig)
        result: list = []
        files: dict[str, Any] = {}
        info: dict[str, Any] = {"evidence_kind": "schematic_review"}
        if mode in ("strip", "loop"):
            path = os.path.join(out_dir, f"{plan.name}_strip.png")
            shown = playback_render.strip(rig, prog, bake, path, views=views or ["side", "front"], frames=frames,
                                          count=every_n if every_n > 1 else 12)
            files["strip"] = path
            info["frames_shown"] = shown
            result.append(Image(path=path))
        if mode == "loop":
            from . import leg_report

            path = os.path.join(out_dir, f"{plan.name}_seam.png")
            info["seam_frames"] = playback_render.seam_strip(rig, prog, bake, path, views=views or ["side", "front"])
            files["seam"] = path
            result.append(Image(path=path))
            info["seam"] = leg_report.seam(rig, bake)
            if not plan.loop:
                info["note"] = "this clip is not marked as a loop (make_loop makes one)"
        if mode in ("loop", "playback"):
            path = os.path.join(out_dir, f"{plan.name}_playback.mp4")
            video = playback_render.playback(rig, prog, bake, path, views=views or ["three_quarter", "side", "front"],
                                             repeat=3 if mode == "loop" else 1)
            files["video"] = video["file"]
            info["video"] = {k: v for k, v in video.items() if k != "file"}
        info["files"] = files
        info["tip"] = ("Columns of a strip are evenly timed: equal poses are a hold, a big change is a snap. "
                       "The video is for a person to watch; playback on the real model is still unverified.")
        result.append(_j(info))
        return result
    if mode not in ("contact_sheet", "gif", "mp4", "both"):
        raise ValueError("mode must be review, strip, loop, playback, contact_sheet, gif or mp4")
    S.ensure_engine()
    # A resumed session has a persisted bake but no live Blender scene.
    S.load_engine(prog)
    files = S.engine.preview(out_dir, mode=mode, every_n=every_n)
    if mode == "mp4" and not files.get("mp4"):
        if bake.engine == "blender":
            raise ValueError("Blender returned no video; read the session's engine log (get_session_status)")
        raise ValueError(
            f"mode 'mp4' renders through Blender, and this session solves with the {bake.engine} engine, "
            "so no video was made. Use mode 'gif' here, or start the session with engine='blender'."
        )
    result: list = []
    sheet = files.get("contact_sheet")
    if sheet and os.path.isfile(sheet):
        result.append(Image(path=sheet))
    result.append(
        _j(
            {
                "files": files,
                "frames": bake.frames,
                "evidence_kind": "offline_render"
                if bake.engine == "blender"
                else "schematic_preview",
                "tip": "Inspect timing, intent, silhouettes and contacts; runtime playback remains unverified",
            }
        )
    )
    return result


CONTACT_SUMMARY_KEYS = ("id", "kind", "source", "status", "max_error", "max_orientation_error_deg",
                        "tolerance", "failed_frames_count", "unreachable_frames_count",
                        "full_strength_frames", "transition_frames", "max_root_adjustment")
WORLD_PLANT_KEYS = ("id", "foot", "status", "failed_because", "warnings", "steps", "shuffles", "max_slide",
                    "max_twist_deg", "max_vertical_error", "max_step_lift", "shuffle_travel", "max_shuffle_hover",
                    "release_frames", "eases_onto_floor", "held_through", "both_feet_up", "feet_crossed",
                    "max_leg_overlap", "max_step_speed", "max_step_turn_deg")


def _compact_critique(report: dict[str, Any]) -> dict[str, Any]:
    """The decision-relevant part of a review; detail=true returns everything."""
    out = dict(report)
    out["constraint_metrics"] = [
        {k: d[k] for k in CONTACT_SUMMARY_KEYS if k in d}
        | ({"failed_frames": d["failed_frames"][:12]} if d.get("failed_frames") else {})
        | ({k: d[k] for k in WORLD_PLANT_KEYS if k in d} if d.get("kind") == "world_plant" else {})
        for d in report.get("constraint_metrics", [])
    ]
    stats = {}
    for key, value in report.get("stats", {}).items():
        if isinstance(value, list):
            stats[key] = [
                {k: v for k, v in item.items() if not isinstance(v, (list, dict))}
                if isinstance(item, dict) else item
                for item in value[:6]
            ]
        else:
            stats[key] = value
    out["stats"] = stats
    out.pop("deprecated_fields", None)
    return out


@session_tool()
def critique_motion(thresholds: Optional[dict[str, float]] = None, detail: bool = False, verbose: bool = False) -> str:
    """Two reviews of the solved motion.
    1) Mechanical: finite samples, joint pops, declared limits, contact residuals
    (plants, grips, aims), ground clearance, loop seams and export rules ->
    mechanical_status and findings (fails block export unless forced).
    2) Craft: animator's notes measured from the motion - anticipation, spacing
    pops, ease, dead holds, overlap (everything stopping at once), arcs, twinning,
    balance, foot skating, strike power chain (hips before hands) and impact
    timing - each with frames, why it matters and a concrete edit. Craft notes are
    advisory and never block export; 'working' lists what already reads well.
    detail=true returns full contact diagnostics. Numbers are not eyes: also look
    at render_preview, and judge notes against the intended style.
    With a scene context (set_scene_context) feet and ground are measured on the game's
    floor, and held frames of the clock's slow-motion windows (at most 6 per window) are
    checked through the game's cameras for grip visibility, overlap, facing and framing,
    with this revision standing in for its clip (scene_holds; flags become
    scene_readability findings). Span tags (span_tags) say where checks change.
    The first critique of a clip lists everything. After that only what changed is
    spelled out: every fail and the mechanical status in full, other findings and craft
    notes in full when new or worsened since the parent revision, and the unchanged
    ones by key (findings_unchanged, craft.unchanged; changes summarises).
    verbose=true or detail=true returns everything.
    legs: what the feet do, measured on the solved frames (see inspect_legs): share of the clip
    each foot stands, slide while standing, sink, largest tilt from vertical, stance spread,
    crossed feet, and for a loop the pose and speed jump at the seam; lines starting '!' are
    what a viewer would notice."""
    return _j(_critique_shown(thresholds, detail, verbose)[0])


def _critique_shown(thresholds=None, detail: bool = False, verbose: bool = False) -> tuple[dict, bool]:
    """The review critique_motion returns (what changed since the parent revision, or everything on
    a clip's first review), and whether this was that first review."""
    prog, bake = S.ensure_solved()
    plan = S.require_plan()
    rig = S.lib.rig(plan.rig)
    report = _critique_report(plan, prog, bake, rig, S.session_id, S.revision, S.provenance()["source_hash"],
                              thresholds)
    S.last_critique = report
    legs = None
    try:
        from . import leg_report

        from .performance_tools import loop_travel

        measured = leg_report.measure(rig, bake, loop=plan.loop, travel=loop_travel(plan),
                                      moving=leg_report.declared_moves(prog))
        if measured.get("feet"):
            legs = leg_report.summary(measured, "").split("\n")[1:]
    except Exception as error:  # a rig the leg measures do not fit must not break the review
        legs = [f"not measured: {error}"]
    clip = f"{plan.name}|{plan.rig}"
    first = S.shown_critique != clip  # nothing of this clip has been critiqued for the author yet
    S.shown_critique = clip
    # detail has always meant the whole report; so does the first critique of a clip
    shown = _critique_changes(report, prog, verbose or detail or first, first=first)
    shown = shown if detail else _compact_critique(shown)
    if legs:
        shown = dict(shown, legs=legs)
    return shown, first


LOOKS = ("keys", "motion", "strip")


def _look(look: str, views: Optional[list[str]] = None) -> list:
    """Pictures of the solved clip by name: 'keys' (key poses in each view), 'motion' (onion skin,
    trails, speed graph), 'strip' (evenly timed filmstrip with foot contacts); joined with '+'."""
    wanted = [part.strip() for part in re.split(r"[+, ]+", look or "") if part.strip()]
    unknown = [part for part in wanted if part not in LOOKS]
    if unknown:
        raise ValueError(f"look is any of {list(LOOKS)} joined with '+', not {unknown}")
    if not wanted:
        return []
    prog, bake = S.ensure_solved()
    plan = S.require_plan()
    rig = S.lib.rig(plan.rig)
    out_dir = os.path.join(_export_root(), plan.name, "preview")
    images = []
    if "keys" in wanted or "motion" in wanted:
        from .review_render import render_review

        files = render_review(rig, prog, bake, out_dir, plan.name, views=views or ["side", "front"])
        images += [Image(path=files[key]) for name, key in (("keys", "review_sheet"), ("motion", "motion_overview"))
                   if name in wanted]
    if "strip" in wanted:
        from . import playback_render

        path = os.path.join(out_dir, f"{plan.name}_strip.png")
        playback_render.strip(rig, prog, bake, path, views=views or ["side", "front"], count=12)
        images.append(Image(path=path))
    return images


def _review(review: bool = True, look: str = "", verbose: bool = False, views: Optional[list[str]] = None):
    """(lines, images) for the session in context: the review as lines when asked, and the pictures."""
    from . import motion_readout

    images = _look(look, views)
    if not review:
        return [], images
    shown, first = _critique_shown(verbose=verbose)
    prog, _ = S.ensure_solved()
    return motion_readout.digest(shown, S.require_plan().name, S.revision, hits=prog.hits, full=first or verbose), images


registry.review_hook = _review


@session_tool()
def review_motion(look: str = "", verbose: bool = False, views: Optional[list[str]] = None) -> Any:
    """Review the clip as it stands, in one reply: solve it if it changed, then the status, each
    finding and craft note that is new or worse since the last review on one line (frames, limb, what
    is wrong, the edit or fix), counts for what did not change, what the legs do, and with look the
    pictures. The same review comes back from any editing tool called with review=true, so after an
    edit this is not needed.
    look: 'keys' (key poses), 'motion' (onion skin, trails, speed graph), 'strip' (evenly timed
    filmstrip with a square per standing foot); join with '+'. views: side, front, back, top,
    three_quarter... (default side and front). verbose=true lists every finding and note, why each
    matters and what already works (a clip's first review does too). critique_motion returns the
    same review as a full JSON report; render_preview has the other picture modes."""
    if S.require_plan().sheet:  # made with animate: reviewed the way animate and edit do
        images = [im for part in re.split(r"[+, ]+", look or "") if part for im in STAGE["pictures"]({"motion": "arcs"}.get(part, part))]
        return [*images, Plain(STAGE["notes"](20 if verbose else 6))]
    lines, images = _review(True, look, verbose, views)
    return [*images, Plain("\n".join(lines))] if images else Plain("\n".join(lines))


@session_tool()
def repair_animation(fixes: Optional[list[dict[str, Any]]] = None, auto: bool = False) -> str:
    """Apply mechanical fixes to the PLAN and re-solve + re-critique in one call.
    fixes: [{'id':'pin_feet'}, {'id':'retime_beat','args':{'beat_id':'h2_windup','dur':0.18}}].
    auto=true applies every fix suggested by the last critique's findings (as before; craft notes'
    fixes are never automatic). Fix ids: pin_feet, retime_strikes, add_contact_hold,
    increase_extension, retime_beat, clamp_reach, smooth_root, align_hit_markers, close_loop,
    clear_self_collision (from a self_collision craft note: pass the note's fix in fixes; the
    result's clearance says how clear the parts now are, as the character shows them). The
    re-critique includes craft. Taste problems (boring choreography, wrong style) are yours to fix
    via plan edits - this tool only handles mechanics."""
    plan = S.require_plan()
    applied: list[str] = []
    todo = list(fixes or [])
    if auto and S.last_critique:
        seen = {json.dumps(f, sort_keys=True) for f in todo}
        for fd in S.last_critique.get("findings", []):
            fx = fd.get("fix")
            if fx and json.dumps(fx, sort_keys=True) not in seen:
                todo.append(fx)
                seen.add(json.dumps(fx, sort_keys=True))
    if not todo:
        return _j(
            {"applied": [], "note": "nothing to fix (pass fixes or auto=true after a critique)"}
        )
    turning = [fx for fx in todo if fx.get("id") == "clear_self_collision"]
    if turning:  # a fix taken from an earlier critique is checked against what the limb holds now
        from .craft import held_fix
        from .scene_context import scene_anchors

        prog, bake = S.ensure_solved()
        source = S.provenance()["source_hash"]
        held = scene_anchors(S.session_id, prog.fps, prog.frames)
        for fx in turning:
            made_on = (fx.get("args") or {}).get("source_hash")
            if made_on is not None and made_on != source:
                raise ValueError("clear_self_collision refused: the fix was worked out on an earlier version of this "
                                 "clip; critique again and pass the new note's fix. Nothing was changed")
            why = held_fix(bake, prog, plan, S.lib.rig(plan.rig), fx, held)
            if why:
                raise ValueError(f"clear_self_collision refused: {why}. Nothing was changed")
    for fx in todo:
        applied.append(
            f"{fx['id']}: " + repair.apply_fix(plan, fx["id"], fx.get("args"), S.last_critique)
        )
    S.mark_dirty()
    prog, bake = S.ensure_solved()
    rig = S.lib.rig(plan.rig)
    S.last_critique = _critique_report(plan, prog, bake, rig, S.session_id, S.revision, S.provenance()["source_hash"])
    craft = S.last_critique.get("craft") or {}
    from .craft import visible_clearance

    clearance = [dict(joint=fx["args"]["joint"], part=fx["args"]["part"], other=fx["args"]["other"],
                      frames=fx["args"]["frames"],
                      **(visible_clearance(bake, prog, plan, rig, fx["args"]["part"], fx["args"]["other"],
                                           fx["args"]["frames"]) or {}))
                 for fx in todo if fx.get("id") == "clear_self_collision" and isinstance(fx.get("args"), dict)
                 and {"part", "other", "frames", "joint"} <= set(fx["args"])]
    return _j(
        {
            **({"clearance": clearance} if clearance else {}),
            "applied": applied,
            "mechanical_status": S.last_critique["mechanical_status"],
            "remaining_fails": S.last_critique["fails"],
            "remaining_findings": [
                f["gate"] + ": " + f["message"] for f in S.last_critique["findings"]
            ][:10],
            "craft": craft.get("summary"),
            "remaining_craft": [n["principle"] + ": " + n["observation"] for n in craft.get("notes", [])][:10],
        }
    )


@session_tool()
def bake_animation() -> str:
    """Force a fresh solve+bake and report bake statistics (frames, per-joint key
    sample counts). solve_animation/critique/export all bake lazily - you rarely
    need this except to confirm determinism or refresh after engine switches."""
    S.mark_dirty()
    prog, bake = S.ensure_solved()
    return _j(
        {
            "engine": bake.engine,
            "frames": bake.frames,
            "joints": len(bake.joints),
            "fps": bake.fps,
            "root_travel": round(
                sum(abs(bake.root_pos[-1][i] - bake.root_pos[0][i]) for i in range(3)), 3
            ),
        }
    )


# ============================================================== export tools
@session_tool()
def export_for_roblox(
    formats: Optional[list[Literal["json", "fbx", "blend"]]] = None,
    tolerance_deg: float = 0.7,
    config_overrides: Optional[dict[str, Any]] = None,
    serve: bool = True,
    force: bool = False,
    position_tolerance: float = .002,
) -> str:
    """Export everything Roblox needs into exports/<move>/: anim.json (KeyframeSequence
    data with quaternion poses + markers, consumed by the Studio companion plugin),
    markers sidecar, combat config JSON + CombatConfig.luau. formats accepts 'json'
    (always included), 'fbx' and 'blend'. FBX/BLEND require the Blender engine;
    unsupported formats or unavailable engines are rejected before writing files.
    Import the JSON with import_animation_to_studio for a native KeyframeSequence.
    Refuses if the last critique had failing gates unless
    force=true. serve=true starts a localhost file server the Studio plugin can pull
    from (it defaults to /latest/anim.json). tolerance_deg controls angular reduction.
    position_tolerance (default .002 studs) refines keys to preserve sampled world
    joints, measured part bounds, tips and contact points at baked frames and half
    frames. Part bounds remain protected after contacts are baked into a sequence.
    Export stats report residual reduction error; this is not collision or artistic approval."""
    requested = list(dict.fromkeys(formats or ["json"]))
    unknown = [fmt for fmt in requested if fmt not in ("json", "fbx", "blend")]
    if unknown:
        raise ValueError(f"Unsupported export formats: {unknown}. Use json, fbx or blend; "
                         "import_animation_to_studio creates native KeyframeSequences from JSON.")
    extra_formats = [fmt for fmt in requested if fmt != "json"]
    plan = S.require_plan()
    if extra_formats:
        S.ensure_engine()
        if S.engine_name != "blender":
            raise ValueError(f"Export formats {extra_formats} require the Blender engine; "
                             "use formats=['json'] for the current engine.")
    prog, bake = S.ensure_solved()
    if S.last_critique is None:
        rig = S.lib.rig(plan.rig)
        S.last_critique = critique_mod.critique(bake, prog, plan, rig)
    if S.last_critique["fails"] > 0 and not force:
        return _j(
            {
                "exported": False,
                "blocked_by": [
                    f["message"] for f in S.last_critique["findings"] if f["severity"] == "fail"
                ],
                "hint": "repair_animation(auto=true) or export_for_roblox(force=true)",
            }
        )
    rig = S.lib.rig(plan.rig)
    files = export_all(
        _export_root(),
        bake,
        prog,
        plan,
        S.lib,
        rig,
        tol_deg=tolerance_deg,
        config_overrides=config_overrides,
        provenance=S.provenance(),
        position_tolerance=position_tolerance,
    )
    if extra_formats:
        S.load_engine(prog)
    for fmt in extra_formats:
        if fmt == "fbx":
            files["fbx"] = S.engine.export_fbx(
                os.path.join(_export_root(), plan.name, f"{plan.name}.fbx")
            )
        elif fmt == "blend":
            files["blend"] = S.engine.save_blend(
                os.path.join(_export_root(), plan.name, f"{plan.name}.blend")
            )
        if not files.get(fmt) or not Path(files[fmt]).is_file():
            raise RuntimeError(f"The Blender engine did not produce the requested {fmt} file")
    out: dict[str, Any] = {
        "exported": True,
        "formats": ["json", *extra_formats],
        "files": files,
        "mechanical_status": S.last_critique["mechanical_status"],
    }
    if serve:
        url = http_serve.serve_exports(_export_base()) + "/" + S.session_id + f"/r{S.revision}"
        out["studio_plugin_urls"] = {
            "latest": f"{url}/latest/anim.json",
            "this_move": f"{url}/{plan.name}/{plan.name}.anim.json",
            "combat_config": f"{url}/{plan.name}/{plan.name}.combat_config.json",
        }
    return _j(out)


@session_tool()
def create_marker_sidecar() -> str:
    """Regenerate just the marker sidecar JSON (timeline of all markers with times,
    frames, hits and hit-pause spans) - for gameplay programmers who want event data
    without re-exporting the animation."""
    plan = S.require_plan()
    prog, bake = S.ensure_solved()
    sidecar = build_marker_sidecar(prog, plan, bake.fps, bake.frames)
    path = os.path.join(_export_root(), plan.name, f"{plan.name}.markers.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sidecar, f, indent=2)
    return _j({"file": path, "sidecar": sidecar})


@session_tool()
def generate_combat_config(overrides: Optional[dict[str, Any]] = None) -> str:
    """Regenerate the combat config (hit windows from markers, damage/knockback from
    the strike catalog, hit pause, cancel windows, root-motion samples, sfx/vfx maps)
    plus the CombatConfig.luau module. overrides merge into the JSON root, e.g.
    {'baseDamage': 7, 'walkSpeedMult': 0.4, 'cooldown': 2.5}."""
    plan = S.require_plan()
    prog, _ = S.ensure_solved()
    cfg = build_combat_config(prog, plan, S.lib, overrides)
    d = os.path.join(_export_root(), plan.name)
    os.makedirs(d, exist_ok=True)
    pj = os.path.join(d, f"{plan.name}.combat_config.json")
    with open(pj, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    pl = os.path.join(d, "CombatConfig.luau")
    with open(pl, "w", encoding="utf-8") as f:
        f.write(emit_combat_config_luau(cfg))
    return _j({"files": [pj, pl], "config": cfg})


# ============================================================== advanced
@session_tool()
def make_variants(count: int = 3, mutation: float = 0.5) -> str:
    """Generate combo variants from the current plan for M1 chains that shouldn't
    feel identical every time: deterministic mutations of timing (cadence jitter),
    style sliders, and mirrored strike substitutions. Writes each variant plan to
    exports/<name>_variants/ and returns summaries - load one with set_plan, then
    solve/critique/export it under its own name."""
    plan = S.require_plan()
    out_dir = os.path.join(_export_root(), f"{plan.name}_variants")
    os.makedirs(out_dir, exist_ok=True)
    summaries = []
    base = plan.to_dict()
    for i in range(count):
        rng = random.Random(int(digest(plan.name)[:8], 16) | (i + 1) << 32)
        v = Plan.from_dict(json.loads(json.dumps(base)))
        v.name = f"{plan.name}_v{i + 1}"
        changes = []
        v.time_scale = round(
            plan.time_scale * (1.0 + rng.uniform(-0.08, 0.10) * (0.5 + mutation)), 3
        )
        changes.append(f"time_scale {v.time_scale}")
        ex = round(
            min(
                1.0,
                max(
                    0.0,
                    float(v.style.overrides.get("exaggeration", 0.55))
                    + rng.uniform(-0.12, 0.18) * mutation,
                ),
            ),
            2,
        )
        v.style.overrides["exaggeration"] = ex
        changes.append(f"exaggeration {ex}")
        if mutation > 0.3 and rng.random() < 0.6:
            cands = [
                b
                for b in v.beats
                if b.role in ("windup", "strike", "contact")
                and b.pose
                and (b.pose.endswith("_l") or b.pose.endswith("_r"))
                and "finisher" not in b.tags
            ]
            hits = sorted({t for b in cands for t in b.tags if t.startswith("hit:")})
            if hits:
                target_hit = rng.choice(hits)
                for b in v.beats:
                    if (
                        target_hit in b.tags
                        and b.pose
                        and (b.pose.endswith("_l") or b.pose.endswith("_r"))
                    ):
                        b.pose = b.pose[:-2] + ("_r" if b.pose.endswith("_l") else "_l")
                for d in v.ik:
                    bt = next((b for b in v.beats if b.id == d.to_beat), None)
                    if bt and target_hit in bt.tags:
                        d.effector = (
                            "right_hand"
                            if d.effector == "left_hand"
                            else "left_hand"
                            if d.effector == "right_hand"
                            else "right_foot"
                            if d.effector == "left_foot"
                            else "left_foot"
                        )
                        if d.shape in ("arc_left", "arc_right"):
                            d.shape = "arc_right" if d.shape == "arc_left" else "arc_left"
                changes.append(f"mirrored {target_hit}")
        path = os.path.join(out_dir, f"{v.name}.plan.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(v.to_dict(), f, indent=2)
        summaries.append({"name": v.name, "file": path, "changes": changes})
    return _j({"variants": summaries,
               "load_with": "set_plan(plan_json=<contents of a variant file>) in this or a new session"})


@session_tool()
def save_as_reference(
    name: Optional[str] = None, tags: Optional[list[str]] = None, notes: Optional[list[str]] = None
) -> str:
    """Promote the current solved animation into the reference database so future
    sessions can find and imitate its timing. Records beat times, cadence, contact
    holds, style/profile used, and your notes about why it works. Use after inspecting the actual performance and confirming its value as a reference."""
    plan = S.require_plan()
    prog, bake = S.ensure_solved()
    stats = (S.last_critique or {}).get("stats", {})
    entry = {
        "name": name or f"{plan.name}_ref",
        "tags": (tags or []) + ["learned", plan.style.base or "custom"],
        "source": f"animmcp result: {plan.name}, source {S.provenance()['source_hash']}",
        "fps": plan.fps,
        "beat_times": [
            round(fr / plan.fps, 3) for fr in sorted(m["frame"] for m in prog.beat_meta.values())
        ],
        "beat_labels": [
            bid for bid, m in sorted(prog.beat_meta.items(), key=lambda x: x[1]["frame"])
        ],
        "contact_hold_frames": max(
            (m["end"] - m["frame"] for m in prog.beat_meta.values() if m["role"] == "contact"),
            default=0,
        ),
        "observations": (notes or [])
        + [
            f"speed contrast {stats.get('speed_contrast')}",
            f"peak tip speed {stats.get('peak_tip_speed')} studs/s",
        ],
        "suggested_profile": plan.timing_profile,
        "suggested_style": plan.style.base,
    }
    path = S.lib.save_reference(entry)
    return _j({"saved": entry["name"], "file": path})


@session_tool()
def save_pose_from_frame(
    frame: int, name: str, tags: Optional[list[str]] = None, desc: str = ""
) -> str:
    """Capture one solved frame as a new named pose in the library (joints whose
    rotation differs from rest by >2 degrees). Use to harvest great IK-solved
    moments - e.g. the exact contact pose of a hit you like - as reusable poses."""
    prog, bake = S.ensure_solved()
    frame = max(0, min(bake.frames - 1, frame))
    joints_euler: dict[str, list[float]] = {}
    for j in bake.joints:
        q = bake.local_quats[j][frame]
        if q_angle_deg(q, (0, 0, 0, 1)) > 2.0:
            e = euler_deg_from_q(q)
            joints_euler[j] = [round(c, 1) for c in e]
    ro = [round(c, 3) for c in bake.root_pos[frame]]
    path = S.lib.save_pose(
        name,
        joints_euler,
        ro,
        (tags or []) + ["captured"],
        desc or f"captured from {S.require_plan().name} frame {frame}",
    )
    return _j({"saved": name, "joints": sorted(joints_euler), "root_offset": ro, "file": path})


@session_tool()
def import_reference_clip(path: str, name: str = "", tags: Optional[list[str]] = None) -> str:
    """Mine a downloaded mocap clip (BVH from Mixamo/Rokoko/DeepMotion/Plask) for
    timing knowledge: activity peaks (strike moments), cadence, hold lengths, root
    travel. Saves the analysis as a reference entry (it does NOT retarget motion -
    it extracts the lessons). Then apply the cadence via timing profiles/beat durs."""
    if not os.path.isfile(path):
        return _j({"error": f"file not found: {path}"})
    entry = analyze_bvh(path, name, tags or [])
    file = S.lib.save_reference(entry)
    return _j({"saved": entry["name"], "analysis": entry, "file": file})


@session_tool()
def reload_library() -> str:
    """Re-read all asset files from disk (after hand-editing poses/styles/grammar)."""
    rigs = dict(S.lib._rigs)
    S.lib.reload()
    S.lib._rigs.update(rigs)
    S.mark_dirty()
    return _j(
        {
            "poses": len(S.lib.poses),
            "fragments": len(S.lib.fragments),
            "styles": len(S.lib.styles),
            "references": len(S.lib.references),
        }
    )


from .stage.tools import register as register_stage
STAGE = register_stage(mcp, registry, S, session_tool, auto_session_tool, _export_root)
register_workbench(mcp, registry, S, session_tool, _export_root)
from .context_tools import register as register_context_tools
register_context_tools(mcp, registry, S, session_tool, _export_root)
from .sequence_authoring import register as register_sequence_authoring
register_sequence_authoring(mcp, registry, S, session_tool, _export_root)
from .motion_retiming import register as register_motion_retiming
register_motion_retiming(mcp, registry, S, session_tool, _export_root)
from .motion_resampling import register as register_motion_resampling
register_motion_resampling(mcp, registry, S, session_tool)
from .motion_matching import register as register_motion_matching
register_motion_matching(mcp, registry, S, session_tool)
from .motion_metrics import register as register_motion_metrics
register_motion_metrics(mcp, registry, S, session_tool)
from .pose_layers import register as register_pose_layers
register_pose_layers(mcp, registry, S, session_tool, _export_root)
from .motion_assets import register as register_motion_assets
register_motion_assets(mcp, registry, S, session_tool, new_session_tool)
from .motion_generation import register as register_motion_generation
register_motion_generation(mcp)
from .performance_tools import register as register_performance_tools
register_performance_tools(mcp, registry, S, session_tool)
from .surface_ground import register as register_surface_ground
register_surface_ground(mcp, registry, S, session_tool)
from .surface_support import register as register_surface_support
register_surface_support(mcp, registry, S, session_tool)
from .motion_studies import register as register_motion_studies
register_motion_studies(mcp, registry, S, session_tool, _export_root)
register_blender_jobs(mcp)
register_studio(mcp, registry)
from .scene_tools import register as register_scene_tools
register_scene_tools(mcp, registry)

from .chain_tools import register as register_chain_tools
register_chain_tools(mcp, registry, S, session_tool, _export_root)

from .package_tools import register as register_package_tools
register_package_tools(mcp, registry, S, session_tool)

from .scene import export_base as _scene_export_base
from .video_tools import register as register_video_tools
register_video_tools(mcp, registry, S, new_session_tool, _scene_export_base)


@mcp.resource("animmcp://docs/video-reference")
def res_video_reference() -> str:
    """Video reference to R6 key poses: the landmark-track format, key picking and the body-control mapping."""
    return _doc("video_reference.md")


@mcp.resource("animmcp://docs/game-context")
def res_game_context() -> str:
    """Game contexts and scenes: the capture format, scene records, render_shot and its checks."""
    return _doc("game_context.md")


@mcp.resource("animmcp://docs/scene-workbench")
def res_scene_workbench() -> str:
    """General Blender scene animation, rendering and job helper API."""
    return _doc("scene_workbench.md")


@mcp.resource("animmcp://docs/motion-authoring")
def res_motion_authoring() -> str:
    """R6, sourced performances, contact fitting, pose layers and long choreography."""
    return _doc('motion_authoring.md')


@mcp.resource("animmcp://docs/cue-runtime")
def res_cue_runtime() -> str:
    """Shared cosmetic cue playback, seeking, looping and owned resource cleanup."""
    return _doc('cue_runtime.md')


@mcp.resource("animmcp://docs/performances")
def res_performances() -> str:
    """Generated, captured and downloaded motion on a rig: adoption, legs without knees, loops."""
    return _doc('performances.md')


# The manual by topic: (file, the '## ' headings that make the topic or None for the whole file, what it covers).
# Reading a resource takes a separate client tool, and the quickstart was opened in 14 of 83 recorded
# sessions; a tool call that returns one section is the cheaper way to the same text.
GUIDE = {
    "animate": ("animate.md", None, "start here: the pose chart, timing, the body in words, effects, what makes a clip good"),
    "examples": ("", None, "whole clips to learn from; section names one and returns its chart"),
    "fixing": ("animate.md", ("Fixing what you see",), "what to change when it looks weak, stiff, floaty, hard to read"),
    # the older way of posing, and everything else
    "loop": ("quickstart.md", ("The loop", "Why hand-posed clips come out alike"),
             "the authoring loop: one call to make a clip, one to change it; why clips come out alike"),
    "seeing": ("quickstart.md", ("Seeing the clip", "Reading the review"),
               "review lines, the per-frame table, the dope sheet, the pictures and how to read them"),
    "controls": ("quickstart.md", ("Axes and signs", "Body controls"), "axes, signs and every body control's fields"),
    "timing": ("quickstart.md", ("Timing and easing",), "eases, anticipation, contact holds, recovery"),
    "channels": ("quickstart.md", ("Per-channel control",),
                 "keying some controls, offsets, per-control eases, stepped spans, pinned polish, automation"),
    "r6": ("quickstart.md", ("R6: straight limbs", "Recipe: R6"), "posing rigid limbs: punches, going low, turning, steps"),
    "recipes": ("quickstart.md", ("Recipe:", "Other moves"), "tested clips as author_poses calls: jab-cross, idle, kick, jump, slip"),
    "game": ("quickstart.md", ("Into a game",), "export_game_pack and the AnimPack runtime"),
    "rigs": ("quickstart.md", ("Same intent, another rig", "When to use other tools"),
             "moving a plan to another rig; which other tools exist"),
    "performances": ("performances.md", None, "generated, captured or downloaded motion: adoption, legs without knees, loops"),
    "motion-authoring": ("motion_authoring.md", None, "the long reference: every authoring tool in depth"),
    "game-context": ("game_context.md", None, "clips through the game's cameras, roots, pins and clock"),
    "scene-workbench": ("scene_workbench.md", None, "Blender scenes: creatures, props, cameras, simulations"),
    "video-reference": ("video_reference.md", None, "key poses drafted from a reference video"),
    "cue-runtime": ("cue_runtime.md", None, "markers and cosmetic cues at runtime"),
    "combat-timing": ("combat_timing.md", None, "frame counts for combat moves"),
    "markers": ("marker_vocabulary.md", None, "the standard marker names"),
    "export": ("roblox_export_rules.md", None, "what Roblox needs from an exported clip"),
    "principles": ("animation_principles.md", None, "the animation principles the craft notes use"),
    "style": ("style_bible.md", None, "the bundled style presets"),
    "quality-gates": ("quality_gates.md", None, "what the mechanical review checks"),
}
GUIDE_WHOLE = 14000  # characters: a page longer than this is returned a section at a time


def _sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """A page as (what comes before its first '## ' heading, [(heading, section text)])."""
    parts = re.split(r"(?m)^(?=## )", text)
    return parts[0], [(part.split("\n", 1)[0][3:].strip(), part) for part in parts[1:]]


def _examples(name: str = "") -> str:
    """The example clips: their names, or one of them as the chart to pass to animate."""
    from .stage.edit import compact

    clips = json.loads((Path(Library().assets_dir) / "stage" / "examples.json").read_text(encoding="utf-8"))
    if not name:
        return "\n".join(["guide('examples', section=name) returns one as its chart:"] + [f"  {c['name']}: {c['say']}" for c in clips])
    found = [c for c in clips if name.strip().lower() in (c["name"] + " " + c["title"]).lower()]
    if not found:
        raise ValueError(f"no example {name!r}; there are {', '.join(c['name'] for c in clips)}")
    return "\n\n".join(f"{c['title']}: {c['say']}\n" + compact({k: v for k, v in c.items() if k not in ('title', 'say')}) for c in found)


@mcp.tool()
def guide(topic: str = "", section: str = "") -> str:
    """The manual, one part at a time. topic: animate (start here), examples (whole clips; section names one), fixing (what to change when it
    looks wrong); then game, performances, game-context, scene-workbench, video-reference and the older ways of posing. With no topic: all of them.
    A long page answers with its headings; section then names the ones to return."""
    if not topic:
        return "\n".join(["guide(topic) returns that part of the manual:"]
                         + [f"  {name}: {covers}" for name, (_, _, covers) in GUIDE.items()])
    key = topic.strip().lower().replace("_", "-").replace(" ", "-")
    if key not in GUIDE:
        raise ValueError(f"no topic {topic!r}; topics: {', '.join(GUIDE)}")
    fname, headings, _ = GUIDE[key]
    if key == "examples":
        return _examples(section)
    intro, sections = _sections(_doc(fname))
    if headings is not None:
        chosen = [body for title, body in sections if any(title.startswith(h) for h in headings)]
        return "".join(chosen).rstrip() + "\n"
    if section:
        chosen = [body for title, body in sections if section.lower() in title.lower()]
        if not chosen:
            raise ValueError(f"no section of {key} matches {section!r}; sections: {[title for title, _ in sections]}")
        return "".join(chosen).rstrip() + "\n"
    whole = intro + "".join(body for _, body in sections)
    if len(whole) <= GUIDE_WHOLE:
        return whole
    return (intro.rstrip() + f"\n\nThis page is {len(whole)} characters; guide({key!r}, section=...) returns the "
            "sections whose heading contains the text:\n" + "\n".join(f"  {title} ({len(body)})" for title, body in sections))


from .tool_surface import install as install_tool_surface
install_tool_surface(mcp)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
