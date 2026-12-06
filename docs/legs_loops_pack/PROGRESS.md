# Legs, loops, game packs and looking: progress

State file for the work the user asked for on 2026-11-22, after playing the M1 combat system built on the first
generated set: "a lot of issues to fix, especially in the legs and making it easier to use these anims in games. And
giving claude a lot more capability to customize and make it better and see the animations. Also looping animations
is horrendous."

## What was wrong, measured (first M1 set, `exports/m1_combo/final`)

`scripts/measure_legs.py exports/m1_combo/final/*.anim.json`:

| Clip | Foot slide while standing (studs, L / R) | Leg tilt from vertical, largest (L / R) | Stance spread max |
| --- | --- | --- | --- |
| M1_1_Jab (0.40 s) | 1.45 / 2.36 | 53 / 55 | 4.1 |
| M1_3_Hook (0.40 s) | 3.69 / 4.70 | 52 / 54 | 4.6 |
| M1_4_Finisher (0.75 s) | 7.78 / 2.62 | 70 / 64 | 5.3 |
| M1_Downslam (0.80 s) | 9.07 / 7.24 | 58 / 61 | 4.6 |
| Block_Hold (loop) | 0 / 0 | 48 / 53 | 4.3, seam jump 3.6 deg |

`critique_motion` passed all six with 0 fails: it had no measure for any of this. Causes:
- each frame's legs were laid along the source's hip-to-foot line on their own, so nothing kept a foot where it stood;
- `build.py` scaled the root's travel after the retarget, which slid every planted foot;
- the "stance" rule swung a leg out up to 58 degrees to chase the performed (bent-knee) pelvis height;
- the R6 torso copied the shoulders' full twist and roll, and R6 hips sit a stud out from the centre;
- loops were a cut plus a 0.12 s seam blend, with no search for where the clip repeats.

Feeding detected contacts to the existing `lock_feet` made it worse (legs to 84-90 degrees): by then the clip's own
contacts are already wrong. Hence a pass that works from the source's contacts.

## Built

| What | Where |
| --- | --- |
| Leg grounding for performed clips: contacts from the source (ankle and ball of the foot), one floor spot per contact, heading held, stance compressed, steps when stretched, levelled stance, pelvis height from the legs, kept performance for re-runs | `server/animation_mcp/leg_grounding.py`, `retarget.py` (`rigid_leg_strategy='grounded'`, `torso_twist`, level hip line, `source_contacts`) |
| Leg and seam numbers | `leg_report.py`; in `critique_motion` (`legs`), `inspect_legs`, `scripts/measure_legs.py` |
| Tools: `ground_legs`, `inspect_legs`, `trim_animation`, `make_loop`, `set_clip`, `compare_clips`, `export_game_pack` | `performance_tools.py` |
| Loop maker: cycle search on pose and motion, closure spread over the cycle, travel removal, three-copy grounding | `loop_maker.py` |
| `render_preview` modes `strip`, `loop`, `playback` (no 3D engine needed) | `playback_render.py`, `server.py` |
| Game pack: `<name>.rbxm` = Sequences + Manifest + AnimPack runtime, built offline with Lune; per-clip `.rbxm` for upload | `game_pack.py`, `roblox/build_pack.luau`, `roblox/AnimPack.luau` |
| Publishing through the Roblox Bridge's Open Cloud key (not run: the user's decision) | `scripts/publish_pack.py` |
| `adopt_generated_motion` defaults to grounded legs; `retime_animation` carries the kept performance | `motion_assets.py`, `motion_retiming.py` |
| Docs | `assets/docs/quickstart.md` (Legs without knees, Loops, Looking, Into a game), server instructions |
| Tests | `scripts/test_leg_grounding.py` (13), `scripts/test_loop_and_pack.py` (10) |

## Design facts worth keeping

- A rigid R6 leg (2 x 1 x 1, pivot at the top outer edge) reaches `2 cos t + 0.5 sin t` down: it gets longer until
  14 degrees and is back to 2.0 at 28. A pelvis cannot be lowered by spreading the legs short of 40+ degrees.
- Solving each leg's own lowest corner onto the floor has two answers and the search ran away to the lopsided one
  (one leg vertical, one at 50 degrees). Both soles are now stood at one shared height and the leftover is split.
