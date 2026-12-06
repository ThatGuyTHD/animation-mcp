# Game context and scenes

A clip that passes every mechanical check can still read wrong in the game, because game code
moves and spins the HumanoidRootPart, pins one body to another, frames the pair with its own
cameras and plays much of the action in slow motion. A **game context** captures that truth by
running the game's own modules; a **scene** composes saved clips with it so the MCP sees a
clip the way the game shows it, before anything is imported.

## Workflow

1. `load_game_context(path, actors={...}, pins=[...])` builds a scene: each actor plays its clips
   on the game's story clock, with the root track game code drives.
2. `render_shot(scene_id, window="catch")` renders the frames the audience stares at, through the
   game's camera on the game's clock, with readability checks. `camera={"name": ...}` uses a saved
   camera, `clip_revisions={"C_Finale": 51}` renders a what-if.
3. Edit the session as usual. A clip set to `latest` picks up the new revision on the next render;
   a latest record that has no bake yet is solved in memory and never written back, so reviewing
   never adds a session revision. The scene's own revision does not change.
4. `verify_scene(scene_id)` re-runs the convention test after a re-capture.
5. `check_chain` / `fix_seam` / `render_chain` for the seams between an actor's clips;
   `import_beat_sheet` / `export_beat_sheet` to move the game's timing in and out (below).
6. `solve_scene` re-solves every clip partners first; `export_scene_package` ships the scene.
7. `export_scene_viewer` opens the scene in a browser: scrub and play it through the game's cameras on
   the game's clock, with the timeline of windows, beats, clips, seams, markers and flags.

## Conventions

- Roblox world studs and seconds, +Y up, look vector -Z. CFrames are 12 numbers in
  `GetComponents` order `[x, y, z, R00, R01, R02, R10, R11, R12, R20, R21, R22]`.
