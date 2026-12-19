# Animation MCP quickstart: pose by intent

This page is the older way of posing (`author_poses`), for rigs that are not people and clips already made with it; its
tools are reached through `more_tools`. A new clip of a character is made with `animate`: see `guide("animate")`.

Describe where the body goes; the server solves the joint rotations for the
actual rig (R6 rigid limbs, R15 elbows and knees, measured custom humanoids).

## The loop

One call makes a clip and shows it. One call changes it and says what changed.

1. `create_rig_session(rig="r6_classic" | "r15_native")`, or
   `create_session_from_studio` for a live avatar. Read `body_reference`: rest
   landmarks measured from the floor (pelvis, chest, head, shoulders, hips,
   hands, feet) plus `arm_length` and `leg_length`, the straight reach from the
   shoulder to the knuckles and from the hip down to the sole.
2. `author_poses(name, poses=[...], intent="combat", polish={"overlap": 0.4,
   "breathing": 0.3}, review=true, look="keys")`. Each pose has `time`, optional
   `id`, `ease` and `hold`, and `body` controls, or a library `pose` to start from
   (`list_pose_library` shows the ones built for this rig; R6 has its own, e.g.
   `"pose": "r6_cross_extend_r"`), whose controls the pose's own `body` replaces
   control by control. A pose may also carry what belongs to it: `markers`
   (`["Hit", {"name": "SFX", "value": "whoosh"}]`), `hit_pause` (frames of
   hit-stop) and `effector` (the limb that lands the hit). Use `joints` only for
   what body controls do not cover. The reply holds the solve's notes, the review
   and the key-pose picture. Fix every `needs_attention` entry it returns: those
   controls did not do what you asked.
3. Read the review lines and look at the picture. When the question is where
   something is or when it moves, `sample_motion()` answers with the whole clip as
   a table, one row per frame.
4. `edit_poses(beats=[...], set={...}, add={"pelvis.turn": 14}, review=true)`
   changes fields on any number of poses and returns the review again, now only
   what is new, worse or resolved since the last one. `edit_pose` replaces whole
   controls. Add `look="keys"` (or `"strip"`, `"motion"`) when the change is one to
   see. `author_poses(merge=true, poses=[{"id": ..., "time": ..., "body": ...}])`
   inserts a pose with a new id at its time (an in-between, an extra beat) or
   replaces the pose that has that id, and keeps everything else. When a change
   made the clip worse, `restore_revision()` puts back the revision before it (or
   `restore_revision(revision=N)` any earlier one; every reply prints the revision
   it left the session at). Repeat.
5. `export_for_roblox`, `import_animation_to_studio`, or `export_game_pack` for a
   set of clips.

`review` and `look` work on every tool that changes the clip (`add_markers`,
`add_hit_pause`, `set_polish`, `add_barrage`, `retime_animation` and the rest), and
`review_motion(look=...)` reviews the clip as it stands. Nothing needs
`solve_animation`: whatever reads the motion solves a changed plan first.

Pass `session_id` on every call; the first six or more characters of the id are
enough. `expected_revision` on an edit guards against something else having
changed the session. `fork_session(session_id)` copies a session into a new one
and leaves the original as it was: work on a copy of anything that has to stay as
it is.

Later additions have their own tools: `add_markers`, `add_hit_pause`, `set_polish`,
and `add_barrage(start, count, gaps=[0.15, 0.085])` for rapid punches.
Re-authoring the same `name` keeps the markers, hit pauses, polish and span
tags of poses that still exist (a pose with an `id` by its id; others follow
the same pose retimed up to 0.1 s) and lists any it drops, or keeps on a
different pose at the same moment (`kept_on_changed_poses`). A pose that states
its own `markers` or `hit_pause` replaces what was kept for it.

## Why hand-posed clips come out alike

Five clips made in a row with the loop above (BlackFlash, BlackFlashHit,
NakimeLand, NadirStomp, SliceSweep) all open on `r6_idle` or `r6_fight_stance`,
keep both feet where they started, and run the same arc: turn and lean the
pelvis, point a hand, settle. The library poses and the recipes below are
vocabulary and syntax. A clip that opens on one of them, or borrows a recipe's
beat times, also takes that recipe's silhouette and rhythm. What changes a body
more than any pose tweak: where the feet are and when they move, how far the
root travels, which way the character faces at the start, what the opening pose
is (the end of the previous move, not a neutral stance), and how long each hold
lasts.

## Seeing the clip

From the cheapest to read to the most expensive:

- **The review lines** (`review=true` on an edit, or `review_motion`): the status,
  each finding and craft note that is new or worse on one line with its frames,
  its limb and the edit that fixes it, counts for what did not change, and what
  the legs do. `critique_motion` returns the same review as a full JSON report.
