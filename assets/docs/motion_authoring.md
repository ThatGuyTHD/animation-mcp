# Motion authoring, R6 and sourced performances

This workbench gives an AI editable animation controls. It does not contain a
trained text-to-motion model and does not certify AAA quality from a prompt or
solver score. Choose an appropriate existing model and good motion references,
then judge the resulting performance on that model in its intended game context.

## Choose the route

| Need | Start with | Follow with |
|---|---|---|
| Actual Roblox avatar | `create_session_from_studio` | Original poses or `retarget_motion_asset` |
| Offline R6 | `create_rig_session(rig="r6_classic")` | Six real joints, rigid limb constraints, native export |
| Offline measured R15 | `create_rig_session(rig="r15_native")` | Measured native proportions; remeasure the live avatar before import |
| Authored motion and its existing skin | `inspect_motion_asset`, `import_motion_asset` | `create_session_from_motion_asset`, solve, render, edit |
| External learned motion with measured joint samples | `create_session_from_motion_asset(motion_file=...)` | Verify source replay, then `retarget_motion_asset(motion_file=...)` on the measured destination |
| Walk/run/idle/combat/sit/lie/cast/weight-shift starting studies | `create_motion_study` | Edit the complete returned plan; these are unapproved drafts |
| Long choreography | `assemble_sequence` | Pose layers, explicit contacts, cues and shot-by-shot playback |
| Creatures, VFX objects, shape keys, cameras or simulations | Scene workbench | Existing geometry, arbitrary Blender channels and rendered evidence |

`list_rig_profiles` lists available fixtures. `r15_blocky` remains a legacy
approximate rig for older pose libraries; it is not a measurement of every avatar.
Imported character previews reuse the source skin, weights and materials. Roblox
part previews show measured bounds, which do not reproduce every MeshPart surface.
Judge final deformation and occlusion in Studio with the actual meshes.

Measured native profiles use the model pivot as their coordinate origin, which
is usually near the hips. When `ground_y` is absent, a profile with both measured
feet uses the lowest rest foot bound as its default support height. The profile
records `ground_reference.kind="rest_foot_bounds"`; this is a standing reference,
not a measurement of the surrounding scene. An R6 pivot three studs above its
soles therefore has `ground_y=-3`, not zero. Explicit `ground_y` values are kept.
For another floor, seat or ledge, inspect the actual surface and set its height
in these same character coordinates before authoring the contact. A native
joint/curve comparison can pass while the whole body floats above the visible
floor, so inspect world placement in the live viewport too.

The Studio importer refines native keyframe intervals when an exported joint
rotates more than eight degrees between keys. Each added pose is sampled from
the same exported curve. This reduces native interpolation error during fast
actions while retaining sparse static holds, cue times and clip duration.
Export reduction metrics and native playback measurements remain separate.

## Increase contact sampling without changing the clock

If a plant or grip meets its tolerance at baked frames but drifts between them,
use `resample_animation(fps=120)` on a saved source revision, then solve and
critique again. The new rate must be a higher integer multiple of the current
rate, up to 240. For example, a 30 FPS source can become 60, 90 or 120 FPS.
Mechanical review compares sampled between-key drift with the contact's declared
tolerance; `interpolated_contact_warn` and `interpolated_aim_warn_deg` remain
explicit review overrides. Each contact report includes its sample count and
`status="not_sampled"` when no checked fraction reaches full strength. A zero
error with no samples does not verify a plant.

Resampling freezes the source acting before contacts are applied. Foot locks
and other constraints stay editable and solve on the denser grid. Captured foot
anchors and measured sole offsets remain fixed. Duration, frame-count hit
pauses, duplicate cues, hit effectors, gameplay travel and object tracks retain
their existing timing in seconds. The complete original plan remains in
`metadata.resampling_source`; the operation and scope are recorded in
`metadata.resampling`. Edit that source when changing semantic choreography;
the new base pose keys are sampled source acting.

Denser solving can change the corrected body trajectory and the orientation
chosen by an existing foot capture policy. Compare root correction speed and
acceleration as well as contact drift. More samples do not guarantee smoother
motion. A clip with no live contacts retains its interpolated acting and gains
no new motion detail. Native playback, floor clearance and artistic review
remain necessary for judging the resulting performance.

## Add travel to an existing performance

`set_root_motion` adds an editable displacement segment between named beats.
`vector` uses **canonical world axes**, not the actor's changing local frame.
For a turn or roll, measure a useful upright source pose, project its forward
direction onto the ground and use that fixed direction for the travel vector.
The body can then rotate through the motion without steering its path upside down.

```python
set_root_motion(kind="drift", from_beat="takeoff", to_beat="landing",
                vector=[1.4, 0, -5.8], ease="sine_in_out", mode="both")
```

This example is a world-space path. Choose the distance, direction, interval and
easing for the measured performance. Finish travel before a planted landing if
the subsequent pose should remain stationary. `lunge`, `dash`, `step` and `drift`
remain at the final displacement; `hop` and `recoil` return to zero. Segment travel
freezes during inserted or already-baked hit-stop windows, with overlapping hold
intervals counted once. Existing pose-root and gameplay-root key curves retain
their own authored sampling; this does not infer a pause in unrelated curves.
Optional root smoothing preserves the added travel's held value, including the
first and last sample of a stop, while still filtering the authored base curve.

`mode="visual"` adds travel to the animated root. `"gameplay"` emits a separate
movement curve. `"both"` writes the same travel to both outputs for inspection and
integration; applying both as world movement would double the displacement.
Choose the intended runtime consumption explicitly. Contacts solve after visual
travel, so world-fixed plants or prop grips may need new intervals or targets.
The tool adds a segment; replace or remove entries in the plan's `root_motion`
list when revising one. Source motion and cue timing remain editable.

## Import a performance faithfully

1. Obtain a suitable existing GLB/glTF, FBX or BVH with usable rights. Keep its
   source page, author, license, scale/facing assumptions and original file.
2. `inspect_motion_asset(path=...)` starts a Blender job. Poll `get_blender_job`;
   inspect exact armature, root bone, action names and durations in the result.
3. Call `import_motion_asset(path, action, rig_name, root_bone, fps,
   units_scale, source_forward, loop, provenance)`. `source_forward` means the
   direction **after Blender import**. A pelvis root excludes a dummy scene root
   when that is appropriate for the actual hierarchy.
4. Poll the import job to completion. `create_session_from_motion_asset(job_id)`
   adopts the measured rig and clip into a new session. Solve and compare with
   the source before retargeting. Elapsed time is preserved across FPS conversion.
5. To adapt it, create/measure a target session and call
   `retarget_motion_asset(job_id, session_id=target_id, expected_revision=...)`.
   This uses measured rest directions and declared humanoid chains. An explicit
   `joint_map` maps exact target names to exact source names; arbitrary rigs may
   require that map. Unsupported non-root translation or animated scale fails
   explicitly; use the scene workbench to retain such channels.

The default `torso_mode="landmarks"` fits the visible torso span when the
destination reduces the source spine articulation, as with a multi-joint spine
adapted to R6. When the mapping covers the complete root-to-chest chain in order,
retargeting keeps those source bone rotations. Applying a collapsed torso fit
to an already complete spine would erase part of a bend or roll, even when
retargeting onto the very same skeleton. `metadata.retarget.torso_adaptation`
records the effective mode, reason and both measured spine paths. Explicit
chest mappings and `torso_mode="bone"` retain their mapped rotations. This
preserves representable acting; different proportions, fewer joints and rest
poses still require contact and deformation review on the destination model.

### Retarget the performance after editing it

Use `retarget_animation(rig="r6_classic", session_id=..., expected_revision=...)`
to adapt the **current edited performance**. This includes its solved acting
layers, IK, contact corrections, assembled choreography and visual/gameplay
travel. It avoids returning to the original import, which has none of the later
edits. The destination can be a library rig or a measured `rig_profile` whose
name matches `rig`. Unusual skeletons or expanded topology may require an exact
destination-to-source `joint_map`; omitted articulation is not invented.

The tool changes the current session's rig and plan after the destination
compiles. It retains the full editable source under `metadata.source_plan`, the
measured source geometry and skin binding under `metadata.retarget_source_rig`,
and its prior session/revision/hash under `metadata.retarget_source_session`.
To reconstruct that source separately, create a rig session with the retained
profile and use `set_plan` with the retained source plan. The original saved
revision also remains available, including its library snapshot. If the source
uses custom pose/style libraries, reuse those dependencies when reconstructing
it. This works even if both profiles use the same
name. Source constraints are baked into the adapted motion; refit contacts on
the actual destination. If source contact guides or other objects are present,
default `object_mode="reject"` requires an explicit choice. Use
`object_mode="bake"` to retain their solved influence on the character while
omitting destination object tracks. The omitted names are listed under
`metadata.retarget.object_adaptation`; the complete original object tracks and
constraints remain in `metadata.source_plan`. Props and VFX themselves need
separate scene adaptation. This choice does not retarget object coordinates or
create a native scene-object player.

Both retarget tools now bind measured hit selectors to destination joints. For
example, R15 `RightHand` becomes R6 `Right Arm`; an alias such as `right_hand`
stays intact when it resolves to the same destination effector. Exact joint
mappings take precedence over semantic limb matching. If a measured source
effector has no unique destination, provide `effector_map`, for example
`{"LowerTorso":"Torso"}`. Its values must be existing destination joints or
effector aliases. Hit times, duplicate cues and existing pause durations remain
intact. Game-owned selectors unknown to the source rig remain unchanged and
are listed in `metadata.retarget.effector_adaptation.external_selectors` for
integration review; this does not verify an external weapon attachment.