- The MCP's canonical R6 frame has the floor at y = 0 and the Torso pivot at (0, 3, 0), where the
  HumanoidRootPart centre sits: `world = HRP * (p - (0, 3, 0))`, `p = HRP^-1 * world + (0, 3, 0)`.
  (Other rigs use their root joint's pivot, or `root_part_offset` when the rig declares one.)
- Part CFrames follow `root * C0 * Transform * C1^-1`, with the clip pose sampled from its stored
  bake at fractional frames (slerped rotations, lerped root), as the game's key-to-key `CFrame:Lerp`.
- Clip time = story time - clip start. The last clip that has started owns the pose; past its end
  it holds its last frame.
- `story(r)` follows the clock segments; `real(s)` is the earliest real time story reaches s
  (it matters during freezes).
- The camera at real time r interpolates the two camera samples around it, except across a shot
  cut: when the shot name changes and the step is a jump or turn far larger than its neighbours,
  the frame switches at the one clock event inside that interval (a window edge or a beat), or at
  the interval's end. A render never shows a camera between two shots.

## Format: `animmcp-game-context`, version 1

Version 1 is exactly the layout Moonshot's capture writes, under the tag
`moonshot-game-context/1` (also accepted: `animmcp-game-context/1`).

| Field | Meaning |
| --- | --- |
| `format` | `moonshot-game-context/1` or `animmcp-game-context/1` |
| `notes` | free text per convention; `notes.clip_sources` = `{clip: {session_id, revision, source_hash}}`: the saved revisions the capture was made from |
| `cast` | `frame`, `victim_start` CFrames and the layout `seed` (informational) |
| `clock.segments` | resolved real -> story map: `{r0, r1, s0, s1, a, b}`; within a segment `x = r - r0`, `d = r1 - r0`, `u = x / d`; story `= s0 + a x` when `a == b`, else `s0 + a x + (b - a) d (u^3 - u^4/2)`; speed `= a + (b - a) smoothstep(u)`; freezes have `a = b = 0` |
| `clock.windows` | the slow-motion windows `{name, at (story s), rampIn, freeze, hold, rampOut (real s), scale}`; `Clock.build` resolves them into segments exactly as the game's TimeMap does |
| `clock.window_times` | per window `{rStart, rAt, rHold, rHoldEnd, rEnd, sAt, sEnd}` |
| `clock.beats` | named beats in story seconds |
| `clock.clips` | `{clip: {start, length}}` on the story clock |
| `clock.story_end`, `clock.real_duration` | ends of the two clocks |
| `story.fps`, `story.s` | story-time sampling (s = i / fps; the stored `s` is rounded) |
| `story.<actor>.root` | the HumanoidRootPart CFrame game code sets, one per story sample |
| `story.<actor>.parts` | the posed part CFrames (`Torso`, `Head`, arms, legs) the game produced, for the convention test |
| `story.<actor>.right_hand_end` | the game's hand point `armCF * (0, -1, 0)`, compared with the R6 `Right ArmTip` landmark |
| `story.grip_point` | where the game puts a held point (Moonshot: the victim's head centre); compared with every pin's target while it is active |
| `camera` | sampled on the real clock: `fps`, `r`, `s`, `cframe`, `fov` (vertical degrees), `shot` (name); includes the game's camera shake |

## Scene records (`animmcp-scene/1`)

Stored beside sessions: `<state>/scenes/<scene_id>.json`, every revision in
`<state>/scenes/<scene_id>/r<rev>.json`, and large arrays (root tracks, cameras, captured parts)
as content-addressed blobs in `<state>/blobs/<sha256>.json`.

- `actors.<name>.clips`: `{name, session_id, start, revision ("latest" or a saved number),
  captured_revision}`; `actors.<name>.root`: `{blob, fps, s0, frames}`.
- `clock` (inline), `floor_y`, `cameras` (`{blob, fps, samples, shots}`), `custom_cameras`.
- `pins`: `{id, actor, point: {joint, offset}, target_actor, target: {joint, offset}, spans}`.
  While a span is active (start <= s < end) the pinned actor's root translation is re-derived so
  its point sits on the target; its rotation comes from its captured track. This is exact while the
  target clip is the captured revision. After a large change it is approximate, because the game
  also derives the held body's swing from the hand. Re-capture for the exact track.
- `contacts`: `{id, limb: {actor, part, end_length}, surface: {actor, part, within}, spans}`;
  by default each pin declares one.
- `expectations`: `{id, actor, check, contact, range: [lo, hi], span, acknowledge}`. With
  `acknowledge: true` an expectation also declares its check's default flags expected: inside its
  span, while its value is in range, they move to the notes, naming it. A `contact_hand` expectation
  speaks for the hand side of a contact flag only and `contact_surface` for the surface side, so a
  flag with both sides hidden stays a flag unless both are declared.
- `reference`: captured parts and points (blobs) for `verify_scene`; `source`: the file's path,
  format and sha256.

A result that poses a scene lists the session revisions and source hashes it used (`revisions`).

## render_shot and the checks

Actors are solid R6 volumes: part boxes at the rig's measured sizes, and the head as a vertical
cylinder 1.24 studs across (radius 0.62). One ray caster makes the image and every check, so
a hand sunk 0.15 studs into a head looks and measures the same.

| Check | What it measures | Raises |
| --- | --- | --- |
| contact | about 24 camera-facing samples on each side, weighted by projected area, each ray-cast to the lens against every other shape. Hand side: the limb's last 0.5 studs (the part sunk into the other body is hidden by it, so a 0.15 sink tops out near 70%). Surface side: the other part's surface within 0.3 studs of that limb end, outside the limb | flag when either side shows < 0.25, naming the blockers |
| overlap | pixels covered by both actors at any depth / the smaller silhouette | flag > 0.4 in a held frame, or for >= 0.15 s of real time (sweep) |
| face cover | share of an actor's head whose nearest surface is its own arm | note > 0.5 |
| facing | torso look vs the lens and vs the partner's head centre, in the ground plane, for torsos within 45 deg of upright | note back to the lens (> 120 deg) or, short of that, turned away past side-on (> 90 deg) in a held frame; expectations flag ranges |
| in frame | share of the silhouette inside the image, measured on a 3x image plane | flag < 0.8 |

Contact samples outside the view count as hidden, with the blocker "out of frame". The in-frame
check covers the subjects: actors in an active contact, plus any actor partly in view. A subject
wholly out of view is flagged "X is out of frame"; an actor in no contact and out of view is simply
not in the shot.

A frame is held when story speed on either side of it is <= 0.3, so a freeze counts from its first
instant and a frozen beat asked for by story time is held. Thresholds are frozen
(`readability.THRESHOLDS`, version `m1-frozen-2`: `m1-frozen-1` plus the turned-away note); see
docs/GAME_CONTEXT_PROGRESS.md for how they were tuned.

### Frames and sweeps

- `real_times`, `story_times`, `window` (its held frames: every freeze, start/middle/end of each slow
  hold) and `held=true` (every held span) can be combined. `max_frames` (1-64, default 12) keeps
  times you asked for, every freeze and one frame per held span first; `picks_left_out` says how
  many others were dropped.
- The duration rule (overlap held for 0.15 s) needs every camera sample, so a sweep runs beside the
  frames: by default over the selected window or held spans. `sweep=[r0, r1]`, `{"shot": name}` or
  `{"window": name}` sweeps any span; `sweep=true` with only times asks you to name one;
  `sweep=false` skips it. Sweep findings come back as spans in real and story time.
- Expectations are checked per sample and reported as spans with the worst value. Their check
  names, windows, actors and contacts are validated when saved.
- Findings no drawn frame shows, the sweep's spans between the drawn frames and the expectations'
  findings, are written in a band under the sheet, so a sheet never looks clean while its result
  is flagged.
- `clip_revisions` renders a what-if without changing the scene. When a pinned clip differs from
  the captured revision the result carries `pin_note`: the held body follows the new hand exactly,
  but its swing still comes from the capture.

## Solving a clip in its context

A scene is review context; it never changes a session on its own. To make the game's context part
of a clip's solve, call `set_scene_context(scene_id)` on that clip's session. It stores in the plan
(so it is part of `source_hash`): the scene and its revision, the actor, the clip's start, the
floor, and blob hashes of the captured root track, the clock and, for a pinned body, the partner's
target points with the partner clips' revisions and source hashes.

- **The root.** The HumanoidRootPart game code drives is never changed or exported: only joint
  rotations (and the Torso, the clip's root joint) change. A held body's root is re-derived every
  solve from the session's own current pose, exactly as the game pins at runtime (rotation from
  the captured track, translation so the pinned point sits on the target). So a session never
  depends on its own revision.
- **Staleness.** Every result of a session with a context carries `scene_context`: `stale: false`,
  or `stale: true` with what changed (the scene's revision, or a partner clip followed as `latest`
  that has a new revision). Refreshing is explicit: call `set_scene_context` again (and
  `set_object_constraints` for partner targets). A partner pinned to a revision number cannot move on.
- **Span tags** (`set_span_tags` for authored ones; the context derives the rest per clip frame):

  | Tag | Derived when | What changes |
  | --- | --- | --- |
  | `airborne` | the HRP is above floor + 3.2 | without a context: ground clearance, foot sliding, skating and balance skip these frames; polish legs swing |
  | `held_by_partner` | a pin holds the body | as airborne |
  | `game_driven_root` | the HRP moves faster than 0.5 studs/s or turns faster than 15 deg/s | without a context: foot sliding and skating skip these frames |
  | `deliberate_snap` | authored only | joint pops (mechanical and combat) and craft spacing skip these frames |
  | `slow_motion_hold` | story speed <= 0.3 at that moment | `critique_motion` checks held frames through the game's cameras |

  With a context, feet and ground are measured on the game's floor in world space instead of
  being skipped: `world_foot_slide` (a foot's planted point moving while its lowest corner touches
  the floor), `ground_clearance` against the game's floor, and each declared foot lock's
  `world_slide` (a lock holds in the clip but slides in the game while the root turns). A tag only
  ever changes a check inside its own frames.
- **Held frames through the game's cameras.** In `slow_motion_hold` spans, `critique_motion` runs
  the `render_shot` checks on at most 6 held frames per clock window, within 10 s, with the
  session's current bake standing in for its clip (`scene_holds`). Flags become
  `scene_readability` warnings; notes become infos.
- **Root-driven dynamics.** Polish folds the game's root into the root joint while it simulates,
  so a whirl or a dash drags the limbs, then unfolds it: only joint rotations change. Legs join
  the simulation only inside `airborne` and `held_by_partner` spans (eased in and out inside the
  span, so a foot that lands at the span's end is still). `set_polish(root_dynamics=false)` turns
  it off; `protect_markers` names the markers around which the spine and arms keep their path.
- **World-space feet.** `plant_feet_world([{foot, from_beat, to_beat | start, end}])` keeps a
  foot's spot and heading fixed on the game's floor while the root turns. A rigid R6 leg tilts to
  keep its bottom centre over the spot and the Torso height puts the box's lowest corner on the
  floor (the clip's own touch height). When the leg's twist would pass `twist_limit_deg` (45), or
  the spot leaves the leg's reach (the authored stance's reach, or 0.55 leg lengths when wider),
  the foot steps to a spot ahead of the turn; feet take turns, and the step length follows the turn
  rate (2 frames to 0.2 s) unless `step_frames` is given. A step lands on a line out from the leg's
  column (where its foot hangs at rest), never in toward the other foot; under a walking root it lands
  ahead along the walk. A rigid leg cannot shorten, so a step swings it out about the hip (the
  pendulum kick of R6 walks): the foot's lowest corner rises in an arc, 0.2 studs clear of the floor
  mid-step, and lands on the new spot; a step under 0.75 studs shuffles along the floor instead.
  After its span a plant releases the leg and the Torso height (from where the body stands) back to
  the clip over 0.1 s; a plant that starts within 0.1 s of the same foot's last one takes the foot
  from there (stepping onto its own spot through the gap). A leg no plant holds is swung clear of
  the floor by the least angle, eased in and out, at most `free_leg_swing_deg` (15) from the clip's
  pose; past that it dips and the plant says so. A plant may not overlap a foot lock on the same leg,
  a held span, or another plant of the same foot.
  Its report (`kind: world_plant` in constraint_metrics) gives the steps, the world slide of the
  planted frames, the twist, the vertical error (against the floor), the step lift
  (`max_step_lift`), any distance a stepping foot travels while still on the floor
  (`step_floor_travel`), shuffles and their hover, the Torso change, frames with both feet off the
  floor (`both_feet_up`), feet that cross (`feet_crossed`), how far the legs pass into each other
  beyond the clip's own (`max_leg_overlap`) and the fastest step (`max_step_speed`,
  `max_step_turn_deg`). Its `status` fails when a planted foot slides or stands off the floor by more
  than 0.1 studs, the twist passes the limit, a shuffling foot floats more than 0.15, both feet stay
  off the floor 4 frames running (a hop), the feet cross, or the legs pass more than 0.5 studs into
  each other; `failed_because` says which. Steps faster than 60 studs/s (or 45 deg of leg turn in a
  frame) and a free leg left under the floor are listed in `warnings`. Two planted rigid legs cannot
  always both touch while the body turns over them, so one may hover; on the Moonshot coil both
  plants pass, the spin taken in steps every 3 or 4 frames (the fastest at 145 studs/s, a warning).
- **Partner targets.** In `set_object_constraints`, `target_partner {actor, point, offset}`
  becomes a dense object track in this actor's canonical frame, p = HRP_self(t)^-1 * world(t) +
  (0, 3, 0), recording the partner clips' revisions and source hashes. Targets that would form a
  cycle are refused (the caster targeting the victim whose root comes from the caster's hand).
- **Socket tracks.** `export_socket_tracks(["Right ArmTip"])` writes each landmark per frame as a
  CFrame relative to the HumanoidRootPart (JSON and a Luau ModuleScript whose sampler lerps like
  CFrame:Lerp): `world = humanoidRootPart.CFrame * Sockets.sample(name, clipTime)`.
- **Both engines.** The Blender engine bakes the reference solve's dense keys, so world plants,
  root dynamics and partner targets bake the same in both; the context's per-frame arrays are not
  sent to Blender.

## Chains and beat sheets

An actor's clips in play order are a **chain**; where the next clip takes over (its start on the
story clock) is a **seam**. If the outgoing clip ended earlier it holds its last frame until then.

- **Marking.** `update_scene(seams={"victim": {"V_Open>V_Flight": "continuous"}, "caster":
  {"C_Open>C_Finale": "cut"}})` (or `load_game_context(seams=...)`). A continuous seam must flow on;
  a cut is an intended discontinuity. Unmarked seams are checked as continuous and asked about.
- **`check_chain(scene_id)`** compares the outgoing pose at the handoff with the incoming first
  frame per joint (flag over 1 deg), the change of each joint's angular velocity across the seam
  (flag over 60 deg/s, in clip seconds), the clip root's offset, and how far the body's parts jump
  in the game world. With the game's camera it says whether the camera cuts there, how much of the
  actor is in frame and how tall it is on screen, and how fast the clock runs. On a cut these are
  notes; on a cut the camera does not hide, a note says so. The full per-joint report is a file.
- **`fix_seam(scene_id, seam)`** on the session of the incoming clip (or the outgoing one,
  `side="outgoing"`) makes the seam continuous by inertialization: the clip keeps its own motion
  plus an offset that starts as its difference from the other clip and settles to nothing.
  `mode="blend"` matches pose and angular velocity (the other clip's momentum carries on and
  settles over `duration`, 0.25 s by default: follow-through; `peak_offset_deg` says how far);
  `mode="copy"` matches the pose only, settling by the next key pose. The fix is an override pose
  layer `seam:A>B`; polish is quiet under an override layer and fades back after it.
- **`render_chain(scene_id, actor)`** shows each seam on the clock: frames across the handoff
  through a camera that follows the actor, the incoming first frame with the outgoing pose drawn
  over it as box edges, and the fastest joint's speed across the seam (a step or spike is a hitch).

A **beat sheet** is a clock in its authoring form: `beats` {name: story seconds}, `clips` {name:
{start, length}}, `windows` and `story_end` (a game-context file's `clock` is one).

- **`import_beat_sheet(scene_id, sheet | path, aliases)`** makes the sheet the scene's clock and
  moves clips to its starts. Each clip owns the story time from its start to the actor's next clip;
  the beats it owns become markers at clip time: a marker with the beat's name (ignoring case and
  separators: `moonCoil` = `MoonCoil` = `moon_coil`, or through `aliases` {beat: [names]}, whose
  keys match the same way) moves there and keeps its beat; otherwise one is added on the nearest key
  pose. Key poses named like a beat that sit more than a frame off it are reported. `changes` lists
  what moved since the scene's sheet; clips whose key poses are off get a `retime` offer, a warp of
  the clip's time: a key pose that sits on a beat keeps riding it (following it when the sheet moved
  it), and one named for a beat moves onto it unless that would carry it past or onto a key pose
  riding a beat (`left_out` says which). Each offer is tried on a copy first; `applicable: false`
  and `why` say when it cannot be applied (it would squeeze key poses onto one frame), and
  `would_leave_off` lists the key poses it would leave off their beats. `retime=true` applies the
  applicable offers and a list of clips applies those clips' (naming one that cannot be applied
  refuses the whole import); every time in the plan moves with the warp (beats, marker offsets,
  pose layers, object keys, span tags, world plants), so key poses stay key poses, and
  `key_poses_off_after` lists any left off. A marker off its beat lands on the frame the warp sends
  its frame to, and a sheet marker counts as placed only when it compiles onto its beat's frame.
  Each clip's offer is worked out against the clock its key poses sit on: the scene's sheet, or, for
  a clip whose offered retime was not applied, the sheet before (the scene records it), so a later
  import, of the same sheet or another, moves them as one import from there would. The new sheet is
  checked against the scene (its windows still name what expectations use) before any session is
  edited, and a save that fails afterwards puts the edited clips back. Every clip is worked out before any session is edited,
  so a refused import changes nothing. Clips with hit pauses are retimed with `retime_animation`
  instead.
