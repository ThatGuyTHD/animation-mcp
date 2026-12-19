# The stage: how clips made with `animate` work

`server/animation_mcp/stage/` is a second way of making a clip, beside the older plan, compiler and engine, and the one clients are shown.
A clip is a document (`Plan.sheet`: style, poses, fx) instead of beats; `compile_plan` and the engines hand it to `stage/bridge.py`, which returns the
same `Program` and `BakeResult`, so reviewing, exporting and Studio import work on both.

## Articulated rigs in flight

For R15 the knee plane travels with the hip-to-sole vector. A fixed forward bend hint becomes parallel to a waist-high kick and can
reverse the whole thigh. The solver carries a basis from a downward direction, tipping that reference forward at high elevations.
The airborne lower link includes the pointed sole. Near the ground the solver blends toward a flat foot, then resolves the ankle.
If a compressed shin would enter the floor, the heel can lift around the measured front edge of the footprint, up to 60 degrees.
Check the toe edge for contact in those frames. The sole centre necessarily travels as the heel rolls up.
The elbow uses the same moving-plane principle with chest-relative reference directions. Explicit elbow hints still take precedence.

Measured hinge angles space the changes in extension between aims. During takeoff and landing a stance offset travels with the body
until contact. Two grounded keys preserve their world-space marks. Consecutive `flight` moves fit limited quadratic tangents to
height keys, so intermediate poses can carry vertical velocity. The review checks parent-relative joint motion and skips deliberate
cuts and stepped spans. Run `python scripts/test_stage.py ArticulatedMotion` to exercise the two R15 fixtures.

## Original design

Why it exists. R6 clips kept coming out stiff and alike, and the causes were structural:

- a limb could only turn about its socket, so arms swung like pendulums and a crouch was the splits. `BakeResult.local_pos` now carries how far a joint slides
  in its parent, `geometry.Pose.slides` takes it through every reader, and the export writes it as the Pose's position;
- poses were solved to joint angles first and those were interpolated, so what lay between two good poses was nobody's decision. Here the controls (hips,
  chest, fists, feet) are interpolated and each frame is solved from them: `motion.py` decides when each part leaves and arrives, `model.py` puts one frame on the rig;
- one key keyed the whole body, so moving a hand halfway through a move stopped the hips there too. Each part now has its own list of poses and its own times
  (`motion.Timing`): `timing` gives a part its own frames into a pose, and a `breakdown` is a pose only the parts it names go through;
- timing was absolute seconds per pose, so lengthening a hold meant rewriting everything after it. Poses now count their own frames;
- an AI describing a pose in angles describes the same few poses. `words.py` gives it parts of poses by name that combine.

Rules the code keeps: what a pose asks for on its own frame is what it gets (effects, drag and overshoot come off on a hit); a part given its own time is
exactly on it, or the notes say why not; a breakdown leaves every part it does not name frame for frame as it was; a planted foot does not move
unless it is told to; turns count on and are never shortened; nothing is random unless seeded; a chart that does not read says what to write instead; a failed
edit leaves the clip as it was.

Adding to it: a pose word is a line in `words.py`; an effect is a function of time returning offsets to named controls in `fx.py`; a note the reviewer
gives is a few lines in `notes.py`; a staging idea is an entry in `ideas.py`. `scripts/test_stage.py` plays every one of them.

`changes.py` says what an edit did to the clip, part by part. `strikes.py` gives every hit in the terms game code uses (CFrames from the HumanoidRootPart), for
`look(what="hits")` and for the game pack.

`tool_surface.py` decides which tools a client is shown. Add a tool to `CORE` only if most clips need it.
