# Motion-model upgrade: progress

State file for the upgrade the user asked for on 2026-11-21: "Heavily upgrade the animation mcp, it still isn't
perfect, just using that method isn't perfect. Would using local ai animation models help?"

## What the user said is wrong (their answers, 2026-11-21)

Movement between poses, the poses themselves, timing and impact, too slow to get right, plus in their words:
"Buggy as well, and it uses a terrible base animation/start animation and all animations look similar where they
shouldn't be."

Evidence for the sameness: the five latest real clips (BlackFlash, BlackFlashHit, NakimeLand, NadirStomp, SliceSweep,
`exports/.sessions`) open on `r6_idle` or `r6_fight_stance`, keep both feet in place, and are all 4-8 beats of pelvis
turn/lean plus hand direction on the same anticipation, contact, follow-through, settle arc. The guidance asked for
exactly that: quickstart "copy the closest one", server instructions "start from the r6_* library poses".

## Decisions made with the user

- Kimodo v1.1 checkpoint (never ran here: missing stats files, gated Llama encoder, invalid HF token) sent to the
  Recycle Bin. `C:\AI\Local-3D-Models\Kimodo\.venv`, `source` and `hosted` stay until the bake-off decides; the
  converter `scripts/convert_kimodo_motion.py` imports the skeleton from that environment.
- Bake-off first on hosted demos (downloading only result clips), then install the winner.

## Candidates (researched 2026-11-21)

