"""Write the current report only after its dependent evidence is complete."""
from pathlib import Path
from verify_sequence_objects_protocol import read


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/charge_gesture'
    target=root/'docs/QUALITY_UPGRADE_REPORT.md'
    previous=root/'exports/quality_upgrade/scene_transitions/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md'
    assert target.read_bytes()==previous.read_bytes(), 'Preserve the prior report before replacement'
    assert not (out/'validation.json').exists()
    protocol=read(out/'protocol_r2/report.json');assert protocol['status']=='passed'
    skin=read(out/'inspection_r3/report.json');media=read(out/'media/report.json')
    assert all(not r['intersection_frames'] for r in skin['contacts'])
    assert media['status']=='verified_media'
    body=f'''# Animation MCP quality upgrade

Native R6/R15 authoring, editable source motion, contacts, sequences and VFX cues are implemented. **Consistent AAA quality across the requested fields is not achieved.** The goal remains active.

Current checkpoint: [supporting-hand and skin-region validation](../exports/quality_upgrade/charge_gesture/validation.json). The [previous transition report](../exports/quality_upgrade/scene_transitions/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) and its source cast are preserved. The previously selected resting revision is unchanged.

`inspect_mesh_contacts` now accepts named weighted regions on existing mesh objects. An AI can explicitly compare a hand, forearm or other non-adjacent body region with the torso, another hand or a prop, including on one skinned character. Selections use actual vertex groups and evaluated deformation. Invalid groups, overlapping surface indices and changed polygon topology reject; legacy whole-object inspection remains available. The [scene workbench guide](../assets/docs/scene_workbench.md) explains thresholds, coordinates and limitations.

The casting example now has an editable supporting-hand phrase: a chest-attached guide, an explicit elbow direction, a curved acquisition path and four staggered finger layers. The hand cups toward the chest while charge builds, opens and withdraws at release, then settles. These remain ordinary editable Plan controls. The [authoring guide](../assets/docs/motion_authoring.md), [controls](../exports/quality_upgrade/charge_gesture/controls_r2.json) and [source example](../scripts/build_charge_gesture.py) show the workflow. R6 uses its rigid arm and measured tip; it has no fabricated elbow or finger joints.

The first hand path passed IK checks but intersected the torso at **16 half-frame samples**, frames 401–408.5. A body-relative outward/forward bow, converted into the guide's rotated coordinate frame, fixes that crossing. The final check finds **zero triangle intersections across all three declared region pairs at 709 half-frame timestamps**, frames 360–714. This is sampled, selected-surface evidence; it is not automatic whole-character collision detection. Open region boundaries make containment and penetration depth unavailable, so a reported zero depth must not be treated as proof of clearance.

Validation:

- **268 Python tests passed**, including four new region/schema/public-transport tests.
- Nine Blender checks on the original weighted skin verify region selection, touching/separated linked instances, invalid input, topology rejection, open-boundary limitations, frame restoration and source preservation. Ten legacy mesh-contact regressions also pass.
- Fresh public MCP creates the same gesture through `set_object_constraints` and four `add_pose_layer` calls. It reproduces the prototype bake exactly, rejects an invalid edit without changing the plan, exports the character and cues, and restores revision **{protocol['revision']}** after a server restart.
- The original beats, six existing scene guides, root motion, leg channels and all ten VFX events remain intact. The guide brings the total to seven object tracks. Maximum foot-world difference is approximately 2e-15 studs, from floating-point calculation.
- Full-strength hand residual is below 6e-15 studs at authored frames. Target-relative error including half frames peaks at **{protocol['max_subframe_contact_error']:.9f} studs**, within the declared 0.002-stud tolerance. A separate public mesh-inspection job verifies 23 timestamps, including the complete formerly intersecting interval.
- Original-skin Blender replay agrees within 0.000015935 studs and 0.000496167 degrees. Whole-clip skin clearance remains **{skin['result']['minimum_skin_clearance']:.9f} studs**, sampled at half frames over the full 6.05 seconds.
- Baseline and authored versions each have two complete 60-FPS videos. All four decode successfully with 364 displayed frames and a final pose time of 6.05 seconds. Encoded duration includes the final displayed interval.
- The isolated wheel exposes **78 tools** and matches all **83 packaged source/resource files**. R6/R15 authoring and export checks remain part of the suite and package verification.

[Public MCP report](../exports/quality_upgrade/charge_gesture/protocol_r2/report.json), [corrected skin inspection](../exports/quality_upgrade/charge_gesture/inspection_r3/report.json), [region regressions](../exports/quality_upgrade/charge_gesture/region_checks_r1/report.json), [media verification](../exports/quality_upgrade/charge_gesture/media/report.json), [package report](../exports/quality_upgrade/charge_gesture/package/report.json), and [test log](../exports/quality_upgrade/charge_gesture/full_suite_r1.txt).

The [editable Blender take](../exports/.jobs/ebd38a3178f14bbfb83ea7cd000e575e/result.blend), [front-facing preview](../exports/.jobs/ebd38a3178f14bbfb83ea7cd000e575e/playback/left.mp4) and [side preview](../exports/.jobs/ebd38a3178f14bbfb83ea7cd000e575e/playback/front.mp4) use Quaternius/Gonzalo Furnier's CC0 Universal Animation Library mannequin. Its source SHA-256 remains `69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997`. No character geometry was created or replaced. Temporary linked instances and a temporary nondeforming selection group were removed after regression checks; original mesh vertices and weights were verified unchanged.

Author inspection compared 12 gesture times in two matching views for both versions, plus individual full-resolution poses. The supporting hand has a clearer role, while the main arm's long extension and limited whole-body escalation remain visible. There was no continuous visual playback review, native Studio/gameplay check, new independent critique or AAA acceptance. The three independent critic rounds were previously exhausted. [Exact inspection scope](../exports/quality_upgrade/charge_gesture/author_inspection.json).

Verification-helper failures are preserved with their exact revisions: an overly strict floating-point comparison, an unsupported camera axis, a dependent report requested before completion, and an exclusive progress-file write. These required helper corrections, not production fixes. Both render jobs completed successfully; their report was recovered by checking job code and artifact hashes, without rerendering.

Weighted selections include only triangles whose three vertices meet the summed threshold. Excluded boundary faces and unpaired regions are outside the measurement. Vertex-to-surface distance is sampled and does not establish a whole-triangle separation bound. Contacts do not infer anatomical limits, friction, force, balance, weight or artistic quality. Scene-object tracks remain editable in the Plan/Program and are separate from Roblox character export. Broader combat/boss choreography, richer acting and native gameplay evaluation remain open work.

Implementation: `4b2118bc4eb54642e5bf16718f482f7e5506e3c53c0aee225fc07cb7e5c83d5f`. The 319,608-byte [wheel](../exports/quality_upgrade/dist/charge_gesture/animation_mcp-0.3.0-py3-none-any.whl) SHA-256 is `6ddf65145c15690deda20382366c89b80d197db1d7916f2ce02b8169443a46cf`.

The current Codex catalog still exposes the older 71 Animation MCP tools. A live session-list smoke call succeeded, but that does not establish the running server's implementation version. Fresh public MCP processes and the isolated wheel use this implementation and expose the current 78 tools. [Catalog observation](../exports/quality_upgrade/charge_gesture/catalog_visibility.json). Reconnect Animation MCP to load the current catalog.
'''
    target.write_text(body,encoding='utf-8')


if __name__=='__main__':main()
