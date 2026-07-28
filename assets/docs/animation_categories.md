# Animation Categories — the per-category playbook

Every animation this system authors belongs to a **category** (`plan.category`,
auto-derived when unset): `combat`, `locomotion`, `idle`, `emote`, `dance`,
`interaction`, `reaction`, `cutscene`, `general`. The category decides which
critique gates apply (treadmill feet are correct on locomotion, low speed
contrast is correct on an idle), which priority to export at, and which config
file ships (`combat_config` for moves with hits, `action_config` otherwise).

Facts below about the Roblox animation runtime are sourced from Roblox's
official creator docs (the open-source `Roblox/creator-docs` repository) and
the default `Animate` script.

## The Animate script's slots (what a full character set needs)

The default character `Animate` script plays these slots; games override them
by replacing the AnimationId children (or via
`HumanoidDescription.{Climb,Fall,Idle,Jump,Mood,Run,Swim,Walk}Animation`):

| Slot | This system's template | Notes |
|---|---|---|
| `idle` (Animation1/2, weighted) | `idle_cycle` | 2 weighted variants; keep peak tip speed 0.25–8 studs/s (`idle_life` gate) |
| `walk` | `walk_cycle` | reference speed: `Humanoid.WalkSpeed` = **16 studs/s** |
| `run` | `run_cycle` | R15 blends walk/run tracks and scales playback by speed |
| `jump` | `aerial` poses (`jump_rise`) | short one-shot |
| `fall` | `fall_loop` pose | loops while airborne |
| `climb` | `climb_cycle` | Animate scales playback by `speed / 5.0` |
| `swim` | `swim_cycle` | authored prone; Animate scales playback by `speed / 10.0` |
| `swimidle` | `swim_idle_cycle` | R15 only (R6 has no swim slots) |
| `sit` | `sit_chair_settle` action | |
| `toolnone/toolslash/toollunge` | strike templates | tool-in-hand poses/attacks |
| `wave, point, laugh, cheer` | `emote_solo` actions | **one-shot** emotes (non-looping) |
| `dance/dance2/dance3` | `groove_cycle` | **looping** emotes (R6 names them dance1-3) |

## Priorities (exact enum values)

`Core = 1000 (lowest rank) < Idle = 0 < Movement = 1 < Action = 2 < Action2 = 3
< Action3 = 4 < Action4 = 5 (highest)`. Tracks are evaluated per joint from
highest priority down, stopping when accumulated weight reaches 1.0.

| Category | Priority | Why |
|---|---|---|
| idle | `Idle` | everything else must override it |
| locomotion | `Movement` | overrides idle, loses to actions |
| combat / emote / dance / interaction | `Action` | must beat locomotion |
| reaction | `Action2` | must cut through whatever the character was doing |
| finisher supers / cinematics | `Action3+` | must beat even other actions |

The `export_rules` gate enforces this map (fail for combat, warn elsewhere).

## Looping rules

- Roblox does **not** interpolate the last keyframe back to the first: a loop
  must end on a duplicate of its first key. Cycle templates append the
  `loop_close` beat automatically; the `loop_seam` gate diffs first vs last
  frame (≤1° mean per joint).
- Animations replacing **default Animate slots** must have their final
  keyframe **named `End`** (case-sensitive): the script drives its re-loop /
  return-to-idle from `KeyframeReached("End")`. The Studio plugin names the
  last keyframe `End` on import, so plugin-imported sets are slot-safe.
- One-shot emotes (wave/point/laugh/cheer) do not loop; dances do.

## Locomotion sync math

In-place cycles + the Humanoid driving travel is the platform convention. To
kill visible foot-slide in game, scale playback to ground speed:
`track:AdjustSpeed(currentSpeed / referenceSpeed)`. At the default 16 studs/s:
a walk cycle covering ~8 studs of virtual stride loops every ~0.5 s of ground
time; the seed `walk_cycle` (~1.0 s at leisure cadence) assumes the Animate
script's own scaling. Author the cycle at a natural cadence and let playback
speed do the sync — never bake speed into the cycle.

## Category gate summary

| Category | Exempt from | Extra gates |
|---|---|---|
| locomotion | foot_sliding (treadmill), floaty | priority=Movement warn |
| idle | floaty, too_basic | `idle_life` (0.25–8 studs/s peak), loop warn |
| dance | foot_sliding (steps move feet) | soft floaty (accent check), priority warn |
| emote / interaction / reaction | — | soft floaty, torso-participation info |
| combat | — | full impact/cadence/silhouette/marker suite |

Beats tagged `feet_move` (sitting down, kneeling — set by actions with
`release_feet`) are exempt from foot_sliding frame-by-frame, and those actions
suppress the automatic foot locks so leg IK doesn't fight the descent.

## Rig notes

- The seed profile is R15 (`r15_blocky`); measure real avatars back into
  profiles with the Studio plugin's *Export Rig Profile*.
- **Combat Warriors — the platform's melee animation benchmark — is an R6
  game**: single-part limbs, no elbow/knee joints, shoulder/hip/neck Motor6Ds
  only. Its feel ("weighty windup, fast release", honest swing arcs that the
  raycast hitbox follows, readable per-weapon telegraphs) transfers to R15
  through timing and torso mechanics, not through rig-specific tricks. A
  native R6 profile (single-bone chains) is on the roadmap.
- First-person combat games (CW-style) layer camera-pitch-locked arms and
  procedural body tilt on top of keyframed animation at runtime — that layer
  belongs to game code; this system's markers (`Hit`, `TrailOn`, `CameraShake`)
  are the hooks it listens to.
