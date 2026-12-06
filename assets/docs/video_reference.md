# Video reference to key poses

`import_video_reference(source)` drafts R6 key poses from a reference clip in a new session:

1. **Landmarks.** 3D landmarks per frame: from a pose estimator run on the video, or from a landmark
   track you pass (`animmcp-landmarks/1`, below). No estimator is bundled; until one is installed, pass
   a track. `start` and `end` (seconds) trim the clip.
2. **Clean-up.** A point the estimator loses (null, or visibility under 0.3) for up to 0.15 s is bridged
   by a straight line between the frames that see it; the result lists what was bridged (`bridged`).
   `camera_pitch` (degrees the camera looks down) levels the view first. A track whose +Y points down,
   or that is mirrored or has its left and right swapped (the face then sits behind the torso its
   sides make), is refused, since every measure here would agree with the wrong pose. Units are
   checked by leg length, measured along the bones when the legs never straighten (a held squat or
   seiza is not taken for centimetres). A track that holds its hips still (within 3 cm of where they
   mostly are: hip-centred, as MediaPipe's world landmarks are, relative to a pelvis root, or jittery)
   has its travel rebuilt from the foot it stands on, and is noted (a jump's height cannot be told).
   A track below 1 fps, or a span over 600 s, is refused.
3. **Key poses.** Keys go where the motion holds or turns. Pass `keys` (video frame numbers) to choose
   them yourself.
   - Motion is measured on a copy smoothed with a centred Gaussian (`smoothing`: its sigma, in
     seconds), which adds no lag. The travel of the hips across the floor is left out, so drifting or
     walking cannot hide a pose's extreme; a jump's rise and fall counts.
   - The clip's own jitter is measured (`jitter_mm`), and stillness is judged against what that jitter
     alone produces, never below an absolute floor.
   - A **hold** is keyed where the pose arrives, read off the raw frames, and holds until it leaves
     (`hold`, `hold_until`). A stop shorter than 0.1 s is a turn.
   - A **turn** is a dip in speed at least `prominence` below the lower of its neighbouring peaks and
     deeper than the jitter makes. It is placed where the raw motion changes direction most sharply,
     or else where it is slowest; a lightly smoothed copy finds brief turns too, such as a head that
     stops leading just as the body starts.
   - Keys stay at least `min_gap` seconds apart, and as far from where a hold ends. The first frame is a
     key; a hold arriving within `min_gap` of it folds into it only when frame 0 already shows that
     pose. The last frame is a key unless a hold lasts to it: the hold then ends the clip, so no raw last
     frame pops after it. A still clip is one key holding to the end.
   - A hold ends at least one frame of the draft's own rate (`fps`) before the next key, and a key
     within one such frame of the key before is skipped (`notes`), so a fast track drafts at a slower
     rate.
   - `key_times` lists every key and every hold's end: the frames to compare with keys marked by eye.
4. **Body controls.** Each key's raw landmarks (averaged over the hold, for a hold) become body
   controls on the R6 rig, relative to the subject's facing at the first key that shows the torso (that
   facing becomes forward, -Z), scaled from metres by leg length:
   - `pelvis`: `turn`, `lean` and `tilt` of the torso, read from the hips and shoulders (R6 has one
     Torso); an `offset` that puts the hips where the video's are across the floor, at the height the
     rigid legs give: the lowest corner of an R6 leg rests on the floor, or as far above it as the
     video's lowest foot when both feet are in the air;
   - arms: `direction`, from the shoulder to the wrist, in the torso's frame, chosen so the part's
     length axis lies along the video's limb (R6 pivots sit off the limbs' centre lines, so the solver's
     pivot-to-tip line would miss it by 14 to 18 deg);
   - feet: `at`, the tip of the R6 leg aimed the same way from the hip to the ankle: a target in place,
     so editing the pelvis later leaves the foot where it stands;
   - `head`: `turn` and `nod`, from the eyes against the ears, read off the smoothed copy (the head's
     points sit a few centimetres apart, so jitter turns it most).
5. **What the estimator did not see.** A key whose frame does not show the torso (both hips and
   shoulders) takes the nearest frame within 2 that does (`landmarks_from`), or is skipped (`notes`).
   A limb missing at a key comes from the nearest frame within 2 that shows it (`borrowed`), or is left
   out (`unseen`) and keeps its pose from the key before.
