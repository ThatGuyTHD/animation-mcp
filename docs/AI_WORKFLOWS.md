# Animation MCP: original AI authoring

## A character animation

Read [animating](../assets/docs/animate.md) (`guide("animate")`). To paste into a chat:

```text
Use animation-mcp to animate <the move>. Call ideas first, then animate. Look hard at the picture and edit until it
reads, two or three rounds. Show me look(what="viewer"), then import_animation_to_studio.
```

Everything below is for the rest: rigs that are not people, captured motion, cutscenes, Blender scenes, and clips made
the older way. Those tools are reached through `more_tools`.

## Everything else

You create the performance; these tools expose animation controls, Blender,
measured rigs, iteration and evidence. Presets are optional conveniences.

Start with [the quickstart](../assets/docs/quickstart.md) (`animmcp://docs/quickstart`).
It covers body controls, timing, tested R15 and R6 recipes, polish, and how to
read the review images and craft notes. For R6, measured R15, source-model
reuse, motion import, pose layers, contact fades and long choreography, read
[motion authoring](../assets/docs/motion_authoring.md) (`animmcp://docs/motion-authoring`).

## Copy-paste prompt (the older tools)

```text
Use animation-mcp. Read animmcp://docs/quickstart. Create an r15_native session
and author <the move> with body controls (pelvis/spine/head/hands/feet), not raw
joint angles. Add Hit/SFX/VFX markers and hit pauses, set_polish overlap 0.4 and
breathing 0.3, then solve. Look at both render_preview images, read the craft
notes from critique_motion, fix the most important note with edit_pose, and
repeat until the notes you agree with are resolved. Then export_for_roblox.
Tell me what you checked and what remains unverified (playback on the real
avatar in Studio).
```

## Full workflow

1. Inspect the brief and references. Whenever modeling an asset, search and gather
   strong reference images FIRST, preferably front/side/rear/detail angles. Use
   Blender MCP reference tools and available web image search. Inspect images and
   record source URLs, observations and uncertain hidden geometry before building.
2. Inspect the real scene or rig. `create_session_from_studio` reads Motor6D,
   AnimationConstraint or Bone rest bases and starts a durable session automatically.
   For offline work use `create_rig_session` with a custom rig_profile, `r6_classic`
   or `r15_native`. The legacy `r15_blocky` is an approximate fixture. Never assume
   a stored fixture matches a custom avatar or a rig after runtime scaling.
3. For original rig motion use `author_poses` with body controls per key pose:
   hand and foot targets, look-at, and pelvis/spine turn/lean/tilt. The server
   solves the joint rotations; planted feet are auto-locked. Explicit joint Euler
   degrees or xyzw quaternions remain available for anything else. `edit_pose`
   changes one pose (body controls merge per control). `set_polish` adds
   follow-through and breathing. `set_plan` accepts a complete editable document.
   The optional pose/fragment libraries and `compose_move` remain available for
   useful starts.
4. Add moving/attached props and constraints with `set_object_constraints`. Use
   authored grip transforms, foot contacts and stable pole directions. Solver error
   reports distinguish failed, unreachable and underweighted contacts. There is no
   silent limb stretching or pose-limit clamping. Clearance is measured explicitly.
5. For arbitrary Blender objects, creatures, shape keys, cameras, control rigs,
   modifiers or simulations use the scene workbench: `inspect_blender_scene`,
   `animate_blender_scene` or `submit_blender_job` with original bpy code. Read
   `animmcp://docs/scene-workbench`. Existing authored geometry can be reused intact.
6. Solve, then `render_preview`. By default it returns labelled side and front
   key poses, plus an onion-skin view with spacing trails and a speed graph. Use
   `mode="mp4"` (Blender) for real-time playback and `mode="contact_sheet"` for
   sourced skins. Inspect world landmarks with `sample_motion`. Render full
   assemblies and fitted equipment using `render_asset_views`. Iterate locally
   and compare the same camera/frame range. Don't polish the wrong major shape.
   `compare_motion` compares saved solved revisions by time or normalized time,
   reporting joint drift, duration changes and added/removed markers.
7. `critique_motion` returns mechanical_status, applicable metrics and contact
   residuals, plus `craft` notes: anticipation, spacing, ease, holds, overlap,
   arcs, twinning, balance, contact, power and impact, each with frames and a
   suggested edit. Calm holds, locomotion and creatures do not inherit combat
   cadence rules. Numerical checks never grant visual or runtime approval.
   Record actual reviewed evidence with `record_motion_review`; any edit
   invalidates that review.
8. Export exact revisions. `export_for_roblox` writes into session/revision folders
   and returns precise URLs; `import_animation_to_studio` creates native sequences
   and optional temporary playtest IDs without a manual plugin/paste workflow.
   Choose the intended named Studio first. Temporary IDs are not production assets;
   publish through the normal Roblox workflow and use native AnimationTracks.
   In an already running Studio playtest, `preview_motion_in_studio` plays the
   exact revision on an owned temporary clone. `get_studio_motion_preview`
   reports marker and landmark telemetry or cancels and cleans up the clone.
   Server telemetry does not establish client visual, sound or gameplay correctness.

Pass `session_id` on every session call and `expected_revision` on edits. Multiple
sessions never share a mutable plan. Invalid edits roll back. `list_sessions` finds
saved sessions after a restart; pass the saved id to resume. Plans, measured rigs,
libraries and solved samples are persisted. `get_plan` returns an envelope with
`plan` and provenance; `set_plan` accepts the envelope or the plan itself.
`release_session_engine` frees a Blender process while preserving resumable work.
Explicit resource paths `animmcp://session/{session_id}/plan` and `/rig` avoid
ambiguity when several sessions are open. Library resources work before any session.

`export_cue_timeline` derives animation/VFX/camera/sound cues from one compiled
timeline and supplies an editable Luau player plus an inert Studio module kit.
`animmcp://docs/cue-runtime` covers effect ownership, track binding, pause, seek,
loops and interruption. Cosmetic markers must not become authority for server damage.

The reference library is timing guidance. `import_reference_clip` mines BVH timing.
For full existing GLB/glTF/FBX/BVH performances use `import_motion_asset`, then
`create_session_from_motion_asset` or `retarget_motion_asset`. These do not estimate
poses from video. Source skins and materials can be reused intact; keep attribution.
After editing acting, contacts or choreography, use `retarget_animation` to adapt
the current performance to another measured rig. It retains the source plan and
rig for reconstruction and binds measured hit effectors to destination limbs.
If contact guides are present, choose `object_mode="bake"` to retain their solved
character influence while adapting props and VFX separately. Refit destination
contacts; see `animmcp://docs/motion-authoring` for mapping and recovery details.
Report supported capabilities and evidence honestly; never substitute a preset for
an unmet brief or mechanical success for convincing acting and gameplay.
