# Animating

How clips are made with `animate` and `edit`. Everything here works on R6 and R15.

## The chart

A clip is a list of poses. A pose says how it is reached, how long it lasts, and what the body does in it:

```json
{"id": "hit", "in": 4, "move": "strike", "stop": 8, "hold": 10, "hit": "r_hand", "go": [0, 2.5],
 "body": ["throw_r", {"lean": 28}], "r_arm": "punch_high", "l_arm": "pulled", "legs": "lunge_l"}
```

- Times are frames, 60 a second. `in` is how long it takes to get there, `stop` how long the whole body freezes when it lands, `hold` how long it
  stays (a hold still breathes and settles). Lengthening one moves everything after it. `"0.2s"` and, with a `bpm`, `"1b"` (beats) work too.
- What a pose leaves out stays as the pose before it left it. So a pose that only moves one arm is `{"id": "x", "in": 12, "r_arm": "point"}`.
- `like` takes the whole body of an earlier pose: `{"id": "end", "in": 30, "like": "ready"}`.
- The first pose is where the clip starts. The last is where it ends; give it a `hold` of 8 to 16 so it settles.

What the engine adds without being asked: hips and feet lead a strike and the fist lands last; loose arms and the head arrive late and swing past; fast
moves overshoot and settle; holds breathe; a hit jolts the body; feet step instead of sliding; the body lowers into a wide stance; jumps follow gravity.
`style` sets how much: `exact` adds nothing.

## Timing that reads

| | in | stop | hold |
|---|---|---|---|
| a light hit | 3-4 | 2-3 | 2-4 |
| a heavy hit | 3-5 | 6-10 | 8-14 |
| a finisher | 2-3 | 10-16 | 14-30 |
| the pose before a hit | 10-34 | | 4-12 |
| recovering | 16-36, `settle` | | 8-16 |
| an idle | 40-90 each way, `loop` | | |

A player sees the pose before the hit and the pose after it. The two or three frames between are felt, not seen: make them few. Contrast is what
makes a clip feel alive: one slow thing, one instant thing, one long stillness. Moves that all take 10 to 15 frames look like a robot's.

## Moves

`ease` natural. `slow` a build. `drift` an even creep, for a hold that stays tense. `float` weightless. `settle` fast out and a long soft landing.
`pop` springs there. `whip` body first, arms after. `strike` accelerates into a hit. `snap` two frames. `slam` falls into it and stops dead.
`leap` off the floor. `fall` back to it. `flight` carries speed through a series of jump poses. `cut` no in-between at all.

## The body

Every part takes words, numbers, or a list of both, where the numbers win: `["wind_r", {"lean": 20}]`. Words take an amount and add up:
`"wind_r*1.3 low"`, `"guard high*0.5"`. `vocabulary()` lists them.

Vectors are [right, up, forward] from the character's own point of view. Degrees: `turn` + right, `lean` + forward, `tilt` + right, head `nod` + down.

- `body`: the torso over its feet. `turn`, `lean`, `tilt`; `right`, `forward` and `drop` in studs. `"+turn"` adds instead of replacing.
- `arms`, `r_arm`, `l_arm`: a word; or `{"aim": [0, 0.3, 1], "reach": 1.2}`, a direction and how far along it; or `{"at": [0.5, 3, 1]}`, a point from
  the floor. `"in": "chest"` turns the aim with the torso; otherwise it is the way the character faces, so a punch goes where they look. `path`: over,
  under, out, in, for the way a hand gets there. `"shoulder": [right, up, forward]` moves where the arm hangs from (hands on hips, behind the back).
- `legs`: a stance. `r_foot`, `l_foot`: `[right, forward]` on the floor, or `"stay"` to leave it where it was while the character moves.
  `r_leg`, `l_leg`: a leg off the floor, a word or `{"aim", "reach"}`.
