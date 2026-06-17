# Marker Vocabulary

Markers become Roblox `KeyframeMarker` instances; game code subscribes via
`AnimationTrack:GetMarkerReachedSignal(name)`. Values are strings (Roblox constraint).
Attach markers to **beats** (`add_markers`), never raw times — the compiler re-resolves
frames after any retime/hit-pause change.

## Core (the exporter guarantees these)

| Name | Value | Meaning |
|---|---|---|
| `Start` | move name | frame 0 — arm gameplay state machines here |
| `End` | move name | last frame — release state, allow next input |

## Combat flow

| Name | Value | Placement |
|---|---|---|
| `Hit` | hit index `"1"`, `"2"`… | exact visual contact frame |
| `HitboxOn` / `HitboxOff` | hitbox id | active window around each hit |
| `CancelOpen` / `CancelClose` | next-move whitelist e.g. `"dash,block"` | input buffering windows |
| `ComboNext` | next anim name | last frame the chain can continue |

## Presentation

| Name | Value | Placement |
|---|---|---|
| `SFX` | sound key, e.g. `whoosh_light`, `impact_flesh` | windups and contacts |
| `VFX` | effect key, e.g. `impact_burst`, `speed_lines` | strike/contact beats |
| `CameraShake` | intensity `"0.0"`–`"1.0"` | contact of heavy hits only |
| `TrailOn` / `TrailOff` | trail name | sword arcs — on at strike start, off after contact |
| `FootL` / `FootR` | surface hint | foot plants (steps, landings) |

## Movement

| Name | Value | Placement |
|---|---|---|
| `DashStart` / `DashEnd` | distance in studs | gameplay root-motion spans |
| `Launch` | velocity hint `"0,18,-6"` | launcher finishers (knock the *target* up) |
| `RootMotion` | curve id | points game code at the sidecar root-motion samples |

## Rules

1. Marker names are PascalCase, values are short strings — parse on the Luau side.
2. One `Hit` per actual hit; the hitbox window must contain its `Hit` frame.
3. Don't fire `CameraShake` more than twice per combo; it's a spice, not a sauce.
4. Custom markers are fine (the schema is open) — document them in the combat config's
   `markers` echo so gameplay programmers can discover them.