- **`export_beat_sheet(scene_id)`** writes `beat_sheet.json` and `Beats.luau`, a module shaped like
  a game's Beats module (beats as fields, `Beats.clips`, `Beats.windows` anchored on beats, plus the
  resolved timing); a game's TimeMap can require it as its Beats.

## Whole scenes: solve and ship

- **`solve_scene(scene_id)`** solves every clip in one call, in dependency order: an actor after the
  actors its placement or partner targets use (a pinned body after the one holding it). A clip whose
  session solves in this scene's context gets its context and partner targets (including a
  `hold_gaze` on a partner) re-taken from the clips solved before it, then is solved; rows report
  only the warnings that changed. `critique=true` also critiques each clip. Clips the scene pins at
  a saved revision are skipped.
- **`export_scene_package(scene_id, out_dir, target_path)`** writes one folder: each clip's
  KeyframeSequence payload (what `import_animation_to_studio` sends) and cue timeline, each actor's
  HumanoidRootPart on the story clock as the scene poses it (pins applied), socket tracks (both hand
  tips and the head centre by default), every marker in story and real time, camera hints (shots,
  samples, saved cameras), the clock as JSON and as a Beats module, the scene record with its blobs,
  and a Luau loader (`ScenePackage.rbxmx`: a ModuleScript with a Data folder) that returns
  `clips[name]` (KeyframeSequence paths under `target_path`), `root(actor, s)`,
  `socket(actor, landmark, s)` (relative to the HumanoidRootPart; `socketWorld` composes it),
  `clipAt(actor, s)`, `markers`, `shots`, `camera(r)`, `story(r)` and `real(s)`.
  `out_dir` must be new or empty (a file is refused). The package is built in a folder beside it
  and moved into place whole, so a failed export leaves nothing; while another program (an indexer,
  an antivirus) holds one of its files the move is retried for about three seconds, and an
  unfinished folder that cannot be removed is named in the error and cleared by a later export.
