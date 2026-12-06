# Mechanical review and visual evidence

`critique_motion` reports `mechanical_status` (passed/warning/failed), individual
findings, applicable/skipped checks, metrics and constraint residuals. The legacy
`quality_score` is null and `shippable` is always false; both are deprecated.

Always checked: sample consistency, finite data, normalized rotations, marker
range and requested contact constraints. Declared rig limits and abrupt angular
motion produce explicit warnings while preserving authored poses. Loop checks
report maximum joint endpoint error, root displacement and angular/root velocity
at the seam, not an average that can hide one broken joint. Grip errors include positional/orientation residuals,
failed frames and unreachable targets. Clearance reports penetration of a tagged
point against its chosen ground threshold; it is not general mesh collision QA.
Full measured part bounds are also checked against the floor. Contact fade
intervals report their target distance separately; contact success applies to
full-strength frames and does not certify a convincing approach or release.

Combat style/cadence/impact suggestions are opt-in via `intent="combat"` and require
the expected measured humanoid landmarks. They are suggestions, not artistic laws.
No pose-count score penalizes a quiet hold or an original noncombat performance.
Roblox Marketplace emote duration rules apply only to `export_target="marketplace_emote"`.
The game-animation route does not impose a universal ten-second cap.

`visual_review` and `runtime_review` are separate states. Inspect actual source
references, rendered assemblies, continuous playback and target-rig behavior before
recording acceptance. Evidence must match the current source hash/revision. Plan
changes invalidate old reviews. Offline rendering is not game capture or measured
runtime performance. Automated repair is opt-in; review suggested changes before
applying them and re-render the same shots afterward.
