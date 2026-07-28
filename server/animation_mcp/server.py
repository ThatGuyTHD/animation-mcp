"""animation-mcp server: MCP tools + resources for AI-driven Roblox animation
(combat, locomotion, idles, emotes, interactions, reactions) through Blender
(or the built-in pure-python solver).

The AI works at Level 1/2 (choreography, poses, IK anchors, timing, style);
the engines produce Level 3 (solved geometry). Tools never accept or return
raw bone transforms.

Run:  animation-mcp            (stdio transport)
Env:  ANIMMCP_ENGINE=auto|blender|fallback   ANIMMCP_BLENDER_PATH=...
      ANIMMCP_EXPORT_DIR=...                 ANIMMCP_ASSETS=...
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass, field
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP, Image

from . import critique as critique_mod
from . import http_serve, repair
from .compiler import compile_plan
from .composer import compose_move as _compose_move
from .engine_base import EngineUnavailable
from .engine_fallback import FallbackEngine
from .kinematics import euler_deg_from_q, q_angle_deg
from .library import Library
from .reference_import import analyze_bvh
from .roblox_export import (build_action_config, build_combat_config,
                            build_marker_sidecar, emit_config_luau, export_all)
from .schemas import (BakeResult, Beat, FootLock, FragmentRef, HitPause,
                      IKDirective, MarkerSpec, Overlay, Plan, Program,
                      RootMotionSeg, canonical_role)

mcp = FastMCP(
    "animation-mcp",
    instructions=(
        "Roblox animation authoring - ANY category: combat moves, locomotion cycles "
        "(walk/run/idle/swim/climb/crouch), emotes and dances, interactions, hit "
        "reactions. For new clients, read animmcp://docs/client-onboarding. Typical "
        "flow: create_rig_session -> search_motion_reference / list_pose_library / "
        "get_motion_grammar -> compose_move (strike, cycle, or sequence templates) -> "
        "refine with set_ik_targets / apply_motion_path / add_hit_pause / "
        "apply_style_modifiers -> solve_animation -> render_preview + critique_motion "
        "(gates judge each category by its own rules) -> repair_animation or plan edits "
        "-> export_for_roblox. Read animmcp://docs/style-bible and "
        "animmcp://docs/quality-gates before composing; animmcp://docs/animation-categories "
        "explains priorities, loops and Animate-script slots per category. You choose "
        "WHAT happens and WHEN; the engine computes all 3D geometry, IK and baking."
    ),
)


def _export_root() -> str:
    if os.environ.get("ANIMMCP_EXPORT_DIR"):
        return os.environ["ANIMMCP_EXPORT_DIR"]
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, "..", "..", "exports"))


@dataclass
class Session:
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

    def require_plan(self) -> Plan:
        if self.plan is None:
            raise RuntimeError("No plan yet. Call compose_move first (or set_plan).")
        return self.plan

    def mark_dirty(self) -> None:
        self.dirty = True
        self.bake = None
        self.last_critique = None

    def ensure_engine(self, prefer: str = "") -> str:
        want = prefer or os.environ.get("ANIMMCP_ENGINE", "auto")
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
                self.engine_name = "blender"
                return self.engine_name
            except EngineUnavailable as e:
                if want == "blender":
                    raise
                note = f" (blender unavailable: {e})"
        self.engine = FallbackEngine()
        self.engine_name = "fallback" + note
        return self.engine_name

    def ensure_solved(self) -> tuple[Program, BakeResult]:
        plan = self.require_plan()
        if self.dirty or self.program is None or self.bake is None:
            self.ensure_engine()
            prog = compile_plan(plan, self.lib)
            rig = self.lib.rig(plan.rig)
            self.engine.new_scene(rig.raw, plan.fps)
            self.engine.solve(prog)
            self.bake = self.engine.bake()
            self.program = prog
            self.dirty = False
        return self.program, self.bake


S = Session()


def _j(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


# ============================================================== resources
def _doc(fname: str) -> str:
    p = os.path.join(S.lib.assets_dir, "docs", fname)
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


@mcp.resource("animmcp://docs/client-onboarding")
def res_client_onboarding() -> str:
    """Beginner-friendly workflow instructions for MCP clients and AI agents."""
    return _doc("client_onboarding.md")


@mcp.resource("animmcp://docs/animation-categories")
def res_animation_categories() -> str:
    """Per-category playbook: locomotion cycles, idles, emotes, interactions,
    reactions - Roblox Animate slots, priorities, loop rules, timing norms."""
    return _doc("animation_categories.md")


@mcp.resource("animmcp://rig/{name}")
def res_rig(name: str) -> str:
    """Full rig profile JSON (joints, chains, anchors, limits)."""
    return _j(S.lib.rig(name).raw)


@mcp.resource("animmcp://library/poses")
def res_poses() -> str:
    """Pose library index."""
    return _j(S.lib.list_poses())


@mcp.resource("animmcp://library/fragments")
def res_fragments() -> str:
    """Pose fragment library index."""
    return _j(S.lib.list_fragments())


@mcp.resource("animmcp://grammar")
def res_grammar() -> str:
    """Motion grammar: strikes, templates, composition rules."""
    return _j(S.lib.grammar)


@mcp.resource("animmcp://references")
def res_references() -> str:
    """Reference animation database (timing signatures + observations)."""
    return _j(S.lib.references)


@mcp.resource("animmcp://bad-examples")
def res_bad_examples() -> str:
    """Known failure modes and which gate catches each."""
    return _j(S.lib.bad_examples)


@mcp.resource("animmcp://session/plan")
def res_plan() -> str:
    """The current semantic animation plan (Level 1/2)."""
    return _j(S.plan.to_dict()) if S.plan else "{}"


# ============================================================== session tools
@mcp.tool()
def create_rig_session(rig: str = "r15_blocky", fps: int = 60, engine: str = "auto") -> str:
    """Start (or restart) an animation session: loads the rig profile and boots the
    solver engine. Call this FIRST. engine: 'auto' (Blender if installed, else the
    built-in solver), 'blender', or 'fallback'. Returns engine + rig summary including
    the semantic anchor names you can target with IK."""
    S.plan = None
    S.program = None
    S.bake = None
    S.dirty = True
    S.rig_name = rig
    S.fps = fps
    name = S.ensure_engine(engine)
    rp = S.lib.rig(rig)
    return _j({
        "engine": name, "rig": rig, "fps": fps,
        "joints": rp.order,
        "ik_effectors": sorted(rp.raw["effector_chain"].keys()),
        "anchors": sorted(rp.anchors.keys()),
        "next": "compose_move, or browse list_pose_library / search_motion_reference first",
    })


@mcp.tool()
def get_session_status() -> str:
    """Current session state: plan summary, solve/bake freshness, last critique score."""
    out: dict[str, Any] = {"engine": S.engine_name, "has_plan": S.plan is not None,
                           "solved": not S.dirty and S.bake is not None}
    if S.plan:
        out["plan"] = {"name": S.plan.name, "beats": [b.id for b in S.plan.beats],
                       "style": S.plan.style.base, "style_overrides": S.plan.style.overrides,
                       "timing_profile": S.plan.timing_profile,
                       "ik_directives": len(S.plan.ik), "markers": len(S.plan.markers),
                       "hit_pauses": len(S.plan.hit_pauses)}
    if S.last_critique:
        out["last_quality_score"] = S.last_critique["quality_score"]
        out["shippable"] = S.last_critique["shippable"]
    if S.compose_warnings:
        out["compose_warnings"] = S.compose_warnings
    return _j(out)


# ============================================================== discovery tools
@mcp.tool()
def list_pose_library(tags: Optional[list[str]] = None, search: str = "") -> str:
    """Browse the pose library (names, tags, descriptions - never raw angles).
    Filter by tags like ['punch','windup','sword'] or free-text search. Poses ending
    _l/_r mirror automatically: requesting 'hook_extend_l' works even if only the _r
    version is authored."""
    return _j(S.lib.list_poses(tags, search))


@mcp.tool()
def list_pose_fragments(tags: Optional[list[str]] = None) -> str:
    """Browse pose fragments: masked partial poses (arms-only guard, torso twist,
    crouch...) you layer onto beats with apply_pose_fragments or across spans with
    add_overlay. Weight >1.0 exaggerates a fragment."""
    return _j(S.lib.list_fragments(tags))


@mcp.tool()
def list_styles_and_timing() -> str:
    """List style presets (continuous sliders: exaggeration, overshoot, drag,
    contact holds, arc bias...) and timing profiles (per-role beat durations).
    Style = how it moves; timing profile = the rhythm."""
    return _j({"styles": S.lib.styles, "timing_profiles": S.lib.timing})


@mcp.tool()
def get_motion_grammar(section: str = "") -> str:
    """The motion grammar: STRIKE catalog (combat: windup/extend pose pairs + IK
    anchors + arcs per strike), ACTION catalog (general: emotes, gestures,
    interactions, reactions as multi-phase motions), move templates (strike
    templates like m1_combo, cycle templates like walk_cycle/swim_cycle, sequence
    templates like emote_solo), and composition rules. section:
    'strikes'|'actions'|'templates'|'rules' or empty for everything."""
    g = S.lib.grammar
    return _j(g.get(section, g) if section else g)


@mcp.tool()
def search_motion_reference(query: str) -> str:
    """Search the reference database for timing signatures and frame-counted
    observations from real/curated animation - combat (boxing, anime rush chains,
    greatsword timing, Combat-Warriors-style M1s), locomotion (walk/run cadence),
    emotes and gestures. Use the beat_times and observations to inform timing
    profiles, holds and cadence - this is how you ground choices in reference
    instead of guessing."""
    return _j(S.lib.search_references(query))


@mcp.tool()
def list_bad_examples() -> str:
    """The anti-pattern database: known failure modes (vacuum punch, foot skate,
    mushy contact...), their causes in this system, and which quality gate catches
    each. Read before composing - cheaper than discovering them by iteration."""
    return _j(S.lib.bad_examples)


# ============================================================== plan authoring
@mcp.tool()
def compose_move(name: str, template: str, strikes: Optional[list[str]] = None,
                 actions: Optional[list[str]] = None,
                 style: Optional[str] = None, timing_profile: Optional[str] = None,
                 loop: bool = False, target_duration: Optional[float] = None) -> str:
    """Create a full semantic plan from choreography. Three template kinds
    (see get_motion_grammar for the full catalog):

    STRIKE templates ('m1_combo', 'single_heavy', 'dash_attack', 'aerial_attack'):
    pass an ordered strike list from the grammar catalog (e.g.
    strikes=['jab_l','cross_r','hook_l','uppercut_r']). Auto-generates beats
    (windup/strike/contact per hit), IK directives to each strike's anchor, foot
    locks, SFX/Hit/Hitbox/CameraShake markers, finisher hit pause and guard
    overlays. style defaults to 'anime_shonen'.

    CYCLE templates ('walk_cycle', 'run_cycle', 'idle_cycle', 'swim_cycle',
    'climb_cycle', 'crouch_walk_cycle', ...): in-place looping locomotion from
    the movement pose library - no strike/action list needed. Auto-generates the
    pose keys (right half mirrored), a seam-closing repeat of key 1, footstep
    markers, loop=true and Movement/Idle priority; deliberately NO foot locks
    (treadmill feet are correct - the Humanoid drives travel). target_duration
    retimes the whole cycle; style defaults to the template's.

    SEQUENCE templates ('emote_solo', 'interaction', 'reaction', ...): general
    animation from the grammar's ACTION catalog - pass an ordered action list,
    e.g. actions=['wave_r'] or actions=['bow_formal'] or
    actions=['point_forward_r','clap_triple']. Each action expands into its
    anticipation/action/hold/transition phases with poses, markers and IK; the
    composer adds a neutral lead-in, a settle back to neutral, and foot locks.
    The plan's category (emote/interaction/reaction) makes critique_motion judge
    it by the right rules.

    Returns the beat list + grammar lint warnings. REPLACES the current plan;
    refine with the other tools afterwards."""
    if strikes and actions:
        raise ValueError("pass EITHER strikes (strike templates) OR actions (sequence "
                         "templates), not both - they are alternative vocabularies for "
                         "the same ordered list")
    items = list(strikes or []) or list(actions or [])
    plan, warnings = _compose_move(S.lib, name, template, items, style,
                                   timing_profile, fps=S.fps, loop=loop,
                                   target_duration=target_duration, rig=S.rig_name)
    S.plan = plan
    S.compose_warnings = warnings
    S.mark_dirty()
    return _j({
        "plan": plan.name,
        "beats": [{"id": b.id, "role": b.role, "pose": b.pose, "tags": b.tags} for b in plan.beats],
        "ik": [f"{d.effector} -> {d.anchor} ({d.shape})" for d in plan.ik],
        "markers": [f"{m.name}@{m.at_beat}" + (f"={m.value}" if m.value else "") for m in plan.markers],
        "hit_pauses": [f"{h.frames}f @ {h.at_beat}" for h in plan.hit_pauses],
        "grammar_warnings": warnings,
        "next": "solve_animation (then critique), or refine beats/ik/style first",
    })


@mcp.tool()
def get_plan() -> str:
    """Return the full current plan JSON (Level 1/2 semantic document)."""
    return _j(S.require_plan().to_dict()) if S.plan else _j({"error": "no plan"})


@mcp.tool()
def set_plan(plan_json: str) -> str:
    """Power tool: replace the whole plan with edited JSON (as returned by get_plan).
    Prefer the granular tools; use this for bulk restructuring or loading a saved/
    variant plan. Validates before accepting."""
    plan = Plan.from_dict(json.loads(plan_json))
    problems = plan.validate()
    if problems:
        return _j({"accepted": False, "problems": problems})
    S.plan = plan
    S.mark_dirty()
    return _j({"accepted": True, "beats": [b.id for b in plan.beats]})


@mcp.tool()
def update_beat(beat_id: str, pose: Optional[str] = None, dur: Optional[float] = None,
                hold: Optional[float] = None, ease: Optional[str] = None,
                role: Optional[str] = None, note: Optional[str] = None) -> str:
    """Edit one beat: swap its pose, retime it (dur seconds to REACH the pose),
    extend its hold, or change its easing (e.g. 'snap', 'back_out', 'cubic_out').
    Only provided fields change."""
    b = S.require_plan().beat(beat_id)
    if pose is not None:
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
    S.mark_dirty()
    return _j({"beat": beat_id, "now": {"pose": b.pose, "dur": b.dur, "hold": b.hold,
                                        "ease": b.ease, "role": b.role}})


@mcp.tool()
def add_beat(beat_id: str, after_beat: str, role: str, pose: Optional[str] = None,
             dur: Optional[float] = None, hold: float = 0.0,
             ease: Optional[str] = None, tags: Optional[list[str]] = None,
             note: str = "") -> str:
    """Insert a new beat after an existing one. Use for extra flourishes a template
    didn't generate (a taunt hold, an extra shuffle step, a weapon twirl windup)."""
    plan = S.require_plan()
    idx = plan.beat_index(after_beat)
    plan.beats.insert(idx + 1, Beat(id=beat_id, role=role, pose=pose, dur=dur,
                                    hold=hold, ease=ease, tags=tags or [], note=note))
    S.mark_dirty()
    return _j({"inserted": beat_id, "order": [b.id for b in plan.beats]})


