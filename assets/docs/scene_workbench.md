# General Blender scene workbench

You author the motion. This server supplies control access, reliable execution,
observation and transport; it does not call a second hosted AI or restrict the result
to a motion catalog. Existing poses and combat helpers are optional.

Start with `inspect_blender_scene(blend_file)` and poll `get_blender_job`. The result
lists actual object names, transforms, bones/rest matrices, shape keys, constraints,
modifiers, actions and NLA tracks. For the current unsaved Blender scene, inspect and
save an editable copy through Blender MCP first.

`animate_blender_scene` keys existing controls in a saved copy. Example tracks:

```json
[
  {"object":"Prop", "data_path":"location", "keys":[
    {"frame":0,"value":[0,0,0],"interpolation":"LINEAR"},
    {"frame":30,"value":[2,0,1],"interpolation":"BEZIER"}]},
  {"object":"Rig", "bone":"Tail.002", "data_path":"rotation_euler", "keys":[
    {"frame":0,"value":[0,0,0]}, {"frame":30,"value":[0.4,0,0.2]}]},
  {"object":"Face", "shape_key":"Smile", "data_path":"value", "keys":[
    {"frame":0,"value":0}, {"frame":15,"value":0.8}]}
]
```

Blender scene tracks use native scene units, Euler **radians** and quaternion
**wxyz**. Animation Plan controls use Roblox character space (+Y up, -Z forward),
Euler **degrees** and quaternion **xyzw**. Do not mix these conventions.

For procedural performance, arbitrary control rigs, action editing, NLA blending,
constraints, retargeting, geometry nodes, cloth or simulation, use
`submit_blender_job`. It executes original Python with full `bpy` access in an
isolated process. This is trusted local code, not a security sandbox. The source
`.blend` is opened without UI and auto-executed scripts are disabled. The runner
automatically saves `result.blend`, the authored code, input provenance, strict JSON
results and logs. Use `output_dir` for extra artifacts. Do not overwrite the source
or write unrelated files from your code.

Helpers available to job code:

```python
result = inspect_scene()
result = animate_tracks(tracks, fps=30, frame_start=0, frame_end=90)
result = render_views(
    output_dir / "review",
    subjects=["AvatarMesh", "Cloak", "Sword"], # or collection="Assembly"
    frames=[0, 15, 30],
    views=["front", "rear", "right", "top", "three_quarter"],
    size=512, mode="material", video=False,
)
# Consecutive frames produce genuine offline animation playback:
result = render_views(output_dir / "playback", subjects=["AvatarMesh", "Cloak"],
                      frames=list(range(91)), views=["three_quarter"], video=True)
```

The renderer frames the full evaluated assembly across the specified poses and
restores camera, frame, object visibility, render settings and display settings.
It includes rear views and supports material, silhouette and wireframe modes.
Request focused subject groups/angles for contact and attachment inspection.
`read_blender_job_image` displays an actual output image for visual inspection.
MP4 playback requires ffmpeg; sparse still frames are not labeled video playback.

Jobs return immediately. Poll status at sensible intervals; cancel owned jobs with
`cancel_blender_job`. Timeouts terminate the owned Blender process. A server restart
reports interrupted jobs as unverified instead of guessing from a reused PID.
The default render budget is 1800 frames per request; `ANIMMCP_MAX_RENDER_FRAMES`
can raise it or you can split long shots. Session solver budgets are independently
configurable through `ANIMMCP_MAX_FRAMES`.

`inspect_mesh_contacts` checks chosen pairs of actual evaluated mesh objects:

```json
{
  "blend_file": "C:/project/character_contact.blend",
  "pairs": [["RightLowerArm", "UpperTorso"], ["RightHand", "Weapon"]],
  "frames": [20, 20.25, 20.5, 20.75, 21], "tolerance": 0.001
}
```

Choose names returned by scene inspection. Up to 64 pairs and 2400 timestamps
are supported; omitting `frames` samples the saved scene range. The isolated job
includes armature/shape-key/modifier deformation and restores the frame. Triangle
intersections include touching/coplanar surfaces. Vertex depth samples interior
vertices against another surface; it is not exact penetration depth or volume.
Positive sampled vertex distance does not prove that whole triangles are clear.

Containment is available only for a single closed consistently oriented shell.
UV/normal seam identifiers are welded for analysis with a local-coordinate
`weld_tolerance`; the source geometry is untouched. Open or multiple-shell
objects still receive intersection/distance checks but no claim about enclosed
volume. Per-frame topology and unsupported containment are explicit in the
result. Adjacent body-part seams may be intentional: choose pairs deliberately.
By default the tool compares whole mesh objects. It supplies evidence for a targeted edit,
such as moving a contact approach away from the torso, before replaying the clip.

### Compare selected regions of a skinned character

An imported character often has its hands, arms and torso in one mesh. Add
`regions` to `inspect_mesh_contacts` to compare explicit non-adjacent surfaces
without splitting or changing the model:

```json
{
  "blend_file": "C:/path/to/authored.blend",
  "regions": {
    "hand": {"object": "Mannequin", "vertex_groups": ["hand_r", "index_01_r", "index_02_r"], "min_weight": 0.55},
    "torso": {"object": "Mannequin", "vertex_groups": ["pelvis", "spine_01", "spine_02", "spine_03"], "min_weight": 0.55},
    "prop": {"object": "ExistingProp"}
  },
  "pairs": [["hand", "torso"], ["hand", "prop"]],
  "frames": [120, 120.5, 121], "tolerance": 0.001
}
```

With `regions`, pairs refer to region labels. Each region names an existing mesh;
omitting `vertex_groups` selects its whole surface. Use the actual skin group
names and include every finger group needed for a complete hand selection. A
vertex qualifies when its summed weight in the requested groups reaches
`min_weight` (default 0.5, greater than zero and at most one). A triangle is
included only when **all three** original vertices qualify. Missing groups,
empty surfaces and pairs sharing surface vertices on the same mesh are rejected.
Prefer non-adjacent regions so ordinary wrist or shoulder seams are not mistaken
for unintended intersections.

Selection uses original vertex identities, evaluated with current armature,
shape-key and compatible modifier deformation. Weighted selections reject changes
to evaluated vertex count or polygon index topology. The source geometry and
weights remain unchanged. Whole-mesh selections retain the existing modifier
support. Region bounds use the selected surface vertices.

Reports retain per-frame intersections, distances and topology, and include the
resolved region definitions and selection counts. A region cut can leave an open
surface: intersection/distance tests still apply, but containment and penetration
depth are unavailable unless it forms one closed oriented shell. Excluded boundary
faces are not tested. These checks are limited to the explicitly paired regions;
they do not automatically search the whole character or establish continuous
collision avoidance, forces, balance or artistic quality.

Requests allow 1-16 regions, 1-64 distinct group names per weighted region,
64 pairs, 2400 timestamps and 40 million evaluated vertex timestamps. The vertex
budget counts the source mesh once per referenced region per timestamp because
each surface is evaluated separately. Shorten the interval for a detailed skin.

For **modeling**, first search/gather/inspect strong references through Blender
MCP, preferably from multiple useful angles. Pass its `references.json` manifest
to a job with `operation="modeling"`. Inspect the same silhouette and attachment
views after localized edits. No render, numerical metric, script completion or
export receipt automatically means the art is accepted.

BVH `import_reference_clip` extracts timing only. `import_motion_asset` preserves
authored GLB/glTF/FBX/BVH clips; `retarget_motion_asset` adapts declared humanoid
chains and supports explicit joint maps. Neither estimates motion from video.
Read `animmcp://docs/motion-authoring` for this route and its measured limitations.
