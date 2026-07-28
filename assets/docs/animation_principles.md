# Animation Principles — as MCP controls

The classic principles, mapped to the exact tool/parameter that implements each one.
Use this as a checklist when a critique report says something feels off but you're not
sure why. The examples lean combat (the hardest case), but every row applies to every
category: an emote's raise is its anticipation, a dance bounce is its timing contrast,
a sit's counter-lean is its solid posing, a reaction's slow recovery is its
follow-through.

| Principle | What it means in motion | The control in this system |
|---|---|---|
| Anticipation | Coil before release | windup beats (grammar adds them); `finisher_mult.windup`; `crouch_small`/`crouch_deep` fragments |
| Timing | Speed contrast carries meaning | timing profiles; per-beat `dur`; `snap` strike easing |
| Slow in / slow out | Eases, never linear body motion | beat `ease`; style `windup_ease`/`recover_ease` |
| Follow-through | Loose parts arrive late | style `drag_frames` (hands/feet/head key offset by chain depth) |
| Overlapping action | Next action starts before last ends | m1 template: next windup IS the recovery; never pass through neutral |
| Arcs | Organic motion curves | IK `shape`+`bow` (`apply_motion_path`); style `arc_bias` |
| Exaggeration | Push past plausible | style `exaggeration`; fragment weights > 1.0 |
| Staging / silhouette | One readable shape per moment | bladed stances, extension past the body box; silhouette gate |
| Secondary action | Small supporting motion | overlays (guard fragments, head snaps); hit-pause vibration |
| Solid posing | Weight, balance, line of action | the pose library encodes it; keep poses from the catalog as bases |
| Appeal | Confidence, clarity | escalate energy, end on the finisher, hold the end pose |

## Force = d(pose)/d(t)

The engine interpolates poses; *perceived force* is pose distance divided by time.
To hit harder you either (a) increase pose distance — windup further from extension,
more exaggeration — or (b) decrease strike time. Never fix weak impact by adding frames
to the strike; that's backwards.

## The 2-frame rule

At 60 fps, any motion that completes in ≤2 frames is invisible as motion — players see a
teleport between two poses. That's *good* for strikes (pose A → pose B + hold = impact)
and *fatal* for windups (the tell disappears). Minimum windup: 4 frames; minimum the
critique gate enforces.