@mcp.tool()
def remove_beat(beat_id: str) -> str:
    """Delete a beat. Anything referencing it (IK, locks, markers) must be re-pointed
    first or validation will reject the plan at solve time."""
    plan = S.require_plan()
    plan.beats.pop(plan.beat_index(beat_id))
    S.mark_dirty()
    return _j({"removed": beat_id, "order": [b.id for b in plan.beats]})


@mcp.tool()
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


@mcp.tool()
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


@mcp.tool()
def add_overlay(fragment: str, from_beat: str, to_beat: str, weight: float = 1.0) -> str:
    """Layer a fragment across a SPAN of beats - the upper/lower body layering tool.
    Examples: guard_arms_tight across recovery so the guard never drops; lean_forward
    across a whole rush; head_snap_right during a dodge."""
    plan = S.require_plan()
    S.lib.fragment(fragment)
    plan.overlays.append(Overlay(fragment=fragment, from_beat=from_beat,
                                 to_beat=to_beat, weight=weight))
    S.mark_dirty()
    return _j({"overlays": [f"{o.fragment}x{o.weight} {o.from_beat}->{o.to_beat}"
                            for o in plan.overlays]})


@mcp.tool()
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
        new.append(IKDirective(effector=d["effector"], from_beat=d["from_beat"],
                               to_beat=d["to_beat"], anchor=d["anchor"],
                               offset=tuple(d.get("offset", (0, 0, 0))),
                               shape=d.get("shape", "straight"), bow=float(d.get("bow", 0.0)),
                               keep_orientation=bool(d.get("keep_orientation", False))))
    plan.ik = new
    S.mark_dirty()
    return _j({"ik": [f"{d.effector} -> {d.anchor} {d.shape} bow={d.bow}" for d in plan.ik]})