- `head`: looks ahead by itself whatever the body does. A word, `{turn, nod, tilt}`, or a point to look at.
- `go`: where the character has got to, from where it started: `[right, forward]`, or `[right, up, forward]` to leave the floor.
- `face`, `flip`, `roll`: the whole character turned. They count on, so `face: 720` is two spins to the right and `flip: -360` a backflip. Reset nothing:
  after a full spin, keep writing 720.

R6 arms and legs are single blocks. Here they slide along their sockets as well as turning, the way hand animators cheat them: `reach` 0.2 draws a
fist back to the ribs, 1.3 throws it past its length, a crouch hides the tops of the legs in the torso. So a straight punch is straight, a crouch
keeps its feet together, and hands meet.

## Jumps on R15

Use `"move": "flight"` for successive airborne poses and the touchdown. Key the height with `go`. The character pushes off at speed,
slows near the apex and accelerates into the landing. The solver measures the bend from the rig and turns the knee with the leg.
Aim the *sole* low to gather a knee, then raise the sole as the knee opens. Keep the arms on different arcs to show the turn.

```json
[
  {"id":"load","body":{"drop":0.6},"legs":"fight_l","arms":"low_back","hold":0},
  {"id":"lift","in":8,"body":"tall","r_arm":"open","l_arm":"raised"},
  {"id":"chamber","in":11,"move":"flight","go":[0,2.0,0.9],"legs":"tuck","r_leg":{"aim":[0.3,-0.5,1],"reach":0.6}},
  {"id":"open","in":6,"move":"flight","go":[0,2.3,1.4],"body":"lean_back","r_leg":"kick_high","l_leg":"hang","r_arm":"wings_low"},
  {"id":"plant","in":17,"move":"flight","go":[0,2.8],"legs":"fight_l","arms":"wide","body":{"drop":0.15}},
  {"id":"catch","in":7,"move":"ease","body":{"drop":0.7,"lean":32},"arms":"wings_low"}
]
```

This example travels forward. Use `travel="game"` for a game-driven root. For a complete return, ask
`ideas("spinning jump kick into a corkscrew backflip")`. Add `left` to mirror the move. Scrub the reported pair
of frames if the review flags a one-frame joint turn. A breakdown can steer a limb without extending the clip.

## One part at a time

A pose's parts arrive together, give or take what the engine adds. To decide it yourself:

- `timing` gives parts their own time into a pose, in frames: `"timing": {"body": -2, "l_arm": 4, "r_arm": {"in": 3, "move": "snap"}}` is the torso two
  frames early, the left arm four late, and the right fist waiting, then there in three. Parts are go, body, head, arms, r_arm, l_arm, legs, r_leg,
  l_leg. A part it names is exactly on that time, with nothing added. What lands a hit is always there on the hit.
- `"breakdown": true` makes a pose that only the parts it names go through; the rest of the body carries on to the next pose as if it were not there.
  That is how a fist goes over the top, a foot steps in the middle of a turn, or a hit lands partway through a spin:
  `{"id": "over", "breakdown": true, "in": 4, "r_arm": {"aim": [0.3, 1, 0]}}`.
- `path` takes a direction to swing by as well as a word: `"path": [0.6, 1, -0.2]`.
- `ease` can be drawn, on a pose or in timing: `[x1, y1, x2, y2]` as in CSS cubic-bezier. A y under 0 dips first; over 1 goes past.

## Effects

On a pose (`"fx": ["shake"]`, over that pose) or on the clip (`"fx": [{"fx": "shake", "from": "coil", "to": "hit", "grow": true}]`). `amount` scales any of
them, `rate` is how many times a second. They add to the poses, so poses stay simple: a laugh is one held pose and `laugh`.

- effort and hits: `shake`, `impact`, `recoil`, `stagger`
- life: `breathe`, `pant`, `sway`, `bob`, `hover`
- walking and running: `stride` (`length`, `lift`, `run` 0 to 1, `arms`); one pose, `loop`, and whole strides
- whole-body: `spin` (`turns`, `axis`), `jump` (`height`), `flail`, `circle` (`limb`, `radius`, `plane`)
- acting: `laugh`, `nod`, `headshake`; wrong: `twitch`, `glitch`; drawn: `stepped` (held drawings, 12 a second)
- `math`: any formula on any control, for anything there is no word for: `{"fx": "math", "on": "body.turn", "add": "20*sin(t*9)*exp(-t*2)"}`.
  `t` is seconds in, `u` 0 to 1 through it.

