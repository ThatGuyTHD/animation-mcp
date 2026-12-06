# Make Claude an animator, not an operator of a solver

## Intent

Animation MCP (`~\Downloads\Projects\Animation MCP`, a Python FastMCP server in
`server/animation_mcp/`, about 109 tools) lets Claude author Roblox animations, R6 by default, from
body-level intent while the engines do the 3D math. It works: planted R6 feet stay planted, Hit markers
land on the right frames, export to Studio is exact. But the user's verdict is that Claude's animations
are "ok, not amazing": "still a lot of mistakes that doesn't give Claude a lot of creativity and ability
to change some specific stuff to its liking."

Your job is to find out why, with evidence, and fix the causes, so that a fresh Claude session using
only this MCP can make an animation a Roblox battlegrounds animator would ship, and can then change
exactly the thing it wants changed, and nothing else.

The one thing that must be true at the end: when Claude looks at its render and decides "the hips
should lead the cross by two frames and the fist should snap in over three", it can say that in one
edit, and the next render shows exactly that, with every other channel and frame unchanged or any
change reported.

## What the evidence already says

Read these before forming your own view; they are the user's own tests and words.

- `~\Downloads\Projects\animtests\REPORT.md` and `NOTES.md` (2026-10-17): five R6
  head-to-head tests, the MCP against Claude hand-keying, judged on engine playback sampled in Studio
  plus a blind review. Hand-keying won 3 of 5. The headline cause: "automatic solver moves that change
  what you asked for without saying so" (collapsed bodies, stance re-solves, re-routed limbs), and a
  critique that missed arms inside the torso in every clip. Its "What I asked for is what I got" section
  is the core of this brief.
- A follow-up session fixed some of its P0 list (assist collapse, R6 arm-block aim, carried-feet hold
  slide) and stopped mid-way. Re-run each P0/P1 item's reproduction and record which are fixed; don't
  trust either the report or this brief on their current status. Known still open: the video estimator
  adapter (`video_tools.py` raises "adapter is not built yet"), and `get_guide` (docs are MCP resources,
  and some clients report "Server does not support resources", so Claude never reads the quickstart).
- The user, on Claude's animations in game sessions: "why are the animations so terrible and terribly
  timed. Why are the legs spread so apart"; "why do you not stick to the exact anime use of that move";
  "the animation is going 1 place and the vfx animation is going the other way... and the slashes are
  different angles"; "after its animation is done it just teleports back". One game session had to write
  its own Studio post-processor (`AimBlades`) because the MCP couldn't point a held blade.
- `docs/QUALITY_UPGRADE_REPORT.md` and `docs/GAME_CONTEXT_PROGRESS.md` show what earlier builds
  optimized: contact-fade acceleration percentages, 0.05-stud world matching. Useful infrastructure,
  but none of it moved the user's verdict. Don't repeat that pattern.

## The diagnosis to confirm or overturn

My hypothesis, from reading the code. Confirm it with a test before you build on it.

1. **Claude can't key one thing.** `quickstart.md` says "Each body pose keys the whole body. Controls
   you leave out hold their previous value", and `curves.py` makes duplicate held values stop the
   tangent. So a breakdown that only reroutes the right hand also keys the pelvis, spine, head and feet
   at their old values, and they stall until that breakdown. Each beat also has one `time` and one
   `ease` for the whole body (`schemas.py` `Beat`). Overlap exists only as a global `set_polish`
   slider. Real animators key per channel, offset channels by frames (hips lead, shoulder, then hand;
   the head settles late) and shape each curve. Moon Animator and the Roblox Animation Editor both key
   per part with per-key easing. **Verify first:** author A → B, then add a hand-only breakdown between
   them, and sample pelvis turn speed across it.
2. **The solver decides, then reports in passing.** Automatic steps, limb re-routing, body lowering,
   stance pivots and refits, R6 slides and assists fix real problems. But each one is a change to the
   authored pose that Claude didn't choose, and many show only as one line among many warnings.
