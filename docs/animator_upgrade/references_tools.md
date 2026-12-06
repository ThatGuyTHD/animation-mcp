# Tool references for per-channel animation controls

Researched 2026-10-24 for the per-channel controls upgrade: keys per body control, per-channel easing and
offsets, stepped "on 2s" blocking, a text dope sheet, and solver automation that is shown and can be refused.
Every fact below comes from a page opened on that date unless it is marked **lead, not inspected**. Quotes
are short (one per source at most). Everything else is paraphrased.

Roblox engine enum and class pages on create.roblox.com render without descriptions. Their full text was read
from the same docs' source YAML in the official `Roblox/creator-docs` GitHub repo, and those raw URLs are cited.

---

## 1. Cascadeur: AutoPosing, AutoPhysics, interpolation, Animation Unbaking

**AutoPosing** (https://cascadeur.com/help/tools/animation_tools/autoposing)
- Controllers start inactive (green) and follow the active ones. Moving a controller makes it active (blue) and
  it then drives the pose. Active state is per keyframe only. Ankle controllers are always active.
- "Fixed" controllers (key R) are left out of pose generation. The page warns against fixing mid-chain joints
  (elbow, knee) because it distorts the pose. Shift+Z, or the Locked option, locks the extra AutoPosing points.
- It **overwrites keys**: "AutoPosing overwrites pre-existing poses." Going back into AutoPosing after manual
  edits on the regular rig replaces those edits. "AutoPosing: Update" recalculates the selected points but may
  shift a pose you set by hand.
- A global "Update autoposing" setting turns off the automatic first-frame re-pose.
- The page documents no strength slider and no per-body-part toggle.

**AutoPhysics** (https://cascadeur.com/help/tools/physics_tools/autophysics)
- The result is a **separate ghost**, the "Physical Assistant": a differently coloured copy of the character
  whose motion is the suggested fix. The animator's keys are untouched until the result is applied.
- Ghost colour is a verdict. Green means the original is fine apart from small deviations. Red means no
  physically accurate solution exists, so the animator must change poses or timing. Blue means the keys were
  edited after the simulation, so it is stale until recomputed.
- **Accept**: *Snap to AutoPhysics* copies the ghost onto the character, together with its extra features
  (compensation motion, smooth rotation, secondary motion and others). **Partial accept by range**: Interval
  Edit Mode, select an interval, then snap, with Step/Linear/Bezier for the result. **Partial accept by
  amount**: an "AutoPhysics Apply" behaviour has *Keep global rotation* and *Keep global translation* sliders
  from 0 to 100, where 0 takes the physics value and 100 keeps the animator's value.
- **Protect**: *Set Priority Frame* keeps the pose on that frame and lets other frames change more. **Freeze**:
  *Switch Frozen AutoPhysics* stops live recomputation (the ghost turns light blue).
- **Reject**: there is no reject button. Not snapping is rejection, and the ghost is advisory until then.
- A coloured line above the timeline shows fulcrum (support) coverage: orange is ballistic, yellow is weak,
  green is strong, grey is not simulated.

**Interpolation** (https://cascadeur.com/help/tools/timeline_tools/interpolation)
- Interpolation is set per interval, the run of frames between keys. The types are Step (the default), Linear,
  Bezier, Bezier viscous, Bezier clamped (for ground contact and fulcrum points) and Fixed (each frame stores a
  full pose). Inbetweening produces Fixed intervals.
- A folder whose Animation Tracks use different types on one interval shows "Mixed", so interpolation can
  differ per track.

**Animation Unbaking** (https://cascadeur.com/help/category/221)
- It turns a fully baked clip into fewer keys "and various types of interpolation". Its three steps are Auto
  Interpolation Keys (keys where fulcrums change, plus the top of a jump), Adjust Keys and Interpolations, and
  Auto Unlock (an AutoPosing pose with as few locked controllers as possible).
- Tolerances: *Interpolation difference* (default 20) and *AutoPosing precision* (default 1, the largest pose
  difference allowed against the baked original). Since version 2024.2 it can run per Animation Track, so
  different body parts can get different amounts of unbaking. Hand-built rigs need a Fulcrum Group per ground
  contact.

**Feeds:** how automatic changes are shown and how they are refused.

**What it implies for the design:** follow AutoPhysics, not AutoPosing. Every solver (IK, foot lock, physics,
overlap) writes to a **proposal layer** beside the authored keys and never into them. The proposal reports a
per-channel, per-frame-range diff and a verdict (`ok` / `impossible` / `stale`). The LLM accepts it with
`apply_proposal(channels?, frames?, keep=0..1)`, where `keep` works like Cascadeur's 0–100 keep sliders, or
simply doesn't apply it. Authored keys can be marked `priority` (Cascadeur's Priority Frame) so the solver must
leave them alone. Any edit to the keys under a proposal marks it `stale`, as the blue ghost does. Never make
AutoPosing's mistake of silently overwriting keys the animator set.

---

## 2. Blender Graph Editor: interpolation, easing, handles; NLA

**Active Keyframe panel** (https://docs.blender.org/manual/en/latest/editors/graph_editor/fcurves/properties.html)
- Interpolation is a property of the key and governs the segment **from this key to the next**. *Constant*
  holds the value until the next key, a stair step the manual recommends for rough blocking. *Linear* is a
  straight line, which removes jumps in value but not in speed. *Bézier* (the default) is smooth in both value
  and speed. There are also Easing families and Dynamic Effects.
- Easing options: Automatic (Ease In for the easing families, Ease Out for the dynamic effects), Ease In (slow
  start), Ease Out (fast start, slow end) and Ease In Out.
- **Back**: with Ease Out the curve overshoots the target and returns; with Ease In it pulls back first. The
  *Back* value sets how far the overshoot goes and which side it lands on.
- **Elastic**: the value overshoots and rebounds with shrinking swings. *Amplitude* is the size of the first
  overshoot and *Period* is the time between oscillations.
- Handle types (they matter only for Bézier): Automatic (smooth), **Auto Clamped** (no overshoot and no
  S-bends between keys), Vector (straight, like linear), Aligned (manual and collinear, so the key stays
  smooth) and Free (manual and independent, so the key can be a sharp corner).

**Enum values** (https://docs.blender.org/api/current/bpy_types_enum_items/beztriple_interpolation_mode_items.html)
- `CONSTANT`, `LINEAR`, `BEZIER`. The easing families, mildest to strongest, are `SINE`, `QUAD`, `CUBIC`,
  `QUART`, `QUINT`, `EXPO` and `CIRC`. The dynamic effects are `BACK`, `BOUNCE` and `ELASTIC`.
- In the API (https://docs.blender.org/api/current/bpy.types.Keyframe.html), `back` is the degree of overshoot
  (any float), `amplitude` is the strength of the elastic bounces (0 or more) and `period` is the spacing
  between bounces. `easing` is `AUTO`/`EASE_IN`/`EASE_OUT`/`EASE_IN_OUT`. `interpolation` applies to the
  segment from this key to the next.

**NLA** (https://docs.blender.org/manual/en/latest/editors/nla/introduction.html,
https://docs.blender.org/manual/en/latest/editors/nla/sidebar.html)
- Tracks stack like image-editor layers, and higher tracks take precedence. Each strip has a blend mode.
  Replace overwrites the tracks below it, or interpolates toward them when Influence is below 1. Add, Subtract
  and Multiply do simple arithmetic scaled by Influence. Combine picks a rule per property type: quaternion
  maths for rotations, multiplication for scale, addition for the rest.
- *Influence* is how much the strip contributes, and it can itself be keyed. Strips also have Blend In/Out
  frames, Auto Blend, Repeat and Playback Scale, plus extrapolation (Hold, Hold Forward, Nothing).

**Feeds:** one curve model the LLM can reason about in numbers.

**What it implies for the design:** use Blender's model as the internal truth. Each key carries
`interp ∈ {constant, linear, bezier, sine…circ, back, bounce, elastic}`, `ease ∈ {in, out, in_out}` with
Blender's meanings, and `back` / `amplitude` / `period` numbers. The handle default is `auto_clamped` so that
untouched keys never overshoot. `free` handles are allowed for deliberate snaps. The semantics are always
"from this key to the next", which matches Roblox Pose easing and FloatCurveKey (section 4). Model layers on
NLA. Authored keys form the base layer. Per-channel offsets are an `add` layer, or `combine` for rotations.
Solver proposals (section 1) are a `replace` layer with keyable influence. Give every layer one influence
number the LLM can set.

---

## 3. Roblox Animation Editor and Moon Animator 2

**Animation Editor** (https://create.roblox.com/docs/animation/editor)
- Each part or bone gets its own track. Moving a part adds a track and a key at the current frame. Keys can be
  edited per track or all at once from the top row.
- Easing is set per key: select the keys, right-click, then *Easing Style* or *Easing Direction*. The styles
  are Linear (the default), **Constant**, **CubicV2**, Elastic and Bounce. The directions are In, Out and InOut.
  The page says Constant "snap[s]" from key to key, with no interpolation between the selected key and the
  next. Read with section 4, Constant therefore holds this key's pose and jumps at the next key.
- Animations run at 30 fps by default, and the timeline reads seconds:frames.
- Promoting a clip to a curve animation removes redundant keys. Where three or more consecutive keys on a track
  hold the same value, only the first and last are kept.

**Curve Editor** (https://create.roblox.com/docs/animation/curve-editor)
- Opening it converts the **KeyframeSequence into a CurveAnimation**, after a confirmation. It shows separate X,
  Y and Z tracks for position and rotation (Euler by default; a quaternion option keeps the clip unchanged).
- Interpolation is set per key (right-click, *Interpolation Mode*): **Constant** (no in-between, jumps key to
  key), Linear (the default) and Cubic. Tangent handles exist only on Cubic keys. Unset handles are placed
  automatically, and a handle can be zeroed or reset.
- Bounce and Elastic are not built in. *Generate Curve* approximates them with extra keys. Converting
  quaternions to Euler cannot be undone. The page does not say whether a CurveAnimation can go back to a
  KeyframeSequence.

**Moon Animator 2** (no official documentation could be found or opened)
- Unofficial DevForum tutorial, 2020 (https://devforum.roblox.com/t/getting-started-with-moon-animator-2-unofficial/476330):
  each model is added as an item with its own track, and a key's easing is set by selecting the key and
  choosing a type. Rotation is auto-keyed. CFrame and scale tracks need runtime scripts and are not exported to
  Roblox. It mentions no layers and no stepped mode.
- DevForum thread, 2024 (https://devforum.roblox.com/t/question-with-moon-animator/3053248): the user who asked
  later reported that setting keys to "None" gives the Animation Editor's Constant look.
- Low-fps DevForum tutorial, 2024 (https://devforum.roblox.com/t/how-to-make-low-fps-blocky-style-animation/2800541):
  stepped look made with keys at a set rate and easing set to None/Constant on every key.
- **Lead, not inspected:** the Creator Store listing (https://create.roblox.com/store/asset/4725618216) came back
  empty, and the third-party API docs (https://troublegy.github.io/Moon-Animator-2-API/) were only a snippet.

**Feeds:** the names and per-key controls that Roblox animators already know.

**What it implies for the design:** expose easing per key on each body control, using the words Roblox
animators know: `Constant`, `Linear`, `CubicV2`, `Elastic`, `Bounce`, plus the Curve Editor's `Cubic` with
tangents. Show `None` as an alias for Constant for Moon users. Moon Animator 2 has no stepped mode; animators
fake one with Constant/None keys at a fixed spacing. The MCP's `step: 2` should therefore just mean "one
Constant key every 2 frames at 24 fps" and export as exactly that, which keeps the clip editable in both
editors. The editor's 30 fps default is not the 24 fps that anime timing assumes, so the step clock must be
stated explicitly (section 5).

---

## 4. Roblox engine API: KeyframeSequence, Pose, CurveAnimation, curve keys

**KeyframeSequence, Keyframe, Pose**
- KeyframeSequence stores all of an Animation's Keyframes. The latest Keyframe.Time sets the clip length.
  Loop and Priority are defaults that the AnimationTrack can override
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/classes/KeyframeSequence.yaml).
- A Keyframe holds Poses at one Time, in seconds. Poses are named after their parts and nested along the joint
  hierarchy. The interpolation style "is determined in the `Pose` object"
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/classes/Keyframe.yaml).
- `Pose` inherits `EasingStyle` and `EasingDirection` from PoseBase. Both describe the move to reach the
  **next** Pose's value, so each Pose (part, key) has its own easing. `Weight` is deprecated
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/classes/PoseBase.yaml).
- `PoseEasingStyle` values: Linear=0, Constant=1, Elastic=2, Cubic=3 (deprecated because its direction is
  reversed between the editor and runtime), Bounce=4, CubicV2=5 (the recommended cubic). Constant's summary
  says poses do not interpolate but snap to the keyframe that the easing direction indicates
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/enums/PoseEasingStyle.yaml,
  value list also at https://create.roblox.com/docs/reference/engine/enums/PoseEasingStyle).
- `PoseEasingDirection`: In=0, Out=1, InOut=2. It is ignored for Linear and Constant. **Roblox's In and Out are
  "backwards" from TweenService and most animation tools**, which the docs put down to legacy compatibility
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/enums/PoseEasingDirection.yaml).
- **Runtime caveat**: a Studio Bugs thread reports that Constant keys began playing at different times between
  8 and 29 August 2024. Before the change the pose moved when the Constant key fired. After it, the pose waits
  for the following key, and Studio's preview no longer matches runtime. The thread has no staff reply, and a
  post dated 2026-04-14 says it still happens
  (https://devforum.roblox.com/t/engine-animation-playback-for-constant-key-frames-changed-behavior-when-roblox-released-the-curve-editor/3650152).

**CurveAnimation and curve keys**
- CurveAnimation is an AnimationClip that stores each channel as its own curve. One Folder per joint, named
  after the Motor6D or Bone, holds a `Position` Vector3Curve and a `Rotation` EulerRotationCurve or
  RotationCurve. FloatCurves animate FaceControls. Partial hierarchies are allowed. It "must first upload"
  before it plays. `AnimationClipProvider:RegisterAnimationClip()` gives a temporary ID for testing in Studio
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/classes/CurveAnimation.yaml).
- Temporary IDs from RegisterAnimationClip or RegisterActiveAnimationClip are set as `Animation.AnimationId` and
  do not work outside Studio. Uploading is required for online use
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/classes/AnimationClipProvider.yaml).
  Both KeyframeSequence and CurveAnimation are AnimationClips, which an Animation instance loads through its
  AnimationId once published
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/classes/AnimationClip.yaml).
  None of the pages opened names `Animator:LoadAnimation` for CurveAnimation specifically.
- `KeyInterpolationMode`: Constant=0, Linear=1, Cubic=2. Constant: "The segment starting at this key will
  constantly evaluate to the value set at this key." Cubic uses this key's RightTangent and the next key's
  LeftTangent
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/enums/KeyInterpolationMode.yaml).
- `FloatCurveKey.new(time, value, interpolation)` defaults to Cubic. RightTangent can only be set on a Cubic key
  (otherwise it errors, and a non-cubic mode clears it); LeftTangent can be set on any key. Unequal tangents make
  a corner, and unset ones count as 0
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/datatypes/FloatCurveKey.yaml).
- `RotationCurveKey` uses a CFrame value (rotation only) with Constant, Linear (slerp) or Cubic (Hermite). Its
  tangent rules match FloatCurveKey, and its Time is in seconds
  (https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/datatypes/RotationCurveKey.yaml).
  **Tangent units are not documented** on any page opened.

**Answers**
- *Can a KeyframeSequence carry a held/stepped key per pose?* **Yes.** Each Pose has its own `EasingStyle`, and
  `Constant` is a valid value.
- *Does Constant hold the value until the next key?* **As documented, yes in effect.** Easing describes the move
  toward the next pose, and the editor docs say Constant removes interpolation up to the next key and snaps.
  **At runtime it is unreliable**: the bug thread reports that Constant timing changed in August 2024 and still
  differed from the editor preview in April 2026. Verify in Studio before relying on it.
- *Can CurveAnimation carry per-channel Constant keys and cubic tangents?* **Yes.** Every key on every
  FloatCurve or RotationCurve has its own KeyInterpolationMode, and Constant is defined explicitly as holding.
  Cubic keys carry LeftTangent and RightTangent, with units undocumented.
- *Limits:* both clip types must be uploaded to play online, and temporary IDs work in Studio only. Uploading is
  the user's call. The Curve Editor's quaternion-to-Euler conversion is one-way.

**Feeds:** whether stepped spans export as constant-interpolation keys or as a dense bake, and which names to use.

**What it implies for the design:**
- Export stepped spans as **Pose `EasingStyle = Constant` keys**, one key per step. That is what Roblox
  animators expect, it stays sparse, and it can be edited in the Animation Editor and in Moon.
- Because of the open runtime bug, the exporter also needs a **`hold_pairs` mode**: for each step, a Linear key
  with the old value 1/120 s before the change and a Linear key with the new value at the change. A Linear
  segment between two equal values is a true hold, and this path does not depend on Constant's timing.
- Make `hold_pairs` the default until a Studio playback test samples the uploaded or registered clip at the
  step frames and shows that Constant matches the authored timing on today's engine. A dense per-frame bake is
  needed only as a last resort.
- Use CubicV2, never Cubic.
- Map the MCP's Blender-meaning `ease: in/out` to Roblox's **swapped** enum at export: MCP `out` becomes Roblox
  `In`, and MCP `in` becomes Roblox `Out`. Check the mapping with the same sampling test.
- Keep CurveAnimation as an optional second exporter for per-axis channels with cubic tangents. Each MCP
  channel maps one-to-one onto a FloatCurve or RotationCurve with Constant, Linear or Cubic keys. Measure the
  tangent units in Studio first.

---

## 5. Anime timing: ones, twos and threes, impacts, smears

- At film's 24 fps, "on ones" means a new drawing every frame (24 per second), "on twos" means each drawing
  is held for 2 frames (12 per second), and "on threes" means 3 frames per drawing (8 per second). Twos are the
  most common timing and a good default. Ones are for fast action that also needs detail
  (https://www.idtech.com/blog/what-does-animating-on-ones-twos-and-threes-mean, 2021).
- Anime TV work is often shot on threes. That figure is "more an average than a constant rule": a talking head
  can sit on fours or more, and high action drops to twos or ones in the same show
  (https://AnimeNewsNetwork.com/encyclopedia/lexicon.php?id=61).
- Impact frames are one striking, high-contrast frame on a key hit, lasting a split second (a pop-culture
  source, not an animator's glossary: https://knowyourmeme.com/memes/cultures/impact-frames).
- Smears are drawings that last a few frames and stretch the form or repeat limbs to show motion too fast to
  see. They are used for fights and other fast moves (https://brush.ninja/glossary/animation/smears/).
- **Lead, not inspected**: Richard Williams' "great ones and twos battles" chapter, via
  https://animationpodcast.com/2005/06/04/ones-and-twos/ (HTTP 429 twice). An archive.org copy of the book was
  found but not used.

**Feeds:** default values for stepped timing.

**What it implies for the design:** the step clock is 24 fps even though Roblox's editor defaults to 30, so
`step: 2` means 1/12 s per held pose. The default should be `step: 2`, with per-span overrides
(`step: 1` for whips, contacts and smears; `step: 3` or more for holds and talking). Steps must be allowed to
differ per channel, as in the mixed timing the ANN entry describes. An impact is a one-frame accent key (1/24
s) followed by a held pose. A smear is a 1–2 frame key with stretched offsets inside an otherwise stepped span,
on R6 a pose exaggeration. Each one is a named key type in the dope sheet so the LLM can see and refuse it.

---

## Decision table

| Decision | Recommended choice | Evidence |
|---|---|---|
| Where solver output goes | A separate proposal layer, never written into authored keys | https://cascadeur.com/help/tools/physics_tools/autophysics |
| How a proposal is accepted | `apply_proposal` per channel and frame range, with `keep` 0–1 | https://cascadeur.com/help/tools/physics_tools/autophysics |
| Protecting authored frames | `priority` keys the solver must keep | https://cascadeur.com/help/tools/physics_tools/autophysics |
| Stale solves | Mark a proposal `stale` when keys under it change | https://cascadeur.com/help/tools/physics_tools/autophysics |
| Whether to overwrite keys silently | Never (AutoPosing's documented weakness) | https://cascadeur.com/help/tools/animation_tools/autoposing |
| Internal curve model | Blender's per-key interp, ease, back, amplitude and period, applied from this key to the next | https://docs.blender.org/manual/en/latest/editors/graph_editor/fcurves/properties.html |
| Default handle | Auto Clamped, so untouched keys never overshoot | https://docs.blender.org/manual/en/latest/editors/graph_editor/fcurves/properties.html |
| Layers | NLA-style base, then offset (`add` or `combine`), then proposal (`replace`), each with an influence | https://docs.blender.org/manual/en/latest/editors/nla/sidebar.html |
| Easing names shown to the LLM | Constant, Linear, CubicV2, Elastic, Bounce (with `None` as an alias for Constant) | https://create.roblox.com/docs/animation/editor |
| Stepped export, default | `hold_pairs` (Linear key pairs) until a Studio test confirms Constant's timing | https://devforum.roblox.com/t/engine-animation-playback-for-constant-key-frames-changed-behavior-when-roblox-released-the-curve-editor/3650152 |
| Stepped export, once verified | Pose `EasingStyle = Constant`, one key per step | https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/classes/PoseBase.yaml |
| Mapping In/Out | Swap at export (MCP `out` becomes Roblox `In`); check by sampling | https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/enums/PoseEasingDirection.yaml |
| Cubic style | CubicV2 only | https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/enums/PoseEasingStyle.yaml |
| Per-axis channels and tangents | Optional CurveAnimation exporter, after the tangent units are measured | https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/reference/engine/datatypes/FloatCurveKey.yaml |
| Step clock and default | 24 fps, `step: 2`, overridable per span and per channel | https://www.idtech.com/blog/what-does-animating-on-ones-twos-and-threes-mean |
| Impacts and smears | Named one-frame accent and 1–2 frame smear key types in the dope sheet | https://brush.ninja/glossary/animation/smears/ |
