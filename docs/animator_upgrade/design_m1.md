# Milestone 1 design: per-channel control

Written 2026-10-24 after the edit-precision suite was frozen. Each decision says what it is, what it rests on, and
what was rejected. "Fixed" items come from the brief; the rest are this session's calls.

## What the baseline shows (evidence this design answers)

- **Diagnosis 1 (confirmed, `probes/verify_sparse.py`):** a body pose keys every joint; a breakdown that names one hand
  pins the torso at its old value until that frame (23 deg torso error, 16 deg legs, both engines).
- **Edit-suite baseline (in progress, `benchmark/baseline/edits/log.md`):** the editors that passed did it with
  workarounds the tool doesn't model: override pose layers of hand-copied joint rotations keyed in seconds ("If the
  beats are edited later, the layer won't update", E01, E04, E09), or extra beats with raw quaternions (E02). The ones
  that made the asked change exactly still failed on collateral the tool added on its own: polish follow-through re-lagging
  the head and arms after a timing edit (E05, E08, E11), spline tangents moving a channel before its previous key (E06),
  the R6 stance pivot sliding the feet (E02).
- **Benchmark animators:** "a body pose keys the whole body, which would have re-timed the torso and the other arm"
  (E04's editor); the T4 animator read back the solver's body position and keyed it on every later beat to stop the
  stance re-solving; the S1 animator solved the sword arm outside the tool.

## 1. Channels and keys (fixed: channel = a body control or an explicitly keyed joint)

Channels: `pelvis`, `spine`, `head`, `right_hand`, `left_hand`, `right_foot`, `left_foot`, and every joint keyed
through `joints` / `joint_quaternions`. A channel's keys are the beats that name it (+ its offset).

**Driven joints.** Each control drives a fixed set of joints: hands -> the arm chain (shoulder to wrist), feet -> the
leg chain, head -> neck and head, pelvis -> the pelvis joint and the root position, spine -> the spine joints. On R6,
`pelvis` and `spine` both drive the one `Torso` joint (their rotations compose, as today).

## 2. Sparse keys: `keying: "channels"` (proposed name, decided)

- `Plan.keying` = `"pose"` (default; today's behaviour, every body beat keys every joint) or `"channels"`.
  `Beat.keying` overrides it per beat. Existing plans have no field, so they compile exactly as before (fixed:
  bit-identical bakes).
- A channels-keyed beat writes keys **only for the joints its named controls drive**. Unnamed channels keep
  interpolating through it on their own curves.
- **How a named control is solved at a sparse key:** the body there is not the previous pose (that is what pins
  today's breakdown) but the pose the clip actually has at that frame. The compiler first builds every joint's curve
  without the sparse key's joints, samples the base pose and root at the key's frame, solves the named controls on it
  (`solve_body` with only those controls), and keeps the solved rotations of their driven joints. A hand placed
  `from: "ground"` therefore lands on its target given the torso's interpolated pose; one placed `from: "chest"` rides
  the chest.
- **Dependents.** A key on `pelvis` (or `spine`) with planted feet must re-solve the legs at that frame or the feet
  would leave their spots; those leg keys are added and labelled `source: dependent` in the dope sheet. Nothing else is
  re-keyed.
- **Holds.** A channel that a channels-keyed beat names twice in a row with the same value holds (as today).
- **Rejected:** filling unnamed controls in control space by interpolating their neighbours and re-solving the whole
  body there (the brief's proposed approach). It keys every joint at the sparse frame, and an eased or splined joint
  curve split at an interpolated value does not reproduce the original curve (a `cubic_in_out` segment split in two
  gets a stop in the middle). Not keying the unnamed joints at all reproduces them exactly by construction, which is
  what the required test asks (0.5 deg / 0.01 studs).

## 3. Channel offsets: `offset_frames` (proposed name, decided)

- Inside a body control: `"right_hand": {"direction": [...], "offset_frames": 2}`: this control arrives 2 frames after
  the beat (negative = before). Integer frames at the plan's fps, on the source clock before hit pauses (fixed).
- Compiled as a sparse key of that control at the shifted time; the beat's own key leaves that control out.
- **Hit limb (fixed):** an offset on the control a `Hit` names (the beat's effector) is rejected: "the Hit limb stays on
  the Hit frame".
- **Neighbour crossing (fixed):** an offset that would put the key at or past the same channel's previous or next key
  is rejected atomically, naming the channel, the beat and the neighbour.
- **Hit pauses (fixed):** a shifted key's time maps through hit-pause insertion like a beat time; every channel is frozen
  through a pause window (channels mid-move get hold keys at both ends of the window).
- **Retime / resample (fixed):** `retime_animation` scales offsets like beat times (rounded to whole frames);
  resampling converts them to the new fps with rounding.
- **Loop seam:** a key shifted past the clip end in a loop wraps to the start (and before 0 wraps to the end); the
  first/last frame identity check stays.

## 4. Per-channel easing (decided: Roblox-style names + one strength number)

- Inside a body control: `"ease": "cubic_in"` shapes that channel's motion into this key; `"overshoot": 0.0-1.0` sets
  the strength for `back_*` and `elastic_*`. Without it the beat's `ease` applies (today's behaviour).
- One model Claude can reason about in numbers: the existing named easings (`linear`, `sine/quad/cubic/quart/expo`
  `_in/_out/_in_out`, `back_*`, `elastic_out`, `spline`) plus **`constant`** (hold the previous value, jump on this key).
  The dope sheet shows the shape as "fraction of the move done at 25/50/75% of the time", which is what the
  ease-shape requests are about. Rejected: free bezier handles (two more numbers per key that an LLM would have to
  tune by trial; Blender's own doc treats them as an expert tool; the brief allows either).

## 5. Stepped timing: `steps` spans (decided: drawings per second, default 12)

- `Plan.steps = [{"from_beat", "to_beat", "drawings_per_second": 12, "channels": [optional]}]`: inside the span the
  clip shows held drawings: every frame copies the pose of the drawing it belongs to. 12 per second = 5 frames per
  drawing at 60 fps (on 2s at 24), 8 = on 3s.
- Drawings are anchored on every beat frame inside the span, so a key pose (the Hit) is always the drawing on its own
  frame (a short drawing is kept rather than moving a key).
- Applied to the final per-frame pose, after polish and contacts, so nothing (springs, breathing) moves inside a held
  drawing; planted feet stay planted because they don't move.
- `render_preview(step=12)` previews stepping without changing the clip.
- **Export:** today's exporter writes sampled linear keys and reduces them within a tolerance; a held drawing becomes
  flat keys and a one-frame change. Roblox's per-pose `Constant` easing exists, but a DevForum bug report says its
  playback timing changed in Aug 2024 and is still reported (references_tools.md), so it is not used until a Studio
  sampling test shows it plays as authored.

## 6. Text dope sheet: `get_dope_sheet` (new tool)

Per channel, one line per key: frame, beat, value summary (turn/lean/tilt, the target), ease, offset and **source**
(`authored`, `held` (a pose-keyed beat that didn't name it), `dependent`, `auto_step`, `assist`, `polish` summary per
region, `stepped`). Plus a frame ruler with Hit markers and hit-pause windows. Optional `controls` and `window`.

## 7. Visible, refusable automation

- Every automatic change to an authored pose becomes an **adjustment** with a stable id
  `<kind>:<control>@<beat>` (no numbers in the id), what, where (beat, frames), how much (studs/deg), why. Kinds today:
  `body_refit` (pelvis moved so planted straight legs reach the floor), `stance_pivot`, `stance_spread`, `stance_refit`,
  `foot_reach` (a placed foot stopped short), `limb_route` (automatic over/around path), `auto_step`, `rigid_rise`,
  `assist`, `polish`.
- Results of author/edit/solve return `adjustments` (new or changed ones in full, the rest counted), and
  `get_dope_sheet` lists them per channel.
- `Plan.automation = {"refuse": [kind or id, ...], "literal": false}`. A refused adjustment is not applied; the
  solver reports what it would have done and the problem left (e.g. "left foot 0.12 studs above the floor"). `literal:
  true` refuses every kind that can be refused. Kinds that cannot be refused yet say so in the result instead of being
  silently applied.
- Polish is automation too: `set_polish` already controls it; the dope sheet shows its contribution per channel, and
  `channels`-keyed edits can pin it (below).

## 8. Collateral from polish: pinned polish for channel edits (decided after the baseline evidence)

The baseline editors' exact edits failed on polish re-lag (E05, E08, E11). Polish is a spring driven by the parent's
motion; when an edit changes the torso's timing, the head's lag changes. For an animator that is sometimes wanted and
sometimes not, so it must be visible and choosable, not silent:
- edit results report collateral per channel (largest change, frames, cause) by comparing the new bake with the
  previous revision's bake on the channels the edit did not name;
- `set_polish(pin=true)` freezes the current polish offsets per joint per frame into the plan as a layer that does not
  recompute when other channels change; `pin=false` returns to live springs. (If it proves unworkable it is dropped
  and the collateral is reported instead; the suite then shows it.)

## End-to-end consumption (fixed)

schema (`schemas.py` Beat/Plan fields, `body_pose.validate_body` accepts `offset_frames` / `ease` / `overshoot`) ->
compiler (channel keys, offsets, eases, steps metadata) -> both engines (the Blender engine keys the fallback's
solved samples, so stepping and channel keys reach it unchanged; smoke test FK agreement must stay 0.000) -> export
(sampled keys; the stepped hold survives key reduction; tested) -> critique (stepped spans are not flagged as pops or
dead holds; offsets don't trip "everything stops at once" checks) -> retime/resample -> docs (quickstart).