3. **The loop teaches imitation.** The quickstart says to copy the closest recipe and change it. The
   docs give one set of numbers for every strike (0.07–0.15 s anticipation, `cubic_in`, a 0.03 s hold,
   overlap 0.4, breathing 0.3), and the craft critique enforces that cadence. So every clip comes out in
   the same rhythm. Anime timing is the opposite: long holds, three-frame snaps, impact frames held on
   twos.
4. **Claude judges motion from stills.** It reviews key-pose panels and onion skins, rarely the game
   camera in sequence, rarely engine playback, and never a reference frame next to its own frame.

## What to build

Decisions are marked **fixed** (user requirement or invariant), **proposed** (your starting point; change
it with evidence) or **open** (your call, guided by the intent).

### Core: per-channel control (milestone 1; decide and build in full)

A **channel** is one body control (`pelvis`, `spine`, `head`, each hand, each foot) or one explicitly
keyed joint (fixed). Its keys, ease and offset shape the control's own value over time: a hand target
moves through the space its `from` names, so a hand placed `from: "chest"` rides the spine, and one
placed `from: "ground"` doesn't. The body is solved from those values, and joint curves are the output.
The dope sheet shows channels. Collateral change is measured on the outputs: joint rotations and the
world landmarks of hands, feet, head and pelvis.

- **Sparse keys** (proposed shape): a pose or breakdown may key only the controls it names; unnamed
  controls keep interpolating through it instead of holding. The current hold-everything behaviour
  stays the default for existing plans (fixed: existing sessions must re-solve bit-identically unless a
  change is named), and new plans opt in by a plan-level or per-pose flag. Pick the name and scope.
  This is the hard part, because body controls are solved together into joint rotations (a hand placed
  `from: "chest"` depends on the spine). A proposed approach: give each control its own timeline of
  values, fill an unnamed control at a sparse key by interpolating its neighbouring values with its own
  ease, then solve the whole body there as today. Required test: with a hand-only breakdown added, the
  pelvis, spine and feet tracks match the version without it within 0.5 deg and 0.01 studs per frame,
  on both engines.
- **Channel offsets**: a control within a pose can arrive N frames before or after the pose's time
  (`"right_hand": {..., "offset_frames": 2}`, proposed). The limb a `Hit` names stays on the Hit frame;
  the others lead or lag relative to it. Hit pauses freeze every channel together. Offsets count frames
  at the plan's fps on the source clock, before hit pauses are inserted. `retime_animation` scales them
  like beat times, and resampling converts them to the new fps with rounding. An offset that would
  cross that channel's neighbouring key is rejected atomically, with the reason.
- **Per-channel easing and curve shape**: an ease per control, plus tunable strength and overshoot, or
  bezier handles. Pick one model that Claude can reason about in numbers.
- **Stepped blocking**: preview and optionally bake a span on held drawings, the way anime is timed
  and the way animators block before splining. Specify the step as drawings per second, not frames:
  anime "on 2s" is 12 drawings a second, about 5 frames per drawing at 60 fps, and "on 3s" is 8.
  Proposed default: 12. Check what Roblox export can carry (see
  references) before choosing between constant-interpolation keys and a dense bake.
- **A text dope sheet** that Claude can read and edit: per control, its keys by frame with ease,
  offset and source (authored, auto-step, polish, assist). This is the LLM-native view of timing,
  where Claude sees offsets, holds and collisions without guessing from an image.
- **Visible, refusable automation**: every automatic change to an authored pose comes back as a named,
  addressable adjustment (what, where, how much, why). Claude can accept it, override it, or disable that
  kind. A literal mode reports instead of adjusting. Keep the solver's strengths (planted feet, no
  stretched limbs); it just stops deciding silently.

Every new field must be consumed end to end: schema → compiler → both engines (fallback and Blender,
whose FK must still agree to 0.000 studs in `scripts/smoke_test.py`) → export → critique. A field that
validates but does nothing is this codebase's known bug class.

### Then (milestones 2–4; intent and acceptance only, design after milestone 1)

- **Judging against intent, not a rulebook.** Claude states the clip's intent as a timing chart
  ("coil 18 f, strike 3 f, hang 6 f, settle"). Critique measures what happened against it and against
  any reference. Cadence rules become optional notes. Physical errors stay hard checks: limbs through
  the body, floor intrusion, skating, pops. Acceptance: on the benchmark, a deliberately slow, heavy or
  stepped clip draws no false "weak impact" or "robotic" notes, and a broken one still gets caught.
