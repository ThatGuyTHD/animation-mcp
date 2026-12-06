"""Publish root-travel fixes and their measured, limited animation evidence."""
from pathlib import Path

from animation_mcp.sessions import IMPLEMENTATION_HASH
from record_surface_support_validation import read


def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/roll_travel'
    report = root / 'docs/QUALITY_UPGRADE_REPORT.md'
    previous = root / 'exports/quality_upgrade/combat_phrase/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes() == previous.read_bytes(), 'Preserve unexpected report changes'
    protocol = read(out / 'protocol_r3/report.json')
    render = read(out / 'render_r2/report.json')
    package = read(out / 'package_r3/report.json')
    reproduction = read(out / 'package_reproduction_r2/report.json')
    assert all(r['status'] == 'passed' for r in (protocol, render, package, reproduction))
    assert protocol['implementation_hash'] == IMPLEMENTATION_HASH
    for key in ('rig', 'plan', 'program', 'bake'):
        assert read(out / 'protocol_r3/combat/authored' / (key + '.json')) == read(
            Path(render['result']['source']) / (key + '.json'))
    assert read(out / 'media/report.json')['status'] == 'verified_media'
    assert not read(out / 'author_inspection.json')['aaa_accepted']
    assert 'Ran 292 tests' in (out / 'full_suite_r3.txt').read_text(encoding='utf-8')
    job = render['job_id']
    report.write_text(f'''# Animation MCP quality upgrade

Native R6/R15 authoring and general source-motion, contact, sequence and VFX workflows are implemented. **Consistent AAA animation across the requested fields remains unachieved; the goal stays active.** This checkpoint fixes travel through hit stops, preserves gameplay travel in exports, and adds editable forward travel to the existing eight-second combat performance. The [previous combat report](../exports/quality_upgrade/combat_phrase/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md), casting variants and selected resting animation remain preserved.

New root-motion segments now advance only during moving frames. Inserted hit stops and baked hold windows pause both their visual and gameplay travel. Overlapping or duplicate holds count once; baked holds do not insert time again. In isolated R6 and R15 reproductions, six-frame stops previously allowed **0.5454545 studs** of travel; that travel is now **zero**. Unpaused motion remains exactly equal to the previous wheel. Existing authored pose-root and gameplay-key curves keep their original sampling: this change governs added root-motion segments. A nonzero segment whose entire nonzero interval is paused is rejected before committing an invalid plan.

An additional interaction check found that optional root smoothing smeared the first and last sample of a stop, reintroducing **0.05 studs** of visual travel. Smoothing now preserves the added travel's held value while retaining its filtering of the authored base curve. The paused visual and gameplay travel again measure zero. Separate R6/R15 checks cover inserted and baked holds, independent base motion, and exact preservation of unpaused smoothed motion against the previous wheel.

Gameplay export previously kept one of every three root samples. That removed a two-frame stop whose start fell between retained samples, producing a **0.0666667-stud** reconstruction error. Export now retains every compiled root sample with eight-decimal times and offsets. An independent keyed-pause reproduction measures about **0.00000002 studs** of remaining error from serialized time rounding. This deliberately makes root curves larger. Consumers should linearly interpolate them.

The `set_root_motion` description now correctly specifies a **canonical world-space vector**. An AI can measure an upright heading once and use that direction through a roll or turn. One-way drift, dash, step and lunge finish at their destination; hop and recoil return. With `mode="both"`, the visual animation and gameplay sidecar carry the same travel. Runtime integration must consume that travel once; the sidecar is not a server movement controller. See the [authoring guide](../assets/docs/motion_authoring.md) and [export contract](../assets/docs/roblox_export_rules.md).

The working combat variant travels **5.75 studs** along the source's upright forward direction from frame 470 through 552 at 120 FPS (3.9167 to 4.6 seconds). Travel ends before the source's low foot surfaces return near the floor around frame 554. The [editable controls](../exports/quality_upgrade/roll_travel/protocol_r3/controls.json) and [public MCP authoring script](../scripts/author_roll_travel.py) preserve every joint quaternion, every original root height, all beats and all 18 phase/attack cues. After travel ends, each world joint retains the source trajectory plus one constant translation; maximum error is 0.00000000000000356 studs. This adds no further travel after landing, but does not correct the source's foot behavior or prove contact mechanics.

| Evidence | Result |
| --- | --- |
| Python tests | **292 passed**, including nine new root-travel and export tests |
| Native R6/R15 public workflows | Fresh MCP sessions; two-frame stops in both root channels, all 63 gameplay samples, duplicate cues, invalid-edit preservation, export and restart |
| Sourced public workflow | Original 961-frame, 120 FPS baseline reproduced exactly; 5.75-stud travel added without changing source rotations, heights or cues |
| Visual/gameplay agreement | Maximum added-root difference 0.00000000000000089 studs; serialized combat offsets within 0.000000008 studs |
| Original weighted skin | 8,546 vertices; 1,921 half-frame samples; minimum ground clearance **0.00499795 studs** |
| Blender replay | Maximum world-point error 0.00002092 studs; rotation error 0.00023647 degrees; repeated application exact |
| Complete final previews | Two fixed views at 640 by 640; 481 displayed frames at 60 FPS; final pose at 8.0 seconds; both videos fully decoded |
| Isolated wheel | 78 tools; all 83 packaged source/resource files match; old/new root-stop and export defects independently reproduced on R6/R15 |

[Full test log](../exports/quality_upgrade/roll_travel/full_suite_r3.txt), [public MCP report](../exports/quality_upgrade/roll_travel/protocol_r3/report.json), [package comparison](../exports/quality_upgrade/roll_travel/package_reproduction_r2/report.json), [package checks](../exports/quality_upgrade/roll_travel/package_r3/report.json), [render report](../exports/quality_upgrade/roll_travel/render_r2/report.json), [media checks](../exports/quality_upgrade/roll_travel/media/report.json), and [checkpoint](../exports/quality_upgrade/roll_travel/validation.json).

[Editable Blender take](../exports/.jobs/{job}/result.blend), [side preview](../exports/.jobs/{job}/playback/right.mp4), and [three-quarter preview](../exports/.jobs/{job}/playback/three_quarter.mp4). The selected render uses the first public run's authored inputs; the final public plan, program and bake match those inputs exactly. All three public runs, three wheels and two render runs are preserved. The final smoothing fix does not change this take, which has smoothing disabled. The render's implementation hash is `{render['implementation_hash']}`; its exact input equivalence to the current public result is verified separately.

The same downloaded Quaternius/Gonzalo Furnier CC0 source mannequin is used. Source model SHA-256: `69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997`. No character geometry was generated, replaced or edited.

The author inspected 20 sampled times in two views, plus two full-size roll and crouch images; see [inspection scope and observations](../exports/quality_upgrade/roll_travel/author_inspection.json). The fixed views show a forward dive, roll and recovery at the new location. Weight, recovery timing, natural guard motion, foot pivots, opponent interaction, longer boss choreography and native gameplay review still need work. There was no continuous visual playback review, new independent critique or AAA acceptance. The three independent critic rounds remain exhausted.

Implementation hash: `{IMPLEMENTATION_HASH}`. The {package['size_bytes']:,}-byte [final wheel](../exports/quality_upgrade/dist/roll_travel_r3/animation_mcp-0.3.0-py3-none-any.whl) has SHA-256 `{package['sha256']}`. Reconnect Animation MCP to load current tool descriptions if the app still uses an older server process.
''', encoding='utf-8')


if __name__ == '__main__':
    main()