6. **Planted feet.** Rigid legs are not held between keys by themselves, so each foot the video sets
   down is planted (`plant_feet_world` in the clip's own space): from the key that places it, through
   the keys where the video's foot stays within 0.15 studs of that spot, until the video's foot leaves
   it (a take-off between keys) or the next key. The leg's bottom centre stays over the spot and the
   Torso height puts its lowest corner on the floor; after the plant the leg blends back to the draft.
   A planted leg that would lean more than 15 deg from the video's at a key steps there instead (R6
   hips are wider and turn with the whole Torso), so the legs stay within the brief's 25 deg. A foot
   the video lifts that its rigid leg (aimed through the bent knee) would push into the floor swings up
   by the least angle that clears it, 10 deg at most; past that it dips, and the key's `notes` say by
   how much. The plants keep the other leg as drafted (it follows the video), and report where it
   dips under the floor (`warnings`). `plants` reports each plant's slide, twist, vertical error,
   status and warnings; two rigid legs cannot always both touch while the body turns over them, and a
   plant says so when one stands more than 0.1 studs off the floor.
7. **The draft.** The keys go into a plan (as `author_poses` makes one), named by video frame
   (`key_34` is video frame 34, whatever the trim) and timed from the first. The result reports, for
   every key, how far each R6 limb and the head lie, after the solve, from the landmarks of the key's
   own frame as the estimator gave them (so a hold's averaging and a planted leg's lean show), and how
   each foot stands there (`feet`: placed or planted). The sheet sets
   each key beside its R6 pose twice: from where the video's camera stood (the video frame, or a stick
   figure of the landmarks), and from the subject's right at the first key (the same side for every
   key, so after a turn it is a three-quarter view).
8. **Video frames.** With a video, the sheet's frames are matched by time. When the track's fps and the
   video's differ, or a key's frame is past the video's end, `notes` says so.

Then `solve_animation`, `render_preview`, `critique_motion`, and refine with `edit_poses`.

## Landmark tracks: `animmcp-landmarks/1`

```json
{
  "format": "animmcp-landmarks/1",
  "fps": 30,
  "joints": ["left_shoulder", "right_shoulder", "left_wrist", "..."],
  "frames": [[[x, y, z, visibility], null, "..."], "..."],
  "source": {"video": "throw.mp4", "estimator": "..."},
  "size": [1920, 1080]
}
```

- **Units and axes.** Metres; right-handed, +Y up, the camera on +Z looking toward -Z (the way a Roblox
  camera looks along -Z). Names are the subject's own left and right. `fps` is above 0 and at most
  1000. The file may start with a UTF-8 byte order mark.
- **Points.** Each frame lists one point per joint, in `joints` order. A point is null when it wasn't
  seen; a point with visibility under 0.3 counts as missing.
- **Joints.** Required: `left_shoulder`, `right_shoulder`, `left_wrist`, `right_wrist`, `left_hip`,
  `right_hip`, `left_ankle`, `right_ankle`. Used when present: `nose`, `left_eye`/`right_eye`,
  `left_ear`/`right_ear` (the head), `left_elbow`/`right_elbow`, `left_knee`/`right_knee`,
  `left_heel`/`right_heel`, `left_foot_index`/`right_foot_index` (the floor and leg length).
- **Video.** `source.video`, when it names a file that exists (as given, or beside the track), puts the
  video's frames on the sheet.

## Limits

- R6 limbs are rigid. A bent elbow or knee becomes a straight limb along its end points.
- A deep crouch stands higher than the video's: rigid legs cannot bend, and the key's `notes` say by
  how much.
- A foot is planted only while the video's stays put. A free leg is the draft's, interpolated between
  keys, so a rigid leg can dip under the floor there (up to 0.22 studs on a front kick's chamber, 0.44
  on a sidestep whose lifted leg is bent past what 10 deg can clear); the plants' `warnings` and
  critique_motion's ground checks show where.
- A track mirrored or swapped that shows no face, toes or bent knee (COCO-17 points standing straight)
  cannot be told from a correct one. A track upside down throughout with the arms past the head reads
  as a handstand.
- Two planted rigid legs cannot always both touch while the body turns over them: one can stand up to
  about 0.1 studs off the floor (the plant's status fails past 0.1).
- Without `camera_pitch`, a camera looking down makes the whole body read as leaning toward it.
- Depth comes from the estimator, so a turn toward or away from the camera is only as good as its depth
  estimate. On synthetic tracks with 3 cm of depth jitter, slow settles were keyed 3 frames early and a
  head turning 6 cm ahead of the body was lost in the jitter.
