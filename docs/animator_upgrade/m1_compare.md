# Milestone 1: one benchmark move reworked with the new controls (C1 Compass Needle)

Baseline: `bench_base_C1` (fresh animator, today's tool, r24). Rework: the same plan with four per-channel edits made
with the new tools (`compare/c1_rework.plan.json`); no pose was changed:

1. `set_steps([{from_beat: "load", to_beat: "stomp", drawings_per_second: 24}])`: the descent is drawn, not splined
   (drawings 16, 18, 21, 23, 26, 28, 31, contact at 33), after the reference's 3 drawings over ~4 frames at 24 fps.
2. `edit_poses(stomp, set {left_hand.offset_frames: 2, right_hand.offset_frames: 2})`: the claws arrive after the foot.
3. `edit_poses(guard, set {right_hand.ease: "cubic_in", head.offset_frames: 3, head.offset_keeps: "pose"})`: the fist
   snaps up; the head settles 3 frames after it.
4. `set_polish(still=[{from_beat: "stomp", to_beat: "impact_hold"}])`: the impact hold is dead still ("nothing eases").

Renders (game-camera and front three-quarter strips through the shared ray-cast renderer, `probes/game_strip.py`):
- `compare/c1_stomp_close.png` (front 3/4, frames 27-40, baseline top, rework bottom)
- `compare/c1_guard_game.png` (game camera behind/above, frames 54-70)
- `compare/c1_baseline_vs_rework_front34.gif` (every frame side by side, 17 ms per frame: play it at real speed)

**Is the difference visible? Honest call:**
- **Stomp:** yes, frame by frame: the baseline's foot is already dropping at f31-32; the rework holds the f31 drawing and
  hits on f33, so the contact reads as one hard drop. At real speed it is a 5-frame event, so the difference is a
  slightly harder, snappier hit, not a different move.
- **Claws after contact:** visible in the front view (the arms still travelling at f35-37); invisible from the game
  camera behind.
- **Guard:** visible from the game camera: at f60 the rework's fist is still low and whips up by f62-64 (a snap) where
  the baseline eases up from f58. The late head is not readable from behind.
- **Impact hold:** stillness vs a slight polish drift; barely visible.
- **What the rework does not fix:** the poses. The reference stance drops the body low with the knees out; on R6 the
  baseline body rises 0.25 studs on the stomp (rigid legs in a wide stance). That is the biggest fidelity gap and it is
  a pose/solver problem, not timing.

Not done: engine playback in Studio (the AnimTests place is not open); only the user can judge real-speed feel.
