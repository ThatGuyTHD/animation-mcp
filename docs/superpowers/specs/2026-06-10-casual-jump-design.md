# Casual Natural Jump — Animation Design

**Date:** 2026-06-10  
**Target:** Roblox, export via AnimMCPImporter  
**Duration:** ~0.9 s @ 30 fps  
**Style:** Casual / natural  

---

## Beat Timeline

| Beat | Time (s) | Pose Fragments | Notes |
|------|----------|----------------|-------|
| 0 — ready | 0.00 | `idle` | Standing start |
| 1 — anticipation | 0.15 | `land_crouch` | Squash, weight loading |
| 2 — launch | 0.30 | `overhead_smash_windup` + `on_toes` | Body stretches upward, heels lift |
| 3 — apex | 0.55 | `jump_tuck` | Knees drawn up, held airborne |
| 4 — land | 0.75 | `land_crouch` | Impact absorption, squash |
| 5 — settle | 0.90 | `idle` | Return to standing |

---

## Root Motion

- **Kind:** `hop` (round-trip — peaks at midpoint, returns to ground by end)
- **Segment:** beat 2 (launch, t=0.30) → beat 4 (land, t=0.75)

## Foot Locks

- **Active:** beats 0–2 (grounded pre-launch) and beats 4–5 (grounded post-land)
- **Off:** beats 2–4 (airborne — legs must stretch and tuck freely)

## Markers

- `grunt` at beat 2 (t=0.30) — effort sound on launch

## Style Modifiers

- `casual` — soft easing, no hit-pause, natural weight

---

## Authoring Flow

1. `create_rig_session` (engine: fallback)
2. `list_pose_library` to confirm fragment names
3. `compose_move` with above beat plan
4. `set_root_motion` — hop seg beat 2 → beat 4
5. `lock_feet` — grounded ranges only
6. `add_markers` — grunt at beat 2
7. `apply_style_modifiers` — casual
8. `solve_animation` (fallback engine)
9. `render_preview` + `critique_motion`
10. `repair_animation` if critique flags issues
11. `export_for_roblox`