@mcp.tool()
def apply_motion_path(effector: str, from_beat: str, to_beat: str,
                      shape: str = "arc_up", bow: float = 0.4,
                      anchor: Optional[str] = None) -> str:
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
        return _j({"error": "no existing IK directive for that span; pass 'anchor' to create one",
                   "existing": [f"{d.effector} {d.from_beat}->{d.to_beat}" for d in plan.ik]})
    S.lib.rig(plan.rig).anchor(anchor)
    plan.ik.append(IKDirective(effector=effector, from_beat=from_beat, to_beat=to_beat,
                               anchor=anchor, shape=shape, bow=bow))
    S.mark_dirty()
    return _j({"created": f"{effector} -> {anchor} {shape} bow={bow}"})


@mcp.tool()
def lock_feet(spans: list[dict[str, str]]) -> str:
    """Pin feet to the ground over beat spans (REPLACES current locks):
    [{'foot':'left','from_beat':'ready','to_beat':'settle'}, ...].
    The engine captures each foot's position at span start and IK-holds it there
    with a flattened sole - this is what kills foot sliding. Templates add full-span
    locks automatically; use this to release a foot for steps/kicks (e.g. lock only
    the standing foot during a kick)."""
    plan = S.require_plan()
    plan.foot_locks = [FootLock(foot=s["foot"], from_beat=s["from_beat"], to_beat=s["to_beat"])
                       for s in spans]
    S.mark_dirty()
    return _j({"locks": [f"{l.foot}: {l.from_beat}->{l.to_beat}" for l in plan.foot_locks]})


