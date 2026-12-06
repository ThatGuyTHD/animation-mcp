# Style Bible — Roblox Combat Animation

How combat animation should *feel* in this system, and which knobs produce which feeling.
You (the AI) control feel through: strike selection, timing profile, style sliders, fragments,
arcs, holds, and hit pauses. These combat style suggestions are optional. Direct joint pose authoring is available for any performance.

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
