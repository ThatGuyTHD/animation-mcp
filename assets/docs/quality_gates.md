# Quality Gates

`critique_motion` runs every gate against the baked Level-3 samples and returns findings:
`{gate, severity, frames, metric, message, fix}` where `fix` is a ready-to-apply repair id
for `repair_animation`. Severities: `fail` blocks export (unless forced), `warn` is judgment,
`info` is taste.

| Gate | What it measures | Threshold (defaults) | Auto-fix |
|---|---|---|---|
| `foot_sliding` | ankle XZ speed while that foot is in a lock span or below contact height | > 0.6 studs/s during contact ⇒ warn, > 1.5 ⇒ fail | `pin_feet` |
| `floaty` | speed contrast: peak effector speed ÷ mean speed across the move | < 3.0 ⇒ warn (motion is uniform), < 2.0 ⇒ fail | `retime_strikes` |
| `weak_impact` | per `Hit` marker: peak striking-effector speed in the 6 pre-contact frames, and hold stillness after | < 18 studs/s peak ⇒ warn; hold < 3 frames ⇒ warn | `add_contact_hold`, `increase_extension` |
| `timing_rhythm` | hit cadence vs combat_timing.md; windup ≥ 4 frames; finisher rhythm break | cadence outside 0.25–0.55 s ⇒ warn | `retime_beat` |
| `silhouette` | extension reach outside torso box at each `Hit`; limb-overlap ratio front view | striking effector < 1.1 studs outside torso ⇒ warn | `increase_extension` |
| `joint_integrity` | elbow/knee angle vs limits; angular velocity spikes (pops) | outside limits ⇒ fail; > 40°/frame spike ⇒ warn | `clamp_reach` |
| `root_motion_bounds` | total root travel, per-frame root teleport | > profile max ⇒ fail; > 0.5 studs/frame jump ⇒ fail | `smooth_root` |
| `marker_alignment` | `Hit` frame vs actual peak-reach frame of the striking limb | off by > 3 frames ⇒ warn | `align_hit_markers` |
| `scale_sanity` | NaNs, reach beyond rig limits, feet through floor | any ⇒ fail | — (re-solve) |
| `loop_seam` | first vs last frame pose distance when loop=true | > 1° mean joint delta ⇒ fail | `close_loop` |
| `too_basic` | distinct pose count, torso-yaw variance, easing variety | < 4 distinct poses or zero torso rotation ⇒ info | (add fragments/strikes) |
| `export_rules` | priority must be a valid AnimationPriority; anims with hits must be Action-tier (locomotion cycles correctly use Movement/Idle); length, density, names | violation ⇒ fail | — |

## Using the loop

1. `solve_animation` → 2. `render_preview` + `critique_motion` → 3. read findings →
4. `repair_animation(fix_ids=[...])` for mechanical fixes, or edit the plan for taste issues →
5. re-solve, re-critique. Converge in ≤ 3 loops; if a gate keeps failing, the plan is wrong,
not the tolerances — change strikes/timing rather than fighting the same fix.

A `quality_score` (0–100) summarizes: 100 − Σ(fail 15, warn 5, info 1), floored at 0.
Ship at ≥ 80 with zero fails.