@mcp.tool()
def set_root_motion(kind: str, from_beat: str, to_beat: str, vector: list[float],
                    mode: str = "both", ease: str = "expo_out") -> str:
    """Add whole-character travel: kind in lunge|dash|step|hop|recoil|drift, vector in
    studs (character space, -Z = forward). mode: 'visual' bakes it into the Root joint
    (small lunges <= 2 studs), 'gameplay' exports a root-motion curve for the game's
    body-mover (dashes - keeps server position in sync), 'both'. ADDS a segment."""
    plan = S.require_plan()
    plan.root_motion.append(RootMotionSeg(kind=kind, from_beat=from_beat, to_beat=to_beat,
                                          vector=tuple(vector), mode=mode, ease=ease))
    S.mark_dirty()
    return _j({"root_motion": [f"{r.kind} {r.vector} {r.from_beat}->{r.to_beat} ({r.mode})"
                               for r in plan.root_motion]})


@mcp.tool()
def add_hit_pause(at_beat: str, frames: int = 3, decay: float = 0.5) -> str:
    """Insert hit-stop at a beat (usually a strike/contact): the timeline freezes for
    N frames with a decaying torso vibration, and everything after (including markers)
    shifts automatically. Light hits 2f, mediums 3f, finishers 4-6f."""
    plan = S.require_plan()
    plan.hit_pauses.append(HitPause(at_beat=at_beat, frames=frames, decay=decay))
    S.mark_dirty()
    return _j({"hit_pauses": [f"{h.frames}f @ {h.at_beat}" for h in plan.hit_pauses]})


