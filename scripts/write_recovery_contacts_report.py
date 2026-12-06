"""Publish the measured stance correction with its release counterexample."""
from pathlib import Path
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/recovery_contacts'
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    prior=root/'exports/quality_upgrade/roll_travel/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==prior.read_bytes()
    p=read(out/'protocol_r3/report.json');r=read(out/'render_sustained/report.json');package=read(out/'package_r2/report.json')
    assert all(x['status']=='passed' for x in (p,r,package))
    assert p['implementation_hash']==r['implementation_hash']==IMPLEMENTATION_HASH
    assert read(out/'media/report.json')['status']=='verified_media'
    assert not read(out/'author_inspection.json')['aaa_accepted']
    left=p['after']['left_recovery']['maximum_tangent_drift'];right=p['after']['right_recovery']['maximum_tangent_drift']
    job=r['job_id'];minimum=r['result']['minimum_skin_clearance']
    report.write_text(f'''# Animation MCP quality upgrade

Native R6/R15 authoring and the existing source-motion, contact, sequence and VFX tools remain implemented. **Consistent AAA animation across the requested fields is still unachieved; the goal remains active.** This checkpoint improves foot placement through the combat recovery and following standing combo, and adds an editable public-MCP workflow for fitting explicit planted intervals on an existing skin. The [previous travel report](../exports/quality_upgrade/roll_travel/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md), earlier combat versions, casting variants and resting animation remain preserved.

Both feet slid as the source roll recovery blended into guard. At the same original foot vertices, drift during frames 607–683 was **0.183777 studs left** and **0.188547 studs right**. A short contact corrected that interval, but releasing it restored the displaced source paths while both feet remained down. Release travel increased from 0.0054/0.0023 studs to **0.1864/0.1883 studs**. That candidate is preserved and rejected as the selected result. The [release diagnosis](../exports/quality_upgrade/recovery_contacts/short_release_diagnosis.json) explains why a passing full-contact measurement was insufficient.

The selected take maintains the intended planted stance through the standing return combo. Contact acquires over frames 596–607 and remains full strength through frame 960, the clip's end. The source keeps both measured foot regions close to the floor over that interval. No new character geometry was generated or edited. The same Quaternius/Gonzalo Furnier CC0 mannequin, source poses and 5.75-stud roll travel are retained.

| Measured property | Result |
| --- | --- |
| Left fixed skin point, frames 607–960 | Drift reduced from **0.208852 studs** to **{left:.8f} studs** |
| Right fixed skin point, frames 607–960 | Drift reduced from **0.262367 studs** to **{right:.8f} studs** |
| Skin contact sampling | 707 full-strength timestamps per foot, including half frames; 105 eligible vertices per region |
| Root, gameplay movement, source beats and cues | Retained; all 18 phase/attack cues survive export |
| Unrelated local joint rotations | Maximum angular difference below 0.00001 degrees |
| Contact adjustment | One measured-skin iteration; maximum guide displacement 0.262403 studs |
| Whole original skin | 8,546 vertices, 1,921 half-frame samples; minimum clearance **{minimum:.8f} studs** |
| Source before acquisition | World poses preserved through frame 596 to numerical precision |
| Fresh public MCP | Baseline reproduction, neutral guides, skin fitting, tracked measurements, export and restart passed |
| Isolated package | 78 tools and all 83 packaged source/resource files checked; R6/R15 behavior executes from the wheel |

The correction changes the fitted thigh, calf and foot local rotations, with a maximum change of about 15.3 degrees. It keeps the body path and upper-body acting. The sampled minimum floor gap falls from the source's approximately 0.005 studs to approximately 0.004085 during acquisition; it remains above the floor. One anchored skin point per foot does not establish whole-sole rigidity, physical balance, weight transfer or continuous collision clearance.

The new [authoring workflow](../scripts/author_model_plants.py) reads a source folder and separate [controls](../exports/quality_upgrade/recovery_contacts/controls_sustained.json). It creates unique external guides from the actual source effector positions and world orientations, preserves knee/elbow bend, selects or accepts an inspected original skin vertex, and calls the existing public `inspect_model_regions` and `fit_model_supports` tools. The result keeps the baseline, neutral guides, fit settings, source model binding and measured before/after samples. Acquisition and release have separate path and endpoint-travel diagnostics. The [authoring guide](../assets/docs/motion_authoring.md) documents the reusable process; this execution demonstrates two feet on the imported skin. Native part rigs use their existing measured `lock_feet` route.

Because support remains active at the clip's end, the next clip must preserve that stance or deliberately release it with an appropriate step or pivot. Fading to a different stationary source foot path would recreate the demonstrated slide. This is a local choreography decision, not automatic physical contact inference.

[Public MCP report](../exports/quality_upgrade/recovery_contacts/protocol_r3/report.json), [source-pose checks](../exports/quality_upgrade/recovery_contacts/pose_preservation.json), [render report](../exports/quality_upgrade/recovery_contacts/render_sustained/report.json), [media checks](../exports/quality_upgrade/recovery_contacts/media/report.json), [package checks](../exports/quality_upgrade/recovery_contacts/package_r2/report.json), and [checkpoint](../exports/quality_upgrade/recovery_contacts/validation.json).

[Editable Blender take](../exports/.jobs/{job}/result.blend), [side preview](../exports/.jobs/{job}/playback/right.mp4), and [three-quarter preview](../exports/.jobs/{job}/playback/three_quarter.mp4). Two complete final previews and the two preserved baseline previews were decoded: each has 481 displayed frames at 60 FPS, with the final pose at 8.0 seconds. The author inspected paired sampled poses, not continuous playback. See [inspection scope](../exports/quality_upgrade/recovery_contacts/author_inspection.json). Weight, natural guard motion, opponent interaction, longer boss choreography and native Studio acceptance remain unfinished. No independent critic round or AAA acceptance occurred; the three-round cap remains exhausted.

The production implementation is unchanged at `{IMPLEMENTATION_HASH}`, so the previous verified **292-test** core suite remains the applicable result. This turn adds a workflow helper, evidence and documentation; the refreshed {package['size_bytes']:,}-byte [wheel](../exports/quality_upgrade/dist/recovery_contacts_r2/animation_mcp-0.3.0-py3-none-any.whl) has SHA-256 `{package['sha256']}`. The source model SHA-256 remains `69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997`.
''',encoding='utf-8')


if __name__=='__main__':main()
