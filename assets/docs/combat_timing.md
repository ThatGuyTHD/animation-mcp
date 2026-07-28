# Combat Timing Rules — Roblox-calibrated numbers

Frame counts assume 60 fps (the export default). These are the numbers the
`timing_rhythm` gate checks against; deviate deliberately, not accidentally.

## M1 chains (left-click combos)

- **Cadence:** one hit every 0.30–0.45 s. Faster reads as spam; slower drops combo feel.
  Players expect the full 4–5 hit chain to take ~1.4–2.0 s.
- **Per hit at 60fps:** windup 7–12f, strike 3–5f, contact hold 3–5f.
- **Finisher:** windup ×1.5–1.8, contact hold ×1.7–2.0, then 0.35–0.7 s recovery (endlag).
- **Rhythm break:** the finisher must break the cadence — the pre-finisher gap is the tell.

## Hitboxes & gameplay sync

- Hitbox active window: 0.05–0.12 s (3–7 frames). `HitboxOn` fires 1–2 frames *before*
  visual contact (latency compensation), `HitboxOff` 1–2 frames after the hold starts.
- The `Hit` marker sits exactly at full extension of the striking limb. The
  `marker_alignment` gate verifies this against the solved motion (peak-reach frame).
- Cancel windows open after contact, never before: `CancelOpen` at contact+2f.

## Hit pause (hit-stop)

- Light hits: 2f. Mediums: 3f. Finishers: 4–6f. More than 8f feels like lag in Roblox
  because the *server* keeps moving — hit pause is visual-only here.
- Hit pause is inserted by the compiler (timeline expansion), so markers after it shift
  automatically. Never hand-shift marker times around a pause.

## Movement during attacks

- Standard M1s: lock both feet, drive with torso/root rotation only. Step-in distance
  via root motion ≤ 1.5 studs per hit (visual mode is fine).
- Dash attacks: 6–12 studs over 0.25–0.4 s — always `gameplay` mode (the game's
  body-mover does the travel; anim carries the lean). Visual-mode dashes desync the
  server position and rubber-band.
- WalkSpeed during a combo is the game's job; the combat config carries
  `walkSpeedMult` per move so gameplay code can slow the attacker.

## Recovery & endlag economics

Endlag is the balancing currency of Roblox combat: fast chains with no endlag are
oppressive. Budget recovery = (total damage dealt / cadence) × ~0.4. The combat config
exports `endlag` so designers can tune without re-animating.

## Benchmark: Combat Warriors (verified numbers only)

The platform's melee benchmark, studied 2026-07 (see the
`combat_warriors_*` reference entries for sources):

- **Feel formula:** weighty windup, fast release. Windups are distinct enough
  per weapon to be recognized from anticipation alone, with a feint window in
  the early windup — your telegraph is a readable, cancelable gameplay contract.
- **Parry:** guard pose with a **~0.5 s** active window; success stuns the
  attacker **~1.75–3 s**, a whiff self-stuns **~1.5 s**. Defense animations need
  distinct stance / success / failure poses that read in under half a second.
- **Hitboxes ride the swing arc** (raycast along the animated blade). The
  `marker_alignment` gate enforces the same honesty here.
- **Every weapon has a unique finisher**; glory kills are paired synchronized
  two-character cinematics. Executions are where quality budget shows.
- **Not publicly documented (do NOT invent):** per-weapon windup/active/recovery
  durations, hit-stop frame counts, camera-shake magnitudes. If you need them,
  measure in game; until then this file's genre norms above are the calibration.