@mcp.tool()
def add_markers(markers: list[dict[str, Any]]) -> str:
    """Attach Roblox animation-event markers to beats (ADDS):
    [{'at_beat':'h2_strike','name':'VFX','value':'speed_lines','offset':0.0}, ...].
    offset is seconds relative to the beat's pose-reached moment. Markers ride beats,
    so retimes and hit pauses keep them in sync. See animmcp://docs/marker-vocabulary
    for the standard names (SFX, VFX, Hit, HitboxOn/Off, CameraShake, CancelOpen...)."""
    plan = S.require_plan()
    for m in markers:
        plan.beat(m["at_beat"])
        plan.markers.append(MarkerSpec(at_beat=m["at_beat"], name=m["name"],
                                       value=str(m.get("value", "")),
                                       offset=float(m.get("offset", 0.0))))
    S.mark_dirty()
    return _j({"markers": [f"{m.name}@{m.at_beat}+{m.offset}s" + (f"={m.value}" if m.value else "")
                           for m in plan.markers]})


@mcp.tool()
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


@mcp.tool()
def apply_style_modifiers(base: Optional[str] = None,
                          overrides: Optional[dict[str, float]] = None) -> str:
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
@mcp.tool()
def solve_animation() -> str:
    """Compile the plan and solve it in the engine: timing resolution, pose
    composition, easing curves, IK to anchors, foot locking, hit-pause expansion,
    follow-through drag - then bake to per-frame samples. Returns solve stats,
    compiler warnings and the resolved beat->frame map. Call after any plan change;
    then render_preview and critique_motion."""
    prog, bake = S.ensure_solved()
    return _j({
        "engine": bake.engine,
        "frames": bake.frames, "seconds": round((bake.frames - 1) / bake.fps, 3),
        "fps": bake.fps,
        "beat_frames": prog.beat_frames,
        "hits": prog.hits,
        "warnings": prog.warnings + S.compose_warnings,
        "next": "render_preview + critique_motion",
    })


