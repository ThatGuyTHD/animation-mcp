"""Publish the completed path-edit checkpoint report while preserving its predecessor."""
from pathlib import Path
from verify_sequence_objects_protocol import read


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/path_offsets'
    target=root/'docs/QUALITY_UPGRADE_REPORT.md'
    previous=root/'exports/quality_upgrade/charge_gesture/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md'
    assert target.read_bytes()==previous.read_bytes() and not (out/'validation.json').exists()
    protocol=read(out/'protocol_r3/report.json');assert protocol['status']=='passed'
    inspection=read(out/'inspection_r2/report.json');assert all(not r['intersection_frames'] for r in inspection['contacts'])
    assert read(out/'media_r2/report.json')['status']=='verified_media'
    target.write_text('''# Animation MCP quality upgrade

Native R6/R15 authoring, source motion, editable contacts and layers, sequences and VFX cues are implemented. **Consistent AAA quality across the requested fields remains unachieved.** The goal stays active.

Current checkpoint: [sparse path offsets](../exports/quality_upgrade/path_offsets/validation.json). The [previous report](../exports/quality_upgrade/charge_gesture/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md), original cast and previously selected resting animation are preserved.

Object guides now accept sparse `position_offsets` over their original trajectory. The AI can change a hand, weapon or effect path using a few displacement keys while retaining the dense source keys underneath. Offsets use world axes or the attached body joint's axes; they do not rotate with the object's own quaternion. Rotation remains unchanged. Retiming, sequence assembly and measured support fitting apply the combined path once and preserve the original controls in source metadata. The [authoring guide](../assets/docs/motion_authoring.md) includes syntax, frame conventions and examples.

A separate input bug is fixed: `preserve_bend="false"` previously enabled bend preservation because the string was truthy. In the preserved package, it produces the same pose as `True`, differing from the actual `False` result by **97.96 degrees** at the upper arm in a controlled R15 fixture. The current package rejects non-boolean values and preserves both valid boolean behaviors. [Isolated before/after reproduction](../exports/quality_upgrade/path_offsets/bend_flag_r2/report.json).

The casting variant uses nine sparse offsets over 727 captured source keys. Its main elbow bends during charge, then returns to the source release, while the supporting-hand and finger phrase stays intact. At 4.65 seconds, measured elbow flexion changes from 22.82 to 72.95 degrees. This is a deliberate pose change, not a quality score. The [editable controls](../exports/quality_upgrade/path_offsets/prototype_r2/controls.json) and [source example](../scripts/build_charge_path.py) retain the original path separately from its displacement.

The first version kept the added IK active beyond the displacement interval. Its hand hit the requested guide, but the elbow shifted by up to 0.00445 studs outside the edit, and the release had a 0.0000311-stud difference. The corrected contact runs only during the intended interval. **All poses through frame 402 and from frame 618 onward now match the source exactly**, including the release at frame 626. Root motion, both feet, the supporting-hand layers and all ten VFX events are preserved. [Before](../exports/quality_upgrade/path_offsets/measurements_r2/report.json) and [after](../exports/quality_upgrade/path_offsets/measurements_r3/report.json) measurements make this distinction explicit.

Validation:

- **277 Python tests pass**, including nine new tests for path composition, parent axes, R6/R15 contacts, interpolation, loop curves, retiming, sequence joins, support fitting and invalid inputs.
- Fresh public MCP verifies R6 and R15 path edits, retiming and repeated sequences. The sourced cast is authored through the same public object/contact tool, reproduces the corrected prototype bake exactly, exports with all cues, and restores after a process restart. Invalid requests preserve the plan and revision.
- Over the common full-contact window of 3.65–5.0 seconds, half-frame contact errors peak at **0.000219340 studs** for the casting hand and **0.000032907 studs** for the supporting hand, within the declared 0.002-stud tolerances. These values describe this window; they are not a comparison with earlier, longer windows.
- Both arms are checked against the torso and the hands against each other: **five explicitly paired skin regions, 709 half-frame timestamps, zero triangle intersections**. Whole-clip floor sampling retains a minimum skin clearance of **0.002713427 studs**.
- Blender replays the original skin within 0.000015935 studs and 0.000496167 degrees of the solved data. Repeated replay is exact. Four complete baseline/variant videos decode successfully at 60 FPS, each with 364 displayed frames and a final pose time of 6.05 seconds.
- The isolated current wheel exposes **78 tools**, matches all **83 packaged source/resource files**, and executes the new path behavior. The source implementation hash is `6f16520d066370d9cb28fc30d13aebaa9041907d70ed433ff4fed8a553bd139e`.

[Public MCP report](../exports/quality_upgrade/path_offsets/protocol_r3/report.json), [skin inspection](../exports/quality_upgrade/path_offsets/inspection_r2/report.json), [media verification](../exports/quality_upgrade/path_offsets/media_r2/report.json), [package verification](../exports/quality_upgrade/path_offsets/package_r3/report.json), and [test log](../exports/quality_upgrade/path_offsets/full_suite_r2.txt).

[Editable Blender take](../exports/.jobs/f28354af34234cd0ab49088fe09e368a/result.blend), [front-facing preview](../exports/.jobs/f28354af34234cd0ab49088fe09e368a/playback/left.mp4), and [side preview](../exports/.jobs/f28354af34234cd0ab49088fe09e368a/playback/front.mp4). The unchanged Quaternius/Gonzalo Furnier CC0 mannequin has source SHA-256 `69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997`. No character geometry was generated or replaced.

Author inspection compared twelve gesture times in two views for both versions, plus an individual full-resolution pose. The elbow bend makes the charge less rigid while retaining the main gesture. Whole-body escalation, richer acting, broader combat/boss choreography and native gameplay evaluation remain open. There was no continuous visual playback review, native Studio check, new independent critique or AAA acceptance; the three independent critic rounds were already exhausted. [Inspection scope](../exports/quality_upgrade/path_offsets/author_inspection.json).

Skin inspection covers the selected triangles and sampled times only. Open region boundaries prevent reliable containment/depth claims; a zero reported depth is not proof of full-body clearance. A zero guide offset restores the path but does not itself guarantee an identical IK pose, which is why the contact interval is also controlled. Retimed/assembled paths are sampled at output frames and may need contact fitting afterward. These tools do not infer anatomy, balance, force or artistic quality. R6 retains rigid limbs; arbitrary inward displacement cannot make its arm shorter.

The earlier contact-window candidate and all helper failures remain preserved. One helper argument name conflicted with the tool's `name` argument before dispatch; another initially asserted before saving preservation measurements. Both helpers were corrected. Initial path experiments used implementation `fec0eb34935cb948c89a2539bf3e80513634e3c83b84b2fc240d3f2688c8ee28`; the final prototype, public runs and final Blender jobs use the current implementation. Superseded media is not the selected result.

The 321,634-byte [current wheel](../exports/quality_upgrade/dist/path_offsets_r3/animation_mcp-0.3.0-py3-none-any.whl) SHA-256 is `04ea70878f4e102c5cb2d883bf26eb3f38ac6c1e96d7d728c4ce9c87d6f58b82`. Reconnect Animation MCP to load the current server and tool descriptions if the app still shows its older catalog.
''',encoding='utf-8')


if __name__=='__main__':main()
