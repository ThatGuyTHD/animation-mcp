# Performances: generated, captured and downloaded motion

A clip can start from a performance instead of from poses: a clip made by the
text-to-motion model on this PC, a mocap take, or any FBX, GLB or BVH file. This
page covers getting one onto a rig, the legs of a rig without knees, and loops.

How it has gone so far: played in a game, a set of retargeted performances on R6
was rejected in favour of hand-posed clips (2026-11-22: "I hate these animations,
just having claude code these was better than the ai generator"). Rigid limbs
read best in poses made for them. For R6 game clips, pose by hand
(`guide("loop")`) unless a performance is asked for. Nobody has judged this
route in a game on R15 or on a custom rig with knees and elbows yet.

## From a performance

`generate_motion(prompt, duration, count)` makes one from
a text description with the motion model on this PC and returns a few variations
of it as clip files. Write the prompt as "A person ..." and say what the limbs and
torso do, in order, in under 60 words; give the action the time a person would
need. It knows human movement, not creatures, props, scenery, emotions, two
people or loops, so describe the body motion a sword or an enemy would cause.
`adopt_generated_motion(path, rig)` takes one of those clips, or one from mocap
or any FBX, GLB or BVH file, and puts it on the rig in one call: on the floor,
limbs mapped, one key per frame. Adopt two or three variations and look at them
side by side (`compare_clips`) before choosing; they differ more than seeds of an
image do. A performance brings
what posing by hand rarely does. The feet step and the weight travels, the hips
turn before the shoulders, the clip opens in whatever stance the motion needed,
and two prompts give two different bodies. What it lacks is game timing: a
captured punch takes about 0.3 s to land and nothing holds.

`retime_animation` gives it that timing. Keys map output time to source time, so
a fast stretch is a long piece of source in a short piece of output, and a hold
is two keys close together in source time:

```
retime_animation(keys=[
  {"time": 0.00, "source_time": 0.00},
  {"time": 0.30, "source_time": 0.80},   # stance and wind-up, a little faster
  {"time": 0.42, "source_time": 1.33},   # step-in and strike in 7 frames at 60 fps
  {"time": 0.72, "source_time": 1.47},   # contact held for 0.3 s while it drifts
  {"time": 1.10, "source_time": 2.33},   # recover
  {"time": 1.25, "source_time": 2.967}   # the end of the clip
])
```

The last `source_time` is the clip's duration (`seconds` from `solve_animation`;
anything within half a frame counts as the end). `resample_animation(fps=60)` first gives a 30 fps clip the
frames a 7-frame snap needs. Find the frames to key with `render_preview(frames=
[...])` or `inspect_motion_landmarks`. After that the clip is an ordinary
session: `set_steps` for held drawings, `add_markers` and `add_hit_pause` on the
contact frame (beats are named `f<frame>`), `add_pose_layer` or `edit_poses` to
change the acting, then export.

The order that works for a game clip:

```
adopt_generated_motion(path, rig="r6_classic", name="M1_1_Jab")   # legs: numbers and where each foot stands
render_preview(mode="strip", views=["side", "front"])              # evenly timed, a square per standing foot
trim_animation(start=0.20, end=0.93, travel=0.5)                   # the action only; the game moves the root
retime_animation(keys=[...])                                       # snap and hold
add_markers([{"at_beat": "f8", "name": "Hit"}])
set_clip(priority="Action")
critique_motion()                                                  # includes the legs lines
```

or, for something that repeats, `make_loop(min_seconds, max_seconds)` instead of
trim and retime, then `render_preview(mode="loop")`.

## Legs without knees

R6 legs cannot bend, and a performance arrives with bent knees. Laying a straight
leg along each frame's hip-to-foot line gives what it gave the first M1 set: feet
that slid 1.5 to 9 studs while they stood, legs 45 to 58 degrees from vertical,
feet at different heights. `adopt_generated_motion` therefore grounds the legs
(`rigid_legs="grounded"`). It reads from the source when each foot stands, gives
a standing foot one spot on the floor and keeps it there, draws the stance
narrower than the performed one, steps a foot the body turns or travels away
from, and lets the pelvis height be what rigid legs give. What that costs, so you
can judge a result:

- **The body does not sink.** A rigid leg has to tilt past about 40 degrees before
  the pelvis drops at all, so a soft-kneed stance stands at full height and a
  crouch is shown by spreading the legs, not by lowering. A deep crouch on R6 is a
  wide stance with the torso leaning.
- **The torso turns less than the shoulders did** (`torso_twist`, default 0.5) and
  keeps its hip line nearly level (15% of the performed tilt). An R6 torso is the pelvis too: its hips sit a
  stud out, so a boxer's 70 degree shoulder turn or a 12 degree roll swings a
  planted foot's leg out by 40 degrees.
- **A tilted leg stands on an edge.** Both soles share the small height error, so
  one corner may sit up to 0.1 studs in the floor and the other as much above it.

`inspect_legs` and the `legs` lines of `critique_motion` say what the feet do:
share of the clip each stands, slide while standing, sink, largest tilt from
vertical and the frame, stance spread, crossed feet. `ground_legs` redoes the
pass with corrections: `contacts` to say when a foot stands (a foot planted that
should swing, or the reverse), `spots` to put a contact somewhere, `travel`,
and `style` (`plant_limit_deg`, default 12, for a narrower or wider stance;
`stretch_limit_deg` for more or fewer steps). The default stance is narrow on
purpose: at 28 the first game build stood each leg 21 to 28 degrees out with the
feet 2.85 studs apart, and the user called it "still super split apart". A lean
along the body's travel while a foot is walked over is the stride, and keeps its
own, wider limit. The clip keeps what the legs performed, so
`trim_animation`, `retime_animation` and `make_loop` each ground the legs again on
the clip they produce, and the feet stay planted through all of them. `ground_legs`
is for a clip that is not yet a loop (a loop's feet are grounded round its seam by
`make_loop`; correct the legs first, then loop). Hand-posed clips are not touched
by any of this; they use `lock_feet` and `plant_feet_world`.

## Loops

A generated walk, run, idle or guard never repeats exactly. `make_loop` finds the
two frames where the whole body is in the same pose and moving the same way,
cuts there, spreads the small leftover difference over the whole cycle (the last
frame then equals the first), and takes the root's travel out at a constant
rate. It returns `mismatch_deg` (under about 6 is clean; over 15 means the clip
does not repeat in that range) and `travel_speed`: the studs per second the feet
treadmill at. A game matches that by setting the walk speed to it or by playing
the clip at `speed / travel_speed` (the pack's runtime does this). Give a range
that holds one full stride: a walk repeats after both steps, not one.
`min_travel_speed` skips the stretch where a generated walk stands before it
starts. `condition_loop` is for a hand-posed loop whose ends are already close.


## Pose by pose instead

**Pose by pose** (`guide("loop")`) when the move has no real counterpart, has to
meet something the game moves, or is a short edit to an existing clip. It has also
been the better route for R6 game clips so far: played in a game, a set of
retargeted performances was rejected in favour of hand-posed ones (2026-11-22).
Rigid limbs read best in poses made for them: upright, legs under the body, one
clear line per pose.