@mcp.tool()
def render_preview(mode: str = "contact_sheet", every_n: int = 0) -> list:
    """Render the solved motion for visual inspection. mode: 'contact_sheet' (grid of
    keyframes - LOOK at silhouettes and spacing), 'gif' (animated), 'mp4' (Blender
    engine only). every_n samples every Nth frame (0 = auto ~12 panels). Returns the
    image so you can actually see it; always inspect before exporting."""
    prog, bake = S.ensure_solved()
    out_dir = os.path.join(_export_root(), S.require_plan().name, "preview")
    files = S.engine.preview(out_dir, mode=mode, every_n=every_n)
    result: list = []
    sheet = files.get("contact_sheet")
    if sheet and os.path.isfile(sheet):
        result.append(Image(path=sheet))
    result.append(_j({"files": files, "frames": bake.frames,
                      "tip": "check: readable silhouettes at hits, big spacing on strike "
                             "panels, feet steady, finisher clearly biggest"}))
    return result


@mcp.tool()
def critique_motion(thresholds: Optional[dict[str, float]] = None) -> str:
    """Run every quality gate on the solved motion: foot sliding, floatiness/speed
    contrast, per-hit impact strength + contact holds, timing rhythm vs combat norms,
    silhouette extension, joint integrity (limits/pops), root-motion bounds, marker/
    peak-reach alignment, scale sanity, loop seam, too-basic heuristics, export rules.
    Returns quality_score (ship at >=80, zero fails), findings with frame numbers and
    ready-to-use fix ids for repair_animation. This is your eyes - run it every
    iteration."""
    prog, bake = S.ensure_solved()
    plan = S.require_plan()
    rig = S.lib.rig(plan.rig)
    S.last_critique = critique_mod.critique(bake, prog, plan, rig, thresholds)
    return _j(S.last_critique)


@mcp.tool()
def repair_animation(fixes: Optional[list[dict[str, Any]]] = None, auto: bool = False) -> str:
    """Apply mechanical fixes to the PLAN and re-solve + re-critique in one call.
    fixes: [{'id':'pin_feet'}, {'id':'retime_beat','args':{'beat_id':'h2_windup','dur':0.18}}].
    auto=true applies every fix suggested by the last critique. Fix ids: pin_feet,
    retime_strikes, add_contact_hold, increase_extension, retime_beat, clamp_reach,
    smooth_root, align_hit_markers, close_loop. Taste problems (boring choreography,
    wrong style) are yours to fix via plan edits - this tool only handles mechanics."""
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
        return _j({"applied": [], "note": "nothing to fix (pass fixes or auto=true after a critique)"})
    for fx in todo:
        applied.append(f"{fx['id']}: " + repair.apply_fix(plan, fx["id"], fx.get("args"), S.last_critique))
    S.mark_dirty()
    prog, bake = S.ensure_solved()
    rig = S.lib.rig(plan.rig)
    S.last_critique = critique_mod.critique(bake, prog, plan, rig)
    return _j({"applied": applied,
               "quality_score": S.last_critique["quality_score"],
               "shippable": S.last_critique["shippable"],
               "remaining_fails": S.last_critique["fails"],
               "remaining_findings": [f["gate"] + ": " + f["message"]
                                      for f in S.last_critique["findings"]][:10]})


@mcp.tool()
def bake_animation() -> str:
    """Force a fresh solve+bake and report bake statistics (frames, per-joint key
    sample counts). solve_animation/critique/export all bake lazily - you rarely
    need this except to confirm determinism or refresh after engine switches."""
    S.mark_dirty()
    prog, bake = S.ensure_solved()
    return _j({"engine": bake.engine, "frames": bake.frames, "joints": len(bake.joints),
               "fps": bake.fps, "root_travel": round(
                   sum(abs(bake.root_pos[-1][i] - bake.root_pos[0][i]) for i in range(3)), 3)})


