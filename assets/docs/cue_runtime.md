# Animation, VFX, sound and camera cues

`export_for_roblox` and `export_cue_timeline` include `CuePlayer.luau`,
`CueTimeline.luau`, `CueBindingsExample.luau`, this guide and `CueRuntime.rbxmx`.
The RBXMX is an inert Folder containing three ModuleScripts; importing it runs no
effect or gameplay code. The timeline preserves the order and multiplicity of
compiled markers, including two identical cues on one frame.

Use one shared CuePlayer ModuleScript for the whole experience, with a separate
timeline and bindings for each move. Requiring different copies creates separate
property ownership registries. Put client cosmetic code and its assets in a
client-accessible location such as ReplicatedStorage; exports do not install or
publish themselves. Match each timeline to the animation from the same export.

## Start with existing effects and the actual rig

```lua
local CuePlayer = require(sharedModules.CuePlayer)
local timeline = require(moveModules.CueTimeline)
local makeBindings = require(moveModules.CueBindingsExample)
local bindings = makeBindings({
    attachment = character.RightHand.SpellAttachment,
    charge = effectTemplates.ChargeEmitter,
    burst = effectTemplates.BurstEmitter,
    burst_count = 16,
})
local player = CuePlayer.new(timeline, bindings, {character = character})
player:BindTrack(track) -- bind before Play to deliver frame-zero pulses
track:Play()
-- Later, in response to a real gameplay transition:
-- player:Seek(2.4) -- changes the track and rebuilds destination effect state
-- player:Cancel(); track:Stop(.1) -- interruption releases owned cosmetics
```

Supply an existing effect attachment on the measured rig. R6 normally has
`Right Arm` instead of R15 `RightHand`; measure the attachment location rather
than hardcoding R15 names into a reusable effect. The runtime itself is rig
independent. This example binds `VFX=charge_start`, `VFX=charge_end` and
`VFX=burst`; add those marker values to the authored plan at the intended beats.
Unbound cues are ignored and counted by `GetStatus().unbound_cues`.

## Bindings and lifetimes

Bindings are nested by exact cue name and exact string value, with no delimiter
encoding. Each action is one of:

- `start`: `create(context)`, optional `channel` and positive `duration` in
  animation seconds. A new start on that channel replaces the old state.
  Without a channel each cue index is independent.
- `stop`: a required `channel`. It closes the state on that channel.
- `pulse`: `create(context)` and optional positive `duration` for a visible tail.
  Pulses are independent, including duplicates. Without a duration all owned
  resources close immediately after that update; use this for instantaneous work.

`create` may return an `Update(age, context)` function. `context.age` is seconds
since the cue; `context.time`, `cycle`, `speed`, `paused`, `reason`, `cue`, `index`
and `data` describe the current sample. `data` is the third argument to `new`.
Use age-based curves for a deterministic light fade, camera offset or prop pose.
Factories invoked after a skipped frame receive their current age, not zero.

`context:Own(instanceOrConnectionOrCleanupFunction)` registers temporary
resources. Cleanup runs once in reverse registration order, including on a
factory/update error. Do not give Own a shared original asset; clone templates.
`context:Set(instance, property, value)` temporarily owns a property value.
Overlapping scopes and players using the same ModuleScript form a stack; removing
an older scope cannot clobber a newer one. Removing the last owner restores the
original value. During a lease, change the property through Set rather than an
untracked external writer. Cleanup failures are recorded and other cleanup
continues. Resources registered through an already closed context are immediately
cleaned; Set on a closed context is rejected.

Callbacks must finish synchronously; yielding is rejected and partial resources
are cleaned. Express ongoing work in Update. Cancel is safe inside a callback;
reentrant Update/Seek calls are rejected. For separately scheduled work, check
`context:IsAlive()` before doing anything. The runtime cannot own unregistered
tasks, effects or arbitrary side effects.

## Time, seeking and interruption

For a custom clock, use `player:Update(position, cycle, speed)`. Position is local
animation time, cycle is a nonnegative integer (default current cycle), and speed
defaults to the last supplied speed. Time is clamped to the clip. Nonfinite time
or invalid cycles reject before effects change. Normal advancement delivers every
crossed cue once, in order; pause updates do not repeat cues. Effects expire in
animation time. At clip end all owned resources close, including pulse tails, so
include a recovery/tail section in the animation when needed.

`Seek(position, cycle)` clears the old state, folds starts/stops/durations without
running old factories, creates only sustained states active at the destination,
and skips pulses. Backward movement and negative speed use the same reconstruction
policy. A single forward loop delivers remaining endpoint cues, closes the old
cycle and starts the new one. Jumps over multiple cycles rebuild the destination
and report `skipped_cycles`, rather than replaying arbitrarily old bursts.

`BindTrack` samples the AnimationTrack TimePosition and Speed on Heartbeat. It
uses a collision-free private marker at the exported final frame to distinguish
natural completion from Stop, including when TimePosition resets before the next
sample. Do not delete that marker when publishing the animation. Bind before Play
for a new playback; binding an already playing track reconstructs the current
state and skips earlier pulses. An explicit jump must use player:Seek; a direct
forward write to track.TimePosition is indistinguishable from a slow frame.
Seek on a bound track requires it to be playing (AdjustSpeed(0) can pause it).
Stop and track destruction cancel cosmetics and disconnect listeners. Cancel
does not stop the AnimationTrack itself. A cancelled player cannot restart; make
a new one for each playback. Manual Update is for unbound players.

GetStatus returns active resource-scope count, bound/state/time/cycle, cue and
rebuild counters, and up to 32 errors plus a total error count. Diagnose these
alongside actual playback. A missing private marker in a different animation
cannot be detected from duration alone; keep the export pair together.

## Visual and gameplay boundaries

Reconstruction restores logical effect state. It cannot rewind Roblox's already
simulated particle positions, trails, physics, audio or arbitrary side effects.
For exact scrubbing, make those handlers reconstruct from age using an appropriate
baked effect representation. ParticleEmitter.TimeScale supports 0..1; the example
pauses particles and handles slower playback, but faster and reverse particle
simulation require a separately authored solution. This is lifecycle plumbing,
not proof of convincing animation, VFX art, client frame time or AAA quality.
Cosmetic cues must not authorize server damage or rewards.

Roblox API references:
https://create.roblox.com/docs/reference/engine/classes/AnimationTrack
https://create.roblox.com/docs/reference/engine/classes/ParticleEmitter
