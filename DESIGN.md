# animation-mcp — Design Document

An MCP server that lets any AI agent author **any Roblox character animation through
Blender** — combat moves, locomotion cycles, idles, emotes, dances, interactions,
reactions — without knowing 3D geometry, bone rotations, CFrames, or rig-space math.
This is not a separate AI app: it is a toolbelt. The AI plans choreography, timing,
style, pose fragments, IK targets, motion paths, markers, and critique loops; the
system does everything spatial. The quality bar is calibrated against the platform's
studied benchmarks (Combat Warriors' "weighty windup, fast release" melee, The
Strongest Battlegrounds' smoothness) — see `assets/references/` and the style bible.

Every animation carries a **category** (combat / locomotion / idle / emote / dance /
interaction / reaction / cutscene / general — auto-derived when unset) and is judged
by its own rules: treadmill feet are correct on in-place locomotion, low speed
contrast is correct on an idle, dance timing is deliberately metronomic, and only
moves with hits get the impact/cadence/silhouette gates.

Everything described here is implemented and verified end-to-end in this repo
(see `scripts/smoke_test.py`, `scripts/verify_movement_poses.py`, and
`scripts/verify_general_animation.py`, which run the engines and assert the pipeline).

---

## 1. High-level architecture

```
┌──────────────────────────────────────────────────────────────────────────┐
│ AI agent (Claude / any MCP client)                                       │
│   speaks: choreography, beats, strikes, style, anchors, critique         │
└──────────────┬───────────────────────────────────────────────────────────┘
               │ MCP (stdio): 33 tools + 12 resources
┌──────────────▼───────────────────────────────────────────────────────────┐
│ animation-mcp server (Python, FastMCP)            server/animation_mcp/  │
│                                                                           │
│  Library          poses · fragments · styles · timing · grammar ·        │
│                    references · bad examples · rig profiles              │
│  Composer         template + strikes ──► semantic Plan (Level 1/2)       │
│  Compiler         Plan ──► Program: frames, eased keys, IK directives,   │
│                    foot locks, hit-pause timeline expansion, drag,       │
│                    vibration, markers, gameplay root curves              │
│  Critique         12 quality gates over baked samples ──► findings+fixes │
│  Repair           fix-id ──► plan mutation ──► re-solve                  │
│  Exporters        anim.json (KeyframeSequence+markers) · marker sidecar  │
│                    · combat config JSON · CombatConfig.luau              │
│  HTTP server      serves exports/ to the Studio plugin (localhost:8973)  │
└─────┬──────────────────────────────────────┬─────────────────────────────┘
      │ Engine protocol (identical Program in, identical BakeResult out)
┌─────▼──────────────────┐   ┌───────────────▼───────────────────────────── ┐
│ FallbackEngine         │   │ BlenderEngine ──TCP──► headless Blender      │
│ pure-python reference  │   │ daemon (blender/animmcp_daemon.py + bpy_ops) │
│ FK eval · analytic     │   │ native F-curves (BACK/EXPO easing) · IK      │
│ 2-bone IK w/ hinge ·   │   │ constraints w/ hinge locks · foot-lock       │
│ foot locks · PIL       │   │ targets · evaluated-pose sampling · real     │
│ contact sheets + GIF   │   │ Workbench renders (PNG/MP4) · FBX export     │
└────────────────────────┘   └──────────────────────────────────────────────┘
      │                                       │
      └───────────────┬───────────────────────┘
                      ▼  BakeResult (Level 3: per-frame local quats + world positions)
            critique gates · exporters
                      │
        ┌─────────────▼─────────────────────────────────────────────┐
        │ exports/<move>/  anim.json · markers.json ·                │
        │ combat_config.json · CombatConfig.luau · preview/ · .fbx   │
        └─────────────┬─────────────────────────────────────────────┘
                      │ http://127.0.0.1:8973
        ┌─────────────▼─────────────────────────────────────────────┐
        │ Roblox Studio companion plugin (roblox/AnimMCPImporter)    │
        │  · builds KeyframeSequence: nested quaternion Poses        │
        │    + KeyframeMarkers (impossible via FBX import)           │
        │  · Register Temp Id for instant playtesting                │
        │  · CombatConfig ModuleScript                               │
        │  · Export Rig Profile (measure real avatars back to JSON)  │
        └────────────────────────────────────────────────────────────┘
```

**Optional mocap/reference inflow** (section 7): Mixamo / Rokoko / DeepMotion / Plask
clips → BVH → `import_reference_clip` mines timing signatures into the reference DB.
Motion is never retargeted blindly; *lessons* (cadence, holds, structure) are extracted
and applied through the semantic layer.

### Why two engines

The pure-python engine is the **reference implementation**: deterministic, dependency-free,
runs in CI, and made every solver bug in development findable (the smoke test asserts IK
reach to the stud and foot pinning to 0.0000 drift). Blender is the **fidelity engine**:
native eased F-curves, constraint-based IK with hinge limits, real lit renders, MP4, FBX.
Both consume the same compiled `Program` and return the same `BakeResult`, and the smoke
test asserts their FK skeletons agree to 0.000 studs — so the critique gates mean the same
thing on either. If Blender isn't installed, everything still works except MP4/FBX.

---

## 2. The abstraction level (the core design decision)

Too low (raw bone transforms) and the AI must be a 3D mathematician — it will produce
garbage quaternions and you'll debug rig-space forever. Too high ("play punch preset #3")
and you've built a soundboard, not an animation system. The right altitude is **the
animation director's vocabulary**:

| The AI decides (semantic)                | The system computes (spatial)              |
|------------------------------------------|--------------------------------------------|
| which strikes, in what order             | every joint rotation                       |
| beat timing, holds, rhythm breaks        | easing curves, interpolation, key placement|
| pose names + fragment layers + weights   | euler/quat composition, joint-limit clamps |
| IK *anchors* ("enemy_head", offset 0.2)  | two-bone IK solving, reach clamping        |
| arc shape + bow ("arc_right", 0.45)      | bezier path sampling in world space        |
| "lock feet here→there"                   | per-frame leg IK, heel-rise fallback       |
| style sliders (exaggeration, overshoot)  | channel scaling, BACK-ease overshoot keys  |
| hit pause frames + markers               | timeline expansion, marker re-resolution   |
| critique reading + repair choice         | gate metrics over baked world positions    |

Three mechanisms keep this from collapsing into presets:

1. **Composition over selection.** A move = template × strikes × fragments × overlays ×
   style sliders × timing profile × IK offsets × arcs × root motion. The seed library's
   ~27 poses and 16 fragments multiply into an enormous expressive space, and weights are
   continuous (a fragment at weight 1.3 is an exaggeration, not a lookup).
2. **Anchors instead of coordinates.** The rig profile names ~20 semantic points
   (`enemy_chest`, `uppercut_exit`, `ground_front`…). The AI offsets from them in studs
   when it wants precision — still never authoring a rotation.
3. **The critique loop is the skill ceiling.** Because `critique_motion` returns measured
   findings (frames, metrics, fix ids) and `render_preview` returns actual images, the AI
   can iterate toward quality instead of hoping. Mechanical fixes are one tool call;
   taste fixes are plan edits. `save_as_reference` / `save_pose_from_frame` then feed
   good results back into the library — the system gets better with use.

The plan is the **single source of truth**. Engines are stateless compilers of it: every
solve rebuilds the scene from the plan, so critique→repair→re-solve never accumulates
state drift, and `set_plan`/`get_plan` make the whole animation diffable JSON.

---

## 3. The layered animation representation

**Level 1 — Choreography** (`compose_move` input): template, ordered strikes, style name,
timing profile, target duration. "A fast anime 4-hit M1: jab, cross, hook, uppercut."

**Level 2 — Animator controls** (the `Plan`, see `server/animation_mcp/schemas.py`):

```jsonc
{
  "name": "m1_anime_4hit", "fps": 60, "rig": "r15_blocky",
  "priority": "Action", "loop": false,
  "timing_profile": "anime_rush", "time_scale": 1.0,
  "style": {"base": "anime_shonen", "overrides": {"overshoot": 0.45}},
  "beats": [
    {"id": "h4_windup", "role": "windup", "pose": "uppercut_windup_r",
     "fragments": [{"name": "crouch_deep", "weight": 0.6}],
     "dur": null, "hold": 0.0, "ease": null,
     "tags": ["hit:4", "effector:right_hand", "strike:uppercut_r", "finisher"]}
  ],
  "ik":          [{"effector": "right_hand", "from_beat": "h4_windup", "to_beat": "h4_strike",
                   "anchor": "uppercut_exit", "offset": [0,0,0], "shape": "arc_up", "bow": 0.5}],
  "foot_locks":  [{"foot": "left", "from_beat": "ready", "to_beat": "settle"}],
  "root_motion": [{"kind": "lunge", "from_beat": "h2_windup", "to_beat": "h2_strike",
                   "vector": [0,0,-1.2], "ease": "expo_out", "mode": "visual"}],
  "hit_pauses":  [{"at_beat": "h4_strike", "frames": 3, "decay": 0.6}],
  "markers":     [{"at_beat": "h4_strike", "name": "Hit", "value": "4", "offset": 0.0}],
  "overlays":    [{"fragment": "guard_arms_tight", "from_beat": "recover", "to_beat": "settle", "weight": 0.7}]
}
```

Key semantics: a beat's pose is **reached at the end of its duration** with the beat's
easing; `dur: null` resolves from the timing profile by role (finisher-tagged beats get
multipliers); markers attach to **beats**, so retimes and hit pauses can never desync them.

**Level 3 — Solved geometry** (`BakeResult`): per-frame local quaternions per joint, root
translation, and world positions of every pivot + hand/foot/head tips. Produced only by
engines, consumed only by critique and exporters. The AI reads *about* it (critique
metrics, previews); it never writes it.

Between 2 and 3 sits the compiled `Program` — engine-neutral: absolute-frame FK keys with
easing names, IK tasks with resolved world targets, lock spans, resolved marker frames,
hit-pause spans, gameplay root samples. All timeline math lives in the compiler so both
engines agree exactly.

---

## 4. MCP resources

Static knowledge the AI reads before/while composing (all under `assets/`, served as
`animmcp://` resources):

| Resource | Content |
|---|---|
| `animmcp://rig/{name}` | R15 rig profile: joint pivots (Motor6D-aligned), IK chains + pole hints + hinge signs, **semantic anchors**, joint limits, drag depths, exaggeration channels, scale sanity bounds |
| `animmcp://docs/style-bible` | how every category should *feel*; energy anatomy of a hit; lessons studied from Combat Warriors/TSB/Deepwoken; per-category taste |
| `animmcp://docs/animation-principles` | the classic principles mapped to the exact tool/parameter implementing each |
| `animmcp://docs/animation-categories` | per-category playbook: Animate-script slots, exact priority values, loop rules ("End" keyframe, duplicate-first-key seams), locomotion sync math (WalkSpeed 16), R6 notes |
| `animmcp://docs/combat-timing` | Roblox-calibrated numbers: M1 cadence 0.30–0.45s, hitbox windows, hit-pause frame counts, endlag economics, verified Combat Warriors benchmarks |
| `animmcp://docs/marker-vocabulary` | standard marker names/values (`Hit`, `HitboxOn/Off`, `SFX`, `VFX`, `CameraShake`, `CancelOpen`, `DashStart`…) and placement rules |
| `animmcp://docs/roblox-export-rules` | plugin path vs FBX path, priority rules, the "markers can't ride FBX" constraint, loop/length/density limits |
| `animmcp://docs/quality-gates` | every gate, thresholds, auto-fix ids |
| `animmcp://library/poses` | pose index: names, tags, descriptions (never angles); `_l/_r` auto-mirroring |
| `animmcp://library/fragments` | masked partial poses: guards, twists, crouches, leans, head snaps |
| `animmcp://grammar` | strike catalog (windup/extend pose pairs + anchor + arc + damage/knockback per strike), ACTION catalog (emotes/gestures/interactions/reactions as multi-phase motions with markers + optional IK), strike templates (m1_combo, single_heavy, dash_attack, aerial_attack), cycle templates (walk, run, idle, swim, swim-idle, climb, crouch-walk, dance groove), sequence templates (emote_solo, interaction, reaction), composition rules |
| `animmcp://references` | reference DB: frame-counted timing signatures + observations (boxing, anime rush, greatsword, iai, launcher, dash, aerial) — grown by `save_as_reference` and `import_reference_clip` |
| `animmcp://bad-examples` | anti-pattern DB: vacuum punch, foot skate, floaty, mushy contact, popping elbow, robot timing… each mapped to the gate that catches it |
| `animmcp://session/plan` | live view of the current plan |

Styles and timing profiles are data (`assets/styles`, `assets/timing`) surfaced through
`list_styles_and_timing`. Everything is plain JSON/Markdown — extending the system is
editing data files, then `reload_library`.

---

## 5. MCP tools (33)

Grouped by phase; every tool's docstring carries "when to call" guidance for the AI.

**Session** — `create_rig_session` (boots engine, returns anchors/effectors),
`get_session_status`, `reload_library`.

**Discovery** — `list_pose_library` (tags/search), `list_pose_fragments`,
`list_styles_and_timing`, `get_motion_grammar`, `search_motion_reference`,
`list_bad_examples`.

**Compose & refine (Level 1→2)** — `compose_move` (strike templates → full plan with
auto IK/locks/markers/hit-pause + grammar lint; cycle templates → in-place looping
walk/run/idle/swim/climb/crouch-walk/dance with mirrored halves, seam closure,
footstep markers and category-correct priority; sequence templates → emotes/
interactions/reactions from the action catalog with neutral bookends, inter-action
resets, gesture markers and foot handling), `get_plan`/`set_plan`, `update_beat`,
`add_beat`, `remove_beat`, `apply_pose_sequence`, `apply_pose_fragments`, `add_overlay`
(span layering: the upper/lower-body tool), `set_ik_targets`, `apply_motion_path`,
`lock_feet`, `set_root_motion` (visual vs gameplay modes), `add_hit_pause`,
`add_markers`, `apply_timing_profile`, `apply_style_modifiers`.

**Solve & iterate** — `solve_animation` (compile+solve+bake, returns beat→frame map and
warnings), `render_preview` (contact sheet/GIF/MP4 — returns the image inline so the AI
*sees* it), `critique_motion` (all gates → findings with frames, metrics, fix ids),
`repair_animation` (applies fixes, re-solves, re-critiques in one call; `auto=true`
applies everything the last critique suggested), `bake_animation`.

**Export** — `export_for_roblox` (anim.json + sidecar + config + Luau (+FBX/blend on
Blender); combat moves ship `CombatConfig.luau` with hit windows/damage/knockback,
everything else ships `ActionConfig.luau` with the marker event timeline, footsteps,
loop/priority/category and root motion; refuses on failing gates unless forced;
starts the localhost server and returns plugin URLs), `create_marker_sidecar`,
`generate_combat_config` (category-aware: emits whichever config fits the move).

**Advanced** — `make_variants` (deterministic combo variants: cadence jitter, style
mutation, mirrored-strike substitution), `save_as_reference`, `save_pose_from_frame`
(harvest a solved frame into the pose library), `import_reference_clip` (BVH timing
mining).

Full input schemas are in `server/animation_mcp/server.py`; example call sequence in
`examples/request_4hit_m1.json`.

---

## 6. Walkthrough: "Make a fast anime 4-hit M1 combo"

The exact flow (this repo's smoke test runs it; artifacts in `examples/`):

1. **Session.** `create_rig_session(rig="r15_blocky", fps=60)` → engine boots (Blender
   if available), returns effectors + anchor names.
2. **Ground in reference.** `search_motion_reference("anime rush 4 hit combo")` →
   `anime_rush_4hit`: strikes are 2–4 frames, finisher windup ×1.7, contact holds 4–6f,
   torso yaw escalates 15→50°. The AI picks `anime_rush` timing + `anime_shonen` style
   from the entry's suggestions.
3. **Choreography.** `compose_move(name="m1_anime_4hit", template="m1_combo",
   strikes=["jab_l","cross_r","hook_l","uppercut_r"], …)`. The grammar lints the strike
   list (alternation ✓, energy 1→2→2→3 ✓, levels vary ✓) and expands it to 15 beats
   (ready; windup/strike/contact ×4; recover; settle), 4 IK directives (jab/cross
   straight to `enemy_chest`/`punch_through_chest`, hook on `arc_left` bow 0.45 to
   `enemy_head`, uppercut on `arc_up` bow 0.5 to `uppercut_exit`), full-span foot locks,
   21 markers (SFX/HitboxOn/Hit/HitboxOff per hit, ComboNext windows, finisher
   CameraShake+VFX), and a 3-frame finisher hit pause.
4. **Taste pass.** `apply_pose_fragments("h4_windup", [{"name":"crouch_deep","weight":0.6}])`
   deepens the finisher telegraph; `apply_style_modifiers(overrides={"overshoot":0.45})`.
5. **Solve.** `solve_animation` compiles: timing profile resolves beat durations
   (finisher windup ×1.7), poses compose with exaggeration on torso/head/root channels,
   strike keys get `snap` (EXPO) easing with BACK overshoot, follow-through drag offsets
   hand/head keys (except the striking chain — hits land on time), the hit pause expands
   the timeline at frame 72 and shifts the 9 markers after it, vibration keys shake the
   torso during the pause. The engine then solves IK along the arcs (hinge-correct
   elbows), pins both feet (heel-rise fallback when the uppercut lifts the body), and
   bakes 124 frames.
6. **Look + measure.** `render_preview` returns a contact sheet (the AI sees silhouettes
   and spacing); `critique_motion` returns score 100 here — in a worse first draft it
   returns e.g. `weak_impact hit2 (peak 14 studs/s, fix: increase_extension)` or
   `foot_sliding (fix: pin_feet)`.
7. **Repair loop.** `repair_animation(auto=true)` applies mechanical fixes and
   re-critiques in one call; taste problems get plan edits instead. Converges in ≤3 loops.
8. **Export.** `export_for_roblox(formats=["fbx"])` → `exports/m1_anime_4hit/`:
   `anim.json` (488 reduced keys from 2040 baked — 76% reduction at 0.7° tolerance),
   `markers.json`, `combat_config.json` + `CombatConfig.luau` (hit windows from markers,
   damage/knockback from the strike catalog, launcher knockback [0,18,-6], cancel
   windows, endlag), `.fbx`, and the file server starts.
9. **Into Roblox.** The Studio plugin imports `latest/anim.json` → `KeyframeSequence`
   with nested quaternion Poses + 23 KeyframeMarkers → *Register Temp Id* → an
   `AnimationTrack` whose `GetMarkerReachedSignal("Hit")` drives the combat system
   configured by `CombatConfig.luau`.

---

## 7. Public tools & services — what to use where

| Tool | Role in this system |
|---|---|
| **Blender Python API (bpy)** | the fidelity engine: F-curves with native BACK/EXPO/ELASTIC easing, evaluated-depsgraph sampling, Workbench headless renders, FBX. Daemon pattern (`blender -b --python animmcp_daemon.py`) keeps one warm process per session. Verified on 4.0 and 5.1 (slotted-actions API handled). |
| **Blender IK & constraints** | per-chain IK constraints with hinge axis locks/limits (`lock_ik_y/z`, `use_ik_limit_x`) so elbows/knees bend anatomically; COPY_ROTATION for foot flattening; influence-keyed handoff back to FK. |
| **Mixamo** | free humanoid clips → download as FBX/BVH → `import_reference_clip` mines cadence/holds. Good for grounded boxing/martial-arts timing references. |
| **Rokoko Video / Vision** | webcam mocap → BVH. Record yourself shadow-boxing the combo you want, import the timing signature. |
| **DeepMotion / Plask** | video-to-3D mocap; same inflow path. DeepMotion's rotation data is noisy — that's fine, we extract *timing*, not transforms. |
| **Cascadeur** | physics-assisted keyframe polish. Outside the loop: export FBX from Blender, polish a hero finisher there, re-export. Not automated (no headless API worth depending on). |
| **MediaPipe Pose / EasyMocap** | self-hosted video→pose for a future auto-reference service; the reference-entry format is already the contract — a MediaPipe worker just writes entries. |
| **FBX / glTF / BVH** | FBX = Roblox import + DCC round-trips (markers do NOT survive it — hence the plugin path). BVH = reference mining (pure-python parser included). glTF = future web previews. |
| **Roblox Blender↔Studio flows** | the official avatar importer accepts our FBX (bones named exactly as R15 parts); the included plugin is the primary path because it carries markers, priority, loop, and temp-id playtesting in one click, and can *measure rigs back* into rig profiles. |
| **Local motion libraries** | drop BVH packs (e.g. CMU conversions) into a folder and batch `import_reference_clip` to grow the reference DB offline. |

---

## 8. Quality control (the gates)

Implemented in `server/animation_mcp/critique.py`; thresholds in
`assets/docs/quality_gates.md`; every finding carries frames, a metric, the matching
anti-pattern id, and a repair id. **Gates are category-aware**: locomotion and dance
are exempt from foot_sliding (treadmill feet / steps are correct), idles and cycles
skip the contrast check, gesture categories get softer accent norms, beats tagged
`feet_move` (sitting, kneeling) exempt frame-by-frame, and idles gain their own gate.

| Gate | Measures | Catches |
|---|---|---|
| `foot_sliding` | ankle XZ speed while locked/grounded (hit-pause + feet_move frames exempt; locomotion/dance categories exempt) | foot skate, ice-skater lunges |
| `floaty` | peak÷mean tip speed (needs ≥3.0 for combat; softer for emotes; skipped for cycles/idles) | underwater motion, uniform easing |
| `idle_life` | idle-category peak tip speed within 0.25–8 studs/s; loop required | statue idles, fidgety idles |
| `weak_impact` | per-hit peak tip speed in the 6 pre-contact frames; post-contact stillness ≥3f | vacuum punches, mushy contacts |
| `timing_rhythm` | hit cadence vs 0.25–0.55s; windup ≥4f; metronome detection | robot timing, invisible tells |
| `silhouette` | striking tip's distance outside the torso box at each hit | unreadable mud |
| `joint_integrity` | euler limits per joint (±6° slack); angular-velocity spikes >40°/frame | broken elbows/wrists, IK pops |
| `root_motion_bounds` | total travel vs rig max; per-frame teleports >0.5 studs | teleporting root |
| `marker_alignment` | `Hit` frame vs closest approach of the effector to its IK target (±3f) | hitbox/animation mismatch |
| `scale_sanity` | NaNs, reach beyond rig limits, feet through floor | exploded solves, wrong-scale rigs |
| `loop_seam` | first↔last pose delta when looping (≤1° mean) | drifting loops |
| `too_basic` | distinct pose count, torso-yaw range, easing variety | preset-feeling output |
| `export_rules` | priority, length ≤10s | Roblox-side surprises |

Score = 100 − (15·fails + 5·warns + 1·infos); export refuses on fails unless forced.
During development these gates caught four real solver bugs (foot-reach clamping,
elbow frame sign, IK→FK handoff pops, Blender IK twist) — they police the system
itself, not just the AI's taste.

---

## 9. Advanced features (how each works)

- **Reference blending**: multiple `search_motion_reference` results inform one plan —
  cadence from one entry, hold lengths from another, applied via `update_beat`/profiles.
- **Upper/lower-body layers**: `add_overlay` masks fragments over beat spans (guard
  during recovery, lean during a rush); foot locks + root motion keep the lower body
  independent. True multi-track NLA layering is roadmap (the Blender side is built for it).
- **Auto M1 variants**: `make_variants` — deterministic seeded mutations (cadence jitter,
  exaggeration shifts, mirrored-strike swaps with IK effector/arc flips). Load with
  `set_plan`, critique each, ship a variant set so combos don't feel canned.
- **Style sliders**: continuous (`exaggeration`, `overshoot`, `settle`, `drag_frames`,
  `contact_hold_extra`, `arc_bias`, `vibration`) — presets are just bundles; overrides merge.
- **Anime exaggeration**: exaggeration scales rig-profile-listed channels (torso/head
  yaw+pitch, root crouch/drive) with per-channel caps + joint-limit clamps; overshoot
  maps to BACK easing (Blender-native; extrapolating slerp in fallback).
- **Hit pause**: compiler-level timeline expansion with decaying torso vibration keys;
  markers re-resolve after the shift by construction.
- **Motion arcs**: quadratic bezier per IK directive (`arc_up/down/left/right/out` ×
  bow); style `arc_bias` defaults arcs for arc-shaped strikes.
- **Dash/lunge root motion**: `visual` (baked into the Root joint, ≤~2 studs),
  `gameplay` (exported as a sampled curve in the combat config for the game's
  body-mover — keeps server position in sync), or `both`.
- **Sword arcs**: sword strikes in the catalog carry `TrailOn/TrailOff` markers and
  arc paths; the thrust lunges via root motion. (Weapon bone/prop attachment: roadmap.)
- **Aerial attacks**: `aerial_attack` template — visual hop root motion, tuck
  anticipation, spike, land-crouch absorb; no foot locks while airborne.
- **Procedural cleanup**: hinge-corrected IK, reach clamping with vertical heel-rise
  fallback, IK→FK blend-out windows, quaternion sign continuity, root low-pass
  (`smooth_root`), key reduction at export.
- **AI critique loops**: preview images + measured findings + one-call repair
  (`auto=true` re-solves and re-scores).
- **Learning library**: `save_as_reference` (timing entries) and `save_pose_from_frame`
  (harvest solved poses) write into `learned_*.json` next to the seed assets.

---

## 10. Folder structure

```
Animation MCP/
├── README.md / DESIGN.md / pyproject.toml
├── server/animation_mcp/
│   ├── server.py            # MCP surface: 33 tools, 12 resources
│   ├── schemas.py           # Plan (L1/2) · Program · BakeResult (L3)
│   ├── library.py           # assets, pose composition, mirroring, learning
│   ├── composer.py          # template+strikes → Plan, grammar lint
│   ├── compiler.py          # Plan → Program (all timeline math)
│   ├── engine_base.py / engine_fallback.py / engine_blender.py
│   ├── kinematics.py        # vec/quat, hinge-aware 2-bone IK, arcs
│   ├── easing.py            # shared easing + Blender F-curve mapping
│   ├── critique.py          # 12 gates
│   ├── repair.py            # fix-id → plan mutation
│   ├── roblox_export.py     # anim.json, sidecar, combat config, Luau
│   ├── reference_import.py  # BVH timing mining
│   └── http_serve.py        # exports file server for the plugin
├── blender/
│   ├── animmcp_daemon.py    # JSON-over-TCP server inside headless Blender
│   └── bpy_ops.py           # rig build, keys, IK, locks, sampling, render, FBX
├── assets/
│   ├── rigs/r15_blocky.json
│   ├── poses/ fragments/ styles/ timing/ grammar/ references/ bad_examples/
│   └── docs/  (style bible · principles · combat timing · markers · export rules · gates)
├── roblox/AnimMCPImporter.luau
├── examples/                # generated from the real pipeline (make_examples.py)
├── scripts/  smoke_test.py · probe_blender.py · make_examples.py
└── exports/<move>/          # anim.json · markers.json · combat config · luau · fbx · preview/
```

Example artifacts (all real pipeline output): `examples/request_4hit_m1.json` (tool-call
sequence), `plan_4hit_m1.json` (semantic plan), `critique_report_4hit_m1.json`,
`markers_4hit_m1.json`, `combat_config_4hit_m1.json`, `anim_excerpt_4hit_m1.json`.

---

## 11. Roadmap

**MVP — done in this repo.** Dual engines (verified agreeing to 0.000 studs), full tool
surface, seed libraries, critique/repair loop scoring 100 on the canonical combo,
exports, Studio plugin, BVH reference mining, variants, learning loop.

**Generalization — done in this repo.** The category system (combat / locomotion /
idle / emote / dance / interaction / reaction) with category-aware gates; role aliases
(anticipation/action/hold/transition); the action catalog + sequence templates (15
seed actions: waves, bows, cheers, claps, points, shrugs, facepalms, salutes, sits,
pickups, drinks, reaches, scares, collapses); five new cycle templates (swim,
swim-idle, climb, crouch-walk, dance groove) with their pose sets; joint-limit-aware
overshoot capping; feet-release handling for sit/kneel; general fragments, styles and
timing profiles; ActionConfig export; the animation-categories playbook; and studied
reference entries from Combat Warriors / TSB / Deepwoken (verified claims only —
unavailable frame data is explicitly marked, never guessed). Verified end-to-end by
`scripts/verify_general_animation.py` (all categories pass their gates at 95–100).

**v0.2 — fidelity & breadth.** Weapon props (sword bone + grip attachments, trail
emitter markers per blade point); **R6 rig profile** (single-part limbs, one-bone
chains — Combat Warriors itself is R6, so this is the authenticity milestone);
pole-target control on the Blender side; richer pose seeds per archetype
(brawler/katana/greatsword/martial-arts packs); paired two-character sequences
(glory-kill-style synchronized executions — attacker + victim clips solved
together); silhouette gate upgrade to rendered-pixel analysis; `verify in Studio`
loop via plugin round-trip screenshots.

**v0.3 — motion intelligence.** Full BVH/FBX retarget onto the R15 profile in Blender
(then `save_pose_from_frame` harvests contact poses from real mocap); MediaPipe worker
for video→reference; NLA multi-track layering (true upper/lower tracks with per-track
weights); curve-level polish tools (per-channel smoothing, settle-bounce synthesis).

**v0.4 — production.** Batch move-set generation (whole M1 chains + skills from one
brief, consistent style); Open Cloud asset upload from the server (publish animations
without Studio clicks); team library sync (shared learned poses/references); per-game
threshold packs for the gates.

**Honest limitations today**: seed poses are functional, not hero-quality (the loop +
fragments + your own `save_pose_from_frame` harvests are how quality compounds);
silhouette/floaty gates are proxies, not perception; no finger/face animation (R15 has
none); Cascadeur stays manual.
