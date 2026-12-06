"""Freeze guarded root-lift smoothing and its measured quality tradeoffs."""
from datetime import datetime,timezone
import difflib
from pathlib import Path
import re
import zipfile

from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read,write,binding


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/ground_lift_smoothing'
    previous=root/'exports/quality_upgrade/current_retarget/validation.json';old=read(previous)
    for item in old['artifacts']:
        p=root/item['path'];assert p.stat().st_size==item['size_bytes'] and binding(p)['sha256']==item['sha256'],p
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    assert not (out/'validation.json').exists()
    matrix=read(out/'matrix_r2/report.json');native=read(out/'protocol_native_r1/report.json')
    cast=read(out/'protocol_cast_r1/report.json');package=read(out/'package_r1/report.json')
    for data in (matrix,native,cast):assert data['status']=='passed' and data['implementation_hash']==IMPLEMENTATION_HASH
    assert native['restart_restored'] and cast['restart_restored']
    assert len(matrix['cases'])==54 and len(native['cases'])==6
    assert matrix['filtered_cases']==45 and len(matrix['retained_cases'])==3
    assert package['status']=='passed' and package['tool_count']==80 and package['source_files_compared']==85
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    suite=(out/'full_suite_r1.txt').read_text(encoding='utf-8')
    tests=re.search(r'Ran (\d+) tests in ([\d.]+)s',suite)
    assert tests and int(tests[1])==361 and suite.rstrip().endswith('OK')
    previous_cast=read(previous.parent/'ground_fit_r3/report.json')
    smoothing=cast['fit']['smoothing'];before=smoothing['before'];after=smoothing['after']
    assert smoothing['method']=='filtered_envelope'
    assert abs(before['peak_vertical_acceleration']-previous_cast['measurements']['after']['peak_vertical_acceleration'])<1e-8
    assert after['peak_vertical_acceleration']<before['peak_vertical_acceleration']*.13
    assert cast['measurements']['after']['minimum_clearance']>=.002-1e-8
    assert cast['maximum_rotation_change_deg']<1e-5 and cast['maximum_gameplay_travel_error']<1e-12
    ground_stats={}
    for name,path in [('old',previous.parent/'ground_fit_r3/after/plan.json'),('new',out/'protocol_cast_r1/after/plan.json')]:
        fitted=read(path)['metadata']['surface_ground_fit'];measured=fitted['after']
        gaps=[s['minimum_y']-measured['ground_y'] for s in measured['samples']]
        ground_stats[name]=dict(minimum=min(gaps),mean=sum(gaps)/len(gaps),maximum=max(gaps),samples=len(gaps))
    assert ground_stats['new']['samples']==3001
    for row in matrix['cases']:
        assert row['minimum_clearance']>=.002-1e-8 and row['denser_minimum_clearance']>=0
        assert row['rotations_cues_horizontal_and_gameplay_preserved']
        for metric,value in row['old'].items():assert row['new'][metric]<=value+1e-8*max(1.,value)
    write(out/'diagnosis.json',dict(implementation_hash=IMPLEMENTATION_HASH,
        problem='Maximums of overlapping lift envelopes create slope changes that can make floor fitting add abrupt vertical body acceleration.',
        fix='Filter the existing envelope, add a positive filtered majorant of remaining floor deficits, and retain the original curve if peak root speed or root/correction acceleration increases. Include loop seam velocity changes.',
        original_cast_floor_fit=before,guarded_cast_floor_fit=after,cast_sampled_floor_gaps=ground_stats,
        original_peak_lift=previous_cast['fit']['max_lift'],new_peak_lift=cast['fit']['max_lift'],
        filtered_cases=matrix['filtered_cases'],retained_cases=matrix['retained_cases'],
        first_prototype='Directly filtering a dilated required-height curve increased acceleration on several sitting/lying studies; it was not promoted.',
        harness_corrections=['A one-frame test fixture was incompatible with the compiler minimum of two frames.',
                             'The first matrix harness did not handle absent gameplay travel keys; the final comparison checks matching frame lists and zero error for empty paths.'],
        native_runtime_accepted=False,aaa_accepted=False,goal_complete=False))
    reduction=100*(1-after['peak_vertical_acceleration']/before['peak_vertical_acceleration'])
    wheel=Path(package['wheel']).relative_to(root).as_posix()
    content=f'''# Animation MCP quality upgrade

The AI can now retarget its **current edited performance** onto another measured rig, including R6, and floor fitting produces a smoother vertical correction when the measured motion allows it. Source hit bindings are adapted correctly: `RightHand` becomes `Right Arm` on R6, and multiple hits on one beat do not repeatedly apply a left/right swap. **Consistent AAA animation across the requested fields remains unproven; the goal stays active.**

The new floor-fitting change addresses a concrete defect: overlapping lift envelopes can introduce abrupt changes in vertical velocity. It filters the existing lift, repairs remaining sampled-clearance deficits conservatively and bounds the peak lift by the original correction. It keeps the filtered candidate only when peak vertical speed, vertical acceleration and correction acceleration do not increase beyond numerical tolerance. Loop checks include the velocity change at the seam. Otherwise it keeps the original curve. `fit_model_ground` reports the selected `smoothing.method`, before/proposed/after peaks and rejected metrics. `smooth_seconds=0` disables smoothing; explicit `mode="support"` retains its contact-following behavior.

On the existing R6 cast, the old floor fit removed 0.609416 studs of intrusion but sharply increased vertical acceleration. The guarded filter now reduces that fitted peak by **{reduction:.1f}%**, preserves joint rotations, horizontal motion, cues and gameplay travel, and keeps all **3,001 measured part-bound samples** above the requested 0.002-stud clearance.

| R6 cast | Peak vertical speed (studs/s) | Peak vertical acceleration (studs/s²) | Minimum sampled clearance (studs) |
| --- | ---: | ---: | ---: |
| Retargeted source, before floor fitting | {cast['measurements']['before']['peak_vertical_speed']:.3f} | {cast['measurements']['before']['peak_vertical_acceleration']:.3f} | {cast['measurements']['before']['minimum_clearance']:.6f} |
| Previous floor fit | {before['peak_vertical_speed']:.3f} | {before['peak_vertical_acceleration']:.3f} | {ground_stats['old']['minimum']:.6f} |
| Guarded floor fit | {after['peak_vertical_speed']:.3f} | {after['peak_vertical_acceleration']:.3f} | {ground_stats['new']['minimum']:.6f} |

The peak lift remains {cast['fit']['max_lift']:.6f} studs. Average sampled floor gap changes from {ground_stats['old']['mean']:.6f} to {ground_stats['new']['mean']:.6f} studs, and the largest gap from {ground_stats['old']['maximum']:.6f} to {ground_stats['new']['maximum']:.6f} studs. Smoother motion therefore still has a local hovering tradeoff. It does not establish planted feet, grips, weight distribution or collision clearance between the recorded samples. The [editable fitted cast](../exports/quality_upgrade/ground_lift_smoothing/protocol_cast_r1/after/plan.json) retains its complete prior plan in `metadata.surface_fit_source`.

**54 motion cases pass** against the preserved previous wheel: nine starting studies (walk, run, idle, melee, sit, lie down, boss cast, VFX charge and weight shift), two native rig profiles and 30/60/120 FPS. The filter is selected in **45 cases**. Three retain the previous curve because filtering worsens a measured peak; six have constant corrections. Final output has no regression in the guarded scalar peak metrics, preserves evaluated rotations/cues/horizontal/gameplay motion, and clears an independent denser part-bound check at eight subframes per interval. These procedural studies test the mechanism; they are not an artistic acceptance set.

**361 tests pass** in {tests[2]} seconds, including five new floor-smoothing tests and the nine current-performance retargeting tests. **Seven fresh public MCP cases pass** fitting, solve, export and exact cold restoration: six native floor studies and the sourced cast adapted to R6. The final isolated [wheel](../{wheel}) verifies **80 tools and 85 packaged source/resource files**. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`.

The [preceding retargeting checkpoint](../exports/quality_upgrade/current_retarget/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) is preserved and all {len(old['artifacts']):,} artifacts were reverified. It records ten public edited-retarget cases, twenty complete retarget/source reconstructions restored after restart, and the earlier separate floor-fit session. Those restart checks used that checkpoint's implementation hash. The seven restart checks above use the final smoothing code.

Use `retarget_animation(rig="r6_classic", session_id=..., expected_revision=...)` after editing the animation. Measured custom rigs are supported. Source plan, rig/skin binding and prior revision identity remain recoverable; saved custom pose/style libraries must be reused when reconstructing their dependencies. Source object guides require explicit `object_mode="bake"` to retain their solved character influence while omitting destination object tracks. The original scene remains in `metadata.source_plan`. Destination support, props and VFX need fitting on the actual model. Both retarget tools adapt measured hit selectors, expose explicit `effector_map` overrides and preserve external game-owned selectors for integration review.

No character geometry, Blender render, Studio preview or independent visual-critic round was added in these checkpoints. Existing sourced mannequin data and measured R6/R15 profiles were used. The three-round critic cap remains exhausted. Continuous visual and native runtime acceptance remains unverified; the last Studio runtime attempt had an unreachable execution bridge and was not repeated here. The older support-transition/contact-sampling acceleration issue is separate and remains unresolved.

Current implementation hash: `{IMPLEMENTATION_HASH}`. Validation used fresh MCP processes. The already connected catalog does not advertise `retarget_animation`; restart Animation MCP to load the new tool and code. `reload_library` reloads data, not Python code.

[Authoring guide](../assets/docs/motion_authoring.md), [54-case comparison](../exports/quality_upgrade/ground_lift_smoothing/matrix_r2/report.json), [native public protocol](../exports/quality_upgrade/ground_lift_smoothing/protocol_native_r1/report.json), [R6 cast public protocol](../exports/quality_upgrade/ground_lift_smoothing/protocol_cast_r1/report.json), [diagnosis](../exports/quality_upgrade/ground_lift_smoothing/diagnosis.json), [package verification](../exports/quality_upgrade/ground_lift_smoothing/package_r1/report.json), and [checkpoint](../exports/quality_upgrade/ground_lift_smoothing/validation.json).
'''
    report.write_text(content,encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/surface_ground.py','server/animation_mcp/motion_assets.py','server/animation_mcp/retarget.py',
        'assets/docs/motion_authoring.md','assets/docs/client_onboarding.md','docs/AI_WORKFLOWS.md','docs/QUALITY_UPGRADE_REPORT.md',
        'scripts/test_ground_lift_smoothing.py','scripts/test_native_ground_fit.py','scripts/test_surface_ground.py',
        'scripts/probe_ground_lift_smoothing.py','scripts/probe_ground_lift_variety.py','scripts/verify_ground_lift_matrix.py',
        'scripts/fit_retargeted_cast_protocol.py','scripts/verify_native_ground_protocol.py','scripts/verify_wheel.py',
        'scripts/record_ground_lift_smoothing_validation.py','scripts/verify_sequence_objects_protocol.py','pyproject.toml']
    for name in names:
        dest=snapshots/name;dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        dest=snapshots/'states'/path.relative_to(out);dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write(path.read_bytes())
    old_package=read(previous.parent/'package_r2/report.json');patch=[]
    with zipfile.ZipFile(old_package['wheel']) as baseline:
        for file,member in [('server/animation_mcp/surface_ground.py','animation_mcp/surface_ground.py'),
                            ('assets/docs/motion_authoring.md','animation_mcp/bundled/assets/docs/motion_authoring.md')]:
            patch.extend(difflib.unified_diff(baseline.read(member).decode('utf-8').splitlines(keepends=True),
                (root/file).read_text(encoding='utf-8').splitlines(keepends=True),fromfile='a/'+file,tofile='b/'+file))
    with (out/'production.patch').open('x',encoding='utf-8') as stream:stream.write(''.join(patch))
    files=[p for p in out.rglob('*') if p.is_file() and '__pycache__' not in p.parts
        and (p.is_relative_to(snapshots) or 'state' not in p.relative_to(out).parts)
        and p.name not in ('checkpoint_console.txt','validation.json')]
    files+=[previous,Path(package['wheel'])]
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(files))]
    validation=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,previous_checkpoint=binding(previous),verified_previous_artifacts=len(old['artifacts']),
        previous_turn='progress',tests=361,new_tests=5,tools=80,packaged_files=85,numerical_cases=54,
        filtered_cases=45,retained_for_motion_cases=3,constant_correction_cases=6,public_protocol_cases=7,cold_restored_sessions=7,
        cast_peak_vertical_acceleration_reduction_percent=reduction,cast_sampled_floor_gaps=ground_stats,
        fixes=['guarded_smoothing_of_root_lift_envelope','loop_seam_peak_motion_check'],
        new_blender_jobs=0,new_native_previews=0,new_independent_critic_rounds=0,
        independent_visual_acceptance=False,aaa_accepted=False,goal_complete=False,wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(dict(status=validation['status'],artifacts=len(artifacts),tests=361,numerical_cases=54,public_cases=7,aaa_accepted=False),flush=True)


if __name__=='__main__':main()
