# Style Bible — Roblox Animation

How animation should *feel* in this system — combat first (it is the hardest
case), then every other category. You (the AI) control feel through: strike or
action selection, timing profile, style sliders, fragments, arcs, holds, and
hit pauses. You never control it through bone angles.

## The one rule

**Fast actions, slow consequences.** The strike itself is nearly instant (2–5 frames).
Everything around it — the windup before, the hold after — is where the time goes.
If a move feels wrong, the strike is almost never the problem; the surrounding time is.

## Energy anatomy of a hit

```
windup        strike   contact      recover
(slow coil)   (snap)   (frozen)     (ease out)
~40% time     ~10%     ~15%         ~35%
```

- **Windup** stores energy: coil the torso the opposite way, drop the weight, chamber the fist.
  The audience reads the windup, not the strike. Bigger windup = heavier promised hit.
- **Strike** spends it instantly. Use `snap`/`expo_in` easing: nothing… nothing… EVERYTHING.
- **Contact** proves it. Hold the extension. Add hit pause on hits that matter.
- **Recover** pays for it. Big moves recover slowly (endlag is a *feel* feature, not a penalty).

## Style recipes

| Feel you want | profile | style | extra |
|---|---|---|---|
| Shonen anime rush | `anime_rush` | `anime_shonen` | hit pause 2–3f per hit, arcs on hooks, finisher launcher |
| Grounded martial arts | `weighty_realistic` | `grounded_realistic` | minimal overshoot, kick re-chambers, short holds |
| Colossus / heavy brute | `heavy_single` | `heavy_brute` | hold at top of windup, vibration on impact, long endlag |
| Blur speedster | `anime_rush` | `speedster` | 2-frame strikes, 8–12 frame *stillness* after the flurry |

## Posing taste

- **Bladed beats square.** A side-on stance gives a silhouette; a square stance gives a wall.
- **The line of action is the torso.** Every strike pose should have a readable C- or
  reverse-C curve through LowerTorso→UpperTorso→Head. The catalog poses do; keep it when editing.
- **Opposites create power.** Fist forward = opposite shoulder back, opposite foot planted.
- **Asymmetry always.** Mirror-perfect poses read robotic; the seed poses bake small asymmetries in — don't zero them.

## Anime exaggeration, specifically

Turn `exaggeration` up (0.5–0.8): torso/head rotations push past realistic. Turn `overshoot`
up (0.35–0.5): limbs blow past their pose and settle back — reads as force, costs nothing.
Long contact holds + hit pause + camera shake markers do the rest. The cheapest "anime"
upgrade is always *more contrast*: slower slow parts, faster fast parts, stiller holds.

## What players actually see

Roblox gameplay cameras sit high-behind. Vertical motion (crouches, rises, overheads) and
silhouette changes read clearly; subtle forward lean does not. When in doubt: deeper crouch,
higher fist exit, bigger torso yaw.

## Lessons from the platform's benchmarks (studied, not guessed)

**Combat Warriors** (the community's melee animation gold standard, animated in
Blender by paid specialists — its credited animator also animates The Strongest
Battlegrounds):

- **Weighty windup, fast release.** Every weapon's windup is distinct enough
  that players — and even auto-parry cheats — recognize the attack from its
  anticipation alone. The telegraph is a *gameplay contract*: feints work
  precisely because the early windup is readable and cancelable.
- **Honest arcs.** CW's hitboxes are raycasts cast along the animated swing
  itself (Raycast Hitbox module): where the blade travels IS what hits. Never
  cheat an arc the gameplay doesn't follow — this system's `marker_alignment`
  gate enforces the same contract.
- **The animation set is a system, not a pile.** Distinct per-weapon M1 sets,
  criticals that ragdoll, parry pose (~0.5 s window), kick/stomp punishes,
  per-weapon finishers, and paired glory-kill cinematics that lock both
  characters. Variety and pairing, not just polish, is what reads as quality.
- **Movement sells the combat.** Sprint/dash/slide/crouch/wall-climb with
  animation-cancel tech make the *spaces between* attacks feel alive. A great
  moveset with stiff locomotion still feels cheap.
- **Physics finishes the job.** Deaths hand off to ragdoll; reactions and
  knockback continue the animation's energy. Author the hit; let physics own
  the aftermath (knockback vectors in the combat config are that handoff).

**The Strongest Battlegrounds**: praised for "smooth motion without excessive
effects" — the feel comes from motion quality and accumulated small details,
not VFX volume. **Deepwoken**: deliberately steppy, "low-bit" stylization that
players love — readable stylization beats raw smoothness; a style is a choice
consistently applied.

## The other categories

- **Locomotion** — author in place; the Humanoid drives travel and the game
  scales playback to ground speed (`AdjustSpeed(speed/16)`). The gait's
  personality lives in posture (lean, arm carriage) and the down/up beat of
  each step, not in tempo. Never bake speed into the cycle.
- **Idles** — alive but calm: breathing, weight shifts, small head drifts.
  Peak tip speed 0.25–8 studs/s (`idle_life` gate). An idle is wallpaper for
  twenty players at once; it must never demand attention.
- **Emotes** — the whole body performs, or it reads robotic: every gesture
  carries torso rotation or lean, a head accent, and a weight shift. Bookend
  at idle_neutral so track fades blend cleanly. Springy arrivals (`back_out`)
  and real holds sell personality.
- **Dance** — keys land ON the beat grid (`dance_beat`, 120 BPM half-beats);
  metronomic timing is *correct* here. Expression comes from pose spacing,
  alternating sides, and bounce depth.
- **Interactions** — believable beats flashy: `subtle_natural` style, the
  torso leads every reach, and the object's weight shows in the counter-lean.
- **Reactions** — fast in, slow out: the hit/scare arrives in 2–5 frames, the
  recovery breathes over half a second. The asymmetry IS the read.