- **The table** (`sample_motion()`): one row per frame, in the units and signs
  poses are written in.

  ```
  frame | t    | pose       | body x y z        | turn lean tilt | r_hand x y z      | l_hand x y z      | r_foot x low z     | l_foot x low z     | head turn nod | speed
  10    | 0.17 |            |  0.04  0.12 -0.01 |   22    1    0 |  1.57  4.24 -0.97 | -0.50  4.12 -1.84 |  0.70  0.02  0.45_ | -0.60 -0.01 -0.55_ |  -23    3     | 11 l_hand
  12-14 | 0.20 | jab *Hit 1 |  0.01  0.09  0.00 |    8    6    0 |  1.27  4.08 -1.39 | -1.40  3.76 -1.71 |  0.70  0.00  0.45_ | -0.60  0.00 -0.55_ |   -9   -2     | 37 l_hand
  ```

  `body` is how far the body stands from rest (the pelvis offset as solved). A
  foot's middle number is its lowest corner above the floor, `_` standing and `^`
  in the air. `speed` is the fastest hand or foot since the row above, in studs a
  second: 0 is a hold, a jump is a snap. A held pose folds into one row with a
  frame range. With no arguments the table covers the clip in about 40 rows and
  always includes the key poses and Hit frames; `window=[first, last]` reads a
  stretch, `every=1` every frame of it, `frames=[...]` exactly those, and
  `joints=[...]` adds a column per named joint or landmark (a prop, a blade tip).
  `format="json"` is the old object per joint, for scripts.
- **`get_dope_sheet`**: every channel's keys by frame, with ease, offset and
  where each key came from.
- **Pictures** (`look=` on an edit or on `review_motion`, or `render_preview`):
  `keys` is the key poses in side and front view, `motion` the onion skin with
  trails and the speed graph, `strip` an evenly timed filmstrip.

`render_preview(mode="strip")` is the fastest way to see time: evenly timed
columns, so equal neighbours are a hold and a big change is a snap, with a square
per foot that fills while it stands. `mode="loop"` adds the frames either side of
the seam and a three-times-round video. `mode="playback"` writes a multi-view
video for a person. `views` takes side, front, back, top, three_quarter and more
in every mode: the top view shows foot placement and torso turn, which side and
front hide. `compare_clips(sessions)` puts several clips in one image, one row
each, for picking among variations before working on one.

## Axes and signs

Character axes: **+X = the character's right, +Y = up, -Z = forward**.
Positions are studs; `from: "ground"` (the default) measures from the floor under
the character's rest position, in fixed world axes.

| Control | Positive means |
|---|---|
| `turn` | toward the character's right (clockwise from above) |
| `lean` | forward (bow) |
| `tilt` | toward the character's right side |
| `nod` (head) | look down |
| foot `turn` | toes point right |

The `spine` is relative to the pelvis and the head is relative to the chest.
`look_at` and `at` are positions, not angles.

## Body controls

| Control | Fields |
|---|---|
| `pelvis` | `offset: [x,y,z]` moves the body (y < 0 crouches); `turn`, `lean`, `tilt` |
| `spine` | `turn`, `lean`, `tilt` |
| `head` | `look_at: [x,y,z]` (clamped to a natural neck range), or `turn`, `nod`, `tilt` |
| `right_hand`, `left_hand` | `at: [x,y,z]` with `from`: `ground` \| `chest` \| `pelvis` \| `head` \| `shoulder`; or `direction: [x,y,z]` with `reach: 0.05..1` (a fraction of full arm length from the shoulder, in chest axes unless `from` says otherwise). `elbow`: `natural` (default) \| `down` \| `out` \| `back` \| `up` \| `in` \| `forward`. `path` into this pose: `direct` \| `over` \| `under` \| `outside` \| `inside`, or `via: [x,y,z]` (a point the hand passes, from the ground). |
| `right_foot`, `left_foot` | `at: [x,0,z]`, the centre of the flat footprint (y > 0 lifts the foot); `turn`; `heel_up` (0..70 degrees, rolls onto the toe edge of that footprint); `knee`: `forward` \| `out` \| `in` \| `up`; `lift` (studs, the step arc to this spot; 0 slides). Or `planted: true`, or `free: true`. `flat: false` points the foot along the shin, for kicks. |
| `feet` | `"planted"` (both feet) or `"free"` |

**By default each body pose keys the whole body** (`keying: "pose"`). Controls
you leave out hold their previous value: the head stays turned and the spine
stays twisted until a later pose says otherwise. To return to neutral, key it,
e.g. `"spine": {"turn": 0}`. Two identical consecutive poses make a still hold.
With `keying: "channels"` a pose keys only the controls it names, and timing can
be set per control; see **Per-channel control** below.

**Hands.**
- The hand point is the knuckles of a straight wrist (R6: the arm tip).
- Between poses a limb takes its shortest turn, so a straight arm swings like a
  pendulum: from a fist at the hip to a punch it would scoop down past the hip.
  `path` picks the side of the swing (`over` the top, `outside`...) or `via` a
  point. A straight (R6) arm striking (a strike or contact beat, a pose's
  `effector`, or a `Hit` marker) whose shortest swing would dip under the waist
  or pass through the torso goes `over` the top on its own, unless the longer
  arc would land in one frame with that ease (a fist that crawls, then leaps):
  then it keeps the shortest swing and says so (add a pose on the way, more
  frames, or `path` with a gentler ease). `author_poses` lists routes under
  `limb_paths`, and the marker tools list any a `Hit` adds or removes
  (`limb_paths_changed`).
- Elbows and knees only bend about their hinge, and interpolation never bends
  them backward.
- A target that can't be reached is reported as `out_of_reach` or `too_close`
  and is never stretched.
- You may also key the wrist joint explicitly; the knuckle target assumes a
  straight wrist.

**Feet.**
- A placed foot stays planted on later body beats until you move it or set
  `free: true`.
