# Roblox Export Rules

What the exporter produces, why, and the constraints Roblox imposes.

## The two paths into Roblox

1. **Primary — `anim.json` + Studio companion plugin (recommended).**
   The plugin builds a `KeyframeSequence` directly: nested `Pose` instances per body part,
   quaternion CFrames, easing styles, **and `KeyframeMarker`s**. This is the only path that
   carries markers — FBX import cannot create them. Quaternions cross the boundary verbatim
   (`CFrame.new(x,y,z, qx,qy,qz,qw)`), so there is no euler-convention risk.
2. **Secondary — FBX via Blender** (`export_for_roblox formats:["fbx"]`).
   For Roblox's Animation Editor importer or external DCC round-trips. Markers must then be
   re-added by hand or via the sidecar + plugin. Use only when a human wants to polish in
   the Roblox editor timeline.

## Hard rules (enforced by the `export_rules` gate)

- **Priority:** combat moves export `Action` (or `Action2`–`Action4` for layered systems) —
  anything lower gets eaten by Movement/Idle tracks. Locomotion cycles are the inverse:
  they export `Movement` (walk/run) or `Idle` so actions override them; the cycle
  templates set this automatically. 
- **HumanoidRootPart is never animated.** Character travel = gameplay code; the `Root`
  joint (LowerTorso) carries visual-only offsets. Gameplay root motion ships as data in
  the combat/action config, not as keys.
- **Config file by category:** moves with `Hit` markers export `combat_config.json` +
  `CombatConfig.luau` (hit windows, damage, knockback, cancel windows); everything else
  exports `action_config.json` + `ActionConfig.luau` (marker event timeline, footsteps,
  loop/priority/category, root motion). The plugin's config button tries both.
- **Default-slot replacement:** animations that replace Animate-script slots (walk, run,
  idle, swim...) need their final keyframe NAMED `End` — the script's re-loop logic
  listens for `KeyframeReached("End")`. The plugin names the last keyframe `End`
  automatically on import.
- **Length:** ≤ 10 s per Roblox limits (combat moves should be ≤ 3 s anyway).
- **Keyframe density:** baked at 60 fps then reduced (quaternion error pruning, default
  tolerance 0.7°). Typical 1.5 s combo ⇒ 25–60 keyframes/joint, well inside asset limits.
- **Names:** `Pose` names must exactly match R15 part names; the rig profile guarantees it.
- **Loops:** `Loop=true` requires first/last poses within 1° per joint (`loop_seam` gate).
- **Scale:** rotations are scale-independent; root translation is in studs calibrated to the
  rig profile. Re-export the profile from your actual avatar if it's scaled (plugin button).

## Easing across the boundary

Engine curves are baked to frames before export, so Roblox easing fidelity is not load-bearing;
reduced keys export as `Linear` poses by default (dense enough that it's invisible). `keys`
mode instead exports sparse authored keys with mapped `PoseEasingStyle` (back→Elastic-ish is
NOT mapped — bake mode handles overshoot correctly; prefer bake mode, the default).

## Asset workflow

The plugin parents the `KeyframeSequence` to `ServerStorage/AnimMCP/<move>`. For playtesting,
the plugin's *Register Temp Id* button uses `KeyframeSequenceProvider:RegisterKeyframeSequence`
(session-local hash id). For production, right-click the sequence → *Save to Roblox* and paste
the published asset id into the combat config (`animationAssetId`).
