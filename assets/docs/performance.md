# Performance direction

Call animate with a pose chart plus optional direction, events and hooks. Start with style="exact" when you want the only secondary movement to come from direction. Existing charts work unchanged. inspect_performance(at=["land","land+3"]) measures the actual bake and returns XYZW transforms in rig-root space. The moving clock pauses during hitstop. Events run on the clip clock so a flash can keep moving through that freeze.

```json
{
  "name": "Drop",
  "rig": "r15_native",
  "style": "exact",
  "poses": [
    {"id":"set","body":{"drop":0.46},"legs":"wide","arms":"low_back"},
    {"id":"push","in":9,"body":"tall","arms":"raised"},
    {"id":"top","in":14,"move":"flight","legs":"tuck","r_arm":"wide","l_arm":"open"},
    {"id":"land","in":13,"move":"flight","body":{"drop":0.25},"legs":"wide","stop":3},
    {"id":"absorb","in":6,"body":{"drop":0.68,"lean":35},"arms":"wings_low"},
    {"id":"rest","in":18,"like":"set","hold":6}
  ],
  "direction": {
    "profile":"grounded","mass":85,"inertia":0.55,"balance":0.68,"follow":0.8,
    "arcs":[{"from":"push","to":"land","height":2.6,"hang":0.08}],
    "forces":[{"at":"land","impulse":[0,-240,44],"torque":[-85,150,0],"frequency":3.2,"damping":0.65}],
    "locks":[{"from":"land","to":"rest","side":"both"}]
  },
  "hooks":{"heel":{"joint":"RightFoot","offset":[0,-0.25,0]}},
  "events":[{"name":"Impact","at":"land","hook":"heel","until":"rest","data":{"power":1}},
            {"name":"Sound","at":"land","hook":"heel","data":{"clip":"Thud"}}]
}
```

## Controls

* Use a pose name, a name plus or minus an integer frame offset, or a clip frame. The compiler resolves names after retiming and refuses missing anchors. Frames run from zero through last inclusive.
* grounded and kinetic add support balance, velocity lag and arm follow-through. free bypasses these. Adjust balance 0–2, inertia and follow 0–3. Set blend to a list of {"at":"top","weight":0} keys to fade automatic dynamics locally. The solver estimates support using the torso, hands and feet. The motion model approximates body mass and contact constraints.
* Impulse is local right/up/forward momentum in mass-studs per second. Torque gives angular velocity changes in twist/lean/tilt degrees per second. Frequency in Hz, damping ratio 0–1 and duration in moving frames govern the spring return. Overlapping forces add. Use negative impulses for recoil and a large mass for a smaller reaction.
* An arc adds height above the authored go trajectory. Supply height or gravity in studs per second squared. The latter derives rise from flight time. The default 196.2 and centered apex produce a ballistic arc. Apex selects the fraction of travel before the top, hang is the fraction spent there. Key the horizontal and rotation path normally. Use hang 0.45 and a late apex for an impossible hover. Put stop on a pose for a true freeze.
* locks keep a grounded l, r or both feet at their starting footprint, including toe direction. Match the adjacent contact poses and leave enough reach. Pin hands with {"at":[right,up,forward],"in":"world"}.
* Use direction.pins for precise contact. For example, {"hook":"palm","from":"land","to":"absorb","floor":true,"limit":0.15,"blend":3} fixes the named contact point to its first position and projects it onto the stage floor. Omit floor to keep its starting height. The correction is a joint translation applied after direct keys on full-body clips. Blend controls moving frames before and after contact. Limit rejects excessive offsets. Place the hook on the actual surface of the hand, foot or prop. Key the approach and release with IK first.
* With direction enabled an explicit ease on a pose or limb controls that span directly. Use a curve such as "bezier(0.3,0.24,0.71,0.67)" for a fast arrival. Leave ease unspecified for continuous motion through ordinary keys.
* For direct FK add direction.tracks. Each has joint, mode set or add and ordered keys with at, rotate (local XYZ degrees), offset (joint translation in native XYZ studs), weight and ease smooth, linear or hold. An unwrapped 720 turns twice. Each track is active over its own keys only. Ramp weight to 0 at the edges to rejoin IK. Overrides run after IK and can deliberately break contact or anatomy. Explicit pins have final priority. Pose timing and motion arcs remain editable.
* Hooks use an actual joint name, optional offset from its pivot in local Roblox XYZ (forward is negative Z) and optional rotate in XYZ degrees. Events have name, at and optional id, data, hook and until or frames. No end makes a pulse. A window is half open. The native sequence gets the event name and an additional name.End marker for a window, with the id as value.

## Integration

Install in Edit with install_performance(studio_id, session_id, expected_revision, expected_place). The pack contains Sequence, Score, Performance and ImpactEffects under ReplicatedStorage/Performances/<name>. Replace only your own generated pack. Keep game callbacks outside the generated folder. export_for_roblox also includes the score and modules for directed clips.

```lua
local pack = game.ReplicatedStorage.Performances.Drop
local Player = require(pack.Performance)
local p = Player.load(pack, function(frame, cycle) return character.HumanoidRootPart.CFrame end)
p:On("Impact", function(c)
    if c.phase == "enter" and c.reason == "play" then
        onContact(c.position, c.data, c.frame)
    end
end)
p:BindTrack(track)
track:Play()
```

Bind before Play. A custom controller can call p:Advance(frame, cycle) with an absolute frame and integer loop count. p:Seek(frame, cycle) reconstructs active windows without firing pulses. On a bound, playing track use p:Seek to update TimePosition and the callbacks together. Reverse playback reconstructs windows without replaying pulses. Cancel with p:Destroy(). Register a synchronous callback using p:On(name, fn) or the wildcard "*". It returns an unsubscribe function. Avoid yielding inside callbacks.

Phases are pulse, enter, sample and exit. Crossed edges dispatch even after a slow render. c.frame is the edge or sample frame, c.observed is the playback frame. c.position is a CFrame at c.frame and c.start is the event origin. Use c.progress to rebuild effects after a seek. Use p:At(hook, frame) for a trail, p:Pose(frame) for part and joint transforms. Supply a historical root function if the game root moves. A current root cannot reconstruct prior world positions. Track speed changes require no timer adjustment. The score represents the authored performance before mixing other tracks.

ImpactEffects.new(p, workspace, options) binds cosmetic windows named Load, Wake, Footfall, Impact, Echo, Halo, Flash and Camera. Call effects:Draw() after Advance or on the render step. Add effects.shake to the base camera once per frame. Sound pulses look up data.clip in options.sounds with id, volume and speed. Supply options.body as part-name to Vector3 sizes for Echo. Destroy the effects object on teardown.

For gameplay, advance the same score on a trusted server clock. Use position and the window to query a shape or explicitly sweep between samples. Validate gameplay state on the server. Local previews never grant damage or rewards. Pulse callbacks cannot replay past audio on a seek. A callback cannot make a delayed render or network packet arrive earlier.