The regression asset is the [Quaternius Universal Animation Library Standard](https://quaternius.itch.io/universal-animation-library),
authored by Quaternius and Gonzalo Furnier under CC0. For its Unreal/Godot GLB,
the exercised settings were `root_bone="pelvis"`, `units_scale=3`,
`source_forward="negative_y"`, `fps=60`. Those settings are asset-specific.
The source model and motion remain external, attributed inputs, not AI-authored
geometry. The [Kenney Furniture Kit](https://kenney.nl/assets/furniture-kit)
provides the existing CC0 chair used for seated-context review.

For other humanoids, `import_motion_asset(..., chains=...)` accepts explicit
`arm_l`, `arm_r`, `leg_l`, and `leg_r` helpers with exact `joints`, `effector`
and `pole` fields. These names declare meaning after Blender measures the
hierarchy; the importer rejects disconnected or zero-length limb chains.

## Optional learned motion source

Large learned models run in their own environment. Animation MCP accepts
`animmcp-joint-motion/1` JSON with a measured rig, integer `fps`, absolute
`root_positions`, canonical `local_quaternions` in xyzw order, independent
measured `world_positions`, and source `provenance`. Every joint must have
the same number of samples. Coordinates must be explicitly
`right-handed,+Y-up,-Z-forward`. No pickle or executable content is loaded.
The import checks every sample with forward kinematics and rejects an
incompatible rest pose or unsupported translated joint. Optional `cues`
use `{frame,name,value}` rows; repeats and ordering are retained. Optional
boolean `contact_observations` remain labelled source observations, and do
not silently become destination foot locks.

Use `create_session_from_motion_asset(motion_file="...", expected_sha256="...")`
to inspect the original. On a measured target session, call
`retarget_motion_asset(motion_file="...", expected_sha256="...", session_id="...")`.
Choose exactly one `motion_file` or completed Blender `job_id` in these tools.
SHA256 is optional for a file but recommended to bind a particular candidate.

The optional `scripts/convert_kimodo_motion.py` adapter reads the official
[NVIDIA Kimodo](https://github.com/nv-tlabs/kimodo) SOMA77 NPZ export. Run it
with the separate Kimodo environment's Python, passing `--source`, `--output`,
`--fps`, and `--provenance` (a JSON file). `--scale` defaults to 3 studs per
source metre. It measures the installed SOMA rest skeleton, converts facing
without mirroring, and hashes the source and skeleton assets. The adapter
uses saved global rotations because recomputing them from the hosted export's
local rotations was observably less faithful. It creates motion data only;
use an appropriate existing model for the final character.

The wheel includes the adapter at
`animation_mcp/bundled/adapters/convert_kimodo_motion.py`. It is not imported
by the server and does not add Torch, CUDA, SciPy or Kimodo dependencies to it.
Generation, model downloads and licence/access requirements belong to the
separate provider environment. Record the actual model revision and seed;
do not label an unrecorded hosted default as a reproducible local generation.
The current Kimodo experiment is a candidate source, not a quality approval.

## Preserve intent when adapting proportions

Torso fitting uses the pelvis and shoulders to preserve the complete trunk span
when several spine bones collapse into fewer target joints. R6 arms follow the
shoulder-to-hand direction; by default its legs follow the source upper leg.
`rigid_leg_strategy="endpoint"` and `torso_mode="bone"` expose alternatives.
R6 cannot reproduce elbow/knee/finger articulation that its model does not have.
Do not replace that limitation with stretched limbs or invented joint names.

Retargeted hands and feet need contact fitting on the destination model.
`ground_mode="prevent_penetration"` raises measured bounds above the ground;
it does not establish a plant, seat support or general mesh collision clearance.
For imported skinned characters, `fit_model_ground(clearance=.01,
smooth_seconds=.12, subsamples=2)` evaluates the original animated vertices,
conservatively smooths the necessary root lift, then measures the edited skin
again before committing. It preserves joint rotations, elapsed time and cues.
Its metadata includes the before/after surface samples and editable source.
The same `fit_model_ground` tool now accepts measured native part rigs directly.
That route uses every oriented part bound, including rotating feet and hands,
and requires a finite profile `ground_y`. It runs without Blender and reports
`measurement_kind="oriented_part_bounds"` and `part_corners`; these are not the
vertices of a MeshPart surface. Imported skins continue to use their actual
evaluated vertices and report `measurement_kind="evaluated_skin_vertices"`.
The older `ground_mode` choice applies specifically to retargeting.

Default `mode="lift"` only raises the body and uses the smoothing envelope.
It now checks a filtered version of that envelope, repairs any sampled-clearance
deficits, and keeps the peak lift bounded by the original correction. The
filtered candidate is used only when peak vertical speed, vertical acceleration
and correction acceleration do not increase beyond floating-point tolerance.
Loop checks include the change in velocity across the seam. Otherwise the
original envelope remains. The tool reports its selected `smoothing.method`,
before/proposed/after motion peaks and any rejected metrics. A smoother lift
can increase local hovering; it still needs support and grip review.
Use `smooth_seconds=0` to disable this smoothing. Full source poses, cues and
horizontal motion remain unchanged; this adjusts the vertical root only.
For a native performance that should maintain floor contact throughout, choose
`mode="support"`. It also lowers hovering poses, then checks the interpolated
part bounds. This mode follows the measured contact height and does not use
`smooth_seconds`; it can increase vertical body motion to maintain clearance.
It is not appropriate for a jump or other intentionally airborne interval.
It does not hold horizontal anchors or infer weight distribution. Imported
skins use explicit `fit_model_supports` regions for support instead.

The public R6 melee study applies a small part-bound ground correction by
default (`mode="support"`, `clearance=.002`, `subsamples=4`). Its original
named poses remain under `metadata.surface_fit_source`. Edit that source and
refit after changing the acting, or call `fit_model_ground` on another native
performance. The correction preserves the solved joint rotations and cue times;
it does not lock the feet or infer a physical stance.

Roblox key reduction also checks the rig's measured part corners, including
after composition or a layer has baked the contact controls into solved poses.
`export_for_roblox(position_tolerance=.002)` bounds added world-space reduction
error at frames and half frames. `position_checked_part_corners` in export stats
shows this coverage. This preserves measured body bounds through export; source
contact errors, unlisted skin vertices and continuous collision need their own
checks. See [export details](roblox_export_rules.md).

The samples cover half-frame intervals by default; they do not prove continuous
collision avoidance. Root correction can alter support and grip placement, so
inspect the result and refit those contacts. This is especially relevant for
lying or seated motion where a skeletal joint can clear the floor while its
surrounding mesh intersects it.
Use `sample_motion` to inspect joint pivots and measured landmarks such as
`Right ArmTip`. Landmark samples have positions and no independent rotation.

`set_object_constraints` supports grips, point contacts, body placement and clearance. Targets
may be in world space, on another joint, or on a moving/attached object. Fit an
effector's actual palm/sole offset instead of placing its wrist/ankle on a surface.
`fade_in`/`fade_out` in seconds smoothly acquire and release a contact. Residuals
cover full-strength frames; transition distances and counts are reported
separately and require playback review. A fade covering the entire interval is
reported as `transition_only`, not a verified full contact.

### Steer body position without erasing other motion

`root_position` accepts `position_axes`, a nonempty list of distinct canonical
world axes: `x`, `y`, `z`. Omit it to keep the original full-position behavior.
For example, steering the hips horizontally can retain an authored crouch or
vertical breathing motion:

```json
{
  "objects": {"body_guide": {"keys": [
    {"time": 0, "position": [0, 0, 0]},
    {"time": 1, "position": [0.1, 0, -0.1], "ease": "spline"},
    {"time": 2, "position": [0, 0, 0], "ease": "spline"}
  ]}},
  "constraints": [{
    "id": "supported_shift", "kind": "root_position", "joint": "Torso",
    "target_object": "body_guide", "position_axes": ["x", "z"],
    "from_beat": "start", "to_beat": "end", "priority": -10,
    "fade_in": 0.25, "fade_out": 0.25, "max_root_adjustment": 0.3
  }]
}
```

Use the actual joint, beat ids and measured support locations. `Torso` is the R6
body joint; other rigs use their measured pelvis/root. Sample the planted foot
points and place the horizontal guide between them to direct a supported weight
transfer. The guide's Y value is ignored in this example. Selecting only `y`
instead can fit body height against a bed or seat while retaining horizontal
travel. Include the existing objects and constraints when calling
`set_object_constraints`; it replaces both supplied collections.

Axes are applied after target transforms and the body's `effector_offset`; they
do not rotate with the actor or target. Other authored constraints may still
move the free axes. The shared `max_root_adjustment` cap bounds the total added
XYZ body displacement across simultaneous body constraints. A target gap on a
free axis does not consume that cap. Full-strength and between-frame residuals
measure selected axes; `max_unmasked_target_distance` records the complete gap
across all active frames, including fades. Partial weights can deliberately leave
a selected-axis miss, which remains visible in the diagnostics.

Body steering does not infer mass, balance, a support polygon or collision.
Retain/refit limb contacts and inspect the actual skin. R6's rigid legs may make
a requested translation incompatible with simultaneous fixed plants; reported
contact failures must be addressed rather than treating the guide as proof of
balance. Use joint layers for counter-rotation and keep the result editable.

### Direct a supporting hand as part of a performance

Give a held gesture a purpose: a supporting hand can gather near the chest as a
charge builds, open as the primary arm releases, then settle at a different
time. Author that phrase with the existing object/contact and pose-layer tools:

1. Inspect the actual rig and sample the source pose. Measure the palm/finger
   directions, shoulder reach and useful body reference joint. Choose phase times
   from the performance and shared VFX cue timeline.
2. Add a guide with `parent_joint` on the chest or body and sparse local position
   and quaternion keys. Use `spline` for a flowing path and duplicate equal keys
   only where a deliberate hold is intended. Keep existing objects when calling
   `set_object_constraints`, which replaces the supplied collections.
3. Add a `grip` for the measured arm chain with `blend_space="effector"`, explicit
   acquisition/release fades and a body-relative elbow pole. `approach_offset`
   can bow the path away from the body. The guide's quaternion directs the palm;
   unreachable targets and orientation misses remain visible in diagnostics.
4. Add small named `add_pose_layer` curves with `stage="before_contacts"` for
   available finger joints. Stagger their opening/closing times rather than
   assigning every part the same pose key. Keep the curves separately editable.
5. Inspect contact trajectories, the actual skin, hand/forearm-to-torso region
   pairs and complete playback. Solve success alone does not establish a natural
   gesture or a clear hand silhouette.

The checkout example `scripts/build_charge_gesture.py` shows one measured
source rig and writes its guide, pole, palm basis and finger curves to
an editable control file. Its amounts are authored choices, not a universal hand
preset. R6 has rigid arms and no finger joints: use its measured arm-tip offset
and feasible rigid reach, and omit channels absent from that hierarchy. Do not
invent elbows or fingers. See `animmcp://docs/scene-workbench` for selected-skin
contact inspection without splitting the source model.

### Aim toward a person, prop or effect

Use an `aim` constraint to direct a measured joint toward a scene point instead
of guessing Euler angles. It works on R6, R15 and imported hierarchies, including
an authored neck, weapon or VFX joint. For example, append this object and
constraint to the existing Plan (the tool replaces the supplied collections):

```json
{
  "objects": {"attention": {"keys": [
    {"time": 0, "position": [2, 4, -4]},
    {"time": 2, "position": [-2, 4.5, -4], "ease": "spline"}
  ]}},
  "constraints": [{
    "id": "look_at_partner", "kind": "aim", "joint": "Head",
    "aim_axis": [0, 0, -1], "up_axis": [0, 1, 0],
    "target_object": "attention", "from_beat": "start", "to_beat": "end",
    "fade_in": 0.3, "fade_out": 0.3, "max_angle_deg": 75,
    "orientation_tolerance_deg": 1
  }]
}
```

Replace the beat ids and coordinates with the actual performance and scene.
`aim_axis` is the joint's local canonical forward direction, not a Blender bone
axis. `target_object`, `target_joint` and the target-frame `offset` work as they
do for contacts; `offset` alone specifies a fixed world point. A target cannot
be attached to the aimed joint or one of its descendants, which would create
feedback. Aim rotates the joint around its pivot and does not translate it.

The solver uses the smallest swing from the authored orientation and preserves
its twist. `max_angle_deg` caps that swing relative to the current authored local
pose (including acting layers); the default is 180 degrees. `up_axis` only
resolves an exactly opposite target and must not be parallel to `aim_axis`.
The axes need nonzero finite components bounded to one million. Acquisition,
release and `weight` blend once even while parent/body contacts are solved.

The target's remaining angular error, applied/requested angles, limit and
coincident-target frames are reported explicitly. A limit or partial weight can
leave a deliberate target error; that is not reported as a successful exact aim.
Full-strength and transition measurements are separate. Between-key review
uses degrees, and export also preserves a unit ray along the aiming axis.

This control does not infer eye motion, anatomical limits, self-collision, or a
body turn when a target goes behind the actor. A path through the exactly
opposite direction is singular; author a body turn or an intermediate target
and inspect playback. Use sparse acting layers for anticipation and breathing,
and explicit contact constraints for supported hands/feet. Raw Blender Program
replay now runs object constraints through the same canonical solver as the
public engine; already-solved FK transport must clear its constraints/layers.

### Smooth moving targets and object paths

Object keys accept `ease`, applied to the segment **arriving at that key**.
The default remains `linear`. Use `spline` for a smooth guided foot, hand, prop
or VFX path through a small number of measured positions and orientations:

```json
{"guide": {"keys": [
  {"time": 0, "position": [0, 0, 0], "quaternion": [0, 0, 0, 1]},
  {"time": 0.2, "position": [0, 0, 0], "quaternion": [0, 0, 0, 1], "ease": "spline"},
  {"time": 0.45, "position": [0.3, 0.5, 0], "quaternion": [0, 0, 0, 1], "ease": "spline"},
  {"time": 0.8, "position": [0.7, 0, 0], "quaternion": [0, 0, 0, 1], "ease": "spline"},
  {"time": 1, "position": [0.7, 0, 0], "quaternion": [0, 0, 0, 1], "ease": "spline"}
]}}
```

Replace these illustrative coordinates with the actual rig or scene targets.
Repeated equal values hold exactly and stop the corresponding tangent. Position
splines preserve each component's endpoint bounds, including nonuniform key
spacing. Rotation splines operate on quaternions. Open endpoints stop; tracks
whose endpoints match in a looping plan use periodic tangents. Use linear keys
for a deliberate constant-speed segment, or the same named eases as pose keys
for explicit timing. `back_in`, `back_out` and `elastic_out` can leave endpoint
bounds; optional `overshoot` is finite 0..2 (default 0.35).

Each object key remains a complete transform. Missing keyed position/rotation
uses zero/identity; static `position` and `quaternion` apply when there are no
keys. Parent-joint transforms are applied after sampling. Solving, contact
diagnostics, spatial export checks and performance retiming share this curve
evaluation and prepare the tracks once per operation.

An object guide is a control, not automatically rendered geometry. It can drive
`target_object` or `pole_object` on existing contacts. Moving a foot or hand
along a smoother path does not establish support, balance, reachability or skin
clearance; inspect those separately. Retiming bakes constrained poses and object
tracks on the same clock, then retains the editable original source metadata.

### Reshape a path without replacing its source keys

Add `position_offsets` to an existing object guide when a sourced hand, weapon,
camera target or effect path needs a different arc. The base `keys` remain intact;
the sparse offsets describe only the change:

```python
guide["position_offsets"] = [
    {"time": 0.0, "offset": [0, 0, 0]},
    {"time": 2.0, "offset": [0, 0, 0]},
    {"time": 2.8, "offset": [0.2, -0.1, 0], "ease": "spline"},
    {"time": 3.2, "offset": [0.3, -0.15, -0.1], "ease": "spline"},
    {"time": 3.5, "offset": [0, 0, 0]},
    {"time": 5.0, "offset": [0, 0, 0]},
]
# Keep all other objects and constraints when submitting the edited guide.
set_object_constraints(objects=objects_with_edited_guide, constraints=constraints)
```

Offsets add in canonical world axes for world objects, or in `parent_joint`
axes for attached guides. The guide's own quaternion does not rotate this
displacement. Parent translation and rotation apply afterward. Guide rotation
is unchanged. The first and last offsets persist outside their keys, so return
to zero for a temporary adjustment. `position_offsets=[]` removes the change.
Times must strictly increase; the maximum is 4096 sparse keys. Easing belongs
to the destination key and defaults to `spline`; `overshoot` follows ordinary
object-key rules. Matching endpoints in a looping plan use periodic tangents.

To reshape a source limb, capture its solved joint position and orientation
relative to the chosen body joint at each source frame, retaining that trajectory
as the guide's base keys. Use the measured effector offset for a palm, tip or
weapon socket. For a two-segment limb, `preserve_bend=True` on a contact keeps
the source bend plane while IK follows the edited guide; fades still apply once.
The source checkout's `scripts/build_charge_path.py` shows this on an existing
imported character. R6 has a fixed arm length: direct an attainable tip arc;
do not ask it to shorten an arm or invent an elbow.

Zero displacement restores the guide path. An added IK contact can still change
the limb pose while reaching that same path. Match its from/to beats and fades
to the intended edit interval, then compare the release and neighboring poses
with the source.

Retiming and sequence assembly sample the combined path on the output clock;
support fitting samples it before applying measured correction. Each then removes
the already-applied `position_offsets` from the baked output and retains the
original sparse controls in its source metadata. This prevents double application.
Their output-frame sampling can still alter between-frame motion. Inspect the
resulting contacts, skin and playback, especially around cuts and releases.

### Fit actual skin against support planes

For an imported character, use `inspect_model_regions` to measure the evaluated
skin rather than assuming that a joint pivot or a rigid offset is its surface:

```json
{"regions": {"left_sole": {
  "joints": ["foot_l", "ball_l", "ball_leaf_l"], "min_weight": 0.5,
  "plane_point": [0, 0, 0], "plane_normal": [0, 1, 0]
}}, "start_time": 2.666667, "end_time": 3.433333, "subsamples": 2}
```

Use the actual rig's joint names and measured support plane. A vertex belongs
to the region when its **total weight on the selected joints** meets the
threshold. Distances are signed along the normalized plane normal. Each sample
can identify the original mesh, vertex, position and all its skin weights.
Minimum-distance witnesses can change during a foot roll; they are not a fixed
surface landmark. `include_samples=true` returns the samples. By default the
tool returns a compact range and eligible-vertex counts. Start/end times round
to animation frames. Inspection leaves the Plan and revision unchanged.

To follow the same weighted skin point throughout the interval, add
`"track_vertex": {"mesh": "Mannequin", "vertex": 251}` to a region. Use the
original mesh name and zero-based vertex index reported by inspection. The
vertex must belong to that region. The result includes its weights, starting
position, maximum displacement and `maximum_tangent_drift` along the plane,
relative to the first sampled position. Full samples include `tracked_point`.
This identity stays fixed even when the region's lowest vertex changes.

After authoring the pose and a unique external `grip`, `position` or `root_position` guide, use
`fit_model_supports` to correct its surface placement. For example:

```json
{"supports": {"left_support": {
  "constraint_id": "left_heel", "joints": ["foot_l", "ball_l", "ball_leaf_l"],
  "min_weight": 0.5, "plane_point": [0, 0, 0], "plane_normal": [0, 1, 0],
  "clearance": 0.005, "mode": "contact"
}}, "max_adjustment": 0.15, "tolerance": 0.002, "iterations": 6, "subsamples": 2}
```

`contact` brings the region's minimum distance onto the requested plane plus
clearance. `clearance` only removes intrusion, so a swing foot or approaching
hand retains its existing air gap. Arbitrary fixed plane normals also support
walls and tilted surfaces; the fitter does not infer moving scene geometry.

By default the fitter changes guide positions only along the plane normal. It retains
authored pose/root keys, orientations at keyed frames, cues and timing. Solved
limb rotations change to follow the fitted guides. `max_adjustment` limits the
**total** change from the original path, not the change on each iteration.
Targets must be external, used by one fitted constraint and have weight 1.
Full-strength intervals come from the constraint's beat span and fade settings.
The nearest fitted correction extends into acquisition/release, where the
existing contact fade controls its influence; those transitions are not fitted
as full contacts. Edits that would open a previously closed object loop fail.

Each iteration measures the real skin. Reachability and whole-skin floor
clearance are rechecked before committing; failure leaves the original Plan
unchanged. The result keeps the editable source in `surface_support_source`
and stores the support specification, iteration history and final measurements
in `surface_support_fit`. Previous ground-fit measurements remain with the
source because they no longer describe the edited skin.

A rapid roll may need a denser pose sampling rate to meet the same subframe
distance tolerance. Increase the Plan's `fps` while retaining beat times, then
fit again. A reach failure reports the affected constraint, residual and frames:
adjust the authored body placement or contact pose. Limb-only fitting rejects
root movement. An explicitly selected `root_position` support permits bounded
body placement as described below.

Both tools require an imported `mesh_source` and Blender. Native R6/R15 part
fixtures use their measured part-contact controls. Requests allow 1–8 regions,
up to 64 joints per region, 300,000 solved joint frames and 20,000 region
timestamps per measurement. A skin measurement is capped at 40 million
evaluated vertex timestamps; split long performances into shots when needed.
The fit uses at most 12 correction iterations and four subdivisions per frame.

#### Hold a measured skin point along the support plane

An ankle or wrist guide can be steady while mixed bone weights still move the
visible heel or palm. Add an optional `tangent_anchor` to its support:

```json
{"tangent_anchor": {"mesh": "Mannequin", "vertex": 251}}
```

The fitter captures that vertex's position at the first full-strength contact
frame once, then holds it in the two directions along the plane. Supply
`"position": [x, y, z]` inside `tangent_anchor` to choose a fixed world location
explicitly. Its component along the normal is ignored: the region's minimum
distance and clearance continue to control height above the plane. This allows
an authored heel roll while correcting sideways or forward skin drift. For a
wall, the same control holds the point along the wall's tangent directions.

The anchor must identify an original member of the selected weighted region.
If both `track_vertex` and `tangent_anchor` are supplied, they must name the same
vertex. `max_adjustment` limits the length of the combined normal and tangential
guide correction from the original path. Both `max_plane_error` and
`max_tangent_error` must meet the requested tolerance before committing. The
resolved anchor and original Plan remain available in the fit metadata.

Use separate contact intervals or omit the anchor when the point should travel.
One anchored vertex does not hold an entire sole rigidly, infer physical balance
or author landing compression. Inspect its acquisition and release with the body
motion; these still use the existing contact fades.

#### Plant a short recovery or settling interval

A source blend can slide both feet while the hips settle into the next pose.
Measure this at a fixed original skin vertex before deciding to constrain it.
The repository's `scripts/author_model_plants.py` automates the existing public
MCP guide, inspection and fitting tools for explicitly chosen intervals:

1. Load the existing `rig.json`, `plan.json` and `bake.json` from a source folder.
   It verifies the original model hash and reproduces the source bake first.
2. Name each measured limb chain, weighted skin region, contact beat span and
   acquisition/release fade in a separate controls JSON. For example:

   ```json
   {
     "max_adjustment": 0.25, "tolerance": 0.002,
     "iterations": 8, "subsamples": 2,
     "plants": {
       "left_settle": {
         "chain": "leg_l", "joints": ["foot_l", "ball_l"],
         "from_beat": "contact_in", "to_beat": "contact_out",
         "fade_in": 0.1, "fade_out": 0.1, "clearance": 0.005
       }
     }
   }
   ```

3. The helper copies the sampled effector position and world orientation into
   a unique external guide. These initial guides preserve the source pose and
   knee/elbow bend. It selects the region's lowest original vertex at the first
   full-strength frame, then tracks that same vertex before and after fitting.
   An optional `vertex: {"mesh": "Mannequin", "vertex": 308}` chooses an
   explicitly inspected member instead. Do not copy an index between models.
4. `fit_model_supports` adjusts the guide within the total displacement bound
   to retain this point along the plane and place the region on the plane.
   `plane_point` and `plane_normal` can describe a wall or another fixed support;
   their default is the rig's ground plane. These are explicit art controls,
   not inferred contact timing or passive physics.
5. The output retains the baseline, neutral guides, fitted plan, original model
   binding, tracked skin samples, cue export and restart verification. Root and
   gameplay paths, cue timing, source beats and unrelated local rotations are
   checked for preservation. Inspect the full acquisition and release in motion;
   a low drift number alone does not establish a convincing performance.

The report measures acquisition and release separately, including tangential
path length and endpoint travel. Releasing a contact restores the source path.
If that path has moved while the foot stayed down, a fade can move the slide to
the end of the contact. Extend support through an intended planted stance, or
author a deliberate step or pivot before returning to that path. A contact held
through the clip end also needs an appropriate transition in the next clip.

Run from the checkout using its Python environment:

```text
python scripts/author_model_plants.py --source <source-folder> --controls <controls.json> --output <new-output-folder>
```

The helper uses imported skins. Native R6/R15 part rigs use `lock_feet` and their
measured part-contact controls below. Keep intended toe rolls, steps and foot
pivots outside full-strength plants; a failed reach or floor check needs a pose
or interval change, not a larger correction limit by default.

Selected weight regions are not complete collision hulls. These controls do not
prove tangential skin locking, self-collision clearance, balance or convincing
weight transfer. Inspect the skin during fades and actual gameplay, and keep
the best earlier candidate if a correction weakens the performance.

### Place the body against a seat, bed or external support

For an imported existing skin, `fit_model_supports` also accepts a `root_position`
constraint. This fits the selected body surface against the plane, using measured
vertices instead of estimating a pelvis-to-cushion or back-to-bed offset. For example,
after authoring an external body guide and a Y-only body constraint named `back_rest`:

```json
{"supports": {"back": {
  "constraint_id": "back_rest", "joints": ["spine_02", "spine_03"],
  "min_weight": 0.5, "plane_point": [0, 0, 0], "plane_normal": [0, 1, 0],
  "clearance": 0.01, "mode": "contact"
}}, "max_adjustment": 0.1, "tolerance": 0.002, "subsamples": 2}
```

Choose the actual rig's joints and measured support plane. The body constraint's
`position_axes` must include every nonzero plane-normal axis. A body `tangent_anchor`
requires all three axes so it can correct motion along the plane as well. The guide
edit and the total resulting root displacement each stay within `max_adjustment`;
multiple body regions share that resulting displacement limit. Root changes must
stay within the selected body constraints' axes and active intervals. The returned
`root_movement` reports the measured displacement and the applicable controls.
Its `measurement_tolerance` accounts for Blender's rounded root readback
(0.00002 studs); it is separate from the authored displacement bound.

Limb-only fits still preserve root motion. Body fitting can move other surfaces, so
include separate limb guides when palms or feet must retain contact. Previously
passing constraints must remain passing, and new floor penetration rejects the
fit atomically. Source poses, timing and gameplay-root keys remain editable; the
solved visual root can change as explicitly directed by the body support. A curved
pose may not place both pelvis and back on a plane through translation alone.
Author its spine/hip pose first and inspect the acquisition and release. Native R6
and R15 part rigs continue to use measured body contact controls below; automatic
skin fitting requires an imported mesh source.

Floor rejection reports the worst additional intrusion's frame, time, original
mesh/vertex, fitted and source clearances, and tolerance. Inspect that witness
before changing a contact. A head can hit the floor during its fade even when the
feet and back pass. The guard requires complete matching frame/subframe samples;
missing, reordered or nonfinite measurements cannot grant a successful fit.

For a supported rest, author orientation before estimating contact positions:

1. Preserve the source and measure its actual skin. Decide whether attention is
   still part of the action or should end before the rest.
2. Use named `before_contacts` pose layers for the neck, head and feet, with an
   explicit weight envelope. Derive axes from measured joint pivots and choose
   the intended world direction. An upward-facing head does not imply that the
   back of the skull touches the floor; those are separate measurements.
3. Solve and measure the newly oriented skin again. Contact heights estimated
   before a foot changes orientation are stale. For a nearly straight two-bone
   leg, choose the target's tangential distance to stay within its measured reach
   at the requested pivot height; allow room for subsequent skin fitting.
4. Author separate external foot guides with acquisition fades, then fit the back,
   arms and feet together. Preserve the source bend plane when it is appropriate.
   Do not force a toe contact to masquerade as a heel contact: inspect the original
   witness vertex and select a suitable region or explicit tracked anchor.
5. Review the entire acquisition and final hold. Rotating a parent and child in
   the same weighted layer can change intermediate clearance; checking only the
   destination pose misses that dip. Keep the prior candidate if a revision
   regresses, and use actual skin measurements for each imported model.

These controls apply to a rest, a landing recovery or a held casting stance. They
do not infer passive muscle relaxation, anatomy, balance or artistic intent. R6
has rigid limbs and must retain its actual articulation limits.

Use `kind="root_position"` to translate the complete character so a chosen
`joint` plus `effector_offset` reaches an external target. Author the sitting,
lying or suspended pose first. The control works with R6 and articulated rigs;
it preserves joint lengths and does not add articulation. For example:

```json
{
  "objects": {"seat_support": {"position": [0, 1, 0.2]}},
  "constraints": [{
    "id": "pelvis_on_seat", "kind": "root_position", "joint": "LowerTorso",
    "effector_offset": [0, -0.63, 0], "target_object": "seat_support",
    "from_beat": "lower", "to_beat": "seated", "fade_in": 0.45,
    "priority": -10, "max_root_adjustment": 0.5, "tolerance": 0.015
  }]
}
```

Those coordinates belong to the measured R15 bench example. Choose the support
location and clearance from the actual model and prop; they are not universal
anatomical values. The prop's world transform stays fixed. A negative priority
lets body placement run before the higher-priority feet/hands in the shared
projection. Simultaneous body contacts use the smallest active body correction
cap. Contradictions and insufficient reach remain failed residuals.

The cap bounds added XYZ root travel in the contact-solving stage, after any
foot-support root fitting. Foot diagnostics report total correction and separate
`max_support_root_adjustment` / `max_body_root_adjustment` contributions, so a
body correction is not mistaken for exceeding the foot fitter's own limit.
`weight=0` disables a contact and removes it from solving and interpolation
checks; it cannot pin the root or undo another constraint.

An external target can move through object keys. A body contact cannot target
the character's own joint or an object attached to it: translating the whole
character cannot change that relative distance. Invalid references are rejected
before committing an edit. Translate external world targets and the declared
ground when moving a plan into a rig measured around a different model pivot;
local pose rotations and root displacements keep their values.

A passing support point does not prove the thighs clear a cushion, the back
touches a bed, or a planted foot stays above the floor during acquisition.
Measure actual surfaces and inspect complete motion. Preserve stepping phases:
locking both feet for a whole seated entry can force a moving leg through the
floor. The fixed-bench example aligns the source route, acquires the right foot
after placement and calibrates pelvis clearance against the original thigh
triangles. It is an editable scene adaptation, not an automatic collision solver.

### Guide a hand into contact around the body

For `grip` or `position`, `blend_space="effector"` blends the measured contact
point before solving IK. `approach_offset=[x,y,z]` adds a smooth curved approach
in the target joint/object frame, before the optional grip quaternion. A world
target uses world axes. The offset is zero at the original and contacted poses,
and reaches its full value halfway through the blend. Entry and release use the
same curve in reverse; author separate contact windows for a different release.

For the measured seated R15 example, the right hand uses a target on the right
thigh with an approach that moves outward and toward the knee while staying
above the thigh. Its editable controls include:

```json
{
  "kind": "grip", "chain": "arm_r", "target_joint": "RightUpperLeg",
  "blend_space": "effector", "approach_offset": [0.4, -0.5, -0.25],
  "pole": [1, 0, -0.35], "pole_joint": "UpperTorso"
}
```

Add this fragment to a complete contact with its `id`, beat span, target offset,
measured palm offset, grip rotation and fades. These distances fit one measured
avatar; they are not anatomical defaults. `pole` is an elbow/knee **direction**.
`pole_joint` or `pole_object` rotates that direction with a character or prop;
choose one. Object position does not affect a pole direction. Without either,
the existing world-space pole convention applies. `preserve_bend=true` instead
keeps the source bend plane. Opposing pole angles retain a continuous branch
while the contact is active, avoiding a sudden switch around 180 degrees.

The default `blend_space="joint"` keeps the previous joint-angle fade behavior.
Effector blending preserves source segment twist, original zero-fade poses,
fixed bone lengths and body-root corrections. `position` follows a point without
an orientation residual; a nonzero `effector_offset` retains the source effector
orientation to keep that offset point on the target. `grip` also fits orientation.
R6's single rigid limb cannot independently position and orient a palm. An
approach inside or outside its fixed reach sphere remains approximate, with
`max_transition_path_error` and full-contact residuals exposing the mismatch.

Use the same controls for a weapon grip, a hand braced on a wall, a reaching
cast gesture or a long boss phase. Author the prop/focus path through object
keys; acquire only during the relevant beat window and retain the performance
outside it. Keep attack, sustained VFX and release cues on their existing named
beats. Inspect wrists, forearms, torso and props together: reaching the endpoint
does not guarantee a collision-free route, balance, force or appealing motion.
The new `inspect_mesh_contacts` tool measures the evaluated mesh at frames and
subframes. Follow it with complete motion inspection and native gameplay review.

### Fit planted feet after retargeting

`lock_feet(spans=[...])` replaces the session's foot locks. Every span names
`foot` (`left` or `right`), `from_beat` and `to_beat`. Optional controls:

```json
{
  "foot": "left", "from_beat": "approach", "to_beat": "release",
  "fade_in": 0.1, "fade_out": 0.1,
  "ground_y": 0,
  "root_adjustment": "vertical", "max_root_adjustment": 0.5
}
```

The default `fade_placement="inside"` places fades within the named span.
The anchor is captured from the unmodified pose at the end of acquisition.
For imported per-frame keys, a plant at frame 25 with a three-frame entry at
30 FPS uses `from_beat="f22"` and `fade_in=.1`. End the span after the desired
release blend. Old spans with no fades still lock immediately. Explicit
`anchor=[x,y,z]` sets a fixed canonical contact point; `ground_y` projects it
to a known surface height. Without `ground_y`, the captured height is retained.

To keep plant timing while changing transition duration, use
`fade_placement="outside"`. The named span is then fully planted, from the
`from_beat` start through the `to_beat` end. Acquisition uses earlier frames and
release uses later ones. For example, at 30 FPS a plant from `f25` through `f50`
can use `from_beat="f25"`, `to_beat="f50"`, `fade_placement="outside"`,
`fade_in=.2`, `fade_out=.1`. Its transitions occupy frames 19–25 and 50–53;
changing those durations preserves the plant window and capture pose. Keep the
chosen rig's support, orientation and root-adjustment controls on the span.

Outside fades round outward to whole frames, and their resolved durations keep
both full-strength boundaries exact. They require room in the existing clip;
the tool rejects insufficient room instead of clipping, wrapping across a loop,
or adding time. Hit pauses remain on the compiled clock. `lock_feet` returns
`resolved_windows` with transition and full-strength frame ranges, actual fade
durations and FPS. A default inside fade that never reaches full strength reports
null full-strength boundaries. Resampling retains the resolved interval and
captured anchor, with the original outside timing available in its saved source.

Longer fades can improve body continuity but also change partial-contact poses,
floor clearance or interpolation error. Inspect those measurements after fitting;
outside placement preserves timing, not artistic quality or every contact pose.

Measured part rigs use the sole center, including the part's rest orientation.
For a bone rig, declare `effector_offset` from the ankle pivot to the actual sole;
otherwise the chain's declared offset (or its effector pivot) is used. This is a
point fit, not a measurement of the full skinned foot. `orientation="auto"`
flattens articulated feet and allows a rigid R6 leg to rotate around its planted
point. `flat`, `preserve` and `free` expose explicit alternatives. A rigid leg
cannot maintain an arbitrary flat sole and planted point while its hip moves.

Vertical root adjustment is opt-in and bounded in studs. It changes pelvis
height to keep support within reach, while retaining authored horizontal and
gameplay travel. Articulated legs compensate a downward pelvis shift to preserve
the swing foot's path where reachable; skipped compensation is reported. The
fitter preserves segment twist and carries a stable knee plane through nearly
straight source poses. Multiple supports are solved together; incompatible plants or
an insufficient correction limit remain reported failures. It does not establish
mass balance, fit a terrain mesh or correct a wrong stride speed. Do not lock
both feet across an entire walking cycle. Fit actual stance intervals and retain
heel/toe roll outside the flat support phase.

Rigid supports have an explicit alternative: `contact_point="support"` captures
the lowest measured face, edge or corner at the anchor pose. The solver can twist
around that planted vector to keep the part above the horizontal contact plane.
It reports corner penetration if no such orientation is possible. Continuity
uses the preceding supported orientation and resets after inactive gaps.

For simultaneous rigid foot locks, `root_adjustment="translate"` fits the shared
root in three dimensions. `max_root_adjustment` bounds the complete translation's
length in studs. One or two supports use the nearest sphere/intersection solution;
incompatible constraints retain residual errors. This option changes **visual
horizontal root placement** as well as height; the gameplay movement curve is
retained. Articulated or mixed foot chains require the vertical mode instead.
All simultaneous rigid locks participate when a translation-enabled lock is active.

For an imported R6 gait, try `root_adjustment="pose"` with
`contact_point="support"`. It selects the shared root near the authored stance
orientations, then plans a continuous path for each free rigid leg when root
correction would push it through the floor. `swing_clearance` adds a configurable
margin (default 0.01 studs). `max_root_adjustment` still caps the complete XYZ
shift. This mode can make a larger root correction than `translate` to avoid a
large leg twist; inspect the resulting speed and body placement in the game.

Pose mode solves planted reach, the root cap and remaining part clearance
together. When the preferred placement reaches the cap, it searches the feasible
boundary instead of discarding the clearance solution. If that height is
impossible, it uses the highest feasible root within the cap and leaves free-leg
clearance to its own solver; other body parts can still expose an infeasible
contact arrangement. The resulting contact and floor reports remain authoritative.

`root_smooth_seconds` controls smoothing of the **added root correction** in pose
mode (default 0.08, range 0 to 0.5 seconds). It penalizes added displacement,
velocity and acceleration in physical seconds across the whole support span.
Each update is projected back onto feasible support and cap constraints, and the
best feasible trajectory is retained if the nonlinear iterations oscillate.
Larger values favor gradual body
corrections; zero keeps independent frame fitting. It retains authored torso/arm
rotations, cues and gameplay travel. Inactive frames and other root fitting modes
are unchanged. Matching loop endpoints use periodic smoothing. The boundaries of
an open support span stay fixed, preserving the clip's root displacement during
sequence assembly. Faded spans use their zero-strength endpoint and one adjacent
unchanged sample as fixed boundary conditions. The first and last nonzero fade
corrections can therefore smooth into the base motion; the correction never
extends outside the declared span. Fixed values are enforced directly in the
temporal solve. The solve uses a bounded iteration
count and does not certify a global optimum. This relaxation cannot
make an infeasible support change continuous or establish physical balance.
Use fades and appropriate plant phases.

During R6 contact acquisition/release, clearance starts from the contact solver's
blended foot pose. A blend that already clears the floor is retained. A blend
that penetrates it still receives a floor correction, reported separately as
`max_contact_blend_adjustment_deg`. Contact transitions may touch the floor:
`swing_clearance` applies to free feet and does not force a lifting margin onto a
fading plant. With no ankle, that small margin could otherwise force a flat R6
foot into a large sideways rotation.

Pose fitting keeps full-strength plants and explicit foot constraints fixed,
retains all six rigid joints, and reports swing rotation changes and infeasible
clearance against the actual floor. Source penetration does not lower the
clearance target. Fixed free-foot poses retain their controls and report any
floor penetration in `fixed_pose_failed_frames`; planted feet use their own
contact checks. It does not alter cues, gameplay travel or poses outside its support
spans. Its finite path search considers authored poses and angular travel;
sampled clearance does not prove continuous collision clearance, physical
balance, or convincing acting. Check entry/release, between-frame ground
clearance and actual native playback. Existing `translate` behavior is retained.

Contact fitting can solve a planted point while distorting the performance.
Reports therefore include `max_pose_adjustment_deg` and horizontal root correction,
with a review warning for support orientation changes above 45 degrees by default.
They also include `support_root_motion` and `root_correction_motion`, which report
peak speed/acceleration of the added correction relative to the original action,
with the offending frames and available acquisition/release edges. Mechanical
review warns above 8 studs/s or 240 studs/s^2 by default; configurable thresholds
are `contact_root_speed_warn` and `contact_root_acceleration_warn`. These are
inspection heuristics. They do not restrict deliberately fast authored travel or
certify the appearance of a slower result.
Capturing one corner for an entire human stance does not reproduce a rolling R6
step. Reauthor incompatible contact phases and the free leg; do not accept a walk
solely because its support-point error becomes small.

`create_motion_study(kind="weight_shift")` provides an editable three-second
braced sway with two planted feet. It uses rigid support fitting on R6 and bent
articulated legs on R15. `intensity` and `tempo` remain editable, and the actual
rig's measured part bounds are required. This is a validated control example,
not an independently approved final performance or a replacement for locomotion.

`critique_motion` reports three-dimensional point error, vertical and horizontal
drift, full-strength/transition counts, root correction and predicted drift
between baked frames. A planted point does not guarantee that tilted foot corners
clear the floor. Check actual geometry and native playback. Source contact flags
can suggest stance timing only after explicitly verifying source/destination
frame alignment; sequence edits and retiming require remapping those observations.

For native verification, `preview_motion_in_studio` accepts `observed_landmarks`
such as `{"left_sole":{"joint":"LeftFoot","offset":[0,-0.26,0]}}`.
Use the actual measured offset, not the example value. These points are converted
to the measured part/bone rest frame and sampled from live native transforms.
The receipt's `landmark_positions` can reveal contact loss between exported keys.

For a long travelling performance, `render_asset_views(..., framing="follow")`
keeps the animated body readable at a constant scale while following its bounds.
The default `static` camera fits the complete route. Follow framing is an offline
inspection view; it does not represent a game's player camera. Use
`forward_axis="positive_y"` for canonical Animation MCP Blender scenes.

## Edit and compose

Use `author_poses` or `set_plan` for original performances. Sparse rotation and
root channels are independent. `ease="spline"` offers time-aware smooth rotation
curves and preserves explicit holds; use linear keys for deliberate hard timing.
Keep anticipation, acceleration, contact, recoil and settle distinct where the
brief needs them. A seated idle or a subtle breath does not need combat cadence.

`add_pose_layer(keys=[...])` adds sparse authored offsets over a solved clip:

```json
[
  {"time":0,"joints":{"Head":[0,0,0]}},
  {"time":1,"joints":{"Head":[0,25,0]},"ease":"spline"},
  {"time":2,"joints":{"Head":[0,0,0]}}
]
```

Unnamed joints keep their base motion. Offsets compose in local canonical axes;
root offsets add in canonical world coordinates, without rotating with the
current character heading. Return a temporary offset to zero explicitly.
`add_motion_layer` adds a masked oscillation for secondary motion. Both preserve
base timing, markers and gameplay displacement, retain their editable source,
and require affected contacts to be rechecked after the layer.

### Keep acting layers editable through contact solving

Use `add_pose_layer(stage="before_contacts", layer_id="landing", keys=[...])`
when changing body weight, chest rotation, head direction, recoil or secondary
acting around existing contacts. This mode keeps the original beats, IK, foot
locks, object guides, cues and gameplay motion. The solver applies the offsets
to the base pose first, then solves its original contact controls once. This
avoids applying an acquisition/release fade a second time to an already fitted
limb, and leaves the original IK hold/release timing intact.

For a one-second R15 clip with planted feet, a small landing compression can be
authored as a named layer:

```json
{
  "stage": "before_contacts", "layer_id": "landing",
  "keys": [
    {"time": 0, "root_offset": [0,0,0], "joints": {"UpperTorso": [0,0,0]}},
    {"time": 0.45, "root_offset": [0,0,0], "joints": {"UpperTorso": [0,0,0]}},
    {"time": 0.55, "root_offset": [0,-0.12,0], "joints": {"UpperTorso": [-6,0,0]}},
    {"time": 0.8, "root_offset": [0,-0.02,0], "joints": {"UpperTorso": [-1,0,0]}},
    {"time": 1, "root_offset": [0,0,0], "joints": {"UpperTorso": [0,0,0]}}
  ]
}
```

Choose times, amounts and exact joint names from the actual rig and action.
R6 has no knee or elbow: a rigid leg cannot absorb a root drop by bending.
Use its measured rigid support controls and appropriate whole-body motion.

The plan stores ordered `pose_layers: [{"id": ..., "keys": ...}]`. Calling the
same `layer_id` replaces its keys in place; `keys=[]` removes that existing id.
Omitting the id creates a new unique layer. Layers compose local rotations in
list order, so two differently ordered turns need not produce the same pose.
Key times use the resolved performance clock, including existing holds; they do
not stretch the clip. If changing the base timing, update these absolute times
or retime the solved performance with `retime_animation`.

The default `stage="baked"` retains its earlier behavior: edit solved poses and
store the source controls in metadata. Assembly, retiming and retargeting also
consume solved motion and retain their source plans. Use `before_contacts` on
the current editable plan when contacts should react to the new acting. Measure
the actual skin after changing leg bend or body pose; preserving a bone target
does not by itself preserve the weighted sole. `fit_model_supports` can refit
external limb guides while keeping these sparse layers editable.

`condition_loop(window_seconds=.12)` edits the first/last windows to match pose
and angular/root velocity while keeping the interior and cues. For locomotion,
prefer conditioning the source before target contact fitting. A traveling root
must be deliberately separated into gameplay motion or composed relatively.

Hit-pause samples are fixed during this fit, including holds inside either seam
window. The fit joins the unchanged side of each hold and preserves its sampled
poses, root offsets and duration. If a hold touches an endpoint, that endpoint
determines the shared seam pose. Incompatible fixed endpoint poses or velocities
reject the edit; revise the held pose or choose another cycle boundary.
`conditioning.preserved_pause_frames` and `preserved_seam_pause_frames` report
the protected sample counts. Source controls remain in `metadata.loop_source`.
As with other operations on solved motion, contacts are baked into the output;
reapply and inspect them if support must remain fixed while the seam changes.

For foot contacts reaching a loop boundary, the solved `root_correction_motion`
also reports `loop_seam.position_error`, `velocity_error` and
`equivalent_acceleration`. The last and first interval velocities contribute to
the reported peak acceleration. Endpoint displacement is reported separately:
the repeated endpoint does not add an extra frame to the cycle. These values
describe correction relative to the original action; inspect the total body
motion too, since a correction can cancel an existing discontinuity.

### Replace part of a performance and blend back

Use `add_pose_layer` with `stage="before_contacts"`, a stable `layer_id`, and
`mode="override"` when a source motion needs a different follow-through, hand rest,
bracing pose, or body recovery. Its joint values are absolute **local canonical
rotations**, like an authored beat. They are not world orientations or additive
offsets. Only joints explicitly present in the layer keys are replaced. Root
translation changes only when a key explicitly contains `root_offset`; in override
mode that value replaces the absolute canonical visual-root offset. Gameplay-root
travel, source beats and cues remain separate.

For example, blend a measured R6 arm into a desired pose during recovery:

```json
{
  "stage": "before_contacts",
  "layer_id": "arm_recovery",
  "mode": "override",
  "weight": 0.8,
  "keys": [
    {"time": 0, "joints": {"Right Arm": [20, 0, -25]}},
    {"time": 1.8, "joints": {"Right Arm": [5, 0, -8]}, "ease": "spline"}
  ],
  "weight_keys": [
    {"time": 0, "weight": 0},
    {"time": 0.8, "weight": 0},
    {"time": 1.0, "weight": 1, "ease": "spline"},
    {"time": 1.5, "weight": 1},
    {"time": 1.8, "weight": 0, "ease": "spline"}
  ]
}
```

This example requires a clip at least 1.8 seconds long and an actual `Right Arm`
joint. Supply the session id with the tool call. Choose the rotations by inspecting
the measured rig and desired pose; these numbers do not define a universal recovery.

`weight` and sampled `weight_keys` multiply once. Both stay within zero and one;
weight curves use non-overshooting easing. `spline` preserves holds between equal
weights. The first/last weights persist outside their keys, so write explicit zero
weights for unaffected spans. Omitted weights default to one. Zero weight leaves the
incoming pose unchanged; full override weight follows the replacement channels.
Multiple layers run in order, then contacts solve. Later layers therefore blend
over earlier ones, and a contact can move a replaced joint to maintain its target.

The same envelope also works with the default `mode="additive"`, scaling local
rotation offsets and world root displacement. Replacing keys on a named layer
preserves omitted mode/weight settings; pass `weight_keys=[]` to clear its envelope.
`keys=[]` removes the named layer without accepting other settings. Default
`stage="baked"` can use either mode, but commits the already-solved contacts into
source metadata; prefer `before_contacts` while iterating on supported movement.

Sparse channels begin at identity before their first authored pose, so define an
initial replacement pose even when its weight starts at zero. Inspect acquisition,
release, full-body weight transfer and actual skin after blending. Pose agreement
does not establish natural motion, collision clearance or animation quality.

### Direct a rotation in the scene while the character turns

Set `rotation_space="world"` on an editable pose layer when a lean, tilt or
orientation must follow fixed canonical world axes. This removes the need to
recalculate a moving parent's inverse rotation in every authored key. The default
`rotation_space="local"` retains the existing joint-local behavior.

- In `mode="additive"`, rotations are world-axis offsets applied to the incoming
  orientation. They rotate about the joint pivot. A chest lean carries its unnamed
  arms and head through ordinary hierarchy inheritance.
- In `mode="override"`, rotations are absolute world orientations. The solver
  blends toward them, then converts them into local channels using that frame's
  updated parent. At full weight, an explicitly controlled child keeps its desired
  world orientation even if its parent is also controlled.

For an R6 performance at least two seconds long, this layered head orientation
keeps the canonical forward and up directions during the middle of a body turn:

```json
{
  "stage": "before_contacts", "layer_id": "steady_head",
  "mode": "override", "rotation_space": "world",
  "keys": [{"time": 0, "joints": {"Head": [0,0,0]}}],
  "weight_keys": [
    {"time": 0, "weight": 0},
    {"time": 0.3, "weight": 1},
    {"time": 1.7, "weight": 1},
    {"time": 2, "weight": 0}
  ]
}
```

Supply the session id and use its measured rig. World identity refers to the
canonical rig, not necessarily the mesh's visible face direction. Inspect a
measured forward landmark or use an `aim` constraint for gaze at a scene object.
Euler keys retain the documented intrinsic XYZ degree convention; quaternion keys
use xyzw. For an arbitrary lean direction, supply a quaternion around the world
axis perpendicular to that direction and world up.

Layers still run in list order. Within one world layer, joints run parent first,
independently of dictionary/key order. Additive turns on both parent and child
accumulate; distribute a desired torso turn across its spine joints instead of
applying the entire turn to each one. Unnamed local channels and unkeyed root
translation remain unchanged. Root offsets always keep their separate world-space
translation semantics; this option does not orbit the character around the scene
origin or convert gameplay travel.

Existing contacts and aiming run afterward and may adjust the result. Use timed
offsets with staggered peaks for a deliberate follow-through, then return to zero
or fade the layer out. Constant world orientation on a moving parent can demand an
uncomfortable local twist: inspect joint limits, skin, supports and playback. This
option supplies coordinate control, not physical follow-through or quality scoring.
Named edits preserve omitted `rotation_space`; pass `rotation_space="local"` to
switch back. Both baked and editable routes support the option.

### Shape the tempo of an existing performance

`retime_animation(keys=[...])` maps output seconds to source seconds with a
smooth, monotone time curve. It samples the complete solved performance, so
joint poses, visual root travel, gameplay displacement and animated object
tracks stay on the same clock. For a four-second walk that should slow down
during its last second and finish after 4.5 seconds:

```json
[
  {"time":0,"source_time":0,"speed":1},
  {"time":3,"source_time":3,"speed":1},
  {"time":4.5,"source_time":4,"speed":0}
]
```

`speed` is source seconds per output second: 1 retains the source tempo, 0 stops
at that key. Omit it for automatic tangents. Repeat a `source_time` at later
output times to hold a pose. Output times must increase and are rounded to
distinct frames at the current FPS. Source times cover the complete original
clip from zero to its duration and never reverse. An excessive speed that would
make source time overshoot or reverse is reduced; `applied_keys` and
`speed_limits` report the actual curve. The requested keys and original Plan
remain editable in `metadata.retiming` and `metadata.retime_source`.

Every source cue fires once at its earliest output occurrence, rounded to the
nearest output frame. Two identical cues remain two cues. A cue on a held pose
fires at hold entry, including a source-end cue followed by an extended final
hold. The private export end marker still follows the actual output duration.
Strike tags and already-baked pause spans are carried through the same map.
Object parents and static object properties remain intact.

Time changes do not invent balancing poses, choose a final footfall, or make a
plain arm raise into a forceful release. Retiming retains solved contacts in
the pose samples but does not retain active constraint solvers. Recheck feet,
grips and surfaces between the new samples and refit them when necessary.
The old plan and its timing-specific metadata are nested under `retime_source`
instead of remaining as misleading current-frame annotations. Loop clips keep
their loop flag and report unequal endpoint speeds; inspect or condition the
seam before using them as a repeating movement state.

### Assemble performances

`assemble_sequence` accepts `{plan, speed, repeat, transition, root_alignment,
root_blend, heading_alignment, heading_offset_deg, start_time, end_time}` per clip. It resamples, crossfades
quaternions, retains markers and accumulates relative root travel. Use
`transition=0` for matching loops. `root_alignment="relative"` matches positions
at the overlap start; `"absolute"` retains the incoming clip's authored position.
`root_alignment="planar"` matches only horizontal XZ position while preserving
each source's canonical Y height. Choose it when clips share the same ground
plane but enter at different heights: standing into a crouched roll, getting
into a seat, or rising from the floor. Height blends across the overlap, then
follows the incoming source. It also keeps world object tracks at their authored
height. A joint-attached object still follows the assembled character.

For example, a roll beginning with a low pelvis and ending upright must not
inherit the standing pelvis height as an offset over its entire trajectory:

```python
clips = [
    {"plan": guard_plan, "transition": 0},
    {"plan": roll_plan, "transition": .18,
     "root_alignment": "planar", "root_blend": "velocity"},
    {"plan": guard_plan, "transition": .22,
     "root_alignment": "planar", "root_blend": "velocity"},
]
```

Planar placement requires a shared authored height reference; it does not infer
different floor elevations, foot plants, chair placement or support. Inspect and
fit those relationships after assembly. `evaluate_motion_transitions` accepts
the same planar setting in each candidate's outgoing/incoming settings.

Optional `start_time` and `end_time` select an inclusive window in seconds from
the **fully solved source**, including inserted hit pauses. Defaults cover the
whole clip. Cuts round to source frames, then speed and destination frame-rate
resampling apply. Each repeat uses the same selected window. The first selected
root sample keeps its authored position; relative placement aligns later clips
to the outgoing trajectory. `boundaries` records the applied source frames/FPS
and every omitted marker, including duplicates. Cues at either selected endpoint
remain; cues outside the window are omitted. Baked pause annotations are clipped
without inserting another pause. Reauthor sustained VFX state when a trimmed
window excludes its start or stop event.

For a moving-to-stationary join, set `root_blend="velocity"` on the incoming
clip. It blends visual and gameplay displacement over the overlap and integrates
from the shared start. This avoids the backward pull that a position blend can
produce when its incoming target stops at the overlap's starting position. It
also avoids a position-blend surge when accelerating into a moving clip.
Velocity blending accepts relative or planar root alignment and can change the
final horizontal position. Relative mode integrates all three axes; planar mode
integrates only XZ and position-blends Y, preventing a residual height offset
after the overlap. Recheck planted feet, ground height and interaction locations.
The default `"position"` keeps existing sequence behavior; use absolute placement
or explicit contact fitting when an exact scene position matters.

Use `heading_alignment="match"` when a turn should establish the direction of
the next walk, attack or charge. It matches the incoming facing at the end of
the overlap to the outgoing final facing, then rotates both visual root travel
and gameplay displacement by the same yaw. Non-root local poses keep their
values. The default `"preserve"` keeps authored world headings. An explicit
`heading_offset_deg` adds a yaw around each clip's first root position; it does
not orbit the character around the scene origin.

For example, pass these clip settings with complete source Plan objects:

```python
clips = [
    {"plan": turn_plan, "transition": 0},
    {"plan": walk_plan, "repeat": 3, "transition": 0,
     "heading_alignment": "match", "root_blend": "velocity"},
    {"plan": charge_plan, "transition": 0.15,
     "heading_alignment": "match", "root_blend": "velocity"},
]
```

Heading matching runs for every repeat, so repeated turn clips can continue
turning. An added heading offset also applies on every repeat. To stage repeated
walks at a fixed 90-degree yaw, use `"preserve"` with `heading_offset_deg=90`;
using `"match"` with that offset adds another 90-degree turn each repeat.
Facing is projected onto the +Y-up floor plane. A near-vertical root, such as
some lying or ceiling poses, needs `"preserve"` and an explicit offset because
its horizontal facing cannot be inferred reliably.

The frame budget counts the actual output after shared endpoints and overlaps,
including speed and repeat. Source clips remain in `plan.metadata.composition`;
`boundaries` records the applied heading and position modes for each occurrence.
Crossfades can break contacts and must be inspected after assembly. Position and
heading alignment do not choose support phases or fix foot sliding.

#### Keep shared scene objects through a sequence

Pass `object_mode="match"` to `assemble_sequence` to retain object tracks such as
contact guides, a shared attention target or a joint-attached prop. Every source
clip must describe the **same named objects**, with the same `parent_joint` and
non-transform attributes. Their positions, rotations and keys may differ. This
is an explicit shared scene: if a clip does not animate an object, supply its
intended static or held transform there. A parent change, different asset metadata
or missing object requires an explicit scene edit before assembly. Default
`object_mode="reject"` keeps the existing requirement to make this choice.

```python
assemble_sequence(
    name="approach_charge_release",
    clips=clips,  # Complete source plans with the same shared object identities.
    object_mode="match",
)
```

The tracks sample the same source times as the character, including selected
windows, speed, repeat and fully solved hit-pause timing. External world tracks
receive the clip's rigid root-position offset and heading rotation around its
first selected root position. In an overlap, their positions and quaternions use
the character's smooth blend weights. Joint-attached tracks blend in their local
space and follow the assembled parent, keeping an attached prop on the character
while it turns. Transform keys use seconds at the destination FPS.

`root_blend="velocity"` changes the character's integrated path; that additional
motion does **not** drag external scenery. An object that should travel with the
character needs the appropriate joint attachment or an explicitly authored world
path. Review any required hand, foot or body contact after a join. Source
constraints are baked into the assembled poses; their editable originals remain
in `plan.metadata.composition`, and `object_assembly` records the track rules.
Reapply contacts with the new sequence's beat IDs when further fitting is needed.

The result keeps editable object curves in the Plan and Program. This operation
does not add scene-object playback to Roblox character animation exports or infer
visibility and spawning; use the scene workbench and shared cue timeline for those
parts of a performance. Motion-transition search and evaluation accept the same
explicit `object_mode="match"`; carry it through search, evaluation and assembly.
Assembly allows up to 2,000,000 object transform samples as well as its character frame
budget; split larger scenes into shots.

### Choose a transition phase from measured motion

`find_motion_transition` compares the current outgoing plan with a supplied
`incoming_plan`. Give an `outgoing_range` of possible **end** times and an
`incoming_range` of possible **start** times. It samples named landmarks at the
start, middle and end of each possible overlap, using the same source-window
resampling and heading alignment as assembly. For walking, use feet and toe
points; for reaching, climbing or weapon work, choose measured hand/prop points.
Rigid R6 limbs need nonzero landmark offsets to distinguish limb rotation from
an unchanged shoulder or hip pivot.

For example, with a measured classic R6 rig and complete incoming Plan:

```python
find_motion_transition(
    incoming_plan=standing_plan,
    outgoing_range=[1.0, 2.0],  # search permitted outgoing cut times
    incoming_range=[0.0, 0.0], # retain the incoming beginning
    landmarks={
        "left_sole": {"joint": "Left Leg", "offset": [0, -2, 0], "weight": 2},
        "right_sole": {"joint": "Right Leg", "offset": [0, -2, 0], "weight": 2},
    },
    transition=0.15,
    velocity_weight=0.1,
    top_k=5,
)
```

Landmark offsets are canonical rest-relative vectors from the named joint,
matching contact and native landmark conventions. Verify them on the actual
model. Positions are relative to the root; velocities include world travel and
use finite differences of the original source. The score is
`hypot(position_rms, velocity_weight * velocity_rms)`. `velocity_weight` has
units of seconds. Weights and raw errors stay visible; they are not artistic
scores or inferred contact states.

The tool leaves the plan unchanged and returns `outgoing_settings`,
`incoming_settings` and `assembly_settings` for each candidate. Apply the first
two to their clips and `assembly_settings` to `assemble_sequence` itself, at
`speed=1`; retime sources first if their tempo needs changing. The settings
retain the outgoing beginning and incoming ending. Ranges round to source
frames, `transition` rounds to output frames, and up to 50,000 frame pairs can
be evaluated. Narrow ranges or increase `sample_step_frames` for large sources.
Use `heading_alignment="preserve"` with an authored offset for near-vertical
roots. Choosing a closer pose cannot supply a missing stopping step or forceful
cast. Check omitted cues, floor clearance, contacts and actual playback after
assembly.

The design uses explicit pose-position and velocity features described in
[Epic's motion-matching documentation](https://dev.epicgames.com/documentation/en-us/unreal-engine/motion-matching-in-unreal-engine).
This is an offline transition search, without a learned model or runtime motion
database. It works on the selected existing source clips and their measured rig.

### Measure the motion after blending

A lower source-pose comparison cost can produce a worse blended foot path.
`evaluate_motion_transitions` assembles candidate pairs and measures their actual
quaternion/root curves through the join and surrounding context. The current
plan is outgoing; supply the incoming Plan, measured landmark points and up to
32 candidates. Rows returned by `find_motion_transition` can be passed directly,
or author settings explicitly:

```python
evaluate_motion_transitions(
    incoming_plan=standing_plan,
    candidates=[
        {"label": "short blend", "outgoing_settings": {"end_time": 2.0},
         "incoming_settings": {"transition": 0.1, "heading_alignment": "match",
                               "root_blend": "velocity"}},
        {"label": "longer blend", "outgoing_settings": {"end_time": 2.0},
         "incoming_settings": {"transition": 0.2, "heading_alignment": "match",
                               "root_blend": "velocity"}},
    ],
    landmarks=measured_foot_points,
    context_seconds=0.1,
    subsamples=2,
)
```

Candidates retain input order, their explicit settings and omitted-cue reports.
The tool does not select or apply a winner. Invalid or over-budget candidates
return `not_evaluated` with a reason while valid rows remain available. Source
clips are solved once per request and reused without modification. The batch
budget is 20,000 assembled frames. Each pair contains one occurrence of each
source; assemble repeated choreography into a source plan first.

Use `inspect_motion_landmarks` on the current solved plan to measure a foot
stance, hand contact, weapon arc or emitter-joint path. `start_time`/`end_time`
select the window, `subsamples=2` includes half frames, and `include_samples=True`
returns the actual point positions for a smaller window. Reports include peak
and RMS speed/acceleration, their peak times, path length, displacement, drift
from the first sampled point and height. Weights affect aggregate RMS values;
peak values still expose the worst named point. Drift alone does not imply
that the point was supposed to stay planted.

These are finite differences of the sampled playback curves, in studs and
seconds. A baked piecewise-linear root curve can have higher measured peak
acceleration at finer sampling. Compare candidates at the same FPS, subdivision
and context; this is not a physical acceleration bound or an artistic score.
Velocity uses the solved visual root. External gameplay-controller movement is
not added to it. A two-sample window has no acceleration estimate and reports
`null` for that measurement.

Optional `part_bounds=True` measures oriented native part bounds at the same
frames and subframes. A point above the floor does not prove the surrounding
skin clears it. Imported models need evaluated-skin measurements such as
`fit_model_ground`; native part bounds are not a mesh-collision test. Reinspect
point paths after fitting because changes in root height can affect their motion.
Inspection is limited to two million joint/point samples; returning raw positions
is limited to 20,000 landmark plus contact values. Narrow the window or reduce subdivisions for
larger performances. These tools leave the current plan unchanged.

#### Measure a grip or planted point relative to a scene object

World travel alone cannot tell whether a hand slips on a moving handle. Add
explicit `contacts` to `inspect_motion_landmarks` or
`evaluate_motion_transitions` to measure each named landmark against a point on
an existing scene object:

```python
contact_points = {
    "left_support": {
        "landmark": "left_sole", "target_object": "left_foot_guide",
        "target_offset": [0, 0, 0], "tolerance": 0.01,
    },
    "right_support": {
        "landmark": "right_sole", "target_object": "right_foot_guide",
        "target_offset": [0, 0, 0], "tolerance": 0.01,
    },
}
comparison = evaluate_motion_transitions(
    incoming_plan=next_plan, candidates=search_result["candidates"],
    landmarks=measured_foot_points, contacts=contact_points,
    object_mode="match", context_seconds=0.1, subsamples=2,
)
```

Use the same names in `landmarks`, and author the corresponding object tracks
in both complete source Plans. Shared identities, parents and non-transform
attributes must agree, as in sequence assembly. Each returned candidate's
`assembly_settings` must match the request's explicit mode. A mismatch reports
`not_evaluated`, so a saved candidate cannot silently change scene policy.

`target_offset` is in the object's **local** coordinates, defaulting to its
origin. Both world objects and objects attached to a `parent_joint` use their
current solved transforms, including eased keys and rotation. The report's
`scene_contacts` contains peak/RMS distance to that point, start/end error,
peak/RMS speed relative to the object, drift from the first relative position,
and peak times. `include_samples=True` also returns object-local landmark
positions and their errors. A moving platform or held prop can travel through
the scene while relative grip movement remains zero.

Declare these relationships only for the intended contact window. Inspection
uses the requested start/end; transition evaluation measures the **whole
overlap plus context**. An optional finite nonnegative `tolerance` produces
`within_tolerance` for peak point error over that window. Without it there is
no pass/fail field. A small error at an ankle pivot does not prove the heel or
skin is touching, and these measurements do not infer support, friction,
collision, or artistic quality.

Search still ranks character positions and velocities. Its cost does not
include scene-object or contact error. Two identical poses can have the same
search cost and very different grip errors after blending. Inspect the actual
candidate measurements, choose settings that satisfy the motion brief, then
assemble with the returned `assembly_settings`. Source constraints are solved
before the cut and baked into blended poses; reapply contacts using final beat
IDs when a join needs fitting, then inspect the original skin and playback.

Retargeting, retiming, looping, layers and assembly carry strike/effector tags and pause
annotations with every event. Two identical cues at the same time remain two
events, including at clip boundaries and during crossfades; remove unwanted
duplicates explicitly. `baked_hit_pauses` contains absolute start/end seconds
already present in sampled poses. These spans annotate gameplay timing without
inserting a second hold. Use `hit_pauses` to add new time to authored beats.

Every Roblox export now includes `<name>.cues.json`; combat configs include the
same ordered `cueTimeline`. Consume those lists for repeated sound/effect cues.
Exports also include editable cue runtime modules and `CueRuntime.rbxmx`, an inert
Studio folder. Read `animmcp://docs/cue-runtime` to bind actual effect assets,
reconstruct sustained state on seeks, preserve repeated pulses and clean up on
interruption. The private final-frame marker belongs to transport, not authored
gameplay events; preserve it when publishing the corresponding animation.
The older `sfx` and `vfx` dictionaries remain for compatibility and retain only
one time per cue value.

A long boss performance needs progression: gathering, increasing effort,
readable telegraph, release, recoil and recovery as appropriate to the brief.
Repeated idle clips prove duration support only. Add variation through authored
poses and staging, not arbitrary shaking. VFX, camera and sound cues come from
`export_cue_timeline`; verify their actual consumers, cancellation, seeking and
cleanup in the game. Cosmetic markers do not authorize server damage.

## Evidence before acceptance

Keep source clips, candidate plans, measured rigs, full playback, comparison
views and runtime receipts associated with their exact revision. Inspect complete
cycles/events and meaningful front/side/rear views. For a chair, weapon, boss or
effect, include the relevant environment and normal player camera.

Mechanical checks cover finite data, contact residuals, full part floor bounds,
angular motion and loop pose/velocity. They cannot assess acting, weight,
silhouette, camera readability or convincing VFX. `record_motion_review` records
an actual review of existing evidence; every edit invalidates old acceptance.

In Studio, measure the rig after avatar scaling in the datamodel where it will
play. `preview_motion_in_studio` runs the exact exported revision on an owned
temporary clone and records Animator timing, markers and joint positions. A
completed telemetry receipt is not client video, audio, combat or VFX acceptance.
Test those in the target experience before calling a performance release-ready.

Native telemetry is stored and retrieved in bounded chunks. The Studio polling
tool returns a compact status and a local receipt path after completion. Read
that receipt for every marker and joint sample; full sample arrays are not
embedded into one oversized MCP response. Partial or inconsistent chunks fail
retrieval instead of being reported as verified completion.

Fallback GIF previews preserve approximate elapsed time using centisecond
delays of at least 20ms and include a `.gif.timing.json` sidecar. A non-looping
clip plays once and includes a 20ms terminal pose hold. GIF viewers can change
timing; use the complete MP4 and its source frame rate for performance review.
The fallback ground line is projected from the rig's measured ground height.