- **`load_scene_package(path)`** rebuilds the scene as a new one; `identical` says the record equals
  the exported one, `sessions_moved_on` lists clips whose sessions moved past the exported revision.

## Seeing the whole scene: the viewer

- **`export_scene_viewer(scene_id, out_dir, serve=true, sweep=true, clip_revisions)`** writes a static
  page (`index.html`, `viewer.js`, `viewer.css`, `data.js`: no third-party code, nothing fetched) and
  serves it on localhost from the export directory (port 8973 when free, else any free port). The
  result gives the `url`, the `page` (it also opens straight from disk) and a `serve_command` that
  serves it from a shell after a restart (port 8974 when free, so the Studio plugin keeps 8973).
  Default folder `<scene export>/viewer`; a what-if with `clip_revisions` gets its own folder. A
  re-export replaces an earlier viewer; a folder holding anything else is refused.
- **Frames.** One per game-camera sample: every actor's parts as the scene poses them, and the game
  camera, precomputed in Python. The page shows those frames and nothing in between, as the game
  does, and draws them as `render_shot` does (R6 boxes and the cylinder head with a depth buffer, the
  same palette, light, floor grid, fog and outlines). A frame it shows matches the `render_shot`
  frame of that sample except at silhouette and grid-line edges and in rounding: on the Moonshot
  catch, 99.7% of pixels are identical and under 0.1% are more than 2 levels apart.
