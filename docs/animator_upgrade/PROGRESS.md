# Animator control upgrade: progress

Brief: `docs/ANIMATOR_CONTROL_PROMPT.md` (the whole spec). This file carries state between sessions; every number
here was measured in a session, with the command or file that produced it.

## Preservation (done before any edit, 2026-10-24)

The working tree holds the user's uncommitted work on `codex/opencode-zcode-integration` (28 modified files,
+4,814/-1,385 lines, 368 untracked files). Nothing is stashed, reverted, committed or switched.

Snapshot: `~\Downloads\Projects\AnimationMCP_snapshots\2026-10-24_pre_animator_upgrade\`
- `HEAD.txt` (6a62b33, branch), `status.txt` (porcelain), `tracked.patch` (`git diff --binary HEAD`, 8,592 lines)
- `untracked/` (all 368 untracked files, paths kept), `modified_full/` (full copies of the 28 modified files)
- `MANIFEST.sha256` (396 files). Restore: `git apply --binary tracked.patch` on 6a62b33, copy `untracked/` back.

New files this work adds to the repo (all under `docs/animator_upgrade/` so far): `PROGRESS.md`, `references.md`,
`references_tools.md`, `refs/*.jpg`, `edit_suite/`.

## Scratch layout (outside the repo)

`~\Downloads\Projects\animmcp-scratch\animator_upgrade\`
| Path | What |
| --- | --- |
| `baseline/` | `server/ assets/ blender/ roblox/ pyproject.toml` copied before any edit (md5 of every `.py` identical to the repo) |
| `sessions/` | copies of the 87 top-level saved session files from `exports/.sessions/` |
| `bakecmp/` | `bake_sessions.py`, `compare_bakes.py` (from the earlier build), `baseline.json` |
| `suite/` | test-suite state/export dirs and logs (`baseline/suite.log`, `smoke_baseline/`) |
| `probes/` | `harness.py` (in-process tool driver), `verify_sparse.py`, `repro_p0p1.py` and their outputs |
| `benchmark/` | `moves.md` (benchmark briefs), `animator_brief.md`, `editor_brief.md`, `quickstart_baseline.md` (sha256 591cf746...), `baseline/<move>/report.md`, `edit_fixtures/` |

Test command (repo root, Git Bash):
```
W=~/Downloads/Projects/animmcp-scratch/animator_upgrade
ANIMMCP_STATE_DIR=$W/suite/<run>/state ANIMMCP_EXPORT_DIR=$W/suite/<run>/exports PYTHONPATH=server .venv/Scripts/python.exe -m unittest discover -s scripts -p "test_*.py"
```
Bake comparison: `python bakecmp/bake_sessions.py <server dir> sessions bakecmp/<name>.json`, then
`python bakecmp/compare_bakes.py bakecmp/baseline.json bakecmp/<name>.json bakecmp/report_<name>.json`.

## Milestone 0: baseline, references, benchmark

### Baseline numbers (untouched code)

- **Test suite: 736 tests, OK (28 skipped), 247.6 s** (`suite/baseline/suite.log`).
- **Smoke test: ALL CHECKS PASSED; with `--blender`, FK agreement worst 0.000 studs** (`suite/smoke_baseline/smoke.log`,
  `smoke_blender.log`).
- **Bake of every saved session: 87 files, 83 baked, 3 hold no plan, 1 is not a session** (`studio_pending_imports`),
  21.3 s (`bakecmp/baseline.json`).

### Verify-first checks

1. **Hand-only breakdown stalls the body: CONFIRMED on both engines.** `probes/verify_sparse.py`: R6, A (t=0) -> B
   (t=0.5), torso turn 0 -> 40, spine lean 0 -> 12, head turn 0 -> -20. Adding a breakdown at t=0.25 that names only
   `right_hand` keys every other joint at A's value: the torso stays at exactly 0 deg through f15, then makes the
   whole 40 deg turn in 15 frames. Worst differences with vs without the breakdown: Torso 23.0 deg, Right Leg 16.3,
   Head 11.0, Left Leg 10.7 (f17); Right Leg block 0.50 studs. Identical numbers with the Blender engine
   (`BlenderEngine` confirmed as the solving engine). Cause: `compiler.py:541`
   (`quats = {**pose_state, **quats, **solved.quats}`) and `:575` (every joint keyed at the beat frame), with
   `curves.py` stopping the tangent on held duplicates. It is worse than a stall: the unnamed controls are pinned to
   the previous value at the breakdown, so their whole motion is squeezed into the second half.
2. **The solver decides silently: CONFIRMED by the baseline animators** (their reports, `benchmark/baseline/*/report.md`):
   "any body height below what the straight legs allow makes R6 split the stance... The feet slid 1.0 to 1.5 studs"
   (T4); "the leg fit absorbed the sideways shift. It landed at about 0.09 studs instead of the 0.25 I asked for"
   (T4); "The tool pivots the stance 9° here, so both feet slide 0.13" and "can only pivot the whole stance" (T1);
   "the solver refits [the pelvis] to the locked feet (moving it 0.2-0.46 studs)" (T5); the workaround in T4 was to
   read back the solver's body position and key it on every later beat.
3. **The loop teaches imitation:** confirmed in the docs (`quickstart.md`: "Copy the closest one and change it"; one
   strike cadence) and against references (`references.md` section 5: anime and battlegrounds timing is snap-and-hold,
   1-3 frame snaps, 4-14 frame holds; a 0.03 s contact hold is the opposite of Black Flash's 6+ frame contact hold).
   The baseline animators' clips will show whether it changes their rhythm (pending review).
4. **Judging from stills:** every baseline animator reviewed only key-pose sheets and speed graphs; each says so
   ("I only checked the move in still renders and speed graphs, never in real-time playback", T4).

### animtests P0/P1 status (re-run 2026-10-24 on the untouched code)

Items with regression tests in the repo pass in the 736-test suite (`test_animtests_regressions.py`,
`test_r6_field_report.py`): P0 1 (assist collapse), 2 (arm-block aim + arm-in-torso critique), 4 (carried-hold
stance), 5 (striking limb + `effector`), 6 (route leap), P1 8 (rig-floor false positive), 9 (first critique hides
everything), 11 (glide eases documented). Re-run of the rest (`probes/repro_p0p1.py`, `probes/work_repro/repro_result.json`):

| item | status | evidence |
|---|---|---|
| P0 3 video estimator adapter | **open** | `video_tools._estimate` still raises "the {estimator} adapter is not built yet" |
| P0 7 `compose_move` run_cycle on R6 | **open** | first frame at rest (identity legs), loop seam 68.69 deg |
| P1 10 import refuses, no force / relax-plants repair | **open** | `import_animation_to_studio` has no `force`; no relax repair |
| P1 11 velocity pop at an ease boundary | not reproduced by my probe (largest jump 1.93 st/s) | probe differs from the T4 case (hand `at`) |
| P1 12a treadmill loop flagged as skating | not reproduced by my probe | no skating note on a 3-pose treadmill |
| P1 12b/c overlap advice, 0.03 s hold flagged weak | not reproduced | no such notes on a library jab with a 0.03 s hold |
| P1 12d landing flagged as hard stop | **open** (moved) | "right hand stops from 13 studs/s to rest at f34 with no slow-out" on hands and head at a landing |
| P1 12e yaw power checks on an overhead slam | **open** | `too_basic` torso yaw 0, `twinning`, `power: arm_only` "turns the chest only 0 degrees" |
| P1 13 planted R6 foot `turn` slides | appears fixed | leg tip stays at (0.7, 0.45) through a 60 deg turn (but the T1 animator still reports slides from foot turns on slanted legs) |
| P1 14 mixed frames in one response | not reproduced | |
| P1 15 `get_guide` | **open** | no such tool (109 tools) |

### References (`references.md`, shown to the user 2026-10-24)

Inspected and frame-stepped in the browser pane: Compass Needle (Mugen Train), Black Flash (official Crunchyroll
clip), Rogue Demon reworked Akaza (60 fps), TSB Garou, JJS anime-vs-game. Tool docs by a research agent
(`references_tools.md`). Discord library: **blocked** (empty; `sync.py` is the user's to run). Finding that changes the
brief: Compass Needle is a stomp into a stance, not a jump-smash; the C1 benchmark move is written from the frames.

### Benchmark (baseline = today's tool; fresh animator subagents; briefs in `benchmark/moves.md`)

Subagents cannot write files; their reports are saved verbatim/condensed by the lead into `benchmark/baseline/<id>/report.md`.

| move | session | rev | status |
|---|---|---|---|
| T1 combo | ff4fbd17043c40fc946b9a7a6ee7f008 | 16 | done (r16 not re-rendered: 3-round limit) |
| T2 slam | 14fc58bafffd430aba46af1e2f039f58 | 18 | done (fists ~1 stud above floor; 2 warnings) |
| T4 taunt | 96a0c99e6af04042aeb2f9c85a2fa060 | 14 | done (critique clean) |
| T5 Muybridge | 3f78e327c118435ab80e5f27d4d66080 | 21 | done (1 failing foot-contact gate, exported with force) |
| S1 sword M1 | be9f80e3594d4b18ad796963ef97110a | 39 | done; 152 tool uses, 28 min: no blade aiming in the tool, arm eulers solved outside it (a 500k-orientation search), prop absent from renders/export; r39 unreviewed |
| C1 Compass Needle | e7e61e37fe6e422f99db6e06bfff205e | 24 | done; the body rises 0.25 on the stomp instead of dropping (R6 wide stance) |

### Edit-precision suite (`edit_suite/`): FROZEN 2026-10-24, before any design work

20 requests (E01-E07 on T1, E08-E12 T2, E13-E16 T4, E17-E18 T5, E19 S1, E20 C1) with measurable expectations, the
fixture plans of the baseline clips, and the evaluator. `evaluate.py --selftest`: all 20 unedited fixtures pass every
protected check and fail every asked check. Hashes (`edit_suite/MANIFEST.sha256`):
- `suite.json` ab03596fb6c9f0c350b7e28aeb2ba82dc309e0c009a668e57cec24fc35b8212b
- `evaluate.py` 5b018d189d7f0408b5846c86259207ba3d6648564b3e8a51656970893004bb1c
- fixtures: C1 246c2633..., S1 e40f6b5f..., T1 a7763e8a..., T2 8b8af52c..., T4 4d082b40..., T5 d01a798c...
(E01-E18 were written and launched before E19/E20 existed; their text did not change at the freeze. One threshold, E11's
"less than 15%" (was a quarter), was tightened before any run of E11 because the unedited clip measured 0.287.)

Protocol: a fresh editor subagent per request (`benchmark/editor_brief.md`), the quickstart, the fixture loaded with
`set_plan` as setup, the request's words only; evaluated with `benchmark/eval_edit.sh <run> <id> <session>` using the
same server code the editor used.

**Baseline result: 10 / 20** (`benchmark/baseline/edits/log.md`, per-request `*.result.json`). Pass: E01 E03 E07 E09 E10
E12 E13 E16 E18 E20; fail: E02 E04 E05 E06 E08 E11 E14 E15 E17 E19. Only **1** pass (E03, a `via`) came from an ordinary
edit to the plan's controls; **7** came from override pose layers of joint rotations the editors computed outside the
plan (their words: "won't update" when beats change), **2** from baking the whole plan into per-frame keys (all controls
lost). Fails: polish re-lagging other channels after an exact timing edit (E05, E08, E11, E14), spline tangents moving the
curve past the neighbouring key (E06, E19), workaround collateral (E02), the asked change not landing (E04, E17), markers
moved by retime (E15). 17-60 tool uses per request, 113-659 s, 157k-313k tokens.

## Milestone 1: per-channel control (built; fresh agents scored 14/20, short of 18; fixes made, re-run pending)

Design and rationale: `design_m1.md`. Code (all opt-in; existing plans compile exactly as before):

| piece | where | what |
|---|---|---|
| sparse keys | `channels.py`, `compiler.py` (`keying`, pass 2 `_place_channel_keys`), `body_pose.solve_body(only=)` | `keying: "channels"` (plan or beat) keys only named controls; a named control is solved on the pose the clip actually has at that frame; R6 pelvis/spine keep separate timelines on the one Torso |
| offsets | `compiler.py` | `offset_frames` per control; maps through hit pauses; wraps at loop seams; rejected on the Hit/effector limb and past the channel's neighbouring key (atomic, named); a holding pose releases on its own frame |
| offset_keeps | `compiler._warp_channels` | `"target"` (default, the brief's rule: re-reach the target in its `from` space) or `"pose"` (the channel's own curve retimed between its neighbouring poses by a monotone C1 time map; ends' slopes pinned; pinned or live polish retimed with it (`engine_fallback._retimed_polish`); nothing else changes) |
| per-channel ease | `compiler.py` put/jobs | `ease`, `overshoot` per control; new `constant` ease |
| stepped spans | `channels.resolve_steps/apply_steps`, `engine_fallback.bake`, `set_steps` | drawings per second (default 12); each pose inside a span is a drawing; drawings spaced evenly between poses; applied to the final pose (after polish and contacts); Blender engine keys these samples |
| dope sheet | `channels.dope_sheet`, `get_dope_sheet` | per channel: keys by frame, beat, source (authored/held/dependent), ease, offset, hold; Hits, pauses, steps, auto-steps, routes, polish, pinned slopes |
| keep_neighbours | `edit_poses(keep_neighbours=true)`, `plan.metadata.tangent_pins`, `FKKey.tangent`, `curves.Curve` 5th key item | pins the neighbouring keys' current slopes so a value edit does not bend the curve past them |
| pinned polish | `set_polish(pin=, still=)`, `engine_fallback.polish_offsets`, `pose_layers._still` | freezes what polish adds into an additive layer; still windows hold it over a span |
| automation | `channels.adjustments/refused_set`, `list_adjustments`, `set_automation`, `solve_body(refuse=)` | every automatic change listed by id `kind:control@beat`; refusable: body_refit, stance_pivot, stance_spread, stance_refit, limb_route, polish; `literal` refuses all; auto_step/assist listed, not refusable yet |
| docs | `assets/docs/quickstart.md` "Per-channel control" | |

Verification (this session, current code):
- **Required test: PASS, exact.** `probes/verify_channels.py`: with `keying: "channels"` a hand-only breakdown changes the
  torso, head, legs and root by 0.000 deg / 0.0000 studs on R6 and R15 (pose keying: 16.3 deg R6, 24.1 deg R15).
- `probes/verify_offsets.py`: hips lead by 2 frames with the Hit frame and the fist's aim kept (0.026 deg); Hit-limb and
  neighbour offsets rejected with names; every channel frozen through a hit pause, a late channel arriving 3 frames after
  it; loop seam closed (0.0000 deg) with a wrapped late head in both keying modes; auto-steps still fire with only a foot
  keyed (R6, R15).
- `scripts/test_channels.py`: 24 tests OK.
- **Bake comparison: 83 of 83 baked sessions identical** to the baseline (`bakecmp/report_m1c.json`), 3 without a plan, 1
  non-session file (unchanged).
- Smoke test with Blender on the final M1 code: FK agreement 0.000 studs, ALL CHECKS PASSED (`suite/smoke_m1d`).
- Full suite on the final M1 code: **760 tests** (736 + 24 new), 28 skipped, one failure
  (`test_another_process_edit_refreshes_cached_session`) caused by editing server code during the run (documented in
  GAME_CONTEXT_PROGRESS M7); it passes run alone at rest (`suite/m1d/suite.log`, `suite/one`). Re-run the whole suite at
  rest before calling M1 done.
- **Rework beside baseline** (`m1_compare.md`, `compare/`): C1 reworked with steps, late claws, a snapped guard with a
  late head and a still impact hold; game-camera and front-3/4 strips plus a real-speed side-by-side GIF. Honest call: the
  difference is visible frame by frame and reads as a harder, snappier stomp and guard; at real speed it is modest, and the
  biggest fidelity gap (the body rises instead of dropping into the stance) is a pose/solver problem that timing cannot fix.
  Engine playback in Studio not done (AnimTests not open).
- **Engineering check, not the benchmark** (`probes/simulate_suite.py`, my own edits with the new controls scored by the
  frozen evaluator): **18 / 20**. The two that cannot pass are both solver automation: E02 (the R6 stance pivot slides the
  feet in step with the torso, 0.30 studs at f21) and E06 (the automatic take-off step plans its path toward the moved kick,
  0.0122 studs at f32 against 0.01). The fresh-agent run decides the milestone, not this.

### Fresh-agent run on the M1 code (2026-10-25; user restarted the server; code frozen in `m1_server/`)

20 fresh editor subagents, same brief as the baseline, `quickstart_m1.md`; scored by the frozen evaluator against
`m1_server/server`. Full table and every editor's approach: `benchmark/final/edits/log.md`.

- **Score 14/20** (baseline 10/20): gained E04, E08, E11, E15, E19; E01 and E07 (baseline: hand-computed per-frame
  layers) now pass with one normal edit; lost E13. **Below the >= 18/20 bar: milestone 1 is not done.**
- Failures: E13, E14, E17 one cause (an `offset_keeps: "pose"` channel with live polish kept its follow-through on the
  old timing, 1-3 deg off; only editors who pinned polish first got it exact); E05 (editor kept original drift inside
  the lengthened hold, confused by `still` appending and `still=[]` doing nothing); E02 (R6 stance slide + polish re-lag
  with a "target" torso offset); E06 (auto-step/straight-leg sweep before kick_load, 0.0128 studs).

Fixes made after the run (server code changed; the restarted server does NOT run them yet):
1. `engine_fallback._retimed_polish` + `Program.polish_warps` (recorded by `compiler._warp_channels`): with an
   `offset_keeps: "pose"` retime, live polish is simulated on the motion before the retime, the retimed channel carries
   its follow-through along its own time map (composed when retimed twice), and every other joint keeps its old
   follow-through exactly. Plans without "pose" offsets are untouched.
2. `set_polish(still=...)` replaces the still list; `still=[]` clears it (error if polish is not pinned).
3. Quickstart: says "pose" offsets carry polish (no pin needed), the still list semantics, and how to hold a lengthened
   pose.

Checks on the fixed code: re-scoring the *same* final editor plans (`benchmark/fixcheck/`): E13, E14, E17 now PASS and
E01, E07, E10, E14, E17, E18 land with 0.000 deg miss (this would be 17/20, but it is a re-score, not a fresh run);
`scripts/test_channels.py` 26 OK (2 new: polish retimed with a channel, also twice; still replace/clear); bakes
83/83 identical to the baseline (`bakecmp/report_m1e.json`); full suite at rest **762 tests OK, 28 skipped, no
failures** (`suite/m1e/suite.log`; the earlier cached-session failure does not recur at rest).

## Next steps

1. **Needs the user:** restart the connected animation-mcp server again so it runs the fixed code, then re-run all 20
   frozen requests with fresh editors (save `quickstart.md` as `benchmark/quickstart_m1b.md`, freeze the code as
   `m1b_server/`, score with `eval_edit.sh final_b <id> <sid> $W/m1b_server/server`). Don't edit server code between the
   restart and the end of that run.
2. E06: the straight-leg sweep into a kick (`stepping.py` "as keyed" branch) still moves 0.01 studs before kick_load
   after a kick edit with `keep_neighbours`; E02: a "target" torso offset re-lags polish and slides the R6 stance (the
   stance pivot is refusable; the editor did not refuse it).
3. **Needs the user:** the AnimTests place open in Studio for engine-sampled playback (`animtests/studio/Sampler.luau`).
4. Blender smoke test on the fixed code (last run: `suite/smoke_m1d`, before the polish fix).
5. Milestones 2-4 (judging against intent, seeing motion, props as effectors, discoverability), ordered by the benchmark:
   S1 shows props/blade aiming hurts most (152 tool uses, an outside solver), then judging (critique asked for a 3-frame
   hit-stop on a deliberate 2-frame brief; flagged a held anime-style stomp) and seeing (no engine playback review).