- Planted feet win over pelvis height. If the requested body height (a
  `pelvis.offset`, a `root_offset` or a library pose's own crouch) leaves a
  planted foot short of the floor, the body is lowered just enough. Lowering of
  0.05 studs or more is listed under `needs_attention` as `adjusted`; from 0.01
  studs it appears only in `edit_pose`'s `controls`, as `placed`. Free a foot to
  leave the floor.
- Lowering cannot help a foot placed too far sideways for the straight leg. That
  foot stops where the leg reaches, off the floor, and is reported as
  `out_of_reach`; its spot is kept, so a later pose that brings the body closer
  plants it there.
- Consecutive body beats that share a placement are foot-locked automatically,
  so interpolation cannot slide them. The foot may pivot or roll its heel about
  the planted toe within one lock.
- **Steps are automatic.** Give a placed foot a new `at` on a later pose and it
  steps there: it rolls off its toe, lifts on an arc (higher for longer strides,
  up to 0.45 studs), lands on the new spot and is planted again, while the other
  foot stays planted. Move both feet in one pose and they step one after the
  other, the foot nearer the direction of travel first. `lift` sets the arc
  height; `"lift": 0` slides the foot, for shuffles and pivots. Adjustments under
  0.12 studs slide. A step needs at least three frames. R6 straight legs slide
  to the new spot unless the foot has a `lift` (see the R6 section).
  `author_poses` lists them as `auto_steps`.
- A beat that keys leg joints, moves the root or uses a library pose ends the
  lock there, so a keyed kick or jump stays intact.
- On blocky R15 legs a deep crouch or a long trailing stride would push the shin
  box through the floor; the heel lifts just enough instead, pivoting on the
  toe, at the pose (the solve report says `heel_lifted`) and on every frame in
  between.

`chest` is the midpoint between the shoulders, `pelvis` between the hips, and
`head` the head's centre. A target given `from` a body part follows that part.
Use `from: "ground"` for things in the world, such as an opponent's chin.

## Timing and easing

`ease` shapes the motion *into* a pose.

- `spline` is the default. It flows through poses; two identical consecutive
  poses make a still hold.
- **Strikes:** use `cubic_in` into the contact pose, so speed peaks at contact.
  `cubic_out` arrives softly; critique flags it as weak impact.
- `snap` (`expo_in`) packs the move into the last frame or two. It reads as a
  one-frame smear, so use it deliberately.
- `sine_in_out` and `cubic_in_out` start and end at rest, so speed has no jump
  at either key. A `spline` beat next to a `cubic_out` one can jump from 0 to
  several studs/s in one frame at the boundary; use these for gestures and
  settles that should glide (also: `sine_in`, `sine_out`, `quad_in`, `quad_out`,
  `quart_out`, `expo_out`, `back_in`, `back_out`, `elastic_out`, `linear`).
- **Anticipation:** a load pose 0.07–0.15 s before the strike, moving the other
  way (hips coil back, fist draws in).
- **Contact:** a 0.03–0.05 s `hold`, or `add_hit_pause` with 2 frames for light
  hits and 3–5 for heavy ones. A hold must end at least one frame before the
  next pose's `time`; longer holds are rejected rather than played backward.
- **Power:** turn the pelvis and spine into the strike between the load and the
  hit, so the hips lead and the hand arrives last.
- **Recovery:** return to guard over 0.3–0.5 s with `spline`. Key every control
  that changed, because unmentioned controls hold.

## Per-channel control (keys, offsets, eases, steps)

A **channel** is one body control (`pelvis`, `spine`, `head`, each hand, each
foot) or one explicitly keyed joint. Animators key and time channels separately:
the hips lead, the hand arrives last, the head settles late. Read the timing as
text first: `get_dope_sheet(controls, window)` lists every channel's keys by
frame with beat, ease, offset and source (`authored`, `held` = a pose-keyed beat
that did not name it, `dependent` = legs re-solved over planted feet), plus Hit
frames, hit pauses, stepped spans, the solver's automatic steps and limb routes,
and pinned slopes.

- **Key only some controls.** `author_poses(..., keying="channels")` (or
  `set_keying("channels")`, or a pose's own `"keying": "channels"`, or
  `edit_poses` path `keying`) makes a pose key only the controls it names: a
  breakdown `{"right_hand": {...}}` moves the hand and leaves the torso, head and
  legs on their own curves. In the default pose keying the same breakdown pins
  every unnamed control at its previous value until that frame.
- **Offset a control off the pose's frame.** Inside a control:
  `"offset_frames": -2` (arrives 2 frames before the pose; positive = after),
  e.g. `edit_poses(beats=["cross"], set={"pelvis.offset_frames": -2,
  "spine.offset_frames": -2})` makes the hips lead the cross. The limb a `Hit`
  (or the pose's `effector`) names stays on the Hit frame and cannot take an
  offset; an offset that would reach the channel's neighbouring key is rejected,
  naming it. A pose that holds still keeps holding until its own hold ends.
  `"offset_keeps"` says what arrives off-frame:
  - `"target"` (default): the control reaches its target late or early, in the
    space its `from` names (a hand placed `from: "ground"` still lands on its world
    point; a `look_at` head still looks at its point), so its joint rotation there
    can differ from the pose's;
  - `"pose"`: the same joint pose arrives N frames later or earlier, riding the
    body. The channel's own curve is retimed between its neighbouring poses, its
    follow-through (polish) with it: nothing outside that span and no other
    channel changes, and live polish needs no pinning. Use it to "delay the hand's
    arrival at the pose" or "make the head lead by 3 frames".
- **Ease one control.** `"ease": "cubic_in"` (and `"overshoot"` for
  `back_in`/`back_out`) inside a control shapes only that control's move into the
  key, e.g. `set={"right_hand.ease": "cubic_in"}`; the pose's `ease` covers the
  rest. `constant` holds the previous value and jumps on the key.
- **Step a span (anime timing).** `set_steps([{"from_beat": "reach", "to_beat":
  "return2", "drawings_per_second": 12}])` shows held drawings: 12 per second =
  "on 2s" (5 frames per drawing at 60 fps), 8 = "on 3s". Every pose inside the span
  is a drawing on its own frame (a Hit pose always shows), the end poses stay, and
  nothing drifts inside a drawing (polish included). `channels: ["right_hand"]`
  steps only those controls.
- **Keep the rest of the curve.** A smooth (`spline`) curve's slope at a key
  depends on the keys beside it, so changing one key also bends the curve just past
  its neighbouring keys. `edit_poses(..., keep_neighbours=true)` pins the slopes the
  neighbouring keys have now (like locking handles in a graph editor).
- **Polish and edits.** Polish springs react to the body's motion, so a timing
  edit re-lags the head and arms elsewhere. `set_polish(pin=true)` freezes what
  polish adds now into a layer, so later edits change only what they touch
  (`pin=false` restores the live springs). `set_polish(still=[{"beat": "jab"}])` or
  `{"from_beat", "to_beat", "controls": ["right_hand"]}` or `{"from_frame",
  "to_frame"}` holds the pinned polish still over a span (`hold: "end"` keeps the
  value the span ends on), so a held pose does not drift and an arm can stay
  loaded while the torso turns. The list is the whole set of still spans: each call
  replaces it, and `still=[]` removes them. To hold a whole pose for a longer
  `hold`, still that beat after lengthening it: every frame of the hold then equals
  its first.
- **Automation you can see and turn down.** `list_adjustments()` lists every
  automatic change the solver made to your poses, by id `kind:control@beat`:
  `body_refit` (the body moved so straight legs reach the floor), `stance_pivot`
  (an R6 stance turned with a big torso turn), `stance_spread` / `stance_refit` (R6
  feet slid front to back), `limb_route` (an automatic path), `polish`, and, listed
  but not refusable yet, `auto_step` and `assist`.
  `set_automation(refuse=["stance_pivot:feet@cross"])` turns one down (or a whole
  kind); `literal=true` turns down every refusable kind: what you key is what you
  get, and what is left (a foot that hovers, legs that cross) comes back as a
  report instead of a silent fix.
- **Check an edit.** `compare_motion` against the previous revision lists every
  channel that changed; anything you did not ask for is collateral to fix or
  accept.

Every recipe below runs in the test suite: a jab-cross for R15 and R6, an idle
loop, a front kick, a jump and landing, and a slip with a step. They show how the
controls are written. Their stances and beat times belong to those moves; a new
move that borrows them looks like them.

## Recipe: R15 orthodox guard, jab, cross (tested on `r15_native`)

```json
{"name": "jab_cross", "intent": "combat", "poses": [
 {"id": "guard", "time": 0, "body": {"pelvis": {"offset": [0, -0.22, 0], "turn": 30}, "spine": {"turn": 0, "lean": 0}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.3, -1.05], "from": "chest", "elbow": "down"}, "left_foot": {"at": [-0.45, 0, -0.6], "turn": 15}, "right_foot": {"at": [0.6, 0, 0.45], "turn": 45, "heel_up": 20}}},
 {"id": "jab_load", "time": 0.14, "body": {"pelvis": {"offset": [0, -0.26, 0.05], "turn": 36}, "spine": {"turn": 4, "lean": 0}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.3, -1.05], "from": "chest", "elbow": "down"}}},
 {"id": "jab", "time": 0.22, "ease": "cubic_in", "hold": 0.03, "body": {"pelvis": {"offset": [0, -0.25, -0.12], "turn": 22}, "spine": {"turn": -12, "lean": 6}, "head": {"look_at": [0, 4.35, -2.6]}, "left_hand": {"at": [-0.05, 4.3, -2.05], "elbow": "down"}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}}},
 {"id": "cross_load", "time": 0.36, "body": {"pelvis": {"offset": [0, -0.28, 0.02], "turn": 34}, "spine": {"turn": 8, "lean": 0}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.3, -1.05], "from": "chest", "elbow": "down"}}},
 {"id": "cross", "time": 0.46, "ease": "cubic_in", "hold": 0.03, "body": {"pelvis": {"offset": [0, -0.3, -0.25], "turn": -15}, "spine": {"turn": -20, "lean": 10}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.05, 4.3, -2.3], "elbow": "down"}, "left_hand": {"at": [-0.4, 0.25, -0.7], "from": "chest", "elbow": "down"}, "right_foot": {"planted": true, "turn": 65, "heel_up": 40}}},
 {"id": "recover", "time": 0.85, "body": {"pelvis": {"offset": [0, -0.22, 0], "turn": 30}, "spine": {"turn": 0, "lean": 0}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.3, -1.05], "from": "chest", "elbow": "down"}, "right_foot": {"planted": true, "turn": 45, "heel_up": 20}}}
]}
```

Then `add_markers([{"at_beat":"jab","name":"Hit","value":"1"},{"at_beat":"cross","name":"Hit","value":"2"}])`,
`add_hit_pause("cross", 2)` and `set_polish(overlap=0.45, breathing=0.3)`.

## Recipe: R6 jab and cross (tested on `r6_classic`)

R6 limbs are rigid boxes, so aim the arms with `direction` and don't place hand
points. `direction` aims the arm block itself (the fist sits at its end, off the
shoulder's pivot line). The shoulder pivot is on the block's inner face, so a guard
angled much more than ~15 degrees inward sinks the arm into the chest.

```json
{"name": "r6_jab_cross", "intent": "combat", "poses": [
 {"id": "guard", "time": 0, "body": {"pelvis": {"turn": 20}, "spine": {"lean": 0}, "head": {"look_at": [0, 4.4, -3]}, "right_hand": {"direction": [-0.32, 0.45, -1]}, "left_hand": {"direction": [0.25, 0.55, -1]}, "left_foot": {"at": [-0.6, 0, -0.55]}, "right_foot": {"at": [0.7, 0, 0.45], "turn": 20}}},
 {"id": "jab_load", "time": 0.12, "body": {"pelvis": {"turn": 26}, "spine": {"lean": 0}, "head": {"look_at": [0, 4.4, -3]}, "right_hand": {"direction": [-0.32, 0.45, -1]}, "left_hand": {"direction": [0.32, 0.4, -1]}}},
 {"id": "jab", "time": 0.2, "ease": "cubic_in", "hold": 0.03, "body": {"pelvis": {"turn": 8}, "spine": {"lean": 6}, "head": {"look_at": [0, 4.4, -3]}, "right_hand": {"direction": [-0.32, 0.45, -1]}, "left_hand": {"direction": [0.05, 0.12, -1], "from": "ground"}}},
 {"id": "cross_load", "time": 0.34, "body": {"pelvis": {"turn": 28}, "spine": {"lean": 0}, "head": {"look_at": [0, 4.4, -3]}, "right_hand": {"direction": [-0.32, 0.45, -1]}, "left_hand": {"direction": [0.25, 0.55, -1]}}},
 {"id": "cross", "time": 0.44, "ease": "cubic_in", "hold": 0.03, "body": {"pelvis": {"turn": -18}, "spine": {"lean": 8}, "head": {"look_at": [0, 4.4, -3]}, "right_hand": {"direction": [-0.05, 0.12, -1], "from": "ground"}, "left_hand": {"direction": [0.32, 0.45, -1]}}},
 {"id": "recover", "time": 0.8, "body": {"pelvis": {"turn": 20}, "spine": {"lean": 0}, "head": {"look_at": [0, 4.4, -3]}, "right_hand": {"direction": [-0.32, 0.45, -1]}, "left_hand": {"direction": [0.25, 0.55, -1]}}}
]}
```

## R6: straight limbs

R6 has one straight part per limb and one torso, so bends are faked by angle and
stance. Results list what R6 cannot show and what stands in for it under
`r6_translations` (an `elbow`, a hand placed closer than the arm's length, a
`heel_up` or `knee`, a spine separate from the pelvis), with a substitute.

- **Poses.** The `r6_*` library poses are written for straight limbs: stances
  (`r6_idle`, `r6_fight_stance`, `r6_guard`, `r6_block_high`, `r6_lunge_l`),
  punches (`r6_jab_*`, `r6_cross_*`, `r6_hook_*`, `r6_uppercut_*`, all `_l`/`_r`),
  `r6_hip_chamber_r`, kicks, smashes, air poses, `r6_flinch`, `r6_dodge_l`. An
  R15 library pose on R6 fails and names the R6 pose that stands in for it.
  `compose_move` on R6 builds from these poses (sword strikes are still adapted
  from R15, and it says so).
- **Punches.** Aim the striking arm with `direction` `from: "ground"`, so the
  torso's turn into the punch doesn't cross the arm over; turn the pelvis 30-45
  degrees into it. A fist chambered at the hip reads the same from every angle; a
  straight arm drawn back level behind reads as a T-pose from the side.
- **Going low.** Straight legs can't bend: a lower `pelvis.offset` over planted
  feet spreads the stance front to back (the lead foot ahead) until the body
  reaches the height, up to a 50 degree lunge, and says where it stopped short.
  Asking for the body higher draws the feet back under it. The legs rest on their
  blocks' lowest corners, so a staggered stance stands a little taller than a
  square one.
- **Turning.** The hips are the torso. Planted legs turn against a torso turn
  and stay on their spots, the body sliding up to about 0.3 studs to keep them
  there; past that, or where the shins would cross, the stance pivots with the
  turn (reported as `pivot`) and pivots back when the turn returns. Going low
  under a torso turned across the stance, the split turns part of the way toward
  the hips (the least turn that gets as low), each foot spreading from its own
  hip, never into an X; rising, the feet draw in along the line they stand on. A
  foot given the same leg `direction` as the pose before stays planted too.
- **Tilting.** A pelvis `tilt` puts the hips at different heights. A small one
  keeps the planted feet where they stand: the low foot rests a hair into the
  floor and the high one hovers (`hover`; over 0.1 studs it asks for attention).
  Past about 0.2 studs of hover the stance is refit front to back, and a
  warning says how far the feet slid.
- **Between poses** the torso's turn, lean and tilt move apart (blended as one
  rotation, a torso turning while it leans would roll its hips on the way).
  Planted feet are held on their spots frame by frame, and with both planted the
  body settles to the height where both reach; a planted foot that still floats
  more than 0.15 studs warns. Stance changes and kick take-offs slide the foot
  along the floor (declared slides, not skating) on an even ease over the whole
  span, whatever the body's snap: a spread or a draw-in slides each foot
  straight, and a pivot swings both feet round their midpoint together, in step
  with the torso's turn. Where a sliding block would dip into the floor the leg
  reaches a little further along the slide (never past its spot). Where a
  straight leg would still dip (a foot passing under the hip) the body rises
  just enough, listed in `auto_steps` as a `pelvis` rise; a rise over 0.25 studs
  also warns, so give an in-between pose if the body should stay low. Feet held
  by `lock_feet` are never refit; where straight shins still press into each
  other more than 0.1 studs the review names it.
- **Steps.** A foot moved to a new `at` slides there unless it has a `lift`.
  With one, the straight leg swings the foot up its arc: once the foot is past
  the hip along the step (a front foot reaching further forward, a back foot
  further back, a foot stepping out) it reaches a little ahead and rises, never
  past its spot, then sets down on it. The planted leg holds the body's height,
  so a step under the hip, or in toward the other leg, cannot lift: it slides,
  and a warning says so. A step that lifts less than asked gives `lifted` (what
  it got) and a note in `auto_steps`.
- **Arms only point**: a hand lands exactly where asked only at the arm's length
  from the shoulder. `query_reach(hand, target, beat)` says whether it can and
  what would fix it; `render_preview(reach_envelope=["right_hand"])` draws the
  reach. Opt-in assists: `right_hand.assist: true` turns or leans the torso
  within limits (never past 85 degrees from upright) before moving the body
  (`"rotate"` only turns it). Straight legs on the floor carry the body: it
  goes only where they can hold it, so even a turn may set it back over the
  planted feet. Carried feet may spread front to back for a
  lower reach, placed or locked feet keep their spots, and what is still out of
  reach comes back as `unreachable` with the reason, instead of a body folded
  into the floor. `head.distribute: true` gives the torso the turn the neck cannot make;
  `hold_gaze` keeps the head on a point every frame while the body moves.
- **Barrages:** `add_barrage(start, count, gaps=[first, last], lead, heights,
  turn)` adds alternating punches whose gaps shrink (a rush that builds), at
  varied heights, the torso counter-turning a little more each time, a `Hit` on
  every punch, the span tagged `barrage` (no combo cadence asked of it) and a
  finisher with a hit-stop.
- **Your avatar in renders:** `set_appearance(body_colors, shirt=<png>,
  pants=<png>, face=<png>)` dresses Blender renders (`contact_sheet`, `gif`,
  `mp4`) in classic 585 x 559 clothing templates. A rig from
  `create_session_from_studio` brings its body colours and the asset ids it
  wears.
- A `self_collision` craft note carries a fix (the smallest limb rotation that
  clears the other part); `repair_animation` applies it as a pose layer.
- Free a foot (`"free": true`) to jump.

## Recipe: R15 relaxed idle loop (tested on `r15_native`)

A living hold: the weight drifts onto the right foot and back, the head
wanders, and the loop ends on a copy of the first pose.

```json
{"name": "idle_loop", "intent": "idle", "loop": true, "poses": [
 {"id": "rest", "time": 0, "body": {"pelvis": {"offset": [0, -0.08, 0], "tilt": 0}, "spine": {"lean": 3, "tilt": 0}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.2, -1, -0.12]}, "left_hand": {"direction": [-0.2, -1, -0.12]}, "left_foot": {"at": [-0.5, 0, -0.05], "turn": -8}, "right_foot": {"at": [0.5, 0, 0.05], "turn": 8}}},
 {"id": "shift", "time": 1.3, "body": {"pelvis": {"offset": [0.07, -0.1, 0], "tilt": -2}, "spine": {"lean": 2, "tilt": 2}, "head": {"look_at": [0.4, 4.5, -4]}, "right_hand": {"direction": [0.22, -1, -0.08]}, "left_hand": {"direction": [-0.18, -1, -0.15]}}},
 {"id": "rest_again", "time": 2.6, "body": {"pelvis": {"offset": [0, -0.08, 0], "tilt": 0}, "spine": {"lean": 3, "tilt": 0}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.2, -1, -0.12]}, "left_hand": {"direction": [-0.2, -1, -0.12]}}}
]}
```

Then `set_polish(breathing=0.5, overlap=0.3)`.

## Recipe: R15 front kick (tested on `r15_native`)

Chamber the knee, snap the foot out with the hips turning in and the torso
leaning back, rechamber, and set the foot down where it started.

```json
{"name": "front_kick", "intent": "combat", "poses": [
 {"id": "guard", "time": 0, "body": {"pelvis": {"offset": [0, -0.2, 0], "turn": 20, "lean": 0}, "spine": {"turn": 0, "lean": 0}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "left_foot": {"at": [-0.45, 0, -0.3], "turn": 10}, "right_foot": {"at": [0.45, 0, 0.35], "turn": 30, "heel_up": 25}}},
 {"id": "chamber", "time": 0.24, "body": {"pelvis": {"offset": [0, -0.12, 0.08], "turn": 12, "lean": -12}, "spine": {"turn": 4, "lean": 4}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "right_foot": {"at": [0.4, 1.25, -0.55], "knee": "up"}}},
 {"id": "kick", "time": 0.36, "ease": "cubic_in", "hold": 0.05, "body": {"pelvis": {"offset": [0, -0.1, 0.12], "turn": 0, "lean": -16}, "spine": {"turn": -10, "lean": 6}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "right_foot": {"at": [0.3, 2.6, -1.9], "flat": false}}},
 {"id": "rechamber", "time": 0.57, "body": {"pelvis": {"offset": [0, -0.12, 0.08], "turn": 12, "lean": -12}, "spine": {"turn": 4, "lean": 4}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "right_foot": {"at": [0.4, 1.25, -0.55], "knee": "up"}}},
 {"id": "recover", "time": 0.9, "hold": 0.25, "body": {"pelvis": {"offset": [0, -0.2, 0], "turn": 20, "lean": 0}, "spine": {"turn": 0, "lean": 0}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "right_foot": {"at": [0.45, 0, 0.35], "turn": 30, "heel_up": 25}}}
]}
```

Then `add_markers([{"at_beat":"kick","name":"Hit","value":"1"}])` and
`set_polish(overlap=0.4, breathing=0.3)`.

## Recipe: R15 jump and landing (tested on `r15_native`)

Load with the arms back, extend onto the toes, tuck in the air (feet placed
`from: "pelvis"` so they ride with the body), touch down on straight legs with
`cubic_in`, then absorb with `cubic_out`.

```json
{"name": "jump_land", "intent": "general", "poses": [
 {"id": "stand", "time": 0, "body": {"pelvis": {"offset": [0, -0.1, 0]}, "spine": {"lean": 2}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.2, -1, -0.12]}, "left_hand": {"direction": [-0.2, -1, -0.12]}, "left_foot": {"at": [-0.45, 0, 0]}, "right_foot": {"at": [0.45, 0, 0]}}},
 {"id": "load", "time": 0.32, "body": {"pelvis": {"offset": [0, -0.7, 0.15]}, "spine": {"lean": 22}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.25, -0.7, 0.7]}, "left_hand": {"direction": [-0.3, -0.75, 0.6]}}},
 {"id": "takeoff", "time": 0.46, "ease": "cubic_in", "body": {"pelvis": {"offset": [0, 0.1, -0.05]}, "spine": {"lean": -4}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.2, 0.6, -1]}, "left_hand": {"direction": [-0.25, 0.5, -1]}, "right_foot": {"planted": true, "heel_up": 45}, "left_foot": {"planted": true, "heel_up": 45}}},
 {"id": "air", "time": 0.66, "ease": "cubic_out", "body": {"pelvis": {"offset": [0, 1.0, -0.1]}, "spine": {"lean": 8}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.35, 0.3, -1]}, "left_hand": {"direction": [-0.4, 0.15, -1]}, "right_foot": {"at": [0.45, -1.55, 0.25], "from": "pelvis", "knee": "forward"}, "left_foot": {"at": [-0.45, -1.5, 0.2], "from": "pelvis", "knee": "forward"}}},
 {"id": "touch", "time": 0.84, "ease": "cubic_in", "body": {"pelvis": {"offset": [0, -0.12, -0.05]}, "spine": {"lean": 10}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.35, -0.1, -1]}, "left_hand": {"direction": [-0.4, -0.2, -1]}, "right_foot": {"at": [0.5, 0, -0.1], "heel_up": 20}, "left_foot": {"at": [-0.5, 0, -0.1], "heel_up": 20}}},
 {"id": "absorb", "time": 0.98, "ease": "cubic_out", "body": {"pelvis": {"offset": [0, -0.6, 0.05]}, "spine": {"lean": 20}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.35, -0.5, -1]}, "left_hand": {"direction": [-0.4, -0.55, -0.9]}, "right_foot": {"planted": true, "heel_up": 0}, "left_foot": {"planted": true, "heel_up": 0}}},
 {"id": "settle", "time": 1.45, "hold": 0.2, "body": {"pelvis": {"offset": [0, -0.12, -0.05]}, "spine": {"lean": 3}, "head": {"look_at": [0, 4.5, -4]}, "right_hand": {"direction": [0.2, -1, -0.12]}, "left_hand": {"direction": [-0.2, -1, -0.12]}}}
]}
```

Then `set_polish(overlap=0.45, breathing=0.3)`.

## Recipe: R15 slip and step (tested on `r15_native`)

Slip outside a jab: the lead foot steps out (an automatic step), the body
drops and tilts under the punch line, then steps back to guard.

```json
{"name": "slip_dodge", "intent": "combat", "poses": [
 {"id": "guard", "time": 0, "body": {"pelvis": {"offset": [0, -0.22, 0], "turn": 25, "tilt": 0}, "spine": {"turn": 0, "lean": 0, "tilt": 0}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "left_foot": {"at": [-0.45, 0, -0.6], "turn": 15}, "right_foot": {"at": [0.6, 0, 0.45], "turn": 45}}},
 {"id": "slip", "time": 0.28, "ease": "cubic_out", "body": {"pelvis": {"offset": [-0.55, -0.42, 0], "turn": 18, "tilt": -6}, "spine": {"turn": -10, "lean": 10, "tilt": -14}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "left_foot": {"at": [-1.15, 0, -0.5], "turn": 15}}},
 {"id": "hold_slip", "time": 0.5, "body": {"pelvis": {"offset": [-0.58, -0.44, 0], "turn": 17, "tilt": -6}, "spine": {"turn": -12, "lean": 10, "tilt": -15}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}}},
 {"id": "recover", "time": 0.85, "hold": 0.25, "body": {"pelvis": {"offset": [0, -0.22, 0], "turn": 25, "tilt": 0}, "spine": {"turn": 0, "lean": 0, "tilt": 0}, "head": {"look_at": [0, 4.35, -2.6]}, "right_hand": {"at": [0.45, 0.2, -0.75], "from": "chest", "elbow": "down"}, "left_hand": {"at": [-0.3, 0.2, -1.05], "from": "chest", "elbow": "down"}, "left_foot": {"at": [-0.45, 0, -0.6], "turn": 15}}}
]}
```

Then `set_polish(overlap=0.4, breathing=0.3)`.

## Other moves

- **Crouch or landing absorb (R15):** `pelvis.offset` y -0.6..-0.9 with
  `"feet": "planted"`. The knees bend on their own; add `spine.lean` 10–20.
  In the deepest crouches the heels lift a little so the shins clear the floor.
- **Walk or shuffle:** move one foot's `at` per pose, 0.3–0.5 s apart, and move
  `pelvis.offset` over the new support foot; each move becomes a lifted step.
- **Look around:** `head.look_at` at points in the world; add `spine.turn`
  toward the target for turns past about 60°.

## Reading the review

`render_preview` returns two images (`look="keys"` and `look="motion"` return
them one at a time).

1. **Key poses**, side and front (`views` adds `back`, `left`, `top`,
   `three_quarter`, `three_quarter_left`, and `low_side`: low, 50 degrees off the
   front, where straight arms can read as a T-pose). Each panel is labelled with frame, time, beat,
   Hit markers and hit-stop. Orange is the character's right, blue the left;
   floor ticks are 1 stud apart. Check silhouettes, the line of action, hand and
   foot placement, and that feet sit on the floor.
   For long clips, `render_preview(window=[start_s, end_s])` reviews one section.
2. **Motion summary.**
   - **Onion skin:** ghosted key poses with hand, foot, head and pelvis trails.
     Each dot is one frame: dense dots are slow and sparse dots are fast. Look
     for arcs rather than zig-zags.
   - **Speed graph:** flat means a hold, a spike means a snap or pop, a ramp
     means an ease; red bands are hit-stops.

`critique_motion`, and the review lines made from it, hold two kinds of evidence.

- `mechanical_status`: data validity, contacts, ground and export rules. Fails
  block export. With combat intent or `Hit` markers (on R6 too) it adds combat
  checks: weightless strikes, muddy silhouettes, robotic cadence, and
  `strike_path` (a punch whose hand swings below the waist or through the torso
  on its way in). A `Hit` on a pose without an effector counts the hand or foot
  driving furthest into it (forward, up, or out to its own side; not the fist
  pulling back) as the strike, which also routes that limb as a strike. That
  guess is reported as inferred (`add_markers` lists `hits`); name the limb with
  the pose's `effector` (`author_poses`, `edit_pose`, or on the marker in
  `add_markers`), and marker alignment never auto-moves a cue for a guessed limb.
- `craft`: notes on anticipation, spacing, ease, holds, overlap, arcs,
  twinning, balance, weight (legs that keep one stance while the body fights:
  stilts), contact, power, impact, self-collision (a hand, forearm or foot
  passing through the torso, head or other leg) and readability: each held pose
  seen from eight angles, and through the game's shot camera with a scene
  context, for a T-pose, a salute or mirror-image arms. Each note has frames, why
  it matters and an edit. They are advisory; a deliberate style can break any of
  them.

Neither replaces looking at playback on the real model.

## Into a game

`export_game_pack(name, sessions)` builds one model file: the KeyframeSequences,
a Manifest with each clip's length, loop, priority, markers, hit time, strike
(the arm that lands the hit, where its end is and which way it travels, in root
space) and travel speed, and the `AnimPack` runtime (`animmcp://docs/cue-runtime`
covers markers and cues):

```lua
local Pack = require(ReplicatedStorage.M1Pack.AnimPack)
local anims = Pack.load(character)
anims:play("M1_1_Jab")
task.delay(Pack.info.M1_1_Jab.hit, land)             -- or anims:onMarker("M1_1_Jab", "Hit", land)
anims:locomotion({ idle = "Idle", walk = "Walk", run = "Run" })
```

Clips play in Studio at once. A published game needs each clip uploaded as an
Animation asset and its id put in `Manifest.assetIds`. The known route is by hand:
in Studio, right-click a KeyframeSequence under `M1Pack.Sequences` and Save to
Roblox. `scripts/publish_pack.py` is written to do it in one go through the
Roblox Bridge's Open Cloud key, using `animations/<clip>.rbxm`, but it has not
been run against Roblox: the Assets usage guide lists Animation uploads and the
API reference does not. Uploading is the user's decision either way.

## Same intent, another rig

Body controls describe intent, so the same plan re-solves on another rig.
`get_plan`, change `rig`, then `set_plan` in a session for that rig. Adjust what
the new rig can't do: R6 arms use `direction`, and R6 bodies get low by
splitting the stance rather than crouching. An
R6 stance is wide for straight R15 legs, so R15 lowers the body to keep the
feet planted; give the pelvis a small `offset` (y -0.1 to -0.2) for soft knees.
`retarget_animation` is still the tool for baked or imported motion.

## When to use other tools

- `joints` / `joint_quaternions`: fingers, props, tails, custom rigs, or exact
  angles.
- `lock_feet`, `set_object_constraints`: explicit plants, grips and aims over
  spans.
- `assemble_sequence`: long choreography from several clips.
- `submit_blender_job`: anything in Blender beyond character rigs.
- More detail: `animmcp://docs/motion-authoring`, `animmcp://docs/scene-workbench`.
- Performances (a generated, captured or downloaded clip put on the rig, grounded
  legs, loops made from a walk or an idle): `guide("performances")`. Played in a
  game, a set of retargeted performances on R6 was rejected in favour of
  hand-posed clips (2026-11-22). Rigid limbs read best in poses made for them:
  upright, legs under the body, one clear line per pose.