- **Playing.** 1x walks the frames at the game's rate, so the slow motion plays as the game plays it;
  1/2x and 1/4x show each frame longer. Scrub the timeline in real or story time (`A` toggles); the
  arrows step a frame, Shift+arrows a story frame (many real frames in slow motion), `[` and `]` jump
  between beats and markers; Loop goes round the slow-motion window at the playhead.
- **Cameras.** The game camera (it cuts where the game cuts), each shot's camera held at its ends (as
  `render_shot`'s `{"shot": name}`), saved cameras, and a free orbit (drag, right-drag to pan, wheel).
- **Findings follow the camera.** The readability sweep runs through the game camera and through
  each saved camera, and the page shows the findings of the camera on screen: the game camera's;
  a shot's camera's inside its shot, where it is the game camera; a saved camera's. The free orbit
  has none of its own, and the page says so. `sweep=false` skips the sweep, which takes about a
  second per 60 frames per camera.
- **Timeline.** The clock's speed (freezes in amber) under its windows, beats, shots, each actor's
  clips (dim where a clip holds its last frame), pinned spans and seams (red when flagged), markers,
  and the flagged and noted spans of the camera on screen. Hover for details; the cards below list
  what is at the playhead. `H` hides the overlay on the picture.
- The URL takes `?window=<name>`, `?r=<real>` or `?s=<story>`, and `&camera=game|shot:<name>|saved:<name>|orbit`
  and `&axis=story`. `window.viewer` exposes the state to automated checks (`setTime`, `advance`,
  `snapshot(w, h)`, `project(w, h)`, `checks`, `state`).

## Limits

- Root tracks are sampled at the story fps. Between samples the root moves on a cubic with limited
  tangents: Catmull-Rom on smooth paths, but no overshoot where game code stops a body dead (a body
  at 10,000 studs/s that hits the moon stays at the impact instead of passing it between samples).
  It is approximate where game code moves a body very fast (an x-ray flight or a launch); capture
  roots at camera times for exactness.
- The set (buildings, effects) is not rendered; the floor grid is at `floor_y`.
- The viewer shows camera samples only. A scene without a game camera gets 60 Hz frames, saved
  cameras and the orbit.
- The in-frame share is measured on an image plane three times the frame; an actor reaching past it
  reports `in_frame_beyond_measured_extent`.
- World planting is for rigid (R6) legs. On a very fast game-driven spin (Moonshot's coil turns at
  up to 750 deg/s) the feet step every few frames and a planted foot can hover up to about 0.2 studs
  while the other steps; the plant report gives the number.
