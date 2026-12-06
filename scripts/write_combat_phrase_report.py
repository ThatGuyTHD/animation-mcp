"""Publish measured ground-plane choreography improvements after their checks finish."""
from pathlib import Path
from verify_sequence_objects_protocol import read


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/combat_phrase'
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    previous=root/'exports/quality_upgrade/path_offsets/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==previous.read_bytes()
    protocol=read(out/'protocol_r2/report.json');assert protocol['status']=='passed'
    render=read(out/'render_fitted/report.json');assert render['status']=='passed'
    assert read(out/'media/report.json')['status']=='verified_media'
    assert not read(out/'author_inspection.json')['aaa_accepted']
    job=render['job_id'];core=protocol['implementation_hash'];package=read(out/'package/report.json')
    report.write_text(f'''# Animation MCP quality upgrade

Native R6/R15 authoring and general source-motion, layer, contact, sequence and VFX workflows are implemented. **Consistent AAA animation across the requested fields remains unachieved; the goal stays active.** Current work adds ground-plane alignment and an eight-second combat phrase. The [previous path-editing report](../exports/quality_upgrade/path_offsets/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md), casting variants and selected resting animation remain preserved.

`assemble_sequence` now accepts `root_alignment="planar"`. It joins horizontal XZ travel while preserving each source clip's canonical Y height. Standing into a crouched roll should not add the standing pelvis height to every subsequent roll pose. This also applies to sitting, lying down, kneeling and getting up when sources share the same ground reference. With `root_blend="velocity"`, planar mode integrates horizontal travel and position-blends height across the overlap, avoiding residual vertical displacement. Existing relative/absolute modes retain their behavior.

The same placement applies to world object tracks, keeping them at their authored height. Joint-attached objects retain their local transforms and follow the actor. Trimmed windows, changed speed, repeated clips, heading turns, gameplay root and duplicate cues remain supported. Candidate transition evaluation accepts the same setting. The [authoring guide](../assets/docs/motion_authoring.md) explains the coordinate semantics and includes a standing/roll/guard example.

The new combat phrase uses the unchanged Quaternius/Gonzalo Furnier CC0 mannequin and four imported source actions: jab, cross, chest hit and roll. Twelve named phases form a guard, repeated punches, counter-hit, evasion and return-to-guard phrase. Six measured extension poses anchor attack cues; these are animation cues, not demonstrated combat-hit detection. All 18 phase/attack cues survive assembly, floor fitting and export. The [editable phase list](../exports/quality_upgrade/combat_phrase/planar/phrase.json) and [builder](../scripts/build_combat_phrase.py) retain each source action and its timing in composition metadata. Use `--phrase` for another arrangement; planar alignment is the builder default.

The original relative/velocity assembly finishes **0.2110858 studs above** the source guard's authored root height. Planar assembly returns that height error to **zero**, preserving horizontal motion and joint rotations. Crossfades still require actual skin inspection: the raw planar take penetrates the floor during the roll transition, so the existing measured-skin fit applies a maximum 0.206681-stud lift. The final take retains at least **0.0049997 studs** of sampled skin clearance. This is floor clearance, not verified foot planting, balance, body collision or artistic acceptance.

| Evidence | Result |
| --- | --- |
| Python tests | **283 passed**, including six new ground-plane alignment tests |
| Native R6/R15 public workflow | Both modes exercised through fresh MCP; planar assembly, duplicate cues, invalid-request preservation, export and restart verified |
| Sourced public workflow | Reproduces the 961-frame, 120 FPS prototype exactly before fitting; all 18 cues preserved |
| Floor fitting | 1,921 half-frame samples of the original weighted skin; minimum clearance at least 0.0049997 studs |
| Rotation preservation through fitting | Maximum angular difference below 0.000003 degrees after quaternion recompilation |
| Complete offline previews | Baseline and fitted variants, two views each, 481 displayed frames at 60 FPS, final pose at 8.0 seconds; all four videos decoded |
| Isolated wheel | 78 tools, all 83 packaged source/resource files match; R6/R15 planar behavior executes from the wheel |

[Full test log](../exports/quality_upgrade/combat_phrase/full_suite.txt), [public MCP report](../exports/quality_upgrade/combat_phrase/protocol_r2/report.json), [render report](../exports/quality_upgrade/combat_phrase/render_fitted/report.json), [media checks](../exports/quality_upgrade/combat_phrase/media/report.json), [package checks](../exports/quality_upgrade/combat_phrase/package/report.json), and [checkpoint](../exports/quality_upgrade/combat_phrase/validation.json).

[Editable Blender take](../exports/.jobs/{job}/result.blend), [front preview](../exports/.jobs/{job}/playback/front.mp4), and [three-quarter preview](../exports/.jobs/{job}/playback/three_quarter.mp4). The rendered fitted take matches the final public MCP bake exactly. Source model SHA-256: `69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997`. No character geometry was generated, replaced or edited.

The author inspected sampled punch, counter, roll and recovery poses; see [inspection scope and observations](../exports/quality_upgrade/combat_phrase/author_inspection.json). This broadens the combat evidence beyond the earlier cast. Whole-body force, natural guard motion, foot pivots through joins, opponent interaction, longer boss choreography and native gameplay review still need work. No continuous visual playback, new independent critique or AAA acceptance occurred. The three independent critic rounds remain exhausted.

Two evidence assertions were corrected without changing production motion: an absolute-position check used exact equality despite existing interpolation roundoff, and the first public workflow required byte-identical quaternions after recompilation. The measured angular difference was 0.000002958 degrees; the corrected check requires less than 0.00001 degrees. The failed logs and first run are retained. The final public workflow was rerun successfully; its fitted bake exactly matches the rendered first-run artifact.

Implementation hash: `{core}`. The {package['size_bytes']:,}-byte [wheel](../exports/quality_upgrade/dist/planar_alignment/animation_mcp-0.3.0-py3-none-any.whl) has SHA-256 `{package['sha256']}`. Reconnect Animation MCP to load the current tool descriptions if the app still uses an older server process.
''',encoding='utf-8')


if __name__=='__main__':main()