- R6 hips are a stud from the centre (a human's are an eighth of the leg length): torso twist and roll move the hips
  four times as far. Half the twist and half the hip-line tilt are kept.
- The frame freeze trick does not apply here; see `Downloads/Projects/CombatM1/README.md` for the Studio-side notes.

## Results (2026-11-22)

The rebuilt set is `exports/m1_v2` (its README has the before/after table, the picks and the limits).

- Tool numbers, after: Jab 0 / 0 studs of slide, tilt 39 / 30, spread 2.6; Hook 0.17 / 0.32, 42 / 36; Finisher
  1.26 / 0.17, 32 / 51; Block_Hold 0 / 0, 22 / 26, seam 0; Walk loops at 3.6 deg mismatch and 2.74 studs/s, Run at
  3.5 deg and 8.36 studs/s, Idle at 4.3 deg.
- Studio: `exports/m1_v2/studio_verify.luau` stepped all fifteen KeyframeSequences of the pack on an R6 dummy in
  Place1 (Edit mode) and measured the feet from the Motor6D transforms. The figures match the tool's clip by clip;
  each loop's step across the seam is no bigger than an ordinary frame step (Block_Hold 0.5 deg).
- The Lune-built pack loads with `game:GetObjects`; its KeyframeSequences match ones built in Studio by
  `AnimationIO` (343 poses, worst difference 0.005 rad).
- `AnimPack` exercised on a dummy in Edit: 15 tracks load, priorities and loop flags come through, markers connect,
  locomotion starts and undoes. CombatM1's `Config`, `Anim` and scripts load against the pack.
- Tests: full suite 806 OK, 28 skipped, 284 s on the final code (`animmcp-scratch/legs/suite2.log`); 25 of them new.

## Second pass, after the user played it (2026-11-22): "the legs are still super split apart in game, why?"

Measured in their running game: the pack was the one playing, idle legs 21-28 degrees out, feet 2.85 studs apart.
Not an install fault: the stance limit was 28 degrees per leg, which only halved the first set's splay. Changed:
`plant_limit_deg` 28 -> 12 and `knee_deg` 12 -> 4; a separate, wider limit for the lean along the body's travel
while a foot is walked over (`stride_*`), without which a walk shuffles; `crouch_limit_deg` 40 -> 28; the hip line
keeps 15% of its performed tilt instead of 50% (legs close under the body cannot make up unlevel hips at all).
Rebuilt and reinstalled; Studio's own playback on an R6 dummy: Idle 13 / 16 degrees, feet 2.10 apart; Block_Hold
12 / 16, 2.06; Jab mean 14 / 15, 1.76; Hook 1.14; Finisher 1.24; Walk 21 / 22 mean (stride), 1.90; Run 32 / 31.
The numbers in "Results" above are from the first pass. Still not played by the user in this state.

## Verdict on the generated route (2026-11-22, after the second pass)

"I hate these animations, just having claude code these was better than the ai generator." The game now uses the
hand-authored October kit, packed with the same tools (`exports/m1_hand`). What stays useful from this work for
hand-posed clips: the strips, loop view and playback video, `inspect_legs` and the legs lines in critique,
`compare_clips`, `set_clip`, `export_game_pack` and the `AnimPack` runtime (a hand-made loop gets its foot speed
measured from its standing feet). `adopt_generated_motion`, grounding and `make_loop` remain in the tool for anyone
who wants them; they are not the route for this user's R6 game clips.

## Not verified, and open

- Nobody has played the pack version of Place1: the user was at the PC, and starting Play pulls Studio to the front.
- `scripts/publish_pack.py` passes its dry run under the Roblox Bridge interpreter but has never uploaded. Roblox's
  Assets usage guide lists Animation uploads (binary `.rbxm`); the API reference lists only Audio, Decal and Model.
- The connected animation-mcp server needs a restart to load any of this. Nothing is committed.
- The saved-session rebake comparison was not repeated: its script is not in the repo, and no file on the path that
  solves a hand-posed session changed (changed: `retarget.py`, `motion_assets.py`, `motion_retiming.py`, `server.py`).
- R15 and other rigs with knees: grounding returns them unchanged (they have IK legs and `lock_feet`); the loop
  maker, trim, strips, comparison and packs work on any rig, but only R6 was run.
- Critique still reports abrupt leg rotation where a step falls inside a three-frame snap, and "contact holds 0
  frames" on three attacks (the hand drifts slightly through the hit hold after the legs are grounded again).
- Idle, walk and run exist; jump and fall clips do not (the pack's locomotion falls back to idle in the air).
- Deep crouches read as a wide stance with a folded torso (Downslam). Untried: limiting torso pitch while planted.
