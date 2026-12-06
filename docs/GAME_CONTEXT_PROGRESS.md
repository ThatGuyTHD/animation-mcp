# Game context, faster loop and the Moonshot wishlist: progress

Brief: `~\Downloads\Projects\Moonshot\notes\animmcp\PROMPT.md` (same text as the uploaded PROMPT.md).
This file carries state between sessions. Every number here was measured in a session; the command that produced it is next to it.

## Scratch layout (outside the repo; nothing under `exports/` is touched)

| Path | What |
| --- | --- |
| `~\Downloads\Projects\animmcp-scratch\baseline\` | `server/`, `assets/`, `blender/`, `roblox/`, `pyproject.toml` copied before the first edit (verified identical by md5 of every `.py`) |
| `...\animmcp-scratch\state\` | `ANIMMCP_STATE_DIR` for development runs: copies of the five Moonshot sessions (all revisions) and their `-r<rev>-studio.json` receipts |
| `...\animmcp-scratch\exports\` | `ANIMMCP_EXPORT_DIR` for development runs |
| `...\animmcp-scratch\suite\` | state/export dirs for full test-suite runs, plus run logs |
| `...\animmcp-scratch\probes\` | throwaway measurement scripts |

Test command (from the repo root, Git Bash):

```
S=~/Downloads/Projects/animmcp-scratch
ANIMMCP_STATE_DIR=$S/suite/state ANIMMCP_EXPORT_DIR=$S/suite/exports PYTHONPATH=server .venv/Scripts/python.exe -m unittest discover -s scripts -p "test_*.py"
```

Baseline before any edit: **472 tests, OK, 64.1 s** (`suite/baseline_run.txt`).
After M1: **492 tests, OK (5 skipped: Moonshot acceptance without its env var), 64.6 s** (`suite/m1_run.txt`).
After the M1 review fixes: **505 tests, OK (7 skipped), 65.4 s** (`suite/m1_fix_run.txt`).
After M2: **527 tests, OK (10 skipped: Moonshot acceptance without its env var), 73.3 s** (`suite/m2_final_run.txt`).
After M3: **546 tests, OK (15 skipped), 80.5 s** (`suite/m3_run.txt`), plus the contact-sheet regression test (27 in `test_game_context`).
After the M3 review fixes: **562 tests, OK (16 skipped), 81.9 s** (`suite/m3fix_run.txt`).
After M4: **572 tests, OK (16 skipped), 102.6 s** (`suite/m4_run.txt`).
After M5: **591 tests, OK (20 skipped), 103.3 s** (`suite/m5_run.txt`).
After M6: **599 tests, OK (22 skipped), 107.7 s** (`suite/m6_run.txt`); the whole Moonshot acceptance, **22 tests OK, 98.4 s** (`acceptance_m6full/run.txt`).
After M7: **607 tests, OK (24 skipped), 125.3 s** (`suite/m7_run.txt`), then the no-camera viewer test (7 in `test_scene_viewer`, 11.2 s). An earlier M7 run had one failure: `test_another_process_edit_refreshes_cached_session` ran while `server.py` was being edited, so its subprocess hashed different code and bumped the revision as designed; it passes with the tree at rest.
After the M7 review fixes and M8: **618 tests, OK (24 skipped), 130.6 s** (`suite/m8_run.txt`).
After the M8 review fixes: **633 tests, OK (27 skipped), 146.1 s** (`suite/m8fix_run.txt`).
On the final code, before the end review: **633 tests, OK (27 skipped), 143.9 s** (`suite/end_run.txt`).
After the end-review fixes: **660 tests, OK (28 skipped), 192.9 s** (`suite/fin3/suite.log`); the whole Moonshot acceptance **24 tests OK, 164.1 s** (`fin/accept_all/acceptance.log`).
After the re-review fixes: **679 tests, OK (28 skipped), 191.4 s** (`suite/rr/suite.log`); the whole Moonshot acceptance **24 tests OK, 158.1 s** (`fin/rr/accept/acceptance.log`); 30 Blender processes before and after (all from before this pass), ports 8973 and 8974 free.
Bake comparison before the end review (`bakecmp/report_end.json`, against the pre-build baseline, 61 session copies): 58 sessions bit-identical, 3 records without a plan.
Bake comparison after the end-review fixes (`bakecmp/report_fin2.json`): **55 sessions bit-identical; 3 changed, all by the named polish fade-order fix** (TheToll up to 5.26 deg, M1_Down 1.36 deg, DS_Water_WaterWheel 0.014 deg, around their protected Hit markers; with only that change reverted all three bake bit-identically, `bakecmp/attrib/`); 3 records without a plan. Details under End review.
Bake comparison after the re-review fixes (`bakecmp/report_rr.json`): the same result, 55 bit-identical and the same 3 changed by the same amounts; against the bakes after the end-review fixes (`bakecmp/report_rr_vs_fin2.json`) all 58 baked sessions are bit-identical, so the re-review fixes change no saved session's bake (C_Finale r51, r61, the other four Moonshot sessions included).
After the second re-review's fixes: **690 tests, OK (28 skipped), 197.8 s** (`suite/rr2/suite.log`); the whole Moonshot acceptance **24 tests OK, 155.1 s** (`fin/rr2/accept/acceptance.log`).
Bake comparison after the second re-review's fixes (`bakecmp/report_rr2.json`): unchanged, 55 bit-identical and the same 3 named changes; against the bakes before it (`bakecmp/report_rr2_vs_rr.json`) all 58 baked sessions are bit-identical.
After the Studio trial's fixes (2026-10-16): **693 tests, OK (28 skipped), 229.3 s** (`suite/studio_fix_full/suite.log`); bakes unchanged: all 58 baked sessions bit-identical to the round before (`bakecmp/report_studiofix_vs_rr2.json`), the same 3 named changes against the baseline (`bakecmp/report_studiofix.json`).

Moonshot acceptance (game data stays outside the repo):

```
ANIMMCP_MOONSHOT_DIR="~/Downloads/Projects/Moonshot" ANIMMCP_MOONSHOT_SESSIONS="$S/state" PYTHONPATH=server .venv/Scripts/python.exe -m unittest scripts.test_moonshot_acceptance -v
```
(7 tests, 19.0 s, after the review fixes; 10 tests, 39.9 s after M2; 16 tests, 72.6 s after the M3 review fixes (`acceptance_m3fix/run.txt`; the workflow class re-run after a test fix: 6 OK, 32.1 s). With `ANIMMCP_ACCEPTANCE_OUT` set, M2's numbers go to `<out>/m2/m2_measured.json` and the workflow's to `<out>/workflow/workflow.json`.)

## Status

| Milestone | Status |
| --- | --- |
| M1 game context, scene, `render_shot`, checks | built, reviewed, review fixes in and re-verified; the r51 / old-shot cell is not met as written (no back-to-lens note through the panel fit), so the brief's fallback was applied: a turned-away note, thresholds re-frozen as `m1-frozen-2`; item 5 (the r51 impact frame) waits on the user's decision |
| M2 context in the solve and checks | built and accepted; end-review, re-review and second re-review fixes in and re-verified (world plants: steps lift on the outer side and land on the foot's own side, ahead along a walk; short ones slide; plants release instead of closing steps; reports name hops, crossed or overlapping legs and fast steps; both coil plants pass; partner targets independent of the actor's own revision) |
| M3 fast, quiet edit loop | built, reviewed, review fixes in and re-verified; accepted on copies; the Studio import accepted in the user's scratch place (2026-10-16), where two Studio-path defects showed and were fixed (Studio trial, below) |
| M4 R6 assists | built and accepted (all items below); bake comparison clean |
| M5 clip chains, beat sheet | built and accepted; end-review and re-review fixes in (the retime keeps key poses on their beats and applies exactly what it offered; `place_markers=false` is a dry run; imports are all or nothing, edited clips put back; markers land on their frames; a second `fix_seam` does not compound) |
| M6 two-actor scenes, scene package | built and accepted; bake comparison clean |
| M7 web viewer | built, reviewed, review fixes in and re-verified; accepted (frames match render_shot at the samples) |
| M8 video reference to key poses | pipeline built, reviewed, review, end-review, re-review and second re-review fixes in (planted feet, root-relative tracks within 3 cm, convention checks, output-rate holds, no closing steps, a lifted leg turned at most 10 deg off the video's to clear the floor) and re-verified on 30 synthetic tracks (every limb within the brief's 25 deg); weight shifts still leave 13 of 135 plants hovering (reported `failed`); the spike and the acceptance wait on the user's estimator approval and reference video |
| Final run | re-run after the second re-review's fixes into `Moonshot\notes\animmcp\final_run\` (every part the brief lists, plus the workflow run and both stand-ins beside the 7.12 panel) |
| End review | done; eight major findings and the minor ones fixed (End review, below); a fresh re-review of those fixes found six of the eight partly fixed and a new major, all fixed (Re-review, below); a second fresh reviewer found four new defects in those fixes that blocked acceptance (three major) and minor ones, all fixed and re-verified (Second re-review, below); taste suggestions recorded separately |

## Waiting on the user (asked in the first message; none blocks the next milestone)

1. ~~Scratch Studio place for M3 and its name in Studio, plus permission to write to it.~~ Given 2026-10-16: the "Place1" Studio windows (not VFX_TEST); see Studio trial.
2. A 3-5 s reference video for M8, or one to download.
3. Approval: numpy (only if the renderer misses its budget); MediaPipe or onnxruntime + ONNX pose model for M8.
4. M1 item 5: accept the r51 impact frame as recorded (nothing measurable separates it), or ask for an impact-frame "fused silhouettes" check. With it: which old-shot stand-in reads as the 7.12 panel (`final_run\m1_matrix\stand_ins_vs_7.12_panel.png` shows both beside the panel; through the panel fit, the brief's definition, the caster is noted as turned away, not back to the lens, and the grip flag sits one sample past the threshold; `final_run\README.md`).
5. A re-capture that also samples both roots at every camera sample's story time (needs Studio), which would make x-ray and launch frames exact.

## M1

### Convention test (done first)

Probe `probes/m1_probe.py` (stored bake of each clip at the listed revision, sampled at fractional frames: slerp rotations, lerp root; canonical FK; `world = HRP * (p - (0, 3, 0))`), every frame each clip owns, all six parts:

| Clip | Frames owned | Max centre error | Max rotation error |
| --- | --- | --- | --- |
| C_Open r43 | 165 | 0.0014 (f141 Right Arm) | 0.26 deg (f79 Right Arm) |
| C_Finale r61 | 460 | 0.0010 (f617 Left Leg) | 0.22 deg (f597 Head) |
| V_Open r11 | 81 | 0.0013 (f30 Right Leg) | 0.25 deg (f77 Left Arm) |
| V_Flight r18 | 117 | 0.0013 (f95 Left Leg) | 0.25 deg (f94 Head) |
| V_Finale r14 | 427 | 0.0014 (f357 Head) | 0.26 deg (f315 Left Arm) |

Caster `Right ArmTip` vs `right_hand_end`: max 0.0014 (f158). Victim head centre vs `grip_point` while held: face grip max 0.0011 (f69), catch max 0.0013 (f255).
The stated conventions hold; no slip. Residuals are export reduction (0.7 deg / 0.002 stud tolerance) plus the fixture's rounding (1e-3 studs, 1e-5 rotation).

### Decisions

- The fixture's format tag is `moonshot-game-context/1`; it is read as-is as version 1 of `animmcp-game-context` (documented in `assets/docs/game_context.md`).
- Story-sampled root tracks are interpolated between samples with a Catmull-Rom position curve and slerped rotation. Reason: leave-one-out at 2h spacing shows Catmull-Rom at or below linear error in every slow-motion window except moonCoil.

### Readability thresholds: frozen before measuring anything else

Tuned only on synthetic cases and on C_Finale r61 through the current catch shot (sweep of every camera sample of shot `catch`, r 6.833-7.533, 43 samples, 2.5 s):
hand side 0.33-0.71, surface side 0.46-1.00, silhouette overlap 0.06-0.19, face cover caster 0.35-0.38 / victim 0.00-0.47, caster 77.4-78.7 deg from the lens and 41.4-41.9 deg off the victim's head (the brief's "about 78" and "41"), in frame caster 0.85-1.00 / victim 1.00.

Frozen as `m1-frozen-1` (`server/animation_mcp/readability.py`):

| Threshold | Value | Why |
| --- | --- | --- |
| held frame | story speed <= 0.3, freezes included | as proposed |
| contact samples | 24 per side, weighted by projected area | as proposed |
| contact hidden (flag) | either side < **0.25** | proposed 0.5 flagged the accepted r61 catch (hand side dips to 8/24 = 0.33 as the victim's right arm swings across); 0.25 is two samples below that minimum |
| silhouette overlap (flag) | > 0.4 in a held frame, or for >= 0.15 s real time | as proposed; r61 max 0.19 |
| face cover (note) | > 0.5 | as proposed; r61 max 0.47 |
| facing | torso within 45 deg of upright; back to lens (note) > 120 deg in held frames | as proposed; r61 78 deg |
| in frame (flag) | < 0.8 of the silhouette inside the image, measured on a 3x image plane | as proposed; r61 min 0.85 |
| turned away (note), added in `m1-frozen-2` | an upright subject more than **90** deg from the lens in a held frame, short of back to lens | the brief's M1 fallback (Re-review, 6): r61 through the current shot 77-79 deg, r51 through the panel fit 96-97 deg |

Definitions settled while tuning (before freezing):
- Contact, hand side: camera-facing surface of the limb's last 0.5 studs (end face plus four side strips), including the part sunk into the other body, so a 0.15 sink tops out near 70% (r61 freeze: 0.71).
- Contact, surface side: camera-facing surface of the other part, outside the limb, within 0.3 studs of that limb end. "Within 0.3 studs of the grip" measured from the hand point is empty for R6: every head-surface point within 0.3 of the hand point lies inside the 1x1 arm, so it was measured from the limb end instead.
- Facing: torso look vector and the direction to the lens/partner head, both projected onto the ground plane. This reproduces the brief's 78/41 deg on r61.

### What was built

- `game_context.py`: Roblox CFrame math, `Clock` (port of the game's TimeMap: `story`, `scale`, `real`, `held_spans`, and `Clock.build` from windows, which reproduces all 33 Moonshot segments and window times exactly), story-sampled `Track`, `CameraTrack`, and the format v1 loader.
- `scene.py`: durable revisioned scene records beside sessions (`<state>/scenes`), content-addressed blobs (`<state>/blobs`), clip bakes read from saved sessions (a `latest` record with no bake is solved in memory and never written), `ScenePoser.pose(s)` = `world_pose`, pins in dependency order (cycles refused), contacts, expectations, `verify_against_capture`.
- `raycast.py`: one ray caster: oriented boxes plus the R6 head cylinder (r 0.62, h 1.25), per-shape screen-bounds culling, depth/shape/face buffers and per-actor coverage at any depth.
- `readability.py`: contact visibility, silhouette overlap, face cover, facing, in-frame, expectations, flagged spans.
- `shot_render.py`: frame selection (real/story/window/held), scene/saved/inline cameras, shading with key+fill light, outlines, floor grid, contact markers and sample dots, labels, `crop_aspect`, `style="silhouette"`, and a camera-rate sweep for duration findings.
- Tools (`scene_tools.py`): `load_game_context`, `get_scene`, `list_scenes`, `update_scene`, `render_shot`, `verify_scene`; resource `animmcp://docs/game-context` (`assets/docs/game_context.md`).
- Tests: `scripts/test_game_context.py` (15 synthetic tests at first, 26 after the review: CFrame math, clock semantics, Catmull-Rom exactness, format validation, the convention test against independent Roblox `root * C0 * Transform * C1^-1` FK with root-3-studs and mirrored-X slips failing, pin spans at both edges, scene revision vs `latest`, render_shot frame selection/files/sweep/expectations, and the check arithmetic). `scripts/test_moonshot_acceptance.py` (5 tests, 7 after the review, skips unless `ANIMMCP_MOONSHOT_DIR` is set; copies the sessions into a temp state dir).

Renderer budget: 480x270 in pure Python, 0.36 s per frame (trace 0.02 s, shading 0.32 s, checks 0.02 s); 640x360 0.55-0.85 s. numpy not needed.

### Acceptance