# ============================================================== export tools
@mcp.tool()
def export_for_roblox(formats: Optional[list[str]] = None, tolerance_deg: float = 0.7,
                      config_overrides: Optional[dict[str, Any]] = None,
                      serve: bool = True, force: bool = False) -> str:
    """Export everything Roblox needs into exports/<move>/: anim.json (KeyframeSequence
    data with quaternion poses + markers, consumed by the Studio companion plugin),
    markers sidecar, gameplay config JSON + Luau (combat config for moves with hits,
    general action config otherwise), and optionally 'fbx' / 'blend' (Blender engine).
    Refuses if the last critique had failing gates unless force=true. serve=true starts
    a localhost file server the Studio plugin can pull from (it defaults to
    /latest/anim.json). tolerance_deg controls keyframe reduction."""
    plan = S.require_plan()
    prog, bake = S.ensure_solved()
    if S.last_critique is None:
        rig = S.lib.rig(plan.rig)
        S.last_critique = critique_mod.critique(bake, prog, plan, rig)
    if S.last_critique["fails"] > 0 and not force:
        return _j({"exported": False,
                   "blocked_by": [f["message"] for f in S.last_critique["findings"]
                                  if f["severity"] == "fail"],
                   "hint": "repair_animation(auto=true) or export_for_roblox(force=true)"})
    rig = S.lib.rig(plan.rig)
    files = export_all(_export_root(), bake, prog, plan, S.lib, rig,
                       tol_deg=tolerance_deg, config_overrides=config_overrides)
    for fmt in (formats or []):
        if fmt == "fbx" and hasattr(S.engine, "export_fbx") and S.engine_name.startswith("blender"):
            files["fbx"] = S.engine.export_fbx(
                os.path.join(_export_root(), plan.name, f"{plan.name}.fbx"))
        elif fmt == "blend" and hasattr(S.engine, "save_blend"):
            files["blend"] = S.engine.save_blend(
                os.path.join(_export_root(), plan.name, f"{plan.name}.blend"))
        elif fmt == "fbx":
            files["fbx"] = "unavailable: fbx requires the Blender engine"
    out: dict[str, Any] = {"exported": True, "files": files,
                           "quality_score": S.last_critique["quality_score"]}
    if serve:
        url = http_serve.serve_exports(_export_root())
        cfg_name = "combat_config" if prog.hits else "action_config"
        out["studio_plugin_urls"] = {
            "latest": f"{url}/latest/anim.json",
            "this_move": f"{url}/{plan.name}/{plan.name}.anim.json",
            cfg_name: f"{url}/{plan.name}/{plan.name}.{cfg_name}.json",
        }
    return _j(out)


@mcp.tool()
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


