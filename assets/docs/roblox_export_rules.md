# Roblox export and native transport

Use measured rigs when targeting a real avatar. `inspect_rig` captures Motor6D C0/C1,
AnimationConstraint attachment bases and Bone rest transforms; canonical deformation
rotations are converted into those native joint bases during export. Ambiguous names,
cycles and unsupported joints are rejected before solving.

`export_for_roblox` emits reduced quaternion key data, markers and optional combat
configuration in an isolated session/revision directory. Exact source provenance is
embedded. `import_animation_to_studio` builds native KeyframeSequences and optional
temporary test IDs. It preserves earlier imported revisions and reuses the same exact
revision on repeated calls. The reusable `roblox/AnimationIO.luau` adapter contains
measurement and import logic. The optional UI uses this same adapter; install the
packaged `roblox/AnimMCPImporter.rbxmx` with its child modules, not a lone UI script.

`tolerance_deg` bounds local angular key reduction (default 0.7 degrees).
`position_tolerance` adds a world-point error budget (default 0.002 studs).
The exporter checks every joint, all measured part-bound corners, declared
tips/landmarks, resolved sole/support points and authored contact offsets,
including targets attached to another joint. Part corners remain in the budget
after assembly, retiming or layers bake away the live contact diagnostics.
It restores contributing ancestor keys until the reduced curves match the baked
FK within that budget at baked frames and half frames. Static holds still reduce
to endpoints; difficult motion can retain more source keys. Original poses,
bone lengths and duplicate cues remain intact. Native preview uses the same
default export path.

This avoids a small angular error becoming a visible palm, weapon-tip or planted
foot displacement through the hierarchy. Export `stats` state the measurement
count, added keys and maximum **pre-serialization** sampled position/angle error.
`position_checked_part_corners` identifies how many measured bound corners were
included. Those bounds use each part's measured rest frame and offset from its
joint pivot; the exporter does not invent bounds for rigs that lack them.
Quaternion/time/root serialization retains additional decimal precision. The
budget measures transport fidelity, not the correctness of the baked pose,
unlisted skin vertices or continuous collision. Check the actual exported motion
in Studio using observed palm/sole landmarks as well as joint pivots; a rigid
limb can rotate incorrectly while its shoulder/hip pivot still matches.

Exports include a separate `CueRuntime.rbxmx` containing inert cosmetic data and
runtime ModuleScripts. This is a helper kit, not the animation itself. Its private
final-frame marker disambiguates natural completion from an interrupted track.
Read `animmcp://docs/cue-runtime` before wiring owned effects and playback controls.

`formats` accepts `json`, `fbx` and `blend`; JSON and sidecars are always included.
FBX and editable BLEND files require a Blender session. Unsupported formats or an
unavailable engine are rejected before export, including when `force=true` is used.
The returned `formats` and `files` describe the actual artifacts. `rbxmx` is not an
animation export format here; create a native KeyframeSequence using
`import_animation_to_studio` and the exported JSON.

Temporary IDs are scoped to Studio. Published AnimationTracks are the production
route; ownership/access and actual playback must be checked in the target experience.
The root container is measured rather than always assumed to be HumanoidRootPart.
Separate visual root offsets from authoritative gameplay movement deliberately.
Gameplay root curves retain every compiled sample with eight decimal places for
time and displacement. Fixed-stride thinning can erase a short hit-stop or alter
a curved path; root-curve consumers should interpolate these samples linearly.
This sidecar is movement data, not a server movement controller. When travel was
authored with `mode="both"`, it is also present in the animated root; choose how
the game consumes these two representations so travel is applied once.

Priorities: Core, Idle, Movement, Action, Action2, Action3, Action4. Choose the priority
appropriate to the performance and track blending. A generic animation should not
automatically inherit a combat priority policy.

Roblox Marketplace emotes must be less than ten seconds, per the official emote
specifications. That is not a universal cap for animations inside experiences.
Selecting marketplace_emote checks the duration only; other Marketplace requirements
still need verification. This exporter does not publish Marketplace emotes.

Sources: https://create.roblox.com/docs/avatar/emotes/specifications
https://create.roblox.com/docs/physics/constraints/animation
