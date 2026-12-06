# Making the server cheaper and quicker for an agent to use (2026-11-22)

Asked for by the user after the generated animations were rejected: "ok now make the animation mcp way
better for claude to use". State file for later sessions; the code is the source of truth.

## What the evidence was

Every Claude Code transcript on this PC was scanned for calls to this server (the scan scripts were
scratch and are not kept): 4,295 distinct calls in 83 sessions, counted once each (forked transcripts
repeat their parent's calls).

| Finding | Number |
| --- | --- |
| Tools that carry the work | 12 of 124 tools made 85% of the calls; 64 were never called |
| `solve_animation` | 735 calls, the most of any tool, though every reading tool already solved a changed plan itself: the instructions string told the agent to call it |
| Largest reply cost | `sample_motion` JSON: 2.6 of the 12 million reply characters, about 9,700 a call, 24 frames at most, so clips were read in several calls back to back. Then `author_poses` (2.0 M), `critique_motion` (1.9 M), `inspect_motion_landmarks` (1.3 M) |
| Every reply | pretty-printed with two-space indentation, plus a 64-character hash and two "not_reviewed" objects |
| The manual | `animmcp://docs/quickstart` was opened in 14 of the 83 sessions |
| Errors | 87: Studio import failures and revision conflicts, missing `session_id` with several sessions open, a numeric marker value, `'light'` as a camera-shake value crashing export, `layer_id` on a baked pose layer, unknown beat roles |

## What changed

- **Replies** (`sessions.dense`): compact JSON, one top-level key per line, one line per item for long lists.
  Only `get_session_status` and `record_motion_review` still carry the source hash and review records;
  `ANIMMCP_REPLY_PROVENANCE=full` puts them back on every reply (the older `build_*` and `record_*` scripts
  read `source_hash` from each reply and need it if they are run again).
  `render_preview` now ends with one JSON object (it used to end with two back to back).
- **One call per step.** Every tool that changes the clip takes `review=true` (solves and returns the review
  as lines: status, each new or worse finding and craft note with frames and fix, the legs) and
  `look='keys'|'strip'|'motion'` (returns that picture). `author_poses` also takes a pose's own `markers` and
  `hit_pause`, and `polish`. `review_motion` reviews the clip as it stands. `solve_animation` is optional.
- **`author_poses(merge=true)`** inserts or replaces single poses by id; **`restore_revision`** undoes the
  last change (the latest earlier revision whose clip differs) or returns to any earlier revision, as a new
  revision.
- **`sample_motion`** returns a table by default (`motion_readout.trace`): a row per frame with body offset,
  turn/lean/tilt, hands, feet (lowest corner, standing or in the air), head, and the fastest limb's speed.
  The old shape is `format="json"`.
- **Sessions**: `session_id` may be the first 6+ characters of an id (unique or an error; also in
  `compare_motion`, `export_game_pack`, `compare_clips` and `fork_session`);
  `fork_session` copies a saved session; `list_sessions` is one line per session with `search` and `limit`.
- **`guide(topic, section)`** returns the manual a part at a time. The quickstart was reordered around
  hand-posing; the performance route (generation, grounded legs, loops) moved to `assets/docs/performances.md`.
  `create_rig_session` replies with a four-line `how`.
- **Instructions string**: hand-posing first, the one-call loop, no "-> solve_animation ->".
- **Input errors fixed**: numeric marker values, named camera-shake strengths (`light`/`medium`/`heavy`),
  clearer `layer_id` and beat-role messages.
- **Review accuracy**: the craft review reads an impact on the limb the author named; the leg lines no longer
  call a kick a sliding, splayed stance: where the solve itself moves a foot a quarter stud or more (a step,
  a leg sweeping up into a kick) the foot is not standing, a smaller declared shift (a stance pivot) still
  counts as standing and as slide, and the splay finding uses the largest lean while the foot stands.

## Measured

The quickstart's R6 jab-cross, made, marked, polished, looked at, critiqued, edited once and critiqued again:

| | Calls | Reply characters | Images |
| --- | --- | --- | --- |
| Before | 10 | 14,562 | 2 |
| After | 3 | about 5,600 | 1 |

Reading the 49-frame clip as numbers: before, 32,194 characters for 10 frames (at that rate about 158,000 for
all 49, in three calls; not run); after, 5,290 characters for the whole clip in one call.

Cold use on a new clip, by the session that made these changes, not a fresh one (`exports/agent_loop/`: a
hand-posed R6 front kick, `Kick_Front_playback.mp4`, `Kick_Front_keys.png`, `kick_calls.tsv`; its plan is
`examples/plan_kick_front_r6.json`): 16 calls and 28,940 reply characters for the whole session. Of six pose
experiments after the first version, one improved the clip (a softer set-down) and five made it worse and
were taken back: each time the R6 solver refit the stance, or the straight leg dipped into the floor, in
answer to a small change. The clip kept is the first version plus that one change. That session is where `merge`,
`restore_revision` and the leg-report fix came from.

Cost: the full tool listing grew from 179,469 to about 199,000 characters (four new tools, `review`/`look` on
42 tools). Clients that load schemas on demand (Claude Code) pay it only for the tools they load.

## Checks

- `scripts/test_agent_loop.py` (21 tests) covers all of the above. Full suite: 806 OK before this work,
  827 OK after (28 skipped in both). `scripts/smoke_test.py` passes.
- Nothing was tried in Roblox Studio; nothing here changes exported animation data.

## Not done, and known

- The connected `animation-mcp` server in the Claude app runs the old code until it is restarted.
- Hit-limb guess: on the quickstart's R6 jab-cross the solve guesses `right_hand` for the jab (the torso turn
  drives the right arm forward further than the left arm travels). The review marks guessed limbs with `?`.
  Naming the limb (`effector`) is the fix per clip; the guess itself was left alone. `export_game_pack`'s
  strike hand comes from the same hits, so a pack built from clips without `effector` can name the wrong hand.
- R6 kicks from a staggered stance: the support foot floats up to 0.25 studs for three frames while the straight
  kicking leg passes under the hip (the solver warns). Three attempts to pose around it made it worse.
- `motion_authoring.md` has two sections of 31,000 and 47,000 characters; `guide` returns them whole when asked.
- No batch-call tool was added: after the changes above the remaining chains are single calls.
- `inspect_motion_landmarks` still answers in its long JSON (the fourth-largest reply cost); `sample_motion`'s
  `joints` columns cover a tip's path, not its part bounds.
- The R6 solver's automatic stance refits are now the main friction in hand-posing: a small change to a foot
  or a pelvis tilt can re-place both feet. `list_adjustments` and `set_automation` exist for it; nothing here
  changed the solver.
- Nothing is committed: the branch already carried a large uncommitted tree before this work, so commits
  are the user's call.