@mcp.tool()
def generate_combat_config(overrides: Optional[dict[str, Any]] = None) -> str:
    """Regenerate the gameplay config + Luau module for the current move. Combat
    moves (with Hit markers) get the combat config: hit windows from markers,
    damage/knockback from the strike catalog, hit pause, cancel windows,
    root-motion samples, sfx/vfx maps -> CombatConfig.luau. Non-combat moves
    (emotes, locomotion, interactions) get the general action config: marker
    event timeline, footsteps, loop/priority/category, root motion ->
    ActionConfig.luau. overrides merge into the JSON root, e.g.
    {'baseDamage': 7, 'walkSpeedMult': 0.4, 'cooldown': 2.5}."""
    plan = S.require_plan()
    prog, _ = S.ensure_solved()
    d = os.path.join(_export_root(), plan.name)
    os.makedirs(d, exist_ok=True)
    if prog.hits:
        cfg = build_combat_config(prog, plan, S.lib, overrides)
        pj = os.path.join(d, f"{plan.name}.combat_config.json")
        pl = os.path.join(d, "CombatConfig.luau")
        var = "CombatConfig"
    else:
        cfg = build_action_config(prog, plan, S.lib, overrides)
        pj = os.path.join(d, f"{plan.name}.action_config.json")
        pl = os.path.join(d, "ActionConfig.luau")
        var = "ActionConfig"
    with open(pj, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    with open(pl, "w", encoding="utf-8") as f:
        f.write(emit_config_luau(cfg, var))
    return _j({"files": [pj, pl], "config": cfg})


# ============================================================== advanced
@mcp.tool()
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
        rng = random.Random(hash(plan.name) & 0xFFFF | (i + 1) << 16)
        v = Plan.from_dict(json.loads(json.dumps(base)))
        v.name = f"{plan.name}_v{i+1}"
        changes = []
        v.time_scale = round(plan.time_scale * (1.0 + rng.uniform(-0.08, 0.10) * (0.5 + mutation)), 3)
        changes.append(f"time_scale {v.time_scale}")
        ex = round(min(1.0, max(0.0, float(v.style.overrides.get('exaggeration', 0.55))
                                + rng.uniform(-0.12, 0.18) * mutation)), 2)
        v.style.overrides["exaggeration"] = ex
        changes.append(f"exaggeration {ex}")
        if mutation > 0.3 and rng.random() < 0.6:
            cands = [b for b in v.beats if canonical_role(b.role) in ("windup", "strike", "contact")
                     and b.pose and (b.pose.endswith("_l") or b.pose.endswith("_r"))
                     and "finisher" not in b.tags]
            hits = sorted({t for b in cands for t in b.tags if t.startswith("hit:")})
            if hits:
                target_hit = rng.choice(hits)
                for b in v.beats:
                    if target_hit in b.tags and b.pose and (b.pose.endswith("_l") or b.pose.endswith("_r")):
                        b.pose = b.pose[:-2] + ("_r" if b.pose.endswith("_l") else "_l")
                for d in v.ik:
                    bt = next((b for b in v.beats if b.id == d.to_beat), None)
                    if bt and target_hit in bt.tags:
                        d.effector = ("right_hand" if d.effector == "left_hand" else
                                      "left_hand" if d.effector == "right_hand" else
                                      "right_foot" if d.effector == "left_foot" else "left_foot")
                        if d.shape in ("arc_left", "arc_right"):
                            d.shape = "arc_right" if d.shape == "arc_left" else "arc_left"
                changes.append(f"mirrored {target_hit}")
        path = os.path.join(out_dir, f"{v.name}.plan.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(v.to_dict(), f, indent=2)
        summaries.append({"name": v.name, "file": path, "changes": changes})
    return _j({"variants": summaries, "load_with": "set_plan(open(file).read())"})


@mcp.tool()
def save_as_reference(name: Optional[str] = None, tags: Optional[list[str]] = None,
                      notes: Optional[list[str]] = None) -> str:
    """Promote the current solved animation into the reference database so future
    sessions can find and imitate its timing. Records beat times, cadence, contact
    holds, style/profile used, and your notes about why it works. Do this whenever
    a critique scores >=90 and you (or the user) like the result."""
    plan = S.require_plan()
    prog, bake = S.ensure_solved()
    stats = (S.last_critique or {}).get("stats", {})
    entry = {
        "name": name or f"{plan.name}_ref",
        "tags": (tags or []) + ["learned", plan.style.base or "custom"],
        "source": f"animmcp result: {plan.name} (score {(S.last_critique or {}).get('quality_score', '?')})",
        "fps": plan.fps,
        "beat_times": [round(fr / plan.fps, 3) for fr in
                       sorted(m["frame"] for m in prog.beat_meta.values())],
        "beat_labels": [bid for bid, m in sorted(prog.beat_meta.items(), key=lambda x: x[1]["frame"])],
        "contact_hold_frames": max((m["end"] - m["frame"] for m in prog.beat_meta.values()
                                    if m["role"] == "contact"), default=0),
        "observations": (notes or []) + [
            f"speed contrast {stats.get('speed_contrast')}",
            f"peak tip speed {stats.get('peak_tip_speed')} studs/s",
        ],
        "suggested_profile": plan.timing_profile,
        "suggested_style": plan.style.base,
    }
    path = S.lib.save_reference(entry)
    return _j({"saved": entry["name"], "file": path})


@mcp.tool()
def save_pose_from_frame(frame: int, name: str, tags: Optional[list[str]] = None,
                         desc: str = "") -> str:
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
    path = S.lib.save_pose(name, joints_euler, ro, (tags or []) + ["captured"],
                           desc or f"captured from {S.require_plan().name} frame {frame}")
    return _j({"saved": name, "joints": sorted(joints_euler), "root_offset": ro, "file": path})


@mcp.tool()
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


@mcp.tool()
def reload_library() -> str:
    """Re-read all asset files from disk (after hand-editing poses/styles/grammar)."""
    S.lib.reload()
    S.mark_dirty()
    return _j({"poses": len(S.lib.poses), "fragments": len(S.lib.fragments),
               "styles": len(S.lib.styles), "references": len(S.lib.references)})


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