- **Seeing motion.** Frame strips through the game or shot camera, and engine-sampled playback in Studio
  (`Animator:StepAnimations` in Edit, as `animtests/studio/Sampler.luau` does) folded into critique,
  because that is how the arm-in-torso clipping was found. Reference overlay: a reference frame (anime
  still, video frame) beside the matching render frame at a matched camera, and a way to frame-step a
  clip and mark keys by eye. Acceptance: Claude can put its key poses beside a reference move's key
  frames and say where each one differs.
- **Props and weapons as effectors**: aim a held item's axis (blade direction, two-handed grips), and
  give critique the blade tip's arc, speed into the Hit and floor clearance. This replaces `AimBlades`.
  Acceptance: a sword M1 authored in the MCP needs no Studio post-processing.
- **Discoverability**: `get_guide(topic)` as a tool, and a quickstart that teaches a process (intent and
  reference → thumbnails → timing chart → stepped blocking → breakdowns → spline → per-channel polish)
  instead of recipes to copy. Keep the recipes as examples labelled as such.
- Open, if the benchmark shows they matter: root-motion handoff at clip end (the "teleports back"
  complaint), animation and VFX alignment through `export_socket_tracks`, the remaining animtests P1
  items, the video estimator adapter (needs the user's approval for MediaPipe in this repo's env).

## References to find first (milestone 0)

Find, inspect and save these as a linked reference sheet in `docs/animator_upgrade/references.md`, with
frame grabs where a look or a timing matters. Each entry names the decision it fed. Show the sheet to
the user when it's ready and keep working; don't wait for a reply. The battlegrounds and anime frame
counts matter most, so spend the time there.

Frame-step in the browser pane (YouTube's `.` and `,` keys step one frame while paused; sakugabooru
posts are short clips) and screenshot the frames you need. If a clip has to be downloaded, ask first
(name the file, source and size) and carry on with stills meanwhile.

- **How tools expose control without overriding the animator**: Cascadeur's documentation (AutoPosing
  and AutoPhysics: what it changes, and how the animator keeps or rejects it), and a quick check of
  Blender's Graph Editor handle types and NLA layers. Feeds: the curve model, and how automation is
  shown and refused.
- **Roblox's own tools**: Moon Animator 2 and the Roblox Animation Editor (per-part keys, easing style
  and direction per key, curve editor); the current `KeyframeSequence` and `CurveAnimation` API (pose
  easing, `KeyInterpolationMode`, constant keys). Search the creator docs; the API changes. Feeds:
  stepped export, naming that matches what Roblox animators already know.
- **The bar**: frame-step M1s and ultimates from The Strongest Battlegrounds, Jujutsu Shenanigans and
  Rogue Demon (the user named Rogue Demon as their standard in an earlier game brief) on YouTube.
  Count key poses, hold lengths in frames, smears and how R6 fakes bends. Feeds: the benchmark bar and
  the critique's timing ranges.
- **Anime source**: sakugabooru and episode clips for Akaza's Destructive Death: Compass Needle (Demon
  Slayer: Mugen Train) and Black Flash (Jujutsu Kaisen). Frame-step them for timing on 2s and 3s, held
  impact frames and how the legs actually load before a ground smash. Feeds: stepped timing, the
  reference overlay, the anime benchmark move.
- **Community know-how** (cheap, one pass): the `discord-library` MCP (`overview`, then `brief` on
  AI-authored animation and Roblox animation workflows). It's chat, so verify anything you rely on.

## Milestones

