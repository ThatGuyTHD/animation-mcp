# Edit-precision suite (frozen)

Measures whether a fresh Claude, given one request in words and a session holding a benchmark clip, can make
exactly that change and nothing else. Written and frozen on 2026-10-24 before any design work on per-channel
control; its SHA-256 hashes are in `../PROGRESS.md` and `MANIFEST.sha256`. Do not edit `suite.json`,
`evaluate.py` or `fixtures/` after the freeze; a change would need a new version and a new baseline run.

- `suite.json`: the requests, the channels each may change (`allowed`, frame windows inclusive) and the
  measurable expectations, plus the tolerances (asked change within 1 frame / 2 deg / 0.05 studs; every other
  channel within 0.5 deg / 0.01 studs on every frame; clip length and marker frames unchanged; a reported
  collateral change still fails).
- `fixtures/<clip>.json`: the plans of the baseline benchmark clips (made by fresh animator subagents with the
  untouched tool), with their source session and revision.
- `evaluate.py`: bakes fixture and edited plan with the same code and checks one request.
  `python evaluate.py <server dir> suite.json --selftest` checks that an unedited clip passes every protected
  check and fails every asked one.

Channels measured: the R6 joint rotations (Torso, Head, Left/Right Arm, Left/Right Leg), the root position, and the
world positions of every part and its tip (hands = arm tips, feet = leg tips, head tip). Body-control names map to
them: `left_hand` = Left Arm + its world points, `pelvis` = Torso + root + torso position, and so on.

Protocol per request: create a fresh session holding the fixture plan (`create_rig_session` r6_classic, then
`set_plan`), give a fresh editor subagent only the request's words, the session id and the quickstart, no
knowledge of `allowed` or `expect`; when it ends, evaluate the session's final plan with the same server code the
editor used.