## Rushes, combos, victims, weapons

- A rush: `{"repeat": 12, "mirror": true, "faster": 0.95, "vary": 0.6, "poses": [one punch]}` among the poses. Every other one is mirrored, each is
  quicker than the last, and none is a copy.
- A combo: one clip with several hits, or one clip a press with `after` naming the session before it, so each starts where the last ended.
- The victim: `react()` on the attack's session writes the other side, freezing on the same frames.
- A weapon: `item: "katana"` draws one in the hand. To turn it in the hand, animate a rig that has it as a part (`rig: "r6_sword"`, or the game's own,
  measured with `create_session_from_studio`) and give arms a `blade` direction: `"r_arm": ["overhead", {"blade": [0, 0.6, -1]}]`.

## Making it good

1. Say what the clip is in one line, and how the character feels. A bored god and a cornered kid do not punch alike.
2. A move people know has real key poses. Say them in order, then write those.
3. Find the one picture that is the move, and push it further than feels right: more turn, more lean, longer reach, deeper stance.
4. Go the other way first. Up before down, back before forward, still before fast.
5. Give both arms, the hips and the head something to do. The free arm pulls back, reaches, or flings.
6. Open and end on something only this clip has.
7. Look. Then fix the worst thing, and look again.

Why clips come out alike: they open in a fighting stance, turn right, put out a hand and go back. `ideas` deals openings, power sources, rhythms and
endings that are not that. `vary` shows other takes side by side.

## Fixing what you see

| it looks | change |
|---|---|
| weak | fewer frames into the hit (`in` 2-4), the pose before further the other way, `stop` 8+, `reach` 1.3, `fx: [{"impact": 1.5}]` |
| floaty | shorter `in`; `strike` or `slam` instead of `ease`; style `snappy` |
| stiff | `hold` fewer frames; `settle` on the way out; both arms moving; a turn in the body; style `cartoon` |
| all at once | `timing`: the body first, the arms late, the head last |
| too busy | fewer poses, longer holds, style `exact` or `{"base": "anime", "over": 0.5, "drag": 0.3}` |
| like a robot | different `in` on every pose; one slow, one instant |
| hard to read | look(what="pose", pose=...): arms away from the body, not in front of it; turn the body side-on to the camera |
| like a pendulum | `reach` changing between poses (0.3 then 1.3), `path`, `at` a point |
| on stilts | a stance: `lunge_l`, `fight_l long`, `crouch`; step with `go` |
| splits | `stand`, `easy` or `fight_l short`; less `drop` |
| off balance | `body` `right`/`forward` back over the feet |
| teleporting at the end | `travel: "game"`, or bring `go` and `face` home |
| like the last one | `ideas`, `vary(["other opening", "other ending"])` |

## Into the game

`import_animation_to_studio` puts the clip in Studio. `export_game_pack` makes one model of many clips with the code that plays them. A clip
that ends away from where it began (a dash, a lunge, a half turn) should have `travel: "game"`: the clip then stays on the spot and the pack's `play`
moves the character along the same path, so it ends where the animation does. Every `hit` is a `Hit` marker; `marks` adds others.

`parts: "upper"` (or `"arms"`, `"r_arm"`, `"l_arm"`) makes a clip of only that much of the body: the legs go on walking or running while it plays. For an
attack used on the move, a carry, a wave, a reload.

Effects, hitboxes and knockback: `look(what="hits")` says where each hit lands and which way it goes, and the plane a cut swings in, as CFrames from
the HumanoidRootPart. Write them from those and they go the way the animation does. A pack carries the same: `anims:onHit(name, function(hit) ... end)`.