1. **Convention test:** passes (table above), also through the tool (`verify_scene`, 0.3 s).
2. **render_shot at real 7.10 vs the current screenshot panel** (`probes/out/compare_710_band.png`: 16:9 render at the game's FOV 47.35, centre band cropped to the panel's 2.353:1). Placement matches: caster at frame left, victim lying to his right held by the head at his right hand, seen from high on the caster's right; the victim's raised arm and legs-to-the-right silhouette line up. Differences: our bodies sit about 17 px of 442 (4%) lower and about 4% further left, at a similar scale (within about 10%); the caster's legs run about 2% past the band's bottom edge, where the game's stop at it. The game screenshot's exact viewport/crop is unknown, which accounts for a few percent. The set, debris and the shock ring aren't rendered.
3. **Old-shot stand-ins.** The old 7.12 camera's numbers are gone, so two stand-ins are saved on the dev scene and in the acceptance test. Both are recorded with their limits.
   - **Wording stand-in** (`old_air_rush_standin`): position (5.8, 4.0, -280.5), look_at (-0.302, 4.5, -271.43), FOV 46. It follows the brief's words: 5.8 left, 1.0 above the HRP, 7.5 behind (37.7 deg round from straight behind toward his left), aimed 0.53 below the grip. Against the panel (`captures/moonshot_rework_sheet.jpg`) it is off by 0.07-0.16 of the frame (reviewer's `t_standin_marks.py`: caster head (0.54, 0.49) vs (0.66, 0.36), torso (0.55, 0.74) vs (0.71, 0.66), grip (0.50, 0.42) vs (0.57, 0.33)). Its back-to-lens note clears 120 deg by only 2.2-3.6 deg (1 stud in +X or +Z drops it); the grip flag holds across that grid.
   - **Panel-fit stand-in** (`old_air_rush_panelfit`, `probes/fit_standin2.py`): fitted to the panel's caster head and torso centres, head width and horizon, constrained to sit behind his left shoulder (15-75 deg round from behind). Result: position (5.22, 3.6, -275.532), look_at (0.816, 3.908, -270.066), FOV 70, i.e. 5.22 left, 0.6 above the HRP, 2.53 behind (63.5 deg round). Landmarks: head (0.683, 0.377) vs (0.661, 0.362), torso (0.692, 0.645) vs (0.71, 0.66), horizon 0.541 vs 0.54, head width 0.085 vs 0.072; the grip, not fitted, lands at (0.603, 0.34) vs (0.57, 0.33). The FOV sits at the fit's upper bound, so this is the best fit inside the constraint, not a recovered camera. Without the constraint the fit moves 7-11 studs to his left side (reviewer's re-run), where r51 shows the grip.
   - Neither can be exact: the old build's caster facing at 7.12 differed (the game notes say that shot "crossed the 180 line"), and the scene keeps r61's captured victim swing (only translation is re-pinned).
4. **The matrix** (thresholds frozen; catch window: 5 held frames plus a 32-sample camera-rate sweep each; `probes/out/matrix/m1_matrix.png`, `m1_matrix.json`, re-run after the review fixes):

   | Pose | Current catch shot | Wording stand-in | Panel-fit stand-in |
   | --- | --- | --- | --- |
   | r61 (fixed catch) | **Nothing flagged.** hand 0.33-0.71, surface 0.46-1.0, overlap 0.06-0.19, caster 77.3-78.7 deg from lens / 41.5-41.9 off partner | grip flagged (hand 0.00, surface 0.04; blocked by the caster's head and arm); overlap 0.43-0.50 flagged; back to lens 136-138 deg noted | grip flagged (hand 0.04, surface 0.25-0.46; caster head, victim head); overlap 0.26-0.34; 110-111 deg, no note (`m1-frozen-2`: noted turned away) |
   | r51 (reported catch, victim pinned) | grip flagged at r 7.10 and 7.33 (surface 0.21; hand 0.29-1.0); victim's own arms cover 51-53% of its head (note); caster 90.6-92.4 deg from lens, 28-30 off partner | **grip flagged** (hand 0.00-0.04, surface 0.29-0.42); **back to lens noted** (122-124 deg) | **grip flagged** in 12 of 32 sweep samples (hand 0.21-0.29; caster head and left arm); 95.8-97.2 deg, no note (`m1-frozen-2`: noted turned away) |

   What the camera caused: through either stand-in, even the fixed r61 pose hides the grip. What the pose caused: through the current shot, r51 dips under the grip threshold and turns the caster 13 deg further from the lens than r61. The brief's two candidate extra checks (arm angle to the view, hand-to-head screen gap; `probes/separate_probe.py`) do not separate r51 through the panel-fit from r61 through the current shot, so none was added at first: the grip flag already fires in every r51 cell.

   Re-review: the cell's expected result ("grip flagged as hidden; back-to-lens noted") is not met as written through the panel fit, the brief's own stand-in: the caster stands 95.8-97.2 deg from the lens, short of the 120 deg note, and the grip flag rests on one sample (5 of 24 where 6 clear it; with 48 samples the hand's lowest share is exactly 0.25 and it no longer flags). So the brief's fallback applies. The caster's angle to the lens separates r51 through the panel fit (95.8-97.2 deg) from r61 through the current shot (77.3-78.7 deg). A held, upright subject turned past side-on (more than 90 deg) is now noted `turned_away`, and the thresholds were re-frozen as `m1-frozen-2` (one added note; every other value unchanged). Through the panel fit, r51 is now noted as turned away. r61 through the current shot still shows nothing. The final run's README records the cell as not met as written and gives every cell's grip margin. What the note cannot do (second re-review): through the panel fit r61 stands 110-111 deg from the lens and reads exactly like r51, so that stand-in cannot tell the two catches apart; through the current shot r51 is noted too, 0.6 deg past the line; and a 1-stud move of the panel-fit camera takes r51 below 90 deg (the reviewer's probe). The README says the first two.
5. **Overlap: not met; waits on the user.** A camera behind the victim looking back along the arm flags overlap (r61 0.73-0.80, r51 0.46-0.49; acceptance test). **The r51 impact frame is not flagged.** Through a profile stand-in matched to the round-2 "6.95 catch, impact frame" panel (camera (11, 4.5, -276) -> (0, 4.3, -271.5), FOV 50; `probes/out/impact/silhouette_compare.png` reproduces the panel's shape) the overlap is 0.056 (0.03-0.14 through the current shot; the reviewer measured the same). The panel's bodies merge because the impact frame draws both flat white and they touch at the grip; the game's `ImpactFrame.luau` says the fused blob was fixed with outlines. A shared-contour measure doesn't separate it either (r51 profile 0.12-0.13 vs the accepted r61 shot 0.14-0.21). The first draft recorded this as "not measurable" under an escape clause the brief gives for a different item; the reviewer was right that the item is unmet. The decision is the user's: accept as recorded, or ask for an impact-frame "fused silhouettes" check.
6. **Synthetic tests** pin each check's arithmetic (above), now 26 tests in `scripts/test_game_context.py`.

### Fresh review (M1)

A fresh subagent got the M1 section, its acceptance list, the data/Studio/test rules and the scratch paths, and ran everything from its own harness (`animmcp-scratch/review_m1/`, report in `REVIEW_REPORT.md`). It reproduced the convention numbers, the exact clock, every matrix cell, the facing angles and the renderer speed, and found the following. Each fix has a test; the reviewer's scripts were re-run against the fixed tree.

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| 1 | Cameras blended across shot cuts (hold edges of all three x-ray windows; story-time renders of 6 beats, including the catch at s 3.3) | `CameraTrack.is_cut` (the shot name changes and the step is a jump or turn far above its neighbours); inside a cut interval the frame switches at the one clock event in it (window edge or beat), else at the interval's end. Never blends across a cut | `t_xray1.py`, `t_cut_render.py` re-run: hold end renders the xray1 camera; story 3.3 is the real catch camera, no false in-frame flag. Unit tests `CutsAndHolds` |
| 2 | Image and checks disagreed out of frame: no frustum test on contacts; an actor with zero pixels was never flagged | contact samples outside the view count as hidden ("out of frame" blocker); subjects = actors in an active contact plus actors partly in view; a subject wholly out of view is flagged "X is out of frame" | `t_edge_camera.py`: looking away gives hand 0%, surface 0%, both flagged. Unit test `test_a_contact_outside_the_frame_is_hidden_and_its_bodies_are_flagged` |
| 3 | A frozen beat asked for by story time was "not held" | `held_at(clock, r)`: story speed on either side of r <= 0.3 | `t_story_held.py`: story 3.3 now notes back-to-lens like real 6.9085. Acceptance test `test_the_frozen_catch_beat_by_story_time_is_the_catch_camera_and_held` |
| 4 | The stand-in result was weaker than recorded | second, panel-fit stand-in; both reported with their errors (item 3) | matrix re-run; acceptance test `test_matrix_r51_panel_fit_stand_in_flags_the_grip` |
| 5 | Impact-frame item unmet | recorded as unmet; the user's decision | item 5 |
| 6 | Expectation validation holes | unevaluated check names removed from `CHECK_NAMES`; window names checked against the clock; actor checks need an actor; contact checks need a known contact | `t_edge_names.py`, `t_edge_names2.py` now raise clear errors. Unit tests |
| 7 | Review tools wrote clip sessions (solving an unbaked `latest`) | a `latest` record with no bake is solved in memory (FallbackEngine, cached on file mtime and size) and never written; provenance says `solved_in_memory` | `t_latest_solve.py`: no new revision, `r53.json` untouched. Unit test asserts every session file is byte-identical after a render |
| 8 | The 0.15 s overlap rule ran only inside window/held sweeps; `sweep=True` with times was ignored silently | `sweep` accepts `true` (the selection's windows or held spans), `[r0, r1]`, `{shot}` or `{window}`; `sweep=true` with nothing to sweep raises | `t_sweep_flag.py` raises with the options named. Unit test |
| 9 | Rebuilding an identical scene bumped the revision | `custom_cameras` always present; the revision bumps only on a content-digest change | `t_scene_record.py`: rebuild keeps revision 1. Unit test |
| 10 | Minor: `max_frames=0` divided by zero; NaN times; revision `true` taken as r1; shapes behind the lens not culled; missing unit tests | `max_frames` 1-64 validated; non-finite times refused; booleans refused as revisions; screen bounds cull shapes behind the lens; tests added for the duration rule, back-to-lens, in-frame, cuts, and the rotation-order and joint-basis slips | unit tests |

Taste suggestions (recorded separately, as the brief asks):

| Suggestion | Done? |
| --- | --- |
| Overlay text covers the actors at 480x270; long flags clipped | done: header and footer bands outside the image, wrapped text |
| `held=True` drops picks silently (the launch freeze is never rendered) | done: freezes and one pick per held span are kept first; `picks_left_out` reports the rest |
| `held=True` over the whole cinematic takes 86 s | now 25.9 s for 12 frames plus a 302-sample sweep (`probes/held_whole.py`; behind-lens culling) |
| Expectation findings one per sample | done: spans with the worst value |
| Blocker names repeat | done |
| "only 80%" shown for 0.798 | done: floored |
| Keep "one ray caster" true | done: equivalence test (image pass vs the check intersector, every third pixel, 0 mismatches) |
| What-if renders should carry the stale-pin note | done: `pin_note` |
| `beyond_measured_extent` dropped from the compact result | done: `in_frame_beyond_measured_extent` |

Nobody here could verify: that the thresholds were frozen before other measurements (a process claim; the record is this file); positions between story samples against game truth (needs a re-capture); the screenshots' exact viewport, crop and shake; the old build's camera and root track at 7.12.

### Measured limits

Root-track interpolation between 60 fps story samples (leave-one-out at 2h, scaled to h: /8 cubic, /4 linear), per slow-motion window, `probes/interp_probe2.py`:
caster exact everywhere except xray2 (dash, 0.063 est.); victim grab 0.003, coil 0.003, xray1 0.14, xray2 0.09, xray3 0.10, catch 0.09 (the catch is pinned, so only rotation comes from the track), moonCoil 0.03, launch 0.25, moon (teleport to the moon at 6.95) not interpolable.
So between story samples the 0.05-stud target holds in the grab, coil, catch and moonCoil windows, but not in the x-ray windows or at launch. A re-capture that also samples both roots at each camera sample's story time would make every camera-clock frame exact (open issue below).

Revised in M6: Catmull-Rom tangents let a body that stops dead overshoot between samples. The victim hits the moon at s 6.95 after moving 176 studs per sample; between the next two samples, both at the impact, the curve swung out **11.06 studs** and back, and the 0.3x moon hold would have shown it. Tracks now use limited tangents (`game_context.limited_tangent`): the central difference, 0 where the steps change sign or one is zero, at most 3x the smaller step. Catmull-Rom is unchanged on smooth motion, and the quadratic-exactness test still passes. Leave-one-out again (`probes/interp_probe3.py`, est@h): caster unchanged (xray2 0.031, was 0.029); victim grab 0.002, coil 0.013 (was 0.002), xray1 0.14, xray2 0.09, xray3 0.10, catch 0.064 (pinned: rotation only), moonCoil 0.019 (was 0.031), launch 0.232 (was 0.249). Past the moon impact: **0.0 studs** (was 11.06). The whole Moonshot acceptance still passes.

## M2

### What was built

- `scene_context.py`: `set_scene_context` stores in the plan (so in `source_hash`) the scene id and revision, actor, clip start, floor, HRP offset and blob hashes of the captured root track, the clock and each pin's partner target points, with the partner clips' revisions and source hashes. `resolve_context` gives per clip frame the captured root, the pin targets and the derived tags; `world_roots` re-derives a held body's root from the session's own current pose every solve.
- `span_tags.py`: authored tags (`set_span_tags`) merged with derived ones; `context_checks.py`: world foot slide, world ground clearance, world lock slide, and the slow-motion-hold readability checks for `critique_motion`.
- `world_feet.py` (`plant_feet_world`), `sockets.py` (`export_socket_tracks`), polish (`root_dynamics`, legs in airborne/held spans, `protect_markers`), partner targets in `set_object_constraints`, `update_marker` / `remove_markers`, staleness on every result (`scene_context`).
- Engine order: FK and layers -> world roots -> polish (root folded in, then out) -> world plants -> IK, locks, contacts. The Blender engine bakes the reference solve's dense keys; polish, world plants and the context are cleared from the program it sends (the daemon's direct path solves them through the fallback first).
- Reference: `assets/docs/game_context.md`, section "Solving a clip in its context".

### Decisions

- A pinned body's root is re-derived from the session's own current pose at solve time (rotation from the captured track, translation from the pin), not snapshotted. Reason: that is the game's runtime pin, and it keeps "a session never depends on its own revision" true while edits to the held body still pin correctly.
- With a context, feet and ground are measured in world space on the game's floor for every frame; without one, authored tags make those checks skip their frames. Reason: world space is what the audience sees; tags only matter where there is no world truth.
- Polish legs ease in and out inside their airborne/held span, not outside it. Reason: a foot that lands on the span's last frame must not keep swinging on the floor (a tag must not act outside its span).
- World planting (rigid R6 legs): the bottom centre stays over the spot and the Torso puts the box's lowest corner at the clip's own touch height. A step swings the rigid leg out about the hip (the pendulum kick of R6 walks) so its lowest corner rises 0.2 studs mid-step (`STEP_LIFT`) and lands on the new spot; the earlier pivot shuffle slid along the floor and the checks skipped it (end review, major 4). Feet are scheduled together so they alternate; step length follows the turn rate (2 frames to 0.2 s); the reach limit follows the authored stance (a wide low coil keeps its width); each plant closes with a step back to the authored foot (still lifting) while the Torso, then the legs, blend back, so the clip continues without a jump. The slide checks skip a step's frames only while the foot is actually up. A plant fails when a planted foot slides or stands off its spot's floor by more than 0.1 studs, or the twist passes the limit (`failed_because`).
- A world plant may not overlap a foot lock on the same leg or a held span (refused with the reason); the clip's own locks over a turn are what slide, so the workflow replaces them.

### Acceptance (Moonshot, copies; `scripts/test_moonshot_acceptance.py::MoonshotContextAcceptance`)

1. **World feet, C_Open coil turn (s 0.60-0.95).** The game spins the caster on the spot there, accelerating through 490-750 deg/s (the whole spin runs s 0.25-1.40, peaking at 985 deg/s). The clip's four canonical locks over the turn were replaced by world plants on both feet. Planted frames slide 0.00002 studs at most (target 0.1); twist peaks at 34.3 / 24.8 deg (limit 45); steps right f38-41, 45-47, 51-57, left f40-43, 48-57 (alternating; the last ones are the closing steps). Recorded limits: a planted foot hovers up to 0.195 studs while the other steps (rigid legs at that spin rate cannot keep both corners on the floor), and the Torso moves up to 0.29 studs from the authored height. World foot slide over the whole clip falls from 28.0 / 27.4 studs to 18.6 / 19.9 (the rest of the spin, s 0.25-0.60 and 0.95-1.40, was not planted). Visual check: `probes/out/coil/coil_footprints.png` (top view: authored feet trace circles, planted feet hold spots and step) and the low-camera sheets beside it (no foot through the floor; the last frame equals the authored pose).
   Synthetic turning root (180 deg/s, `test_scene_context.WorldFeet`): slide 0.0, twist 44.4 deg, feet alternate, no world-slide finding afterwards, no floor penetration.
2. **Socket tracks.** `Right ArmTip` from C_Open r43 and C_Finale r61 (re-solved copies), read through the generated Luau sampler under Lune and composed with the fixture's root track, against `right_hand_end` at all 625 story samples: **max 0.00091 studs** (target 0.05). Unit test: Luau sampler vs the Python sampler at 7 times (including fractional and out-of-range) within 1e-3.
3. **Root-driven dynamics, V_Open whirl (s 1.05-1.35).** With polish overlap 0.6 (the clip's own), regions arms 0.8 / legs 1.2, max_angle 20 and the scene's partners pinned to the captured revisions: hands' and feet's mean distance from the spin axis (the caster's root) exceeds the authored pose's at every frame (min +0.024) and by **+0.101 studs on average** (max +0.156; proposed 0.1). Peak offsets: arms 19.95, legs 20.0, head 9.85 deg (within max_angle). The clip's own settings alone measured +0.079 in the M2 prototype.
4. **Span tags.** Tag edges are tested on both sides for deliberate_snap (pops), airborne (ground clearance) and game_driven_root (craft skating); derived tags on synthetic roots match their thresholds exactly (airborne from the first frame above floor + 3.2; held = pin span [start, end)).
5. **Engine agreement.** `test_scene_context.EnginesAgree`: the Blender transport replays world plants, root dynamics and a partner target to within 1e-4 deg and 1e-9 studs.
6. **Bake comparison** (`animmcp-scratch/bakecmp/`: `bake_sessions.py` run once with `baseline/server` and once with `server` on copies of all 55 saved sessions plus the six Moonshot revisions; `compare_bakes.py`, `report_m2.json`): **58 sessions bake bit-identically** (max rotation 0.0 deg, max quaternion component 0.0, max root 0.0); 3 records hold no plan in either version. No M2 feature changes a bake without a context. The Moonshot stored bakes (Blender) match today's re-bake within 0.0001 deg and 0.00001 studs.

## M3

### What was built

- `edit_poses` (`pose_edits.py`): beats=[...] or from_beat..to_beat; `set {path: value}`, `add {path: delta}`, `remove [path]` for body-control fields (`pelvis.turn`, `right_hand.at`, ...), `joints.<joint>`, `root_offset`, `time`, `ease`, `hold`; one compile and one revision. Effective values follow the solve's own grouping (fixed after the review): pelvis turn/lean/tilt, spine turn/lean/tilt and head turn/nod/tilt are each one rotation (a beat naming any field sets all of them, the missing ones 0; a beat naming none holds the latest earlier one, which an explicit key or library pose ends); `pelvis.offset` is its own position; hands and feet carry as whole controls; `joints.X` reads the beat's Euler or quaternion key (as Euler), else the latest earlier one. A set/add on a beat that holds a rotation copies the held fields in first, so only the named field changes. Turn or nod on a look_at head keys it by turn and nod from the aimed angles; setting a limb's at/direction/planted/free switches its mode. Removing the last field of a rotation makes the beat hold the earlier one, and the result says so (`notes`). Values are read from the plan as it was before the call, so a delta is added once per beat. `edit_pose` is unchanged.
- Report only what changed (`warning_ledger.py`, `Session.ledger`): every compiler warning, finding and craft note has a stable key with no measured numbers and no ordinals: kind (+ check where one gate runs several), subject and beat (`compile:aimed:right_hand@catch`, `weak_impact:hold:right_hand@h2_strike`, `craft:power:chain_order:right_hand@h1_strike`); craft notes map to beats through the moment they are about (their `time`); items sharing a key are one item (worst measure, highest severity). Worsened = the measure moved the bad way by more than 25% (per check: a smaller speed contrast or wind-up is worse) or the severity rose; measures that are not numbers count only by severity. Every craft note is keyed, not only the ten shown. The baseline is the parent revision: stored keys from this code (ledger rows carry the implementation hash), else computed from the parent's saved snapshot; a session opened by new code saves its bumped revision before anything edits it, so the parent is the plan it was opened with. A missing or unreadable baseline is reported (`warnings_baseline`, `changes.baseline`), not treated as "everything is new" silently. Edit and solve results return `warnings` (new), `warnings_worsened`, `warnings_resolved`, `warnings_unchanged` (a count), `support_moves` (R6 body moves of 0.05-0.25 studs that are new or grew). `critique_motion` keeps the mechanical status and every fail in full, shows other findings and up to 10 craft notes in full only when new or worsened (`craft.more` counts the rest), and lists the unchanged ones by key. `verbose=true` returns everything.
- The session registry keeps a tool's compact single-line JSON compact.
- Stable-path import (`import_animation_to_studio`): `target_path`, `name`, `replace` (rebuild an existing KeyframeSequence in place: same instance, references survive, non-keyframe children kept), `dry_run` (Studio untouched; the exact payload goes to `<export>/<session>/r<rev>/studio_import_dry_run-<target>.json`, one file per target, and the result is that file plus a summary), `expected_place` (checked in Studio before any change), attributes `AnimMCPSession`, `AnimMCPRevision`, `AnimMCPSourceHash`, `AnimMCPImportedAt`. Without the new arguments nothing changes (ServerStorage/AnimMCP/<session>/<name>_r<rev>_<hash12>, which a default dry run now names exactly). Luau: `IO.importSequenceAt` in `roblox/AnimationIO.luau`.
- Live swap (open item, built): `live=true` during Play swaps the sequence in the running Server datamodel and queues the Edit write (`<state>/studio_pending_imports.json`); `apply_pending_studio_imports` writes it once Play has stopped.
- Docs: `edit_poses` is in the quickstart's loop and the server instructions; `support_moves` in the R6 limits.
- Fixed in passing: `render_shot` contact sheets cut off frames that carried an extra check line (regression test added).

### Decisions

- A saved revision still names its plan when new code opens it: the scene shows r52, opening it under new code bumps it to r53 (same plan), and `edit_poses(expected_revision=52)` is accepted until the plan changes. Reason: the brief's six calls pass the revision the scene showed; the bump is a re-solve, not an edit.
- The bumped revision is saved before the call runs. Reason: the edit's baseline is then the parent snapshot the brief names, with the opened plan in it, never a stale file at that number (the user's own r53 in a copied history).
- `dry_run` returns a file and a summary, not the payload inline. Reason: the payload is about 220 KB for C_Finale, too large for a tool result; the file holds it exactly.
- `remove` deletes the field; when that leaves a rotation unnamed, the beat holds the earlier one (as the solve does) and a note says which values. Reason: the brief defines remove as deleting a field; the note keeps the solve's carry visible. Use set 0 to zero a rotation.

### Acceptance

1. **Against the real history** (`MoonshotWorkflowAcceptance`, scratch copy of C_Finale r52 as the current record, with the user's r53 and r54 present as the brief's whole-folder copy would have them): one `edit_poses` on ready, catch, shudder, shudder_back, still, hold_end with `add {"pelvis.turn": 14, "right_hand.at": [0.65, 0.05, 0]}` reproduces r58 within **0.4 deg** (shudder: the hand-made edit used +13.6) and **0.0141 studs** (targets 0.5 deg, 0.02 studs); lean, tilt and offset identical to r58 on all six beats.
2. **Quiet result:** **1,175 bytes** (target 1,500); `warnings` empty; **5 worsened** by key with before/now (the rigid arm's aim error grows on ready, catch, shudder_back, still, hold_end, as in the hand-made r58); **18 unchanged** counted; support moves shudder 0.0927 and shudder_back 0.0767 studs. The baseline is the opened r52 (saved as r53 before the edit; checked).
3. **Studio:** replace-in-place, references, attributes, the place guard and refusals verified under Lune against a simulated DataModel; dry run and Edit/Server call sequence verified with Studio mocked. **Run in the user's scratch place (2026-10-16):** the import lands at a stable path with its attributes and a re-import replaces it in place (Studio trial, below).
4. **The target workflow, six calls and no others** (`workflow/workflow.json`): `load_game_context` -> `render_shot(window="catch")` -> `render_shot(camera=stand-in)` (**grip flagged, back to the lens noted**) -> `edit_poses(expected_revision=52)` -> `render_shot(window="catch")` (**nothing flagged**) -> `import_animation_to_studio(dry_run=true, target_path="ReplicatedStorage.Moonshot.Clips", name="C_Finale", replace=true)`. The first version of this test made an uncounted `get_session_status` call (which saved r53 and hid finding 2 below); it is gone and the count is asserted exactly.
5. **Bake comparison after M3** (`bakecmp/report_m3.json`): 58 sessions bit-identical to the baseline; 3 records without a plan.

### Fresh review (M3)

A fresh reviewer ran the suite (547 OK), the Moonshot acceptance (15 OK), diffed every tool's signature and result keys against the baseline (only additions), and probed edge cases with its own scripts (`animmcp-scratch/review_m3/`). Verdict: needs revision. Findings and what was done:

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| 1 | `critique_motion` crashed after an edit when a craft note's measure was a dict (the power-chain order note on R15 combos) | measures that are not numbers count only by severity | `LedgerFixes.test_critique_after_an_edit_on_a_combat_combo_with_a_power_chain_note`; probe on 6 R15 combos: no crash |
| 2 | Baseline read from disk by revision number: in the literal workflow the parent (the bumped r53) was never saved, so the result was 3.7 KB with every warning "new" (only r52 copied), or diffed against the user's own r53 (whole folder copied); passing 52 conflicted; the acceptance hid it with an uncounted call | bumped revision saved before the call; pre-bump revision accepted until the plan changes; ledger rows tagged with the implementation hash; unavailable baseline reported | `LedgerFixes.test_an_edit_on_a_session_opened_by_new_code_diffs_against_the_plan_it_opened` (decoy history), `...without_any_saved_history...`, `...unreadable_parent...`; acceptance item 4 |
| 3 | `add`/`set` looked back field by field, unlike the solve (held lean/tilt dropped to 0; a named rotation's missing field read from an earlier beat; turn on a look_at head silently ignored; remove reverting to earlier lean/tilt silently) | effective values follow the solve's grouping (above) | `CarriesLikeTheSolve` (each case compared with a plan written out in full: < 0.01 deg) |
| 4 | Worsened inverted where a smaller number is worse (speed contrast, wind-up, ...) | a worse-direction per check | `LedgerFixes.test_worse_follows_each_checks_direction` |
| 5 | Notes past the 10 shown were reported resolved | every note keyed; the display caps separately | combat-combo test above; probe: no false resolved |
| 6 | Ordinal suffixes (`#2`) and keys that moved with a hold edit | subjects and checks on findings and notes, merging instead of ordinals; notes keyed by their moment | `LedgerFixes.test_keys_carry_no_ordinals...`, `...keys_by_its_moment...` |
| 7 | `add joints.X` ignored quaternion keys | reads them as Euler | `CarriesLikeTheSolve.test_add_to_a_joint_keyed_as_a_quaternion` (30 + 2 = 32 deg) |
| 8 | The support-moves test could not fail (empty list) | a 20 deg hip turn on planted R6 feet: 0.077 studs | `ReportOnlyWhatChanged.test_support_moves_are_surfaced` |
| 9 | Swallowed baseline errors; dry-run docstring; dry runs overwrote each other; default dry-run target was a template; `edit_poses` docstring and missing docs | each fixed (above) | `StablePathImport.test_dry_run_never_touches_studio_and_returns_the_payload` |

Also found while fixing: `edit_poses` has a parameter named `set`, which shadows the builtin inside the tool (caught by a probe; the tool body avoids `set(...)`).

Taste suggestions (recorded, not acted on):
- The quiet critique of C_Finale is still about 9 KB, mostly unchanged `stats` (5 KB) and `constraint_metrics` (2.4 KB). Trimming them in quiet mode would change result keys beyond the warning diff the brief allows; left for the user to decide.
- The first critique after an unsolved parent costs about 5.5 s (the parent is solved to key it); later ones about 0.5 s.

## M4

Built in a scratch copy of the package while the M3 review ran (the repo stayed frozen), then ported with patch scripts (`animmcp-scratch/patches/patch_*_m4.py`, applied in order body_pose, tools, workbench_helper, selfcollision, hold_gaze, docs) on top of the M3 fixes; the ported files that M3 did not touch are byte-identical to the scratch build.

### What was built (all opt-in; nothing changes unless asked)

- **Reach query** (`query_reach(hand, target, beat | time)`, `assists.py`): reachable or not, the shoulder, the arm length (a rigid R6 arm only points, so its hand lands exactly on one distance, 1.581 studs), the shortfall (+ too far, - too close) and, when it cannot reach, the smallest torso rotation that helps, stage by stage, then the root translation that finishes it (what `assist` would add). **Envelope overlay:** `render_preview(reach_envelope=["right_hand", ...])` draws each hand's reach around its shoulder in the review views.
- **Rotate before translate:** `body.right_hand.assist: true` turns or leans the torso within limits (turn 45, lean forward 30, back 15) before moving the root, until the hand reaches; R6 turns the Torso (the pelvis), R15 the spine, then the pelvis, then the root. `assist: "rotate"` never moves the body. Each beat's control reports `assist` {before, stages [{joints, turn, lean}], root, after}. A torso keyed explicitly at the beat is skipped (reported).
- **Look-at distribution:** `body.head.distribute: true` turns the head to its limits (80 turn, 60 down, 50 up) and gives the torso the rest (within turn 90), reported as `torso_added`. **Per-frame gaze:** `hold_gaze(from_beat, to_beat, target | target_partner)` holds the head on a fixed or partner point every frame with the existing `aim` constraint, instead of interpolating look_at between keys; the target is lowered by the eyes' height above the head pivot, so the line from the eyes meets it.
- **Self-collision fixes:** each `self_collision` craft note carries a fix: the smallest rotation of the limb about its proximal pivot (shoulder or hip) that leaves the part 0.05 studs clear of the other part over the colliding frames (axes across the limb: straight away from the other part first, then 24 around it; 2 degree steps to 90, then bisection), as an additive pose layer eased in and out over 0.1 s. Its id `clear_self_collision` appears in `available_fixes`; `repair_animation` applies it (auto included) and its re-critique includes craft (`craft`, `remaining_craft`).

### Decisions

- The search over (turn, lean) runs along 36 directions inside the limit box and bisects to the reach band; the smallest rotation wins. Reason: rigid arms make reach a band, not a point, so a gradient method has nothing to follow.
- `hold_gaze` lowers the target by the eye offset rather than adding an eye-aimed constraint. Reason: the aim constraint (both engines) turns the head about its pivot; the offset makes the gaze exact for an upright head with no new solver code.
- The fix is a pose layer, not an edit of the beat's body controls. Reason: it applies over a span of frames (between keys too), stays editable by id, and leaves the authored poses as they were.

### Acceptance (synthetic R6/R15 fixtures, `scripts/test_assists.py`, 10 tests; numbers from `animmcp-scratch/probes/out/m4n/m4_numbers.json`)

1. **Reach query agrees with the solver on 20 random targets** (R6): the query's shortfall equals the solver's error to 0.000000 studs on all 20 (all beyond a rigid arm's single distance); with `assist`, all 20 reach (error at most 0.0001).
2. **R6 rotate before translate:** a target 0.951 studs out of reach: the Torso turns -37.5 deg (the best turn there, within the 45 limit), then the root moves (0.494, 0.338, -0.366) for the rest: reached. `assist: "rotate"`: the same turn, 0.702 studs left, no body move. Within the Torso's reach (another target): turn only, no root.
3. **R15 rotate before translate:** a target 0.422 studs out: the spine (UpperTorso) leans to its 30 deg limit (turn -5.3), the pelvis (LowerTorso) adds turn 2.5 and lean 6.8, and the hand reaches with no root move.
4. **Look-at distribution** (R6): a target about 140 deg behind: head at its 80 deg limit, Torso adds -60.2 deg, gaze error 0.0 deg (60.2 deg without distribute, status `limited`).
5. **Per-frame gaze:** while the body turns 60 deg and moves 3 studs, look_at interpolated between keys drifts up to 4.99 deg off the target; `hold_gaze` stays within 0.000001 deg at every frame. Replacing a gaze keeps one constraint.
6. **Self-collision fix** (R6): the Right Arm passes 0.582 studs into the Torso; the fix is a 56.1 deg rotation about the shoulder; after `repair_animation(auto=true)` no self_collision note remains.
7. **Defaults unchanged:** `assist: false` and no assist bake identically; the bake comparison after M4 (`bakecmp/report_m4_repo.json`, repo code with the M3 fixes): 58 sessions bit-identical to the baseline, 3 records without a plan.
8. **Both engines:** a session with assist, distribute, the repair's pose layer and a `hold_gaze` aim constraint is sent through the Blender transport and replayed in the fallback: identical within 1e-4 deg (under Blender, programs with pose layers or constraints are solved by the same reference solver and baked as dense keys).

## M5

### What was built

- **Chains** (`chains.py`, tools in `chain_tools.py`): each actor's clips in play order are a chain; seams are marked per actor in the scene record (`update_scene(seams=...)`, `load_game_context(seams=...)`; a rebuild keeps them).
  - `check_chain(scene_id, actor?, clip_revisions?)`: the handoff is the incoming clip's start on the story clock; an outgoing clip that ended earlier holds its last frame. Per joint: pose angle (flag > 1 deg) and the change of angular velocity across the seam (outgoing backward difference, incoming forward difference, clip seconds; flag > 60 deg/s). Also the clip root's offset, the largest world-space part jump (pins and game root included), and, with the game's camera, whether it cuts within a sample of the handoff, the actor's in-frame share and on-screen height, and the clock speed. Cut seams: the same numbers as notes. Unmarked seams: checked as continuous, plus a note asking for a mark. The full per-joint report goes to `<scene export>/chains/seam_report.json`.
  - `fix_seam(scene_id, seam, mode, duration, root, side)` (session tool, on the session playing the side to change): inertialization. The clip keeps its own motion plus an offset that starts as its difference from the other clip and settles to zero offset, velocity and acceleration over the span. `blend` matches pose and angular velocity: offset = x0 * (1 - 10u^3 + 15u^4 - 6u^5) + v0 * T * (u - 6u^3 + 8u^4 - 3u^5), which has slope v0 and no acceleration at the seam. `copy` matches the pose only, settling by the next key pose. Written as an override pose layer `seam:A>B`, replaced on a second call; the result re-measures the seam with the session's new solve standing in.
  - `render_chain(scene_id, actor)`: per seam, frames across the handoff on the real clock (slow motion shows more of it) through a camera that keeps its direction and follows the actor's root; the incoming first frame with the outgoing pose drawn over it as box edges; and the fastest joint's speed across the seam.
- **Polish under override layers:** an override pose layer is the pose where it holds, so overlap springs and breathing fade out under its weight, per joint. No saved session has an override layer (checked across all 61 records), and the bake comparison is identical.
- **Beat sheets** (`beat_sheet.py`):
  - `import_beat_sheet(scene_id, sheet | path, aliases, place_markers, retime)`: the sheet becomes the scene's clock (windows resolved as the game's TimeMap does; resolved values the sheet carries must agree within 1e-6, and are kept as given) and clips move to its starts. Each clip owns story time from its start to the actor's next clip. Owned beats become markers at clip time; an existing marker matched by name (ignoring case and separators, or through aliases) moves there when more than half a frame off and keeps its beat; otherwise one is added on the nearest key pose. Key poses named like a beat and more than a frame off are reported.
  - `changes` diffs the sheet against the scene's (beats added, removed, moved; clips; windows; story_end). Clips with key poses off get a retime offer, a warp of the clip's time: key poses that sit on a beat ride it (they stay, or follow a beat the sheet moved; `beat_riders`), named key poses move onto their beats unless that would carry them past or onto a rider (`left_out`, with the reason), and each offer is tried on a copy before it is made (`applicable`, `why`, `would_leave_off`). `retime=true` applies the applicable offers, a list of clips those clips' (an inapplicable one refuses the import); it uses `warp_plan`: every time in the plan moves (beats, marker offsets, pose-layer keys and weights, object keys, span tags, world plants, gameplay root keys), key poses stay key poses, and a squeeze onto one frame is refused. Every clip is worked out before any session is edited (end review, major 5: the first offer dragged C_Open's `coil` key off coilPeak, f57 to f60, reported nothing, and a failing multi-clip retime left C_Open edited). Clips with hit pauses are pointed to `retime_animation`. Aliases are kept for the next import.
  - `export_beat_sheet(scene_id, out_dir)`: `beat_sheet.json` plus `Beats.luau`, shaped like the game's Beats module: beats as fields, `Beats.clips`, `Beats.windows` with `at = Beats.<beat>` where one beat has that exact time, then the resolved timing and any extra keys.
- Docs: "Chains and beat sheets" in `assets/docs/game_context.md`.

### Decisions

- Seams live in the scene record, per actor. Reason: the handoff is a time on the scene's story clock, and the scene already orders each actor's clips. A separate chain record would duplicate the placements.
- `fix_seam` is inertialization, not a crossfade to the other clip's motion. Reason: the victim's seams match in pose but not in velocity. A crossfade to the outgoing clip's motion carried on by its exit velocity first left 129 deg/s, then, with a flat start, swung the arm about 180 deg and whipped it back (8,235 deg/s peak in the preview strip). The offset form gives a follow-through that settles: 2,581 deg/s peak, the clip's own range.
- Polish fades under override layers. Reason: polish springs start at rest at a clip's first frame and lagged the fix (63 deg/s left on the incoming side; 1.2-1.5 deg of end pose on the outgoing side). With them quiet under the fix: 6.8 deg/s.
- Names match ignoring case and separators. Reason: the game's beats are camelCase (`moonCoil`), the clips' markers PascalCase (`MoonCoil`), beat ids snake_case (`moon_coil`).
- A matched marker moves only when it is more than half a frame off. Reason: sub-frame moves (V_Flight's Impact2 by 0.2 frames) would add revisions without changing the exported frame.
- The retime keeps key poses (warping the plan's times) instead of offering `retime_animation`. Reason: `retime_animation` resamples into dense frames, which would end editing by body controls on clips such as C_Finale.
- Camera evidence reports the actor's on-screen height. Reason: "in frame" alone overstated a pop that is 4% of the frame tall.

### Acceptance (Moonshot, copies; `MoonshotChainAcceptance`, 4 tests, 9.5 s; numbers in `acceptance_m5/m5/m5_measured.json`)

1. **The victim chain's seams are measured** (`victim_seam_report.json`):
   - V_Open>V_Flight (continuous): pose 0.0 deg; angular velocity changes by **1,511.9 deg/s** (Right Arm; all 6 joints over 60), **flagged**. The game camera does not cut (spin>chase1); the victim fills 43% of the frame. The most visible hitch.
   - V_Flight>V_Finale (continuous): pose 0.0 deg; **1,776.4 deg/s** (Right Leg), **flagged**. Notes: the camera cuts here (catchApproach>catch); the clock is frozen, then runs at 0.25x (444 deg/s on screen).
2. **The caster's C_Open>C_Finale (cut):** notes only. 109.4 deg (Right Arm), 146 deg/s, clip root 0.608 studs; C_Open's last frame holds 0.65 s before C_Finale starts. The camera does not cut (chase3) and the caster is in frame, 3.8% of the frame tall ("on screen (small)").
3. **fix_seam** on V_Flight (blend, 0.25 s): **1,511.9 -> 37.1 deg/s**, pose 0.0, no flags; follow-through peaks at 74.7 deg. The preview shows the handoff without a step.
4. **The fixture's beat sheet round-trips without loss:** importing the context's clock gives no changes; the export is **identical** to the context's clock. The exported `Beats.luau`, required by the game's own `TimeMap.luau` under Lune, reproduces the Python clock at 401 samples each: story(r) within **2.7e-15**, real(s) within **2.8e-12**; the windows count is the same.
5. **What the import found in the real clips:**
   - markers added (C_Open 7, C_Finale 9, V_Open 3, V_Flight 7, V_Finale 4);
   - key poses off their beats: C_Open `lift` 6 frames early, `settle` 3 frames early; C_Finale `look_up` **24 frames after** the game's `lookUp`;
   - retimes offered, not applied (the user's call).
6. Unit tests `scripts/test_chains.py` (15): seam marks; the check's numbers (280 deg/s on a 300 -> 20 deg/s arm, 104.48 deg on a cut); unmarked seams; pose jumps; the preview; blend and copy on both sides with polish on; refusals; import, re-import and retime; clip moves; bad sheets; export round trip with the Luau module checked under Lune; the plan warp.
7. Bake comparison after M5 (`bakecmp/report_m5.json`): 58 sessions bit-identical, 3 without a plan.

## M6

### What was built

- `solve_scene(scene_id, critique, verbose)` (`package_tools.py`): every clip in dependency order. Actors are topologically sorted over pins (a held body after its holder) and over the partners named by each clip's context and partner targets; cycles are refused. For each clip on `latest`, its session (opened through the registry, one revision if anything changed) re-takes its scene context and partner targets from the clips solved before it (`scene_context.refresh_partners`, which keeps a `hold_gaze` target's eye shift), then solves. Rows give the changed warnings (and critique status with `critique=true`). Pinned clips are skipped.
- `export_scene_package(scene_id, out_dir, target_path, landmarks, clip_revisions)` (`scene_package.py`), one folder:
  - `clips/<clip>.anim.json`: each clip's KeyframeSequence payload with provenance, exactly what the Studio import sends;
  - `clips/<clip>.root.json`: a clip's own gameplay root curve, when it has one;
  - `cues/<clip>.json`: cue timelines, `animmcp-cues/1`;
  - `roots/<actor>.json`: each actor's HumanoidRootPart at the story fps, as the scene poses it (pins applied);
  - `sockets/<actor>.json`: per clip frame, relative to the HumanoidRootPart (default both hand tips and the head centre);
  - `markers.json`: every marker in story and real time;
  - `camera.json`: shots, samples and saved cameras;
  - `clock.json` and `Beats.luau`: the clock;
  - `scene.json` and `blobs/`: the record and every blob it references;
  - `luau/ScenePackage.luau` with `luau/Data/*.luau`, plus `ScenePackage.rbxmx` (a ModuleScript with a Data folder);
  - `README.md`.

  The loader returns `clips[name]` (paths under `target_path`), `root(actor, s)`, `socket(actor, landmark, s)`, `socketWorld`, `clipAt(actor, s)`, `markers`, `shots`, `camera(r)`, `story(r)`, `real(s)` and `sequence(name)`. Every sampler has a Python twin (`sample_root`, `sample_socket`, `camera_at`, `clip_at`; story and real are `game_context.Clock`).
- `load_scene_package(path, name)`: the record and blobs (each blob's hash checked) as a new scene; `identical`, `sessions_moved_on`, `sessions_missing`.
- Found by its tests:
  - a partner target's default point was "Head", which is not an R6 landmark; it is now the head's centre, and a point may name a joint (its pivot), as sockets already allowed;
  - the root-track overshoot, see M1 "Measured limits".

### Decisions

- Data modules are split per kind and actor (largest 111 KB for Moonshot) rather than one module. Reason: Studio handles many medium modules better than one large one; the loader requires them as children of its Data folder.
- Roots in the package are the posed roots (pins applied) sampled at the story fps, interpolated as the scene interpolates a track. Reason: a game reading the package gets the body where the scene shows it, without the pin logic.
- The package refers to clips by path and carries their payloads; reloading needs the sessions in the state directory. Reason: the scene record refers to sessions; the payloads are for import into the game.
- `solve_scene` reuses each session's registry path, one revision per changed clip. Reason: re-taking a context or a partner target is an edit, with the same revision and provenance rules as any other.

### Acceptance (Moonshot, copies; `MoonshotPackageAcceptance`, 2 tests, 22.5 s; numbers in `acceptance_m6/m6/m6_measured.json`)

1. **The Moonshot scene exports** in 1.43 s: 25 data files (the manifest's count; 37 in the folder with the manifest, the Luau loader and modules, `ScenePackage.rbxmx`, `Beats.luau` and a README), every clip at `ReplicatedStorage.Moonshot.Clips.<clip>`.
2. **The package reloads into a scene identical to the source:** the record is identical, and world poses at every 5th story sample are equal (max part distance **0.0** studs).
3. **The Luau loader against Python under Lune**, 301 samples each:

   | Sampler | Max difference |
   | --- | --- |
   | story(r) | 1.8e-15 |
   | real(s) | 1.1e-14 |
   | root | 1.9e-4 |
   | socket | 4.1e-6 |
   | camera | 2.2e-4 |

   All within 0.001. The root and camera remainders are `CFrame:Lerp` against slerp on 12 deg-per-sample spins.
4. **Between samples**, the packaged root is within **0.042 studs** of the scene's own root (was 11.0 before the track fix); the remainder is in pinned spans, where the scene computes the root from the hand exactly.
5. **solve_scene** on the real scene: order caster, victim; C_Open r44, C_Finale r62, V_Open r12, V_Flight r19, V_Finale r15, all with the Blender engine.
6. Unit tests `scripts/test_scene_package.py` (6):
   - partners solved first, and a stale context and partner target re-taken (equal to a fresh materialisation);
   - a gaze's eye shift kept;
   - pinned clips skipped;
   - the package's contents, payload provenance, markers in story and real time, and sockets composed with roots against the scene's world landmarks (< 1e-4);
   - identical reload;
   - refusals;
   - the loader under Lune.
7. Bake comparison after M6 (`bakecmp/report_m6.json`): 58 sessions bit-identical, 3 without a plan.

## M7

### What was built

- `export_scene_viewer(scene_id, out_dir, serve, sweep, clip_revisions)` (`package_tools.py`; data in `scene_viewer.py`; the page in `assets/viewer/`): a static page served by `http_serve` from the export directory (the server the Studio plugin uses: port 8973 when free, else any free port). The result gives `url`, `page`, `folder`, `serve_command`, the frame count, cameras, counts of markers, seams, flags and notes, the sweep and the seconds taken.
- `scene_viewer.build`: one frame per game-camera sample (60 Hz without a camera): story time, speed, each actor's parts as world CFrames (`ScenePoser`: clips on the clock, game roots, pins), the clip and clip frame owning each actor, pinned spans, and the camera (CFrame, FOV, shot). Plus windows, beats, shots, saved cameras, markers in story and real time, seams (`chains.check`), and the readability sweep's flagged and noted spans (with expectations) through the game camera and through each saved camera. Python twins of the page: `frame_index`, `camera_at`, `part_at`, `project_parts`.
- The page: `index.html`, `viewer.js` (48 KB), `viewer.css`, `data.js`. No third-party code, no CDN, nothing fetched, so it also opens from disk.
  - WebGL1 with a depth buffer: sky and floor per pixel (the floor plane seen from above, a grid every 2 studs, major every 10, fog); part meshes (a unit box, a 48-sided cylinder head) with render_shot's colours and camera-relative key and fill light, colours truncated where render_shot truncates; an ID pass and render_shot's outline rule in a composite pass.
  - The clock, ported from `game_context.Clock` (story, real by 48-step bisection, speed after).
  - Cameras: the game camera, each shot's camera held at its ends (render_shot's `{"shot"}`), saved cameras, a free orbit (drag, pan, wheel; F frames both actors).
  - The timeline (2D canvas): a ruler; the clock's speed curve with freezes and windows; beats; shots; per actor the clips (dim where a clip holds its last frame), pinned spans and seams; markers; flags and notes in lanes. Real or story axis, wheel zoom, drag to scrub, hover tooltips; a label that does not fit is left to its tooltip.
  - Transport: play at 1x, 1/2x, 1/4x; frame and story-frame steps; beat and marker jumps; loop (the window at the playhead, else the whole scene); keyboard. The HUD shows frame, real, story, speed, shot, FOV, the flags on the frame, each clip's frame and a held pin; cards list the flags on the frame, markers and seams within 0.25 s, and the clips.
  - Findings follow the camera on screen: the game camera's; a shot's camera's inside its shot, where it is the game camera; a saved camera's. The orbit has none of its own, and the HUD, card and flags lane say so.
  - `window.viewer`: `setTime`, `setFrame`, `setCamera`, `setAxis`, `play`, `advance`, `setRate`, `setLoop`, `jump`, `snapshot(w, h)`, `project(w, h)`, `checks`, `tooltips`, `state`.
  - The stage sizes itself so the header, stage, transport and timeline fit on screen (at 1440x900: stage 818x460, timeline bottom at 854 px). At 375 px wide nothing scrolls sideways.
- `http_serve`: fixed types for .html, .js, .css and .json (the Windows registry can map .js to text/plain), `Cache-Control: no-cache` so a re-export shows on reload, `served_url`, and a command line (`python http_serve.py <folder> [--port N]`; standard library only; port 8974 when free, so the plugin keeps 8973) that says which port it took.
- `scene.export_base()`; the wheel bundles `assets/viewer`; the server instructions mention the viewer.

### Decisions

- **Frames only, no in-betweens.** The first build interpolated between camera samples. At all 918 interval midpoints of Moonshot that was off by: median 0.002 studs (0.03 px), p95 0.30 studs (1.6 px), max 5.3 studs (off screen), and up to 25.7 px on screen (the victim launched at r 9.69). It also blended across clip cuts and pin switches that the scene makes instantly (`probes/m7_between.py`). The game shows camera samples, and so does the viewer now. Reason: every frame it shows is a render_shot frame, and slow playback repeats frames like slowed footage instead of inventing motion.
- **Shading reproduces render_shot rather than looking nicer.** Reason: the two are compared frame against frame, and a different look would hide or invent differences.
- **Shot cameras in the camera list.** Reason: "the catch from the catch camera" is render_shot's `{"shot": "catch"}`, held at the shot's ends, and it differs from the game camera outside the shot.
- **data.js as a script, not fetched JSON.** Reason: the page opens from disk as well as from the server.
- **Served from the export base when the folder is inside it.** Reason: one server and port for the plugin and the viewer, and 8973 stays the plugin's default.
- **A window in the URL opens on the window's first frame, and the loop takes the window within half a frame.** Reason: the nearest frame can be the last frame of the shot before.

### Acceptance (Moonshot, copies; `MoonshotViewerAcceptance`, 2 tests, 43.7 s after the review fixes; numbers in `acceptance_m7/m7/m7_measured.json`)

1. **The scene exports and serves.**
   - Export: 34.7 s for 919 frames, sweeping the game camera and both saved cameras (14.6 s with the game camera alone); data.js 773 KB, viewer.js 53 KB.
   - Contents: 30 flagged and 15 noted spans, 14 markers, 3 seams (2 flagged).
   - Every 7th frame checked against the scene's own poses and camera: 8.2e-6 studs, 0.001 deg; camera 0.0.
2. **The catch plays from the catch camera.**
   - Headless Chrome played the catch window at 1x, one display frame (1/60 s) at a time, through the catch shot camera and through the game camera: frames 410 to 441, each shown once and in order (0.517 s). Inside the catch the game camera's frames are the catch camera's, pixel for pixel.
   - Real time: in the browser pane play advanced 61 frames in 1.03 s; the reviewer, driving Chrome over CDP, measured frames 410 to 441 in 518 ms against 517 ms expected; the unit test drives the page's own requestAnimationFrame loop at 60 Hz.
3. **At sampled frames it matches render_shot.** The reference is `shot_render.render_frame`, what render_shot draws per frame, through the same camera at 480x270. Across 8 frames of the window:
   - 99.65 to 99.81% of pixels are identical;
   - 0.029 to 0.079% differ by more than 2 levels and 0.029 to 0.069% by more than 24, on silhouette and grid-line edges (rasterising against ray casting); the asserted bound is 0.5% over 2 levels, sturdier than an identical share, which shaded close-ups lower through 1-level rounding;
   - part centres agree within 0.006 px, and FOV and shot are identical.
   - The reviewer compared 68 frames of its own choosing through the `render_shot` tool (every shot's first, middle and last frame, the catch camera inside and after its shot, the saved stand-in, the last frame): shot and FOV matched in all 68, 99.742% of pixels identical, 0.032% more than 2 levels apart (worst frame 0.106%); against the next frame the bodies drop to 0-85% identical, so the comparison tells adjacent frames apart.
   - The depth buffer: at the grip in close-up (960x540), 0.035-0.104% of pixels differ by more than 24 levels; with the depth test off, 28-44% (reviewer).

   Side by side: `acceptance_m7/m7/m7_capture/catch_viewer_vs_render_shot.png`. The same comparison in the browser pane gave 99.59 to 99.81%.
4. **The page's clock against Python**, at 301 real and 301 story times: 0.0.
5. **The findings follow the camera.** Through the saved stand-in for the shot the user saw, at frames 410 and 423, the page shows `contact:grip` and `overlap` flagged and `back_to_lens:caster` noted, as render_shot does through that camera.
6. **Unit tests**, `scripts/test_scene_viewer.py` (8):
   - frames against `ScenePoser` and `resolve_camera` (positions < 1e-4 studs, angles < 0.01 deg, projections < 0.01 px), and frame rounding;
   - the timeline data: clock, windows, beats, shots, markers in story and real time, pinned spans, flags ending with their last frame, and the sweep switched off;
   - a scene without a game camera: 60 Hz frames, no sweep, the page starting on the orbit;
   - the page is static and self-contained;
   - the page's own `viewer.js` run under Node against Python: the clock to 1e-12; frames, the game camera and shot cameras to 1e-6 px; the URL's window and camera, and a bad number ignored; play at 1x and 1/2x, the page's requestAnimationFrame loop at 60 Hz, the loop round a window that starts between frames, and the end; jumps on each beat's and marker's first frame; the findings per camera (game, orbit, a shot outside its shot, a saved camera); escaped names in tooltips;
   - the WebGL path in headless Chrome: a hand sunk into a head against render_shot's frame (under 0.5% of pixels more than 2 levels apart);
   - served from the export base with script types and no-cache, with hidden folders refused;
   - the port fallback and the shell command.

### Fresh review (M7)

A fresh subagent got the M7 section, the build brief's intent and context, the data, Studio and test rules, and the scratch paths, without these notes (`animmcp-scratch/review_m7/`). It ran the tests, the acceptance and its own harnesses (headless Chrome over CDP, the `render_shot` tool on 68 frames, serving probes, other scenes: one actor, an R15 caster, no camera). It found no blocker, 1 major and 9 minor defects, all fixed and re-verified:

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| 1 (major) | The flags shown were the game camera's on every camera: on the saved stand-in the HUD said none where render_shot flags the hidden grip, and at frame 0 through the catch camera it flagged an actor nobody could see | The sweep runs through each saved camera too; the page shows the camera on screen's findings (a shot camera inside its shot), says when a camera has none, and labels the flags lane | acceptance item 5; unit test (game, orbit, a shot outside its shot, a saved camera) |
| 2 | Looping the catch flashed frame 409, the shot before | The loop goes round from the window's first frame, after the last frame has had its time | unit test with a window starting between frames |
| 3 | `[`/`]` landed a frame before 11 of 37 beats and markers | Jumps go to the event's first frame | unit test against Python |
| 4 | `?r=abc` threw and stopped playback for good | URL numbers are checked; an error in a frame is shown and the loop goes on | unit test |
| 5 | Scene names went into tooltips unescaped (script ran on hover) | Every name and message is escaped | unit test with a marker named as an HTML tag |
| 6 | Zoomed in, the clock lane named a window that was off screen | Window, shot and clip labels go on their visible part only | read and seen in the pane |
| 7 | `export_scene_viewer` overwrote any folder, and a what-if replaced the scene's viewer | A folder holding other files is refused; a what-if gets its own folder | unit and acceptance runs |
| 8 | The shell serve command took 8973, the plugin's port; a builder's server held it | The shell server prefers 8974; the leftover server was stopped and 8973 checked free | `http_serve` test; port check |
| 9 | Two docs overclaimed ("interpolated between", "to the pixel") | Reworded with the measured numbers | guide, docstrings |
| 10 | Test gaps: the game camera as the catch camera, the page's own loop, the depth path; a fragile "identical > 99%" bar; a favicon 404 | All covered (above); the bar is now pixels more than 2 levels apart; an inline favicon | acceptance and unit tests |

A process slip, reported by the reviewer itself: early on it ran `grep -rn` from the repo root, which read through `exports\` for under 2 minutes before it stopped it. It only read; nothing there was written, and the rest of its work used copies in `review_m7\`.

Taste suggestions from the review (recorded, not acted on unless cheap and clearly right):
- Done: the camera picker gives the keyboard back after a choice; `H` hides the overlay; "Frame" became "Frame actors"; zoomed labels stay on the visible part of a clip or shot.
- Not done: the picture is small on short screens (at 1366x768 the stage is 554x311 while nine lanes take about 300 px; collapsible lanes or a theatre mode); show the grip (hand point, pin target and contact ring, as render_shot draws them); group the flags lane by check so "grip hidden" stands out; an r51/r61 A/B toggle; an orbit that follows the actors; onion skin or a hand trail through the catch.

## M8

### Waiting on the user

The brief's order is spike, then marking the clip's keys by eye, then the pipeline. The first two need:
- a 3 to 5 s reference video (one person, full body, a static camera, a single clear action);
- approval of a pose estimator.

Neither has been given, so nothing was installed or downloaded. The estimator-independent pipeline was built first, behind a landmark-track boundary that any estimator's output converts to. Still to do once the user decides:
- the spike: version, licence and speed on this CPU, and what the review says to check on real output (jitter and visibility drops, depth noise, where the estimator puts the ears against the eyes, a phone clip's variable frame rate);
- the estimator adapter: its output to `animmcp-landmarks/1` at a constant frame rate (until then `_estimate` refuses even with the package installed);
- marking the clip's keys by eye, before the detector sees it;
- the acceptance: `scripts/test_video_acceptance.py`, which runs when `ANIMMCP_VIDEO_REFERENCE` names a JSON file with the track (or video) and the eye-marked frames.

Checked on 2026-10-13, without installing:

| Candidate | Version | Licence | Windows wheel |
| --- | --- | --- | --- |
| MediaPipe (Pose Landmarker) | 1.1.0, 2026-10-06 | Apache-2.0 | `py3-none-win_amd64`, 22.4 MB |
| onnxruntime | 1.31.0, 2026-10-09 | MIT | `cp312-win_amd64` |

- **MediaPipe.** It gives 33 landmarks with world coordinates (hips at the origin); its models are separate downloads, and the terms in its model card (a PDF) could not be read here.
- **onnxruntime with RTMW3D.** It would need an ONNX 3D model. OpenMMLab's RTMW3D code is Apache-2.0, but its weights were trained on datasets that include Human3.6M, whose terms are research-only.
- **Already present.** The repo's venv has neither; the system Python has onnxruntime and OpenCV, but no pose model.

Recommendation for the user's decision: MediaPipe, one package that gives 3D world landmarks on CPU.

### What was built (as it stands after the review)

- `video_reference.py`:
  - **Landmark tracks** (`animmcp-landmarks/1`): metres, +Y up, the camera on +Z looking toward -Z, the subject's own left and right. Eight joints are required (shoulders, wrists, hips, ankles); the head, elbows, knees, heels and toes are used when present. Points below 0.3 visibility count as missing.
  - **Clean-up.** `fill_gaps` bridges a point missing for up to 0.15 s with a straight line; `level` undoes a camera pitched down.
  - **Keys** (`pick_keys`), on the raw frames:
    - motion is measured on a copy smoothed without lag (`smoothing`, seconds), with the hips' travel across the floor taken out (a jump's rise and fall stays in);
    - stillness is judged against the clip's own jitter (`jitter`, from third differences, so a fast clean swing is not mistaken for jitter) through a simulated still body (`stillness`), never below an absolute floor;
    - a hold's arrival and departure are the first and last raw frames within the jitter of the held pose (the joints' jitter-scaled distances, summed); the whole hold must stay there, its head included; it is keyed at its arrival and holds to its departure;
    - a turn is a speed dip, at least `prominence` deep and deeper than the jitter's own dips; it is placed where the raw motion changes direction most sharply (`turning`, trusted only where both steps clear the jitter), or else at the least motion on a copy smoothed a third as much, which also finds brief turns of its own;
    - keys keep `min_gap` from each other and from a hold's end; the clip's end frames are keys; a still clip keys only those; `key_times` lists keys and hold ends, the frames to compare with eye marks.
  - **Body controls** (`controls`), relative to the facing at the first key that shows the torso, scaled from metres by leg length:
    - pelvis turn, lean and tilt from the hips and shoulders (the exact inverse of `body_pose.body_rotation`);
    - a pelvis offset that puts the hips where the video's are across the floor, at the height the rigid legs give: aimed along the video's legs, the lowest corner of an R6 leg sits 0.002 studs above the floor, or as high as the video's lowest foot when both are in the air; a deep crouch stands higher, with a note;
    - arm and leg `direction` controls whose part length axis lies along the video's shoulder-to-wrist or hip-to-ankle line (`aim_for_axis`; R6 pivots sit 14 to 18 deg off the parts' centre lines);
    - head turn and nod from the eyes against the ears, read off the smoothed copy.
  - **Poses** (`poses_for`): named by video frame (`key_34` is frame 34 whatever the trim); a hold's landmarks averaged over the hold; a key whose frame lacks the torso takes the nearest frame within 2 that has it, or is skipped with a note; a missing limb is borrowed from a frame within 2, or left out (it keeps the previous key's pose) and reported.
  - **The sheet.** Per key: the video frame (or a stick figure of the landmarks) and the R6 pose from the video's camera, then both from the subject's right at the first key.
  - **Video.** `probe`, and `extract_frames` with `-fps_mode passthrough`.
- `video_tools.py`: `import_video_reference(source, name, keys, start, end, smoothing, min_gap, prominence, camera_pitch, fps, engine, estimator)`, a new-session tool.
  - It checks its inputs: finite numbers, the source's type, JSON errors that name the file, `estimator` one of mediapipe and onnxruntime.
  - It drafts the R6 plan (one beat per key, timed from the first kept key) and solves it on the fallback engine.
  - It measures each R6 limb's length axis and the head against the landmarks each pose came from, and writes the sheet and the trimmed, levelled, bridged track.
  - It matches a video's frames by time, with a note when the rates differ or a key's frame is past the video's end.
  - It reports `key_times`, `bridged`, `jitter_mm`, per-key `hold_until`, `landmarks_from`, `landmarks_averaged`, `borrowed`, `unseen` and notes.
- `scripts/test_video_reference.py` (21 tests); `scripts/test_video_acceptance.py` (gated, above); `assets/docs/video_reference.md` (resource `animmcp://docs/video-reference`); the server instructions mention the tool.
- `import_reference_clip` is unchanged (the BVH timing miner).

### Decisions

- **A landmark-track boundary.** Reason: the estimator is the user's choice and is not installed; everything after the landmarks can be built and tested now, and any estimator converts to the track.
- **Limb directions mean the part's length axis**, not the solver's pivot-to-tip line. Reason: that is what reads as the limb on screen, and what the brief's 25 deg compares. Aiming pivot to tip leaves every R6 limb 14 to 18 deg off, and a hanging arm swung into the torso.
- **`direction` controls, not joint quaternions.** Reason: they stay editable with `edit_poses`. The draft's values are compensated, and the result says so.
- **Poses come from the raw landmarks; smoothing only finds keys.** Reason: the review measured the default smoothing moving a punch's wrist 14 cm and its arm line 32 deg, while the error reported against the smoothed track read 0 deg. Two exceptions, both measured: the head reads the smoothed copy (its points sit 8 to 10 cm apart, so jitter turns it most: up to 40 deg raw under 3 cm depth jitter, 17 deg smoothed), and a hold averages its own frames (the pose is still there, so averaging removes only jitter).
- **The rigid legs set the body's height.** Reason: hips placed at the video's height left rigid legs reaching for a floor they could not reach; the support solve then threw the body about 2 studs with legs 37 to 85 deg off. Legs aimed along the video's with their lowest corner just above the floor are kept as aimed by the solver.
- **Stillness against the clip's own jitter, with absolute floors.** Reason: a fixed share of the peak speed sat below 1 cm jitter, so holds broke into noise keys, and a perfectly still clip got keys from float noise.
- **Turns placed at the raw change of direction.** Reason: at a fast-in, slow-out extreme every speed taken at the extreme frame includes the fast step, so the slowest frame falls a frame onto the slow side even on raw frames; the direction changes on the extreme itself.
- **A hold keys its arrival and holds; its departure is a key time, not a key.** Reason: the compiler holds the pose exactly, where a second near-identical key would let the spline drift between them; the departure is still a frame an animator marks.
- **The draft is solved on the fallback engine for its measurement and sheet**, whatever engine the session uses. Reason: a fast, engine-agreed bake for the numbers; the user's own solve follows.

### Measured

`scripts/test_video_reference.py`: 21 tests, 16.0 s, on synthetic tracks (a human-proportioned body posed by known parameters, eased between keys):
- **Keys.** The throw within 1 frame clean and 2 with 1 cm jitter; a fast-in (4 frames), slow-out (18) strike exactly on its frame; a 12-frame hold's arrival and departure within 1 frame clean and 2 with jitter, nothing keyed inside it; a head leading a turn keyed within 2 frames; a still clip keyed at its ends only, clean and with jitter; a body holding while its head turns 40 deg not taken for a hold.
- **Jitter.** 0.2 to 0.3 mm on a clean fast throw; within 0.8 to 1.3 of the truth at 5 and 20 mm.
- **Controls.** Pelvis turn, lean and tilt and head turn and nod come back exactly; limb directions within 1e-4 deg; `aim_for_axis` on 50 random directions within 1e-4 deg; a camera pitched 20 deg reads as a 20 deg lean, and `camera_pitch` levels it exactly.
- **The tool.** R6 limbs within 0.5 deg of the raw landmarks and the head within 5 deg (the throw, 0.5 cm jitter). A deep crouch: legs within 0.5 deg of the video's, the lowest corner at 0.002 studs, the hips within 0.1 studs of the video's across the floor, and a note. A 0.3 m jump: the lowest corner at its scaled height. What the estimator lost: bridged, borrowed, unseen, moved and skipped keys, each reported. Bad inputs. A four-panel sheet. A 15 fps video under a 30 fps track: matched by time, with both notes.

The reviewer's six motions (`review_m8\probes\motions.py` and `synth.py`, its own generator), copied to `animmcp-scratch\m8fix_eval\` with its harness adapted to frame-named beats and `key_times`: 30 fps; each clean, with 1 cm jitter, and with 1 cm plus 3 cm depth jitter; 35 eye marks per level (`m8fix_eval\out\final_summary.json`; before: `review_m8\out\summary_*.json`):

| | Before the fixes | After |
| --- | --- | --- |
| Eye marks with a key time within 2 frames: clean | 32 of 35 | 35 of 35 |
| With 1 cm jitter | 30 of 35 | 33 of 35 |
| With 3 cm depth jitter | 27 of 35 | 29 of 35 |
| Worst R6 limb against the truth: clean / 1 cm / 3 cm depth | 85.3 / 80.7 / 81.4 deg (the crouch) | 0.5 / 6.8 / 11.6 deg (the punch) |
| Worst head against the truth: clean / 1 cm / 3 cm depth | 2.3 / 7.9 / 17.2 deg | 2.5 / 7.8 / 17.2 deg |
| Lowest R6 corner at every key | legs heaped on the floor (crouch); a foot up to 0.15 studs up (punch) | 0.002 studs in all 18 runs |

- **Still missed with 1 cm jitter:** the turn's head lead (frame 8: the head's 6 cm of travel is below the jitter in whole-body speed), and a 15-frame slow settle (3 frames early).
- **Still missed with 3 cm depth jitter:** three slow settles (3 frames early), the head lead, the wave's last extreme (3 early) and a landing (3 late).
- **A weight shift on planted feet** (the reviewer's `planted.py`): R6 legs 0.0 deg from the video's (9.4 before), no body adjustments (0.28 and 0.39 studs before), leg bottoms between -0.004 and 0.04 studs; they still slide 0.49 to 0.57 studs (the open issue below).
- **Between keys** (`m8fix_eval\between.py`): the lowest corner of the grounded motions stays between -0.05 and +0.19 studs.
- **Failure paths** (the reviewer's `failures.py`): every malformed track names its file and fault; NaN start, a source that is not a path, keys outside the clip, trims past the end and an unknown estimator give clear errors; clips of 3 to 8 frames, a still clip, only the required joints, and a wrist occluded through a punch's extension all draft.
- **The acceptance script**, dry run on a synthetic punch with 1 cm jitter and its eye marks: every mark within 2 frames; worst limb 7.1 deg from the raw landmarks at the key frames, measured from the solved pose (`m8fix_eval\accept\m8_acceptance\`).

### Fresh review (M8)

A fresh subagent got the M8 section, the build brief's intent and context, the data, Studio and test rules, and the scratch paths, without these notes (`animmcp-scratch/review_m8/`). It ran the tests and built its own synthetic generator, six motions at three noise levels, failure, crouch, planted-feet, speed-curve and video probes. Verdict: needs revision, with 4 major and 6 minor findings. All are fixed or, for m5's sliding, recorded as an open issue:

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| M1 (major) | Crouches: legs 37 to 85 deg off, the body thrown about 2 studs; the guide claimed otherwise | The rigid legs set the body's height (above) | crouch test; crouch runs 0.3 / 3.2 / 7.1 deg |
| M2 (major) | Default smoothing moved a fast wrist 14 cm (32 deg); errors were measured against the smoothed track, so 18.9 deg read as 0 | Poses and errors from the raw landmarks; head smoothed; holds averaged | tool test under 0.5 deg; acceptance script measures independently |
| M3 (major) | Keys missed fast-in/slow-out timing, holds under jitter and a head lead | Jitter-relative stillness; holds bounded on raw frames; turns at the raw change of direction; travel taken out of speed; lighter-copy turns | 7 key tests; eye marks 32/30/27 to 35/33/29 of 35 |
| M4 (major) | Occlusion silently dropped a limb, or a missing torso aborted the import | Bridging, borrowing, unseen limbs reported, keys moved or skipped by name | occlusion test |
| m5 | Feet skate and float | Float fixed at keys (lowest corner 0.002 studs); sliding between keys remains | planted-feet runs; open issue |
| m6 | The sheet misread limbs pointing toward or away from the camera | Each key also from the side | sheet test; sheets viewed (crouch, turn) |
| m7 | A shorter video crashed; differing rates paired wrong frames | Frames matched by time; notes for both cases | video-matching test |
| m8 | Beat ids and notes counted from the trim | Named by video frame | trimmed-keys test |
| m9 | Guide errors: smoothing units; a pitched camera reads as leaning toward it, not back; the crouch claim | Guide rewritten, with measured limits | `assets/docs/video_reference.md` |
| m10 | NaN start, a non-string source, unnamed JSON errors, float-noise keys in a still clip, the estimator list, `-vsync 0` | All handled | inputs test; still-clip test; failure probe |

The reviewer's readiness note asked for an acceptance script that compares keys with the eye marks and R6 limb axes with the raw landmarks: `scripts/test_video_acceptance.py`. The reviewer kept to its folder and searched only `server\`, `scripts\`, `assets\` and `docs\`.

A process slip of mine: a patch script with a bad newline argument truncated `video_reference.py` (Python opened the file for writing before rejecting the argument). It was this milestone's own new file; I restored it from my rewrite in this session, then re-ran the tests and the evaluation. Nothing under `exports\` was involved.

Taste suggestions from the review (recorded, not acted on unless cheap and clearly right):
- Done: a side view on the sheet; keys found on the smoothed copy and placed on the raw motion; the still threshold relative to the measured jitter; a camera pitch parameter; beats named by video frame.
- Partly: per-part speeds for leads and overlapping action. Taking the hips' travel out of speed and the lighter copy key the head lead on clean tracks. A head-speed detector was tried and dropped: it added noise keys and moved good ones.
- Not done:
  - planting the feet the video shows still (needs planting that keeps the hips within reach of rigid legs; open issue);
  - estimating the camera's pitch from the floor;
  - calibrating the head's neutral at the first key (it waits on how the chosen estimator places ears against eyes);
  - extracting only the key frames for the sheet (all frames of a 3 to 5 s clip take seconds);
  - calling `author_poses` instead of building the plan as it does (the review found the plans and bakes identical).

## Final run

`~\Downloads\Projects\Moonshot\notes\animmcp\final_run\`, made on 2026-10-13 (re-run after the re-review fixes) by
`animmcp-scratch\final_run_script.py` through the real tools on scratch copies of the five sessions (C_Open r43,
C_Finale r61, V_Open r11, V_Flight r18, V_Finale r14): 26 tool calls, 175.6 s (the script's last line, line 352 of
`animmcp-scratch\final_run_log.txt`, before the shell's timing; a trial run into `animmcp-scratch\final_run_test\` first). The script replaces only
the entries it writes in final_run and refuses a folder holding anything else; it removes its work folder only when its
own marker is in it.
The scene is pinned to those revisions, so the renders, matrix, package and viewer stamp them, and the beat-sheet
round trip reads them. The hand socket, made by a session tool on its opened copy, runs last and stamps C_Open r44
and C_Finale r62 (the same plans). The x-ray windows declare in-frame expectations with `acknowledge` (the victim at
least 0.25 in frame, the caster anything; the run's own ranges, which the README says the user should set).
The script refuses to clear a folder holding files it did not write. `summary.json` holds every number; `README.md`
explains each part and ends with the three questions for the user.

| Part | What it shows |
| --- | --- |
| `renders\` | grab, coil, xray1 to xray3, catch and launch through the game's camera on the game's clock, sheets and results; the x-ray in-frame flags read as notes naming their expectation, and xray2's caster flag stands on a speck (14 cells of the in-frame grid, 9 inside the frame); catch: nothing flagged or noted |
| `check_report\` | the convention test passed: worst part 0.00138 studs and 0.261 deg (tolerance 0.05 studs); every window's flags and notes |
| `m1_matrix\` | the catch for r51 and r61 through the catch camera and both stand-ins, thresholds `m1-frozen-2`, each tile labelled, `m1_matrix.json` stamped with each pose's clip revisions; `stand_ins_vs_7.12_panel.png` puts both stand-ins (r51 at real 7.12) beside the panel; the README records the r51 / panel-fit cell as not met as written (grip flagged by one sample, the caster 96-97 deg from the lens: noted as turned away, not back to the lens), the fallback applied, every cell's grip margin per side, and the impact frame's overlap (0.031 / 0.109 / 0.242 against 0.4, the words stand-in flagging only the grip) |
| `hand_socket\` | C_Open and C_Finale sockets as JSON and Luau; read through Luau under Lune and composed with the game's root, within 0.00138 studs of the game's hand over 625 samples (largest single-axis difference 0.00091) |
| `victim_chain\seam_report.json` | both seams continuous; angular velocity jumps of 1,512 and 1,776 deg/s flagged (open issue above) |
| `beat_sheet\` | imported back as a dry run (no change to the clock, nothing saved); exported again byte-identical, the Luau's header included |
| `scene_package\` | 37 files (the 25 data files `package.json` hashes, the manifest itself, the Luau loader and its 7 data modules, `ScenePackage.rbxmx` holding both for Studio, `Beats.luau` and a README), clips at `ReplicatedStorage.Moonshot.Clips.<clip>`; reloaded identical |
| `viewer\` | 919 frames, the game camera, both stand-ins and the orbit (26 flagged and 22 noted spans through the game camera); the serve command; opened straight from disk (`file://`) in headless Chrome it starts on catch frame 410 of 918 with no error (`probes\out\file_url\`, before this re-run) |
| `workflow.json` | the six calls: `load_game_context`, `render_shot` x2, `edit_poses`, `render_shot`, `import_animation_to_studio` (dry run); its acceptance test OK; step 3 through the words stand-in flags the grip and notes the back (122 deg), through the panel fit (`old_shot_panel_fit`, outside the six) flags the grip and notes the caster turned away (96 deg) |

Checked by eye: the catch sheet (five held frames through the catch camera, the grip's visibility and the caster's
angle to the lens on each); the xray2 sheet (the acknowledged notes and the band under it); the stand-ins beside the
7.12 panel (the panel fit frames the caster's back right of centre with the victim above-left, as the panel does,
at a much closer, wider lens; the words stand-in centres the caster and covers more of the victim).

## End review (fresh reviewer, on the final code) and the fixes

The end reviewer ran the acceptance on fresh copies and found eight major and many minor issues
(`animmcp-scratch\review_final\`). Each fix below has a regression test or a probe; the full suite and the whole
Moonshot acceptance pass on the fixed code (top of this file).

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| 1 | `repair_animation(auto=true)` applied the new self-collision fix to C_Finale (the arm turned 23.6 deg in the grip, the hand moved 0.651 studs) and the fix did not clear what it claimed | `auto` applies findings' fixes only; the self-collision fix is measured against the limb as it shows (head as a cylinder), widens only past a 0.05-stud graze, reaches 0.05 studs of clearance with a margin, eases in and out, and is refused for locked limbs, scene anchors and feet on the floor | `test_assists.SelfCollision` (clearance 0.049+, `auto` applies nothing) |
| 2 | Polish went quiet under every override pose layer, so existing sessions baked differently | Only layers `fix_seam` marks (`quiet_polish`) quiet the polish | `test_chains.OverrideLayersAndPolish` |
| 3 | `export_scene_package` crashed on a gameplay root curve and left a half-written folder | Root curves written as `{fps, frames, positions}`; the export writes to a temp folder and renames; a failed export leaves nothing | `test_scene_package` (root curve, failed export and retry) |
| 4 | World-plant "steps" slid the foot along the floor (1.8-3.6 studs, up to 74 studs/s) and the checks skipped them; planted feet hovered up to 0.187 studs while reporting passed | Steps lift: the rigid leg swings out about the hip so its lowest corner clears the floor by 0.2 studs mid-step (`STEP_LIFT`), and a step onto the same spot pivots in place; the checks skip a step's frames only while the foot is up; a plant fails when a planted foot slides or stands more than 0.1 studs off its spot's floor (`failed_because`); the closing blend moves the Torso before the legs; each plant starts from the authored twist (a strongly tilted leg no longer starts 50 deg off and steps at once) | `test_scene_context.WorldFeet`; C_Open coil: slide 0.00002 / 0.00001 studs, twist 33 / 39 deg, steps lift 0.20 / 0.27 studs, 0 studs of floor travel; the left plant reports `failed` (0.17 studs of hover, below) |
| 5 | The retime offered after a beat-sheet re-import moved C_Open's on-beat `coil` key off coilPeak (f57 to f60) and reported nothing; C_Finale's offer raised; a failing multi-clip retime left C_Open edited | Key poses that sit on a beat ride it (stay, or follow a beat the sheet moved); a named move that would cross one is left out with the reason; each offer is tried on a copy first (`applicable`, `why`, `would_leave_off`); every clip is worked out before any session is edited, and a refused import changes nothing; alias keys match ignoring case | `test_chains.BeatSheets` (4 new tests); the reviewer's probes: `coil` stays on f57, `settle_hold` on impact1, C_Finale's offer not applicable (`look_up` would land on `hold_end`), nothing raised; Moonshot import records the offers |
| 6 | The "back to the lens" result for the old shot depends on the stand-in, and the README and workflow used the favourable one without saying so; the panel fit's grip flag rests on one sample | The README names the panel fit as the brief's stand-in, gives both stand-ins' numbers, and states what rests on it (below); workflow step 3 also records the panel fit (`old_shot_panel_fit`, outside the six calls); the matrix tiles are labelled with revision and camera | `final_run\README.md`, `final_run\m1_matrix\m1_matrix.json`, `final_run\workflow.json` |
| 7 | M8 was not ready for real estimator data: feet got directions and slid 0.49-0.57 studs between keys; 240 to 60 fps tracks failed; Y-down, mirrored, swapped and hip-centred tracks drafted wrong poses silently | Feet get `at` targets (the leg aimed along the video's) and are planted (`plant_feet_world` in the clip's own space) while the video's foot stays put, until it leaves its spot; a planted leg that would lean more than 15 deg from the video's steps instead; holds end a whole output frame before the next key; a track with +Y down, mirrored or swapped sides is refused, a hip-centred one noted; fps capped at 1000; a byte order mark is read; a hold to the clip's end ends it (no one-frame pop); a larger `min_gap` folds a hold into key 0 only when the clip starts in it; `aim_for_axis` handles limbs in their rest plane; limbs are measured against each key frame's raw landmarks | `test_video_reference` (30 tests); reviewer's tracks: planted feet 0.002-0.01 studs of footprint drift (was 0.53), no sinking; synthetic eval: key timing unchanged, worst leg 7 deg clean, 14.9 deg with 3 cm depth noise |
| 8 | A pinned actor's partner target went wrong (0.218 studs) after an edit of its own head and said `stale: false` | The target records the root it was taken against; a session with a fresh bake reports it stale ("own pose", with how far) once its own derived root moves more than 0.01 studs | `test_scene_context.PartnerTargets.test_a_pinned_actors_own_edit_stales_its_partner_target` |

Minor findings fixed:

| Finding | Fix |
| --- | --- |
| The gated acceptance errored without `scripts` on the path; it leaked Blender engines | `sys.path` set in the module; sessions dropped by tests close their engine |
| The critique diff reported a merged self-collision note "resolved" when a worse moment elsewhere re-keyed it | Notes carry their moments (`spans`); the ledger keys each moment |
| `critique_motion(detail=True)` no longer meant everything | `detail=true` returns the whole report again |
| A partner reopened under new code staled its dependents | A partner whose revision moved but whose plan did not is not stale (`reopened` says so) |
| Plans always serialized the new fields, so the code before this work could not open sessions saved now | Empty `context`, `span_tags`, `world_plants` (and the program's) are left out; checked: the baseline code opens and solves a session saved now |
| Six tools' output turned compact | Results are pretty JSON again; only `edit_poses` stays compact |
| A second `fix_seam` compounded the first (up to 132 deg/frame) | It measures the clip without its earlier fix: the same fix again |
| `hold_gaze` turned the head to 91.6 deg | The aimed head stays within the head's range on the torso (80/60/50), as body controls hold it |
| Marker protection popped 0 to 9.6 deg in a frame (ramp before the clamp) | Fades scale the clamped spring offset (bake change below) |
| x-ray close-ups' in-frame flags could not be acknowledged | An expectation with `acknowledge: true` turns its check's flags into notes inside its span and range |
| Sheets did not show flags found only by the sweep | A band under the sheet lists them (`sweep.between_drawn_frames`) |
| A viewer exported outside the export base took port 8973 | It is served on its own port (8974 when free) |
| `set_scene_context(clear=true)` with nothing to clear wrote a revision | A no-op; the final run now stamps the user's revisions (the scene is pinned to them) |
| Root curves and pin edges in the package; the rbxmx prolog and CRLF; sockets' between-frame claim; the package README | Fixed earlier in this pass (breaks at pin edges, camera cuts at clock events, LF without prolog, honest docs) |
| Huge coordinates crashed the track reader; a track saved as `.landmarks` was read as a video; a clip with no torso said "no key pose" | Coordinates bounded; JSON recognised by content; "no frame shows the torso" |

Measured and left as they are (not defects):
- **Blend momentum.** After `fix_seam`'s default blend on V_Open>V_Flight, the arm's frame-to-frame velocity change peaks at 1,161 deg/s at frame 4: below the seam's 1,512 deg/s jump it replaces and V_Flight's own 3,441 deg/s at frame 24. Carrying a fast handoff's momentum and settling it in 0.25 s needs that deceleration; a longer `duration` spreads it but carries further (peak offset 149 deg at 0.5 s).
- **Steep look-at with `distribute`.** The head reaches its nod limits and the Torso its lean limits; the result says `limited`.
- **Legs with `root_dynamics=false`.** A held or airborne body's legs still swing (documented); `regions {legs: 0}` keeps them as authored.
- **Whirl gain.** +0.101 studs needs the tuned settings in M2; the clip's own settings give +0.079, and the held head swings 9.85 deg.

Bake change from these fixes (`bakecmp/report_fin2.json`, against the pre-build baseline): 55 sessions bit-identical,
3 changed, 3 without a plan. The three are the polish fade-order fix: TheToll up to 5.26 deg (RightHand, frames 36-69
around its Hit), M1_Down 1.36 deg (Left Arm, frames 3-35), DS_Water_WaterWheel 0.014 deg. With only that change
reverted, all three bake bit-identically to the baseline (`bakecmp/attrib/`).

Taste suggestions from the end review (separate from defects):
- Done as fixes: label matrix rows and cameras; draw sweep-only findings on sheets; stand-in numbers in the README; expectations that acknowledge a default flag; craft fixes out of `auto` with a pin- and contact-aware self-collision fix; polish gated only for `fix_seam` layers; empty plan fields omitted; LF rbxmx without a prolog; real lifted steps.
- Not done: a silhouette-separation measure for impact frames (waits on the user's M1 decision); a "face hidden from lens" note beside the 120 deg torso rule; reusing the render's in-memory solve at import; judging seam velocity against the clip's own frame-to-frame motion and demoting it to a note under a hard cut; weighting the shoulders more in the M8 torso.

## Re-review (fresh reviewer, after the end-review fixes) and the fixes

A fresh reviewer re-ran the suite and the gated acceptance on the end-review fixes. Both passed.
They found majors 2 and 3 fixed, the other six only partly fixed, and a new major in M8
(`animmcp-scratch\fin\rr\rereview_report.md`; their probes are in `review_fix\`). Everything below
is fixed and has a regression test or a probe. The full suite, the whole Moonshot acceptance and
the bake comparison pass on the fixed code (top of this file).

| # | Re-review finding | Fix | Evidence |
| --- | --- | --- | --- |
| 1 | Self-collision: without scene context (how the user's session opens) C_Finale's gripping arm was offered the fix, which moved the grip 0.697 studs at f155; `repair_animation` never re-checked the pin; the turn was 25.3 deg where 14 would clear (the box gap took the first separating axis's, not the largest) | Box gaps are exact (the largest separating-axis gap) and clearance is measured against whole parts; a session with no context of its own finds the saved scenes that pin its limbs (scene anchors), so a held limb gets no fix, in the critique and again when `repair_animation` applies one; the note says how far the hand moves (`end_moves`) | C_Finale r61 copy (`fin\rr\f1_selfcollision.py`, `f1_with_scene.py`): with the Moonshot scene saved, no fix ("the right hand holds pin 'grip' (victim Head) in scene Moonshot at f146-f155"); with no scene, the fix turns the arm 15.9 deg and says the hand moves up to 0.44 studs (measured 0.4407 at f155); `auto` applies nothing; after an explicit repair the tool reports 0.059 clearance (0.05 required), and the second reviewer measured 0.084 or more against the head cylinder inside the fix span (the largest separating-axis gap is a lower bound on the distance, not exact: it turns the arm 15.9 deg where 14.1 would clear); `test_assists`, `test_scene_context` |
| 4 | World feet on the coil turn: a 199 studs/s step with a 104 deg one-frame leg flip, both feet up; the right foot "passed" 0.103 above the floor (height measured against its spot); a failed plant's critique line read "error 0.00001"; the acceptance asserted slide and twist only | `world_feet.py` rebuilt: a foot steps when its twist or reach runs out, early enough that the other foot stays down (and strictly when it is up); it lands ahead about the body by half the twist limit, at the reach the other planted foot needs; steps lift on the outer side of the leg's column; a step under 0.75 studs slides instead (a shuffle, reported, skipped by the slide checks); the body's height follows the planted feet with a slope limit and eases on and off; heights are measured against the floor; plants end by releasing back to the clip; free legs are kept out of the floor; the critique line names why a plant failed | Coil turn (`MoonshotContextAcceptance`, `fin\rr\accept\m2\m2_measured.json`): both plants pass (slide 0.00002, twist 44.2 / 38.3 deg of 45, 0.067 / 0.096 studs off the floor, steps lift 0.20); fastest foot 144.9 studs/s, largest leg turn 66.6 deg in a frame, Torso step 0.05; both feet up on 7 frames inside the plants between quick steps (three 2-frame runs and one single; one more in the release); the acceptance now asserts all of these; `test_scene_context.WorldFeet` |
| 5 | Beat-sheet retime: the two-call flow the tool recommends applied anchors other than those offered (coil f57 to f60, `key_poses_off_after: []`); `place_markers=false` committed the sheet; a failure while applying left earlier clips edited and an orphan revision | An offer is bound to the sheet it was worked out from (`offers_from` with the sheet's digest), so the follow-up applies exactly what was offered; `place_markers=false` edits and saves nothing; a failed apply puts the edited clips back (new revisions holding their earlier plans) and the scene keeps its sheet; a failed record write removes its revision file | The reviewer's probe re-run (`review_fix\h2_m5m6\probes\f2_retime.py rr2_coil_two coil two`, `fin\rr\logs\rr2_coil_two.log`): applied anchors equal the offered ones for all five clips, coil lands on coilPeak (f54), every owned beat has its marker; `test_chains` (4 new tests) |
| 6 | Old-shot stand-in: no back-to-lens note through the panel fit; the README said "yours to judge" instead of recording the cell as not met; the brief's fallback not applied; the r51 / current-shot grip margin and the panel fit's r61 flag undisclosed | The fallback applied (M1, item 4: `turned_away`, `m1-frozen-2`); the final run's README records the cell as not met as written, gives every cell's grip margin, and shows both stand-ins beside the 7.12 panel | `final_run\README.md`, `final_run\m1_matrix\` |
| 7 | M8 not ready for real estimator data: hip-centred (MediaPipe-style) tracks slid 1.15 / 0.66 studs; weight shifts left planted feet 0.30-0.42 off the floor; mirrors and swaps without a nose, a root-relative offset, 2D plus depth and unit mixes passed silently; a held handstand was refused; `smoothing` was unbounded (2.42 GB); aiming straight up missed by 36.9 deg; NaN and UTF-16 input gave misleading messages | A track that holds its hips still is noted and its travel rebuilt from the foot it stands on; the body's height comes from the feet the video has on the floor, and a lifted foot the rigid leg would push into the floor swings up along the thigh; the convention checks vote over face, toes and knees and measure leg length (units), and accept a handstand; `smoothing` is 0 to 1 s; aim handles straight up; NaN and UTF-16 get their own messages | 30 synthetic tracks (`fin\rr\m8\probes\m8_feet.py`, `conventions.py`; `out\m8_feet.json`, `out\conventions_rr.log`): hip-centred, root-locked and pelvis-rooted variants draft the same keys as the world track (worst limb within 2.3 deg of it); Y-down, mirrored and swapped tracks (with or without a nose), and centimetre, millimetre, inch, stud, pixel-plus-depth and normalised ones are refused with the fix to make (a track both mirrored and swapped is a valid mirror-image performance and drafts as one); aiming straight up lands within 0.2 deg (was 36.9); no leg under the floor at a key; 125 of 138 plants pass, 13 report `failed` (0.11-0.38 studs off the floor, below); `test_video_reference` |
| 8 | Pinned partner target: in pinned-revision scenes (the final run's setup) the target stayed 0.218 off and `stale` survived the refresh; before a solve the session said `stale: false` | A partner target is taken against the actor's own clip at its latest revision, so a session never depends on its own revision; the pose a target was taken against is stamped, so an edit stales it at once, before any solve | `test_scene_context.PartnerTargets` (pinned scene, pre-solve) |
| new | M8 phantom closing steps: 83 of 142 plants ended with a 6-frame step swinging the leg about 0.85 studs while the subject stood still, and reported passed | Plants end by releasing back to the clip over the blend; no closing step | 30 tracks: the R6 foot moves 0.0 studs over every plant's last 6 frames (138 plants) |

Minor findings fixed:

| Finding | Fix |
| --- | --- |
| A single-span note re-keyed as "resolved" plus "new" when its moment moved one beat | The ledger reports it as `moved` (`warnings_moved`, `changes.moved`), neither new nor resolved; a moved finding that got worse is still shown |
| Flags raised only by expectations were never drawn | They are written in the band under the sheet with the sweep's |
| A `contact_hand` expectation acknowledged a flag raised by the surface side | Contact flags carry their hidden sides; each side needs its own expectation |
| Package: an out_dir that is a file raised `NotADirectoryError`; a file held open at the move left a hidden folder | A file is refused plainly; the move is retried for about 3 s, and an unfinished folder that cannot be removed is named in the error and cleared by the next export |
| A marker could land a frame off after a warp | It lands on the frame the warp sends its source frame to; a sheet marker counts as placed only on its beat's frame |
| A free leg pushed 0.32-0.37 studs under the floor at a key (M8) | Swing-up of lifted feet; none under the floor at a key (worst 0.000) |
| The mirror check depended on the nose point | It votes over the face, toes and knees |
| The README gave 0.00091 (the largest per-axis difference) as the socket's distance; "nothing is flagged" for the impact frame omitted the words stand-in's grip flag | The README gives the distance and the per-axis figure, and the impact frame's flags as they are |
| The hand socket and the beat-sheet round trip stamped r44 / r62 | The socket export runs last, so only it stamps the opened copies; the round trip is a dry run and stamps the captured revisions |
| The final run did not use the x-ray acknowledge, and xray2's caster flag rests on a speck | The x-ray windows declare in-frame expectations with `acknowledge`; the README names what each acknowledged and the speck's size |
| `plant_feet_world` promised metrics from the solve that never came | `solve_animation` returns `world_plants`; the critique gives each plant's constraint metrics |
| Viewer tests and the gated acceptance held ports 8973 / 8974 while running | They record the port the code asks for and bind any free one |

Taste suggestions (separate from defects):
- Done: clearance against the head cylinder (a lower bound on the distance), the hand's travel in the note, craft fixes out of `auto`; retime offers bound to their sheet and a true dry run; both stand-ins beside the 7.12 panel; the closing step dropped.
- Not done: pivoting on the planted foot through fast spins instead of quick lifted steps (the coil's 600-760 deg/s turn takes a step every 3-4 frames, the fastest at 145 studs/s; a pivot mode would read calmer, but it changes how the foot meets the floor, which is the user's call); merging an M8 track's consecutive plants; a minimum silhouette size before a body counts as partly in view (xray2's caster flag stands on a speck).

## Second re-review (fresh reviewer, after the re-review fixes) and the fixes

A second fresh reviewer re-ran everything (`animmcp-scratch\review_rr\`; suite and acceptance passed, bakes unchanged,
the tool interface only grew) and found the fixes' rough edges: the rebuilt world feet misbehaved in layouts the
acceptance does not try while reporting "passed", the M8 swing-up broke the brief's 25 deg limb check, the retime
binding failed once a different sheet followed an offer, and a sheet the scene refused left the clips edited. Everything below is fixed with a regression test or a probe,
and the second reviewer's own probes were re-run on the fixed code (copies in `animmcp-scratch\fin\rr2\probes\`,
outputs in `fin\rr2\logs\`).

| # | Finding | Fix | Evidence |
| --- | --- | --- | --- |
| 1 | M8: the lifted-leg swing-up (to the video's sole height, up to level) failed the brief's 25 deg acceptance: sidestep 59.5 deg (11.4 the round before), front kick 40.6; 10 of 30 tracks past 25; the free-leg clearing added more (50 deg on the sidestep) | A lifted leg swings only as far as clearing the floor needs, 10 deg at most, in its own lean plane first; past that it dips and the key's `notes` say by how much; M8's plants keep the other leg as drafted (`free_leg_swing_deg: 0`, a new optional plant field) and report where it dips (`warnings`) | The repo's `VideoReferenceAcceptance` on the reviewer's tracks: sidestep 14.9 deg, front kick 1.7; 30 synthetic tracks: worst limb 24.7, none past 25 (`fin\rr\m8\probes\limbs_all.py`); `test_video_reference` (swing limit, draft limbs within 25 and no leg through the floor at a key on the throw) |
| 2 | World plants crossed or overlapped R6 legs on a moving root and reported "passed": a 2 studs/s walk landed the feet at x -0.07 / +0.07 (legs 1.18 into each other); 7 of 17 all-pass layouts overlapped past 0.5 | A landing whose line from the hip joint would point in toward the other leg (R6's hip joint is half a stud outside the foot's column) moves on a line out from the column instead, through where the clip stands it with any inward part removed, or ahead along the way the body carries the leg (a walk lands ahead); a foot that would only hover moves a short way or stays. The reports now measure both feet off the floor (a run of 4 fails: a hop), crossed feet, leg overlap beyond the clip's own (past 0.5 fails) and fast steps (warnings) | The reviewer's 22 layouts (`wf_synth.py`, before/after in `fin\rr2\logs\wf_synth_before.out`, `wf_synth_after2.out`): the plants cross the feet in none, by the reviewer's own side-of-the-root measure (`wf_synth_cross_after2.out`); walks' overlap 1.18 -> 0.21; the slow turn's 8-frame hop -> 1 frame; the coil unchanged (both plants pass, same numbers); `test_scene_context.WorldFeet` (10 tests, 4 new: walking root, no long hop, release and free leg, close plants); the walking test fails on the old landing (legs 0.63 into each other). The reviewer's 42-layout sweep (`wf_grid.py`: three stances, walks to 4 studs/s, turns to 90 deg/s, both feet planted 2 s; `fin\rr2\logs\wf_grid_after2.json`): no layout whose plants pass crosses, overlaps past 0.5 or hops (before: 7 overlapped, up to 1.18, and 2 hopped, the 4 studs/s walk on 72 frames); the two fast turning walks that still cross for 1-2 frames fail (legs 0.81 and 0.95 into each other); 34 of the 84 plants pass (53 before, most of the difference the newly reported overlaps, hops and floating shuffles) |
| 3 | A retime offered from sheet X, then sheet Y with `retime=true`, moved C_Open's coil to f60 while Y's coilPeak is f51, and said it was on | Each clip's offer is worked out against the clock its key poses sit on (the scene records, per clip, the sheet it was last fitted to while an offer stays unapplied), so a later import of any sheet moves them as one import would | The reviewer's probe (`rr_retime_xy.py xy`): coil f51, settle_hold f108, as the one-call import; `test_chains.BeatSheets` (2 new tests) |
| 4 | Free-leg clearing rebuilt the leg per frame (0.53 studs out and back on a one-foot coil; 35 one-frame jumps of 0.5-1.69 studs in M8) | The least swing about the hip that clears the floor (15 deg at most, `free_leg_swing_deg`), eased in and out over 0.1 s | Coil, right foot alone: the free left foot moves no faster than the clip moves it (44.9 studs/s against 43.3); `test_scene_context.WorldFeet.test_a_release_and_a_free_leg_ease_without_a_jolt_or_a_pop` |
| 5 | M8: a pelvis root 5 cm below the hips, or 3 mm of jitter, slipped past the 1 mm hips-held test: feet 0.56-0.80 off the floor, 594 frames with both feet up, 76/78 plants "passed" | Hips within 3 cm of where they mostly are count as held (a world track of a subject standing in place rebuilds to itself) | The reviewer's wobble and jitter variants (`m8_feet_dir.py`): they draft as the exact root-relative ones, 0 frames with both feet up |
| 6 | The scene save sat outside the put-back: a sheet that renamed a window an expectation uses edited all five clips, then failed | The new record is validated before any session is edited; a save that fails afterwards puts the clips back; a scene revision file whose record write fails is removed | `test_chains.BeatSheets.test_a_sheet_the_scene_refuses_edits_no_clip_and_a_failed_save_puts_them_back` |
| 7 | The final run's guard only checked for `summary.json`, so a re-run would delete a user's file in final_run; the work folder was removed unchecked | It replaces only the entries it writes and refuses a folder holding anything else; the work folder carries a marker and is removed only with it | `final_run_script.py` |

Minor findings fixed:

| Finding | Fix |
| --- | --- |
| The release eased back from the unclamped Torso offset (a 0.148 drop in one frame) | It eases from where the slope limit left the body |
| Adjacent plants of one foot jumped 0.45 studs at the seam | A plant within 0.1 s of the same foot's last one takes the foot over: it holds through a one-frame gap and steps onto its spot through a longer one |
| Shuffles floated up to 0.16 | A foot shuffling alone carries the body; a shuffle floating more than 0.15 fails the plant |
| A hover the body's speed limit caused was blamed on rigid legs | The reason names the limit |
| A sudden turn's 2-frame flick (138 studs/s, 83 deg in a frame) passed silently | Steps faster than 60 studs/s or 45 deg of leg turn in a frame are listed in the plant's `warnings` (the plant still passes: a fast turn is the clip's, not a planting error) |
| A clear_self_collision fix from an earlier critique was applied to a changed clip (0.228 inside the head) | Fixes carry the source hash they were worked out on; repair refuses a stale one |
| A scene context hid other saved scenes' pins (the grip moved 0.566) | Every saved scene's pins count, with a context or without |
| Narrowed `frames` bypassed the held check | It covers the frames the fix's layer turns |
| `hold_gaze` on a pinned head reported not stale and took 4 refresh rounds | The target records the pose before the gaze, so the status shows the change at once; `solve_scene` re-takes own-pose targets until the root settles |
| Facing notes named bodies the shot does not show | Only bodies with some silhouette in the image are noted |
| A failed package move deleted an empty out_dir; an empty out_dir held open gave a raw WinError 32 | The folder is put back; the held folder is refused in plain words |
| Aiming straight up put the left arm 30.8 deg off | The half turn is taken about the axis perpendicular to the effector and the part (0.2 deg for either arm) |
| A held deep squat and seiza were refused as centimetres | Legs are measured along the bones when they never straighten |
| 1e308 raised a raw OverflowError; a 0.001 fps track made a 120,000-frame job | start/end, min_gap and prominence are bounded; fps is at least 1 and a span is at most 600 s |
| `m1_matrix.json` held no clip revisions though the README said it was stamped | It records each pose's revisions |
| Docs: "0.058", "7 single frames", the M1 table's panel-fit cells, the calls and seconds cited to a log without them, "25 files", "plants ease on", "re-verified on 30 tracks" without the 25 deg check | Corrected above (the final run's script now prints its calls and seconds into its log) |

Taste suggestions from the second re-review (separate from defects):
- Done: land steps on the column's side; report crossed legs and both feet up; swing a lifted M8 leg only as far as
  clearance needs; detect root-relative tracks by how the hips move, not within 1 mm; note facing only for bodies in
  view; say in the README that the panel fit cannot tell r61 from r51.
- Not done: pivot through fast spins; plant the coil through its 0.12x hold (or say that the release slides each foot
  3.1-3.8 studs inside it); exact (GJK) distances for the self-collision fix; a fix for C_Finale's arm after the grip's
  release.

Tried and not kept: a step that would leave its foot hovering lands nearer the hip joint instead (out from the column,
so never toward the other leg). It fixed the 2 s stride turn (0.13 -> 0.07) and 2 more of the 42 layouts' plants, but
three faster 1 s stride turns then stood a foot 0.101-0.104 off the floor where they had 0.08: a landing that touches
at its own frame can hover more later in the turn. Overall a wash, so the reviewed code stands
(`fin\rr2\probes\hover_rates.py`, `fin\rr2\logs\*_hover_experiment.*`; the coil and M8 were unchanged by it).

## Studio trial in the user's scratch place (2026-10-16, after the reconnect)

The user reconnected the server and gave the scratch places: the two Studio windows named "Place1", not VFX_TEST. Both
were read first (placeId 0, no scripts, an empty baseplate each), so neither is the Moonshot game; every write went to
one of them (`8cd4f47c...`) and checked `game.Name == "Place1"` and `PlaceId == 0` before changing anything. The
user's sessions were not opened: the trial used a fresh R6 session (`TrialJab`, fallback engine, so no Blender
process) created through the live server, and the Moonshot scene was loaded pinned to the captured revisions, which
reads saved revisions only (they stayed at their latest: C_Open r43, C_Finale r61, V_Open r11, V_Flight r18,
V_Finale r14). Evidence: `animmcp-scratch\studio_trial\`.

| Check | Result |
| --- | --- |
| The reconnected server | the new tools answer: `list_scenes`, `load_game_context`, `verify_scene`, `render_shot`, `edit_poses`, the stable-path import |
| Import at a stable path (M3 acceptance) | `ReplicatedStorage.AnimMCPTrial.TrialJab`: a KeyframeSequence, 86 keyframes, 3 markers, 0.95 s, `AnimMCPSession`, `AnimMCPRevision` 1, `AnimMCPSourceHash`, `AnimMCPImportedAt` (read back from Studio separately) |
| Re-import replaces in place (M3 acceptance) | after `edit_poses` (pelvis.turn +12 at the strike) the re-import says `replaced`; an ObjectValue planted before it still points at the same instance, the folder holds one sequence, the attributes say revision 2 and the new hash, and the keyframes changed (the Torso's yaw summed over keyframes -114.6 -> -159.0 deg) |
| The loop in a real session | `edit_poses` 0.27 s (a one-line result: the changed value, no new warnings, 6 unchanged) then the re-import 0.48 s: about 0.75 s from edit to Studio (wall time between calls, tool overhead included) |
| Live swap during Play (after the fixes below; direct calls with this tree's code on a scratch copy of the trial session) | live import 0.79 s: the running game's copy replaced (revision 4), the Edit write queued; after Play stopped the Edit copy still said revision 2; `apply_pending_studio_imports` 0.45 s: the Edit copy replaced in place (revision 4, the same instance) |
| Game camera against Studio | the catch (r 6.983 s; the game's camera there, FOV 47.76 deg) rebuilt in the scratch place from the capture's part CFrames (game truth) and seen through that camera in Studio, against `render_shot` at the same instant: overlaid at Studio's 1355x790 viewport the bodies coincide; the victim's extents agree within 1-4 px and the caster's within 1 px, except the heads (13-15 px: the render draws R6's head as a cylinder, Studio's Head mesh is rounded); silhouette overlap 0.94 for the caster, 0.78 for the victim, where shading and Studio's floor shadow trim the colour masks (the overlay shows no doubled edges). `verify_scene` on the live server: all 625 story samples within 0.0014 studs and 0.26 deg of the game's captured parts (`catch\studio_render_overlay.png`, `catch\compare_catch.json`) |

Defects the trial found, fixed with regression tests:

| # | Defect | Fix | Evidence |
| --- | --- | --- | --- |
| 1 | Every refusal from Studio (the place guard, a missing parent, a Luau error) reached the caller as "unhandled errors in a TaskGroup (1 sub-exception)": `studio_call` raised inside the MCP client's task groups, which wrap the error and hide the reason. The same wrapping made `live=true` outside Play crash instead of importing (the Play probe could not catch it) | `studio_call` raises after leaving the client (and raises the error itself out of any transport error group) | a read-only probe that errors on purpose arrived as a nested ExceptionGroup before the fix (`studio_trial\probe_wrap.py`); `StablePathImport.test_a_studio_refusal_arrives_as_itself_not_as_a_task_group_error` (a fake client that wraps as the real one does; fails on the old code); `test_a_live_import_outside_play_is_an_ordinary_edit_import` |
| 2 | The live swap could never run with `expected_place`: during Play the running game's datamodel is named "Game", so the importer's guard refused it (the live call failed with the wrapped error above; nothing was changed or queued) | during Play the guard checks the place name the Studio shows (its MCP listing, without a "(placeId: N)" suffix; it still showed "Place1" in Play) before any change; the Server write skips the name check; the queued Edit write keeps it | `test_live_swap_during_play_queues_the_edit_write` now passes `expected_place` to a fake that names the Server datamodel "Game" (fails on the old code); `test_a_live_swap_into_another_studio_is_refused_before_any_change`; the live-swap row above, in Studio |

Not run: an import naming another place, live in Studio (the session's auto-mode classifier blocked an import naming
"Moonshot", even as a guard test). The refusal is covered by the Lune test against a simulated DataModel and by the
tests above. Not checked: whether a game that already loaded the sequence plays the swapped keyframes without
reloading it.

Left for the user to look at: in the scratch place, `ReplicatedStorage.AnimMCPTrial` (TrialJab and its reference) and
`Workspace.AnimMCP_CatchFrame` (the 12 captured parts at the catch; the game camera there is CFrame
(-8.103, 9.327, -270.412) looking at (0.641, 4.480, -270.651), FOV 47.758); in the live state, the trial session
`c73d79b0...` (TrialJab r3) and the Moonshot scene `23959b9a...` with its catch renders. The live server runs the code
before these two fixes until it is reconnected.

## Open issues

- Root tracks between story samples miss 0.05 studs in the x-ray windows and at launch (above). Fix: re-capture with roots at camera times (needs Studio: the user's call).
- Moonshot findings from M5 (authored data, not fixed): the victim's V_Flight>V_Finale seam changes angular velocity by 1,776 deg/s (behind a camera cut and a freeze); V_Open>V_Flight by 1,512 deg/s in full view (`fix_seam` closes it); C_Finale's `look_up` key pose sits 24 frames after the game's `lookUp` beat.
- World planting on fast spins: the C_Open coil's plants both pass, but the spin is taken in quick lifted steps (one every 3-4 frames), with both feet up on 8 frames (three 2-frame runs and two singles, one in the release) and the fastest step at 145 studs/s (66.6 deg of leg turn in a frame; a warning). A pivot through the spin would read calmer (taste suggestion above). Plants that end inside the coil's 0.12x hold (0.60-1.00 s) fail honestly (0.20 off the floor).
- World planting in harder layouts than the coil: on the reviewer's 42 stress layouts (both feet planted for 2 s under walks to 4 studs/s and turns to 90 deg/s) 34 of 84 plants pass, and the rest say why instead of passing: mostly a foot 0.10-0.20 studs off the floor (two rigid legs over a moving body), then hops, legs overlapping past 0.5 and floating shuffles. Steps faster than a foot can follow are warnings.
- M8 weight shifts: two rigid R6 legs cannot both touch while the subject's knees bend and its weight moves, so 13 of 135 plants on the synthetic tracks stand 0.11-0.38 studs off the floor and report `failed` with the reason. Between plants the release blends back to the draft, which can move the R6 foot up to 1.67 studs where the subject's ankle moves 0.56, and 9 of 30 tracks have frames with both R6 feet up while the video has one down (34 frames, mostly jumps' take-offs and landings). A Torso roll or a crouch that shortens a leg's reach could close the first; not built (a roll moves the arms).
- M8: the drafted legs follow the video, so a leg the floor cuts stays cut: a lifted leg the video bends past what a 10 deg swing clears dips at its key (0.41 studs on the synthetic sidestep, noted on the key), and a free leg between keys can dip (the plants' warnings). Clearing them would turn the legs past the brief's 25 deg.
- M8: a track mirrored or swapped that shows no face, toes or bent knee cannot be told from a correct one, and a track upside down throughout with the arms past the head reads as a handstand.
- A scene package export that fails because another program holds one of its files leaves the unfinished folder beside out_dir (the error names it). The same server clears it on its next export there; after a restart, an export clears it only once it is an hour old (a younger one may be another export still running).

## Follow-ups (out of scope, noted only)

- `body.head.look_at` aims from the head's rest centre rotated by the chest, not from the posed head, so a turned or nodded neck aims slightly off (about 5 deg in the M4 gaze fixture). Fixing it changes existing bakes; `hold_gaze` measures from the eyes and is exact.
- Fallback `render_preview(mode="mp4")` returns no files and says nothing.
- The Studio plugin's default URL isn't the path `export_for_roblox` serves.
- The first `critique_motion` of a revision takes 6.5 s on C_Finale (it solves the parent for the diff) against 0.5 s after; keeping the parent's critique items when they are first computed would avoid it.
- No tool frame-steps a video to mark keys by eye (M8 step 2 is done by hand).
- `scripts/test_workbench.py` (from before this work) serves `export_for_roblox` on port 8973 while it runs, as the viewer tests did before the re-review fix.
