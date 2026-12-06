# Reference sheet: animator control upgrade (milestone 0)

Inspected 2026-10-24. Frame grabs are in `refs/`, which stays local: it is third-party footage, so it is not in the
public repository, and the source links below lead to the videos. (The grabs are contact sheets drawn from the playing
video in the browser pane,
labelled with the source time in seconds). Each entry says what was inspected, what was measured, and which
decision it feeds. Tool documentation (Cascadeur, Blender, Roblox API, Moon Animator, timing primers) is in
[`references_tools.md`](references_tools.md), written by a research agent from pages it opened, with a URL per
claim; its key answers are summarised in section 4. Nothing was downloaded.

Frame counts: anime sources are 23.976 fps (counted at 1/24 s steps); Roblox gameplay videos are 60 fps when the
uploader's stream offers it (Rogue Demon at 720p60), 30 fps otherwise (TSB, JJS videos below), so their counts are
±1 frame at 30 fps (±2 at 60).

## 1. Anime sources

### 1.1 Akaza, "Technique Development, Destructive Death: Compass Needle" (Demon Slayer: Mugen Train)

Source: [YouTube lEI1GvHoN5w](https://www.youtube.com/watch?v=lEI1GvHoN5w) ("Technique Development...Compass
Needle", 21.8 s, 854x480, an uploaded excerpt of the film/TV version). Grabs: `refs/compass_needle_overview_1s.jpg`,
`refs/compass_needle_claw_stomp_12fps.jpg`, `refs/compass_needle_stomp_24fps.jpg`, `refs/compass_needle_stance.jpg`.

**Correction to the brief.** Compass Needle is not an attack and not a jump-and-smash. It is a stance: a stomp
that plants the lead foot, the snowflake "compass" spreads out from under him, and he settles into a wide stance
with a guard. The "ground smash" in it is the **foot stomp**. The benchmark move C1 is written from what the frames
show (a stomp into a stance), not from the brief's wording.

What the frames show (times are the clip's):

| span (s) | frames @24 | what happens |
|---|---|---|
| 2.58 - 3.08 | ~12 | close-up: hands flex into claws; drawings change on 2s, then **hold still ~8 frames** (2.83-3.08 identical) |
| 3.167 | 1 | empty ground (the foot is above frame): a one-drawing gap that reads as a beat before the hit |
| 3.208 = 3.250 | 2 | sole enters the top of frame, **same drawing held 2 frames (on 2s)** |
| 3.292 | 1 | one more drawing, foot lower |
| 3.333 | 1 | **contact**: foot flat on the ground, dust ring bursts |
| 3.333 - 3.75 | ~10 | the planted foot is **held** (dust settles); then purple aura 3.83-4.08 |
| 8.2 - 10.2 | ~48 | wide shot: snowflake under him; he stands in a **wide, knees-out horse stance**, right fist up at the chin, left fist at the hip, squared to camera (`compass_needle_stance.jpg`) |
| 17.0 - 17.8 | | low ground-level shot of the pattern, feet at the far edge |
| 18.2 - 19.0 | | close-up: open right palm raised toward camera |

Read: **the stomp is 3 drawings over ~4 frames of descent, then a 10-frame hold.** Nothing eases: the foot is
either moving fast or held. The loading happens in the hands (claws) before, not in a visible crouch, and the
"leg load" is implied by the cut. The final stance is very wide with the knees turned out: on R6 that is a wide
lateral stance (straight legs angled out), not a front-to-back split.

**Feeds:** C1 benchmark move (written below), stepped timing (on 2s with one-frame accents), the reference overlay
(the stance frame is the match target), and the "legs spread" question (here a wide stance is the point; in
neutral idles it isn't).

### 1.2 Black Flash (Jujutsu Kaisen S1, Yuji and Todo vs Hanami)

Source: [Crunchyroll, "Consecutive Black Flashes | JUJUTSU KAISEN"](https://www.youtube.com/watch?v=8nQa67lhnZA)
(official channel, 72.6 s, 854x480). Grabs: `refs/black_flash_fist_approach_12fps.jpg`,
`refs/black_flash_impact_frames_24fps.jpg`, `refs/black_flash_flash_to_contact_12fps.jpg`,
`refs/black_flash_contact_hold_24fps.jpg`.

| span (s) | frames @24 | what happens |
|---|---|---|
| 2.5 - 2.9 | ~10 | black/red lightning cut-ins (pre-flash) |
| 3.0 - 4.25 | ~30 | close-up of the fist pushing forward **slowly** (small changes every 2-3 frames): the approach is slow, not fast |
| 4.333 | 1 | first black-red impact frame |
| 4.375, 4.417, 4.459, 4.500 | 4 | impact frames **on 1s**: each frame a different abstract drawing |
| 4.542 - 4.75 | 6 | flash drawings **on 2s** (4.625 = 4.667, 4.709 = 4.750) |
| 4.79 - 5.38 | ~14 | white/red slash flashes, on 2s and 3s |
| 5.417 | 1 | radial-blur shake frame (camera impact) |
| 5.459 - 5.500 | 2 | blurred body, the hit lands |
| 5.542 - 5.75+ | 6+ | **contact pose held** (Hanami bent around the fist), only the camera shakes |

Read: the impact is the opposite of a "peak speed at the hit, 0.03 s hold" rule. It is **slow approach -> ~1 s
of impact frames (abstract, on 1s then 2s) -> the contact pose held 6+ frames.** In a 3D game this maps to:
a held contact pose (hit-stop of 6-10+ frames at 60 fps), camera shake and VFX carrying the frames the anime
draws as flashes, and a deliberately slow, readable approach before it.

**Feeds:** stepped timing and hold lengths; critique must not call a long hit-stop or a slow approach "weak
impact" or "robotic" when the clip says that's the intent (milestone 2's acceptance).

## 2. Roblox battlegrounds games (the bar)

### 2.1 Rogue Demon, reworked Akaza (the user's stated standard)

Source: [xavier, "ROGUE DEMON REWORKED AKAZA [IT'S INSANE]"](https://www.youtube.com/watch?v=UsmCMbVeAdU)
(832 s, viewed at 720p60). Grabs: `refs/rogue_demon_akaza_m1_lunge_30fps.jpg` (31.60-32.37 s at 1/30 s),
`refs/rogue_demon_akaza_lunge_impact_60fps.jpg` (31.88-32.26 s at 1/60 s),
`refs/rogue_demon_compass_counter_30fps.jpg` (154.30-154.87 s).

M1 string into a lunge (counts at 60 fps from the 1/60 s sheet; ±1 frame):

| span (s) | frames @60 | pose |
|---|---|---|
| 31.60 - 31.93 | ~20 | alternating straight-arm punches, one every ~6 frames; each extended arm **held ~4 frames** |
| 31.947 | 1 | turning (one in-between) |
| 31.963 - 32.03 | ~5 | **deep lunge**: body sideways to the target, legs split very wide front-to-back, torso low; snapped into in **1-2 frames** |
| 32.047 - 32.097 | ~4 | lunge held, the arm adjusts |
| 32.113 - 32.13 | 2 | rises out of the lunge |
| 32.147 | 1 | blue impact burst |
| 32.163 - 32.26+ | 7+ | body **held** while shockwave rings expand |

Compass Needle in Rogue Demon (154.4-155.0 s) is a **counter**: the R6 body changes little; the snowflake
appears for ~3 samples at 0.1 s steps (three colours: purple, blue, red) and the effect, not the pose, carries the
moment.

Read: **pose-to-pose with snaps of 1-2 frames and holds of 4-10 frames**, extremely wide R6 stances for power
(straight legs at a big angle), and VFX doing the in-betweens. Nothing like an even spline between keys.

### 2.2 The Strongest Battlegrounds, Garou "Flowing Water"

Source: [Cat Spot, "All Garou's moves in The Strongest Battlegrounds VS Anime"](https://www.youtube.com/watch?v=h82b_Y5NOsw)
(157 s, 720p30). Grab: `refs/tsb_garou_flowing_water_barrage_15fps.jpg` (8.8-10.33 s at 1/15 s, cropped).

The counter's follow-up is a barrage: the R6 body **holds one low, wide stance** (torso turned, knees implied by
leg angle) while the arms alternate on every sample (~every 4 frames at 60 fps) inside blue water-trail VFX. The
legs never move during the barrage. Camera is a wide third-person shot, so the silhouette (stance width, arm
extension) is what reads, not limb detail.

The other TSB showcases tried (official "Undying Hero" update showcase, [RQTGZHn2aZk](https://www.youtube.com/watch?v=RQTGZHn2aZk))
were gun-ultimate footage with the character small in frame: inspected only as an overview, no counts.

### 2.3 Jujutsu Shenanigans, anime-vs-game comparisons

Source: [KTG Gaming, "EVERY Jujutsu Shenanigans Attack VS Anime Comparison!"](https://www.youtube.com/watch?v=WIc3yX4ysN4)
(75 min, 720p30). Grab: `refs/jjs_vs_anime_sword_draw_pair.jpg` (423-430.5 s: anime sword draw, then the game).

Inspected one anime/game pair and an overview: JJS recreates the **iconic held key pose** of the anime moment
(the draw stance) and leaves the in-betweens to VFX (black smoke panels, cut-ins); the body motion between poses is
short. Black Flash itself in JJS is a visual effect on a normal hit (per the game guides found while searching:
[Twinfinite](https://twinfinite.net/guides/all-jujutsu-shenanigans-secret-moves/), lead, not inspected), not a
separately animated move. Limited inspection: one pair.

**Feeds (all of section 2):** the benchmark bar and critique timing ranges. Concretely:
- snaps of 1-3 frames between key poses and holds of 4-10 frames are normal and deliberate;
- hit-stops/contact holds of 6-14 frames at 60 fps are normal for heavy hits (RD lunge 7+, Black Flash 6+ at 24);
- a wide stance is a power pose, used on purpose; an idle with the legs spread is not;
- the game camera is wide: silhouette (stance width, arm extension, torso angle) is what must read.

## 3. Community know-how (Discord library)

Not available: the `discord-library` MCP returns "The library is empty. Run sync.py first". Syncing is the user's
call (per their standing rule), so this pass is **blocked**, not skipped.

## 4. Tool documentation (summary of `references_tools.md`)

| decision | finding (inspected) | implication |
|---|---|---|
| how automation is shown and refused | Cascadeur **AutoPhysics** shows its result as a separate ghost; the animator snaps to it (whole range, an interval, or partly via 0-100 keep sliders), protects frames (Priority Frame), and the ghost goes stale (blue) after key edits. **AutoPosing** overwrites poses (the pattern to avoid). | Solver adjustments become named, addressable proposals that are applied by default only where the plan says so; a literal mode reports them without applying. |
| curve model | Blender: interpolation is set per key for the segment to the next key (Constant/Linear/Bezier, easing families with In/Out/In-Out, Back overshoot, Elastic amplitude/period); Auto Clamped handles prevent overshoot. Cascadeur: Step/Linear/Bezier/Bezier clamped per interval and per track. | Per-channel ease = an easing family + direction + one strength number (Back overshoot), segment from this key to the next; Roblox-style names. |
| stepped export | Roblox `Pose.EasingStyle` has `Constant` per pose; `CurveAnimation` keys have `KeyInterpolationMode` Constant/Linear/Cubic. A DevForum bug report (Aug 2024, still reported Apr 2026, no staff reply) says Constant's playback timing changed. | Default to a dense/linear bake of held spans ("hold pairs"), switch to Constant keys only after a Studio sampling test confirms timing. |
| easing direction | The agent reports Roblox In/Out reversed vs TweenService. The user's own Studio measurement (animtests `NOTES.md`, 2026-10-17) found **legacy `Cubic` inverted and `CubicV2` matching TweenService**. | The two disagree on which styles invert: verify by sampling in Studio before relying on direction mapping; today's exporter bakes linear keys, so this matters only for a Constant/eased export. |
| naming | Roblox Animation Editor: per-key easing style + direction, Constant as a style; Curve Editor: Constant/Linear/Cubic per key. Moon Animator 2: per-item keys, per-key easing (community posts only; no official docs found). | Use "keys per channel", "ease" with Roblox style names, "constant"/"stepped". |
| stepped default | "On 2s" at 24 fps = each drawing held 1/12 s; 2s is the default, 1s for fast action, mixed with 3s. Confirmed by the frames in 1.1 and 1.2 (on 2s, accents on 1s). | Step specified as drawings per second, default 12; one-frame accents allowed. |

## 5. What this changes in the plan

1. **C1 benchmark move** is "stomp into the Compass Needle stance", written from 1.1 (below), not a jump-smash.
2. **Timing in docs and critique**: the quickstart's single strike recipe (0.07-0.15 s anticipation, cubic_in, a
   0.03 s hold) is one style. The references show the opposite for anime and battlegrounds: snaps of 1-3 frames,
   holds of 4-14, slow approaches before big hits. Milestone 2 makes these intent-driven.
3. **Per-channel control** is needed for exactly what the references do: the arm snaps while the stance holds
   (TSB barrage), the body is held while one limb moves (RD lunge arm), a held contact with only the head/torso
   settling (Black Flash contact hold).

## C1 benchmark brief (written from 1.1)

### C1 - Akaza, Destructive Death: Compass Needle (stomp into stance), anime fidelity (~1.6 s)

| t (s) | beat |
|---|---|
| 0.00 | Standing, relaxed, arms at the sides. |
| ~0.10-0.45 | Load: the hands tense into claws at the hips (R6: fists turn slightly out), the right knee lifts the right foot (R6: right leg raised forward-up, foot ~1 stud off the floor), weight onto the left leg; small rise. **Hold** the load still for ~8 frames before the drop. |
| 0.55 | **STOMP** (Hit): the right foot drives down and plants out to the side in 3-4 frames, the body drops into a wide, knees-out stance (R6: both legs angled out, feet ~2.5-3 studs apart side to side, body lowered), squared to the front. Hit-stop ~4 frames. |
| 0.55-0.90 | Hold the impact: nothing eases out, the stance stays planted (dust/VFX would carry it). |
| 1.00 | Guard: right fist up in front of the chin, left fist at the hip, head level, chest square. |
| 1.60 | Hold the stance with life (no drift of the feet). |

Pass criteria: the stomp reads as one hard drop (fast in, then still), the load holds before it, the stance is wide
and square like `refs/compass_needle_stance.jpg`, the feet don't slide after the plant, nothing sinks into the
floor; timing is snap-and-hold, not an even ease. Compared key pose by key pose with the reference frames.