**0. Baseline, references, benchmark.** Snapshot the tree before any edit (the working tree holds about
4,800 uncommitted lines of the user's work on branch `codex/opencode-zcode-integration`: preserve it,
don't revert or commit it). Record the full test suite and a bake comparison of every saved session, as
`GAME_CONTEXT_PROGRESS.md` did. Run the verify-first checks. Then build two instruments:

- **Benchmark moves** (R6, 60 fps): animtests T1 combo, T2 slam, T4 taunt and T5 Muybridge (briefs in
  `animtests/BRIEFS.md`), plus the Compass Needle leg smash from its reference frames and a sword M1
  with a blade. The animator for every benchmark run is a fresh subagent that gets the brief, the MCP and
  its docs, at most three review rounds, and none of your knowledge of the internals, because the user
  will meet the tool that way. Its brief must say R6, and that props come from Blender or found models,
  never Parts. Paste the quickstart text into every animator brief, baseline and final alike, so a docs
  fix and a control fix aren't credited together. Author the baseline with today's tool.
- **An edit-precision suite**: about 20 specific requests on benchmark clips, each with a measurable
  expectation. Three of the kinds it should cover: "delay only the left hand's arrival at `cross` by 2
  frames"; "hold the slam's apex 4 frames longer without moving the landing frame"; "send the jab over
  the top instead of straight, and leave the feet alone". A fresh subagent makes each edit from the
  request's words alone. Proposed tolerances: the asked change lands within 1 frame, 2 deg or 0.05
  studs; unasked channels stay within 0.5 deg and 0.01 studs (`compare_motion`, sampled landmarks).
  A collateral change counts as a failure even when it's reported, unless the request implies it.
  Write the suite and its tolerances to a file and freeze it, with its hash in PROGRESS.md, before any
  design work. Then run it on today's tool for the baseline.

The connected animation-mcp server loads its code once, at start. To benchmark changed code, run the
subagents against a fresh server process: either the user restarts the server (ask once, at the point
you need it, and keep working meanwhile), or a fresh stdio server started from a test script.

Write `docs/animator_upgrade/PROGRESS.md` and keep it current; a later session continues from it.

**1. Per-channel control.** Build the core above, and document the new controls in the quickstart so
the fresh animator subagent can find them. Test the classic failures: a channel offset on the Hit limb
must not move the Hit frame; offsets and sparse keys must wrap cleanly at a loop seam; auto-steps must
still fire when only a foot is keyed. Done when the edit-precision suite passes at least 18
of 20 (proposed) under the frozen suite's rules, existing bakes are unchanged, and one benchmark
move reworked with the new controls sits beside its baseline at the game camera and in engine playback.
Write down whether the difference is visible, and make that call honestly.

**2–4.** Judging, seeing, props and discoverability, in the order the benchmark says hurts most.
After each, a fresh reviewer agent (`craft-review`) checks the milestone against this brief and its
evidence. Fix what it finds before moving on.

**Final.** Re-run every benchmark move with a fresh animator subagent on the finished tool. Have a
blind reviewer compare anonymised A/B sets (`animtests/tools/blind.py`): new against baseline, which
is the bar, and new against the four animtests hand-keyed versions, which is for information only. For
the anime move, the same reviewer puts each key pose beside its reference frame at a matched camera
and rates new against baseline on silhouette and timing.

## Done means

- Test suite green, smoke test FK agreement 0.000, bake comparison clean apart from named changes.
- Edit precision: baseline score against final score, per request.
- Blind review: the new tool's clips preferred over baseline on at least 4 of 6 with medium or better
  confidence (proposed bar), with the reviewer's reasons quoted.
- Engine-sampled Studio playback of each final clip (the AnimTests place, if open; touch no other place),
  with the same contact, clipping, floor and Hit-timing measurements as animtests.
- Rendered evidence for every claim: sheets, game-camera strips, and reference beside render.
- A short rationale per consequential design choice, with the evidence behind it.

Only the user can judge real-speed feel and whether it is "amazing": say so, and point them to the
clips to play.

## Working agreements

- Keep the scope: tool and docs changes that make Claude a better animator. Don't build game features.
- R6 first (fixed, the user's default); keep R15 and custom rigs working.
- Opt-in by default for anything that changes how existing plans solve. If you change a default, name it
  and show the bake diff.
- Tie every progress claim to output from this session. Don't polish metrics nobody watches: a
  smaller acceleration number is not a better animation.
- If something is blocked (Studio not open, a download needing approval), finish the rest and name
  exactly what's missing. Ask before downloading models or installing packages into the repo env, and
  before writing to any Studio place other than AnimTests.
