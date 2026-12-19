# Animation MCP: original AI authoring

A character animation is `ideas`, `animate`, `edit`, `look`: read `animmcp://docs/animate` (`guide("animate")`) and stop
there. What follows is for everything else, and those tools are reached through `more_tools`.

You create the performance; these tools expose animation controls, Blender,
measured rigs, iteration and evidence. Presets are optional conveniences.

Start with `animmcp://docs/quickstart`: body controls (place hands and feet,
aim the head, turn/lean the pelvis and spine), timing, tested R15/R6 recipes,
secondary-motion polish and how to read the review images and craft notes.
Read `animmcp://docs/motion-authoring` for R6, measured R15, source-model reuse,
motion import, pose layers, contact fades and long choreography.

1. Inspect the brief and references. Whenever modeling an asset, search and gather
   strong reference images FIRST, preferably front/side/rear/detail angles. Use
   Blender MCP reference tools and available web image search. Inspect images and
   record source URLs, observations and uncertain hidden geometry before building.
2. Inspect the real scene or rig. `create_session_from_studio` reads Motor6D,
   AnimationConstraint or Bone rest bases and starts a durable session automatically.
   For offline work use `create_rig_session` with a custom rig_profile, `r6_classic`
   or `r15_native`. The legacy `r15_blocky` is approximate. Never assume a stored
   fixture matches a custom avatar or a rig after runtime scaling.
3. For original rig motion use `author_poses`: sparse, explicit joint Euler degrees
   or xyzw quaternions, root offsets, timing, holds and interpolation. `edit_pose`
   changes one pose. `set_plan` accepts a complete editable document. The optional
   pose/fragment libraries and `compose_move` remain available for useful starts.
4. Add moving/attached props and constraints with `set_object_constraints`. Use
   authored grip transforms, foot contacts and stable pole directions. Solver error
   reports distinguish failed, unreachable and underweighted contacts. There is no
   silent limb stretching or pose-limit clamping. Clearance is measured explicitly.
5. For arbitrary Blender objects, creatures, shape keys, cameras, control rigs,
   modifiers or simulations use the scene workbench: `inspect_blender_scene`,
   `animate_blender_scene` or `submit_blender_job` with original bpy code. Read
   `animmcp://docs/scene-workbench`. Existing authored geometry can be reused intact.
6. Solve, inspect selected world landmarks with `sample_motion`, and render. A
   contact sheet checks shape/poses; continuous playback checks motion. Render full
   assemblies and fitted equipment using `render_asset_views`. Iterate locally and
   compare the same camera/frame range. Do not polish the wrong major shape.
   `compare_motion` compares saved solved revisions by time or normalized time,
   reporting joint drift, duration changes and added/removed markers.
7. `critique_motion` returns mechanical_status, applicable metrics and contact
   residuals. Calm holds, locomotion and creatures do not inherit combat cadence
   rules. Numerical checks never grant visual or runtime approval. Record actual
   reviewed evidence with `record_motion_review`; any edit invalidates that review.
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
timeline. Cosmetic markers must not become authority for server damage.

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
# Contact continuity when authoring equipped motion

Use measured grip attachments and object constraints. The contact solver retains
the preceding solved bend axis so a near-perpendicular anatomical hint does not
cause an arbitrary 180-degree segment roll. The authored pole still determines
elbow position. Mechanical review also samples local quaternion interpolation at
quarter, half and three-quarter intervals and reports predicted contact drift.
This predicts a transport risk; inspect fractional-time native playback and full
normal-speed cycles separately. Keyframe grip success never proves continuity.

When the solver implementation changes, restart its process before new authoring;
saved bakes and reviews are invalidated by the implementation hash on reload.
Keep accepted exported animations unchanged until a new solve has its own review.