| Model | Controls | Local needs | Notes |
| --- | --- | --- | --- |
| HY-Motion 1.0 (Tencent) | text only | ckpt 4.17 GB + Qwen3-8B 16.4 GB + CLIP-L 1.7 GB; card says 24-26 GB VRAM (community runs quantise the encoder) | SMPL-H FBX out; 3000 h pretraining; no loops/in-place; licence excludes EU, UK, South Korea |
| Kimodo v1.2 (NVIDIA) | text + full-body key poses, hand/foot targets, root path | model 1.13 GB + gated Llama-3-8B 16.06 GB (user's licence click + valid HF token) + 2 x 168 MB adapters | SOMA skeleton; 10 s max; v1.2 = corrected data split over v1.1, no claimed quality gain; empty prompt + constraints needs no encoder (`load_model(text_encoder=stub)`) |
| MotionBricks SOMA (NVIDIA, Oct 2026) | pose-to-pose in-betweening, no text | about 0.8 GB weights or 723 MB ONNX in the repo; Python >= 3.12, TensorRT | Windows tested; 18-58 valid frames per transition; no gate |
| ARDY-SOMA (NVIDIA) | text + constraints, real time | needs the same gated Llama | tested on Linux only; deferred |

## Bake-off so far (one hosted sample per model, same prompt)

Prompt 1: "A person steps forward and throws a powerful right straight punch, then pulls the fist back into a
fighting stance."

- HY-Motion (hosted Space, 3 s, 4 seeds saved in `exports/motion_models/bakeoff/hymotion/`): a stepping lunge-punch
  that travels about 3 studs, deep lunge, back to guard. All four seeds do the same action with different depth.
  The free ZeroGPU quota ran out after the first prompt (resets daily; signing in to Hugging Face raises it).
- Kimodo v1 (hosted demo, 6 s default, seed 42, `bakeoff/kimodo/p1_punch/`): holds a fighting stance, throws one
  compact cross with about 90 degrees of torso rotation in 0.5 s, returns to guard. No step forward. The demo gives
  5 minutes after a queue; its panel does not take automated clicks reliably (buttons were pressed through the DOM).
- Side-by-side video sent to the user: `exports/motion_models/bakeoff/punch_side_by_side.mp4` (current hand-posed
  BlackFlash, both models raw on R6, both with a `retime_animation` anime pass). User's verdict: pending.
- Prompts 2 (stomp) and 3 (sword) not run: quota and session limits.

What the samples show: mocap-style motion survives the R6 retarget (stepping feet, travelling weight, hip rotation,
a different opening stance) and `retime_animation` turns its timing into snap-and-hold. What they do not show: which
model is better (n = 1 each, different durations), and how either handles moves with no real counterpart.

## Built in the MCP (all tested; connected server needs a restart to load them)

| Change | Where |
| --- | --- |
| `adopt_generated_motion(path, rig, ...)`: clip file to an editable R6/R15 session in one call (was 6 calls) | `server/animation_mcp/motion_assets.py` |
| Limb names recognised on import: SMPL, SOMA, Mixamo, Unreal; only on a complete exact match; `rig.limb_naming` | `blender/motion_assets.py` `known_limb_chains` |
| Bug: action names with `\|` or spaces made a plan name the schema rejects at retarget | `blender/motion_assets.py` `safe_plan_name` |
| Bug: clip with rest pose at the origin retargeted floating about 3 studs up; `source_ground` option ('auto' for imported files, 'rest' default for authored sessions, 'motion', number) | `server/animation_mcp/retarget.py` `_source_floor`, `retarget_motion_asset` |
| Bug: `render_preview(mode="mp4")` on the built-in solver returned no file and no error; now says why | `server/animation_mcp/server.py` |
| Per-frame clips returned a 180-line beat map on every solve/preview; now a 4-field summary | `server/animation_mcp/server.py` `_beat_frame_report` |
| Guidance: "Two ways to start a clip", the retime recipe, "Why hand-posed clips come out alike"; recipes described as syntax, not templates; R6 library poses described as vocabulary, not a required opening | `assets/docs/quickstart.md`, server instructions |
| `retime_animation` rejected a clip end that was off by rounding (2.967 for 2.9666...); an end within half a frame now counts as the end, and the error names the duration | `server/animation_mcp/motion_retiming.py` |
| Rigid-leg rule `rigid_leg_strategy='stance'` (default in `adopt_generated_motion` as `rigid_legs`): a straight leg that would dig into the floor (crouch, lunge, raised knee) swings out along its own heading, up to 58 degrees, so the pelvis keeps its height; the first 17% of leg length of excess is left to the ground lift so soft-kneed stances do not splay | `server/animation_mcp/retarget.py` `_swing_rigid_legs_clear` |
| Rigid-arm rule `rigid_arm_strategy='fold'` (default in `adopt_generated_motion` as `rigid_arms`): a straight arm follows the upper arm while the source elbow is bent and the hand once it straightens, so a guard hangs low and a punch reads as a thrust | `server/animation_mcp/retarget.py` `_folded_arm_direction` |
| Tests | `scripts/test_generated_motion.py` (10), `scripts/test_motion_generation.py` (8), one more in `scripts/test_motion_retiming.py` |

Verification (2026-11-21, final code): full suite 781 tests OK, 28 skipped, 254 s
(`animmcp-scratch/animator_upgrade/suite/motiongen_4/suite.log`; baseline before edits 762 OK). Saved sessions
re-baked: 83 of 83 identical to the last reviewed bakes (`animmcp-scratch/animator_upgrade/bakecmp/report_motiongen4.json`).
Leg rule before/after on a stomp and a punch: `exports/motion_models/bakeoff/stance_before_after.mp4` (punch: ground
lift 0.85 -> 0.35 studs and a wider, lower lunge; standing frames identical; deep crouch barely changes).
`adopt_generated_motion` run through a private server on an HY-Motion FBX (R6) and a Kimodo joint-motion file (R15):
`exports/motion_models/bakeoff/work/adopt`. One generated clip taken the whole way on R6 (`calls_full_path.json`,
`work/full_path`): adopt, retime with the rounded end, Hit and VFX markers on `f25`, a 4-frame hit pause, a stepped
span at 12 drawings per second, solve, `critique_motion` (0 fails, 3 "abrupt rotation" warnings on the snap frames),
`export_for_roblox` (exported, JSON). `import_animation_to_studio` was not run: the open places are the user's.

Not verified: Studio playback of any generated clip; the connected server running this code; the wheel
(`scripts/verify_wheel.py` still asserts 80 tools and was already stale).

## Bake-off tooling

`exports/motion_models/bakeoff/`: `mcp_client.py` drives a private MCP server over stdio (state under `work/<run>`;
Blender import jobs still land in the real `exports/.jobs`), `calls_*.json` are the call lists, `run_hy.sh <clip>`
retargets one HY-Motion clip. Session engine must be `blender` for mp4.

## HY-Motion installed locally (2026-11-21, after the user said "I like hy motion")

- Install: `C:\AI\HY-Motion` (its `README.md` has paths, prompting notes, measured times and VRAM, licence points).
  22.3 GB of weights, every file checked against Hugging Face's size and sha256 (`tools/verify_weights.py`).
- Runner: `C:\AI\HY-Motion	ools\generate_motion.py job.json`. Encodes the prompt, caches the features, releases
  the 16 GB encoder, then runs the motion model; refuses to run if any learned weight is missing from the checkpoint.
- MCP: `generate_motion(prompt, duration, count | seeds, game_style, name, wait_seconds)` and `get_motion_job(job_id)`
  in `server/animation_mcp/motion_generation.py`. Out of process, receipt per job under the generator's `outputs/`,
  paths from `ANIMMCP_HYMOTION_DIR` (default `C:\AI\HY-Motion`) or the `ANIMMCP_MOTION_GENERATOR_*` variables.
  Tests use a stand-in runner: `scripts/test_motion_generation.py` (8).
- Measured: new prompt 57 s for 4 variations of 3 s (load 9.7, encode 29.5, generate 9.7), card peak 20.6 GB;
  repeated prompt about 23 s; generation alone peaks at 5.4 GB.
- Local output matches what the user liked in the hosted demo (same prompt, 4 seeds: stance, stepping lunge-punch,
  back to guard) without the optional prompt rewriter: `exports/motion_models/bakeoff/local_punch_4seeds.mp4`.
- Range check, `exports/motion_models/bakeoff/local_range.mp4`: stomp into crouch, spinning two-handed slash (prompted
  as body motion, "as if slashing with a sword"), punch with `game_style`. The three read as different moves; two
  seeds of one prompt read as the same move done differently. On R6 the crouch folds the torso forward over straight
  legs: the worst-looking case so far.
- Whole MCP path run on a private server: `generate_motion` -> `adopt_generated_motion` x4 -> `solve_animation` ->
  `render_preview(mode="mp4")` (`bakeoff/calls_local_punch.json`, `work/local_punch`).
- Kimodo removed from `C:\AI\Local-3D-Models` at the user's instruction: checkpoint, source and samples to the Recycle
  Bin, the Python environment deleted outright (its paths were too long for the Recycle Bin). Sample clips and
  provenance copied to `exports/quality_upgrade/kimodo/source_clips`. `scripts/convert_kimodo_motion.py` now has no
  Kimodo install to run in.
- Licence fact to keep in front of the user: HY-Motion's licence section 5(c) bars use, distribution or display of
  the model **and its outputs** in the EU, UK and South Korea. Told to the user; shipping is their call.

## First real use: battlegrounds M1 set (2026-11-21, user: "Make animations for battleground game m1s")

`exports/m1_combo/` (its `README.md` has the table, method and limits): six R6 clips, `final/*.anim.json` with `Hit`
markers, previews `M1_combo_string.mp4` and `M1_set_loops.mp4` sent to the user. Not imported into Studio: the open
places were Dig to the Core, Chop a Fruit and Smash the Castle, none a battlegrounds game, so the user has to say
where. What the job taught:

- The model adds actions it associates with the prompt ("cross" came as jab then cross in all four seeds): cutting
  to a frame window is part of every use. There is no trim tool; `build.py` slices the plan and calls `set_plan`.
- Picking among 24 clips needed measurements (strike hand, contact frame, reach, travel) before looking; that
  lives in `exports/m1_combo/analyse.py`, not in the MCP.
- R6 arms needed the fold rule; `render_preview(mode="mp4")` has one fixed three-quarter camera, so the side and
  front review sheet was what showed whether a punch reads.
- A true contact hold is two retime keys with the same source time; a drifting hold trips critique's
  "contact holds only 0 frames".

## Open, in the order the evidence suggests

1. Done: the user picked HY-Motion; it is installed and wired in (section above).
2. R6 crouches: the leg rule helps lunges, but a deep crouch still reads as the torso folding forward over the legs
   (the source really folds; R6 has no knees to take it up). Untried: limiting torso pitch when the pelvis is low,
   or trading it for a wider split. Needs the user's eye on what an R6 crouch should look like.
3. A timing helper that proposes `retime_animation` keys from the clip's own speed profile (approach, contact,
   recover); today the keys are chosen by eye from `render_preview`.
4. Key reduction: a generated clip keeps a key per frame, so pose-level edits go through layers, not `edit_poses`.
5. Rest of the user's list not touched here: open P0/P1 rows in `docs/animator_upgrade/PROGRESS.md` (video
   estimator adapter, `compose_move` run_cycle on R6, import refusal without force, false critique notes), the M1
   fresh-agent re-run, Studio playback review.
6. A way to compare variations in one image before adopting (today: adopt each, render each).
