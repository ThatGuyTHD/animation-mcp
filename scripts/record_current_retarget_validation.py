"""Freeze direct edited-performance retargeting and destination hit bindings."""
from datetime import datetime, timezone
import difflib
from pathlib import Path
import zipfile

from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/current_retarget'
    previous=root/'exports/quality_upgrade/retarget_spine/validation.json';old=read(previous)
    for item in old['artifacts']:
        path=root/item['path'];assert path.stat().st_size==item['size_bytes'] and binding(path)['sha256']==item['sha256'],path
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    assert not (out/'validation.json').exists()
    protocol=read(out/'protocol_r3/report.json');package=read(out/'package_r2/report.json')
    ground=read(out/'ground_fit_r3/report.json')
    assert protocol['status']==package['status']=='passed' and protocol['implementation_hash']==IMPLEMENTATION_HASH
    assert ground['status']=='passed' and ground['implementation_hash']==IMPLEMENTATION_HASH and ground['restart_restored']
    initial,fitted=ground['measurements']['before'],ground['measurements']['after']
    assert initial['minimum_clearance']<-.6 and fitted['minimum_clearance']>=.002-1e-8
    assert ground['maximum_rotation_change_deg']<1e-5
    assert ground['maximum_gameplay_travel_error']<1e-12 and ground['maximum_horizontal_root_error']<1e-12
    assert len(protocol['cases'])==10 and protocol['restart_restored']
    assert protocol['tools']==package['tool_count']==80 and package['source_files_compared']==85
    assert all(c['invalid_mutations_atomic'] and c['reconstructed_source_exact'] for c in protocol['cases'])
    suite=(out/'full_suite_r2.txt').read_text(encoding='utf-8')
    assert 'Ran 356 tests' in suite and suite.rstrip().endswith('OK')
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    cases={c['label']:c for c in protocol['cases']}
    assert cases['layered_cast']['source_pose_layers']==8 and cases['layered_cast']['source_constraints']==6
    assert len(cases['layered_cast']['source_objects'])==6
    assert cases['recovery']['seconds']==8 and cases['long_performance']['seconds']>20
    assert cases['r15_to_r6']['hits'][0]['effector']=='Right Arm'
    assert [h['effector'] for h in cases['duplicate_swapped_hits']['hits']]==['LeftHand','LeftHand','RightHand']
    assert cases['same_name_different_rig']['reconstructed_source_exact']
    for case in protocol['cases']:
        assert case['comparison']['rotation_error_deg']<1e-5 and case['comparison']['world_position_error']<1e-8
    # Bind the new tool's absence to the actual preceding package as well.
    old_package=read(previous.parent/'package/report.json')
    with zipfile.ZipFile(old_package['wheel']) as wheel:
        assert 'def retarget_animation(' not in wheel.read('animation_mcp/motion_assets.py').decode('utf-8')
    write(out/'diagnosis.json',dict(implementation_hash=IMPLEMENTATION_HASH,
        new_workflow='Retarget the current solved edited performance directly, retaining its semantic source plan, measured rig and prior revision identity.',
        fixed_event_binding='Known source hit joints and aliases resolve to destination joints; missing measured bindings require an explicit effector_map.',
        duplicate_hit_rule='Rewrite each original beat once, even when several hits share it and left/right selectors are swapped.',
        object_mode='Explicit bake preserves solved character influence and omits destination object tracks, retaining originals in source_plan.',
        source_preservation_cases=[c['label'] for c in protocol['cases'] if c['preserved_source']],
        destination_comparison_cases=[c['label'] for c in protocol['cases'] if not c['preserved_source']],
        omitted_scene_tracks={c['label']:c['source_objects'] for c in protocol['cases'] if c['source_objects']},
        destination_floor_followup=dict(source='layered_cast_r6_classic',measurements=ground['measurements'],
            maximum_gameplay_travel_error=ground['maximum_gameplay_travel_error'],
            scope=ground['scope']),
        aaa_accepted=False,goal_complete=False))
    table='\n'.join(f"| {c['label']} | {c['seconds']:.3f} | {c['source_pose_layers']} | {c['source_constraints']} | {len(c['source_objects'])} | {c['cues']} |"
                     for c in protocol['cases'])
    wheel=Path(package['wheel']).relative_to(root).as_posix()
    content=f'''# Animation MCP quality upgrade

The AI can now adapt its **current edited performance** directly to another measured rig with `retarget_animation`. Acting layers, solved contact corrections, choreography, duplicate cues, existing pauses and scaled visual/gameplay travel are included. This removes the manual export/reimport step that was needed after editing an imported clip. A related bug is fixed: a source hit named `RightHand` now binds to `Right Arm` on R6. **Consistent AAA animation across the requested fields remains unproven; the goal stays active.**

Use `retarget_animation(rig="r6_classic", session_id=..., expected_revision=...)`, or supply a measured `rig_profile` with a matching name. The tool switches the session's rig and plan only after destination compilation. It preserves the full source under `metadata.source_plan`, its measured rig and skin binding under `metadata.retarget_source_rig`, and the previous session/revision/hash under `metadata.retarget_source_session`. Source reconstruction was verified even when the destination replaced a different skeleton with the same profile name. Saved revisions also retain library dependencies; custom pose/style libraries must be reused during reconstruction.

Source object guides require an explicit choice. Default `object_mode="reject"` leaves the session intact. `object_mode="bake"` retains their solved influence on the character and omits destination object tracks, listing the omitted names in `metadata.retarget.object_adaptation`. The original objects and constraints remain recoverable in the source plan. Props and VFX themselves need separate scene adaptation. Destination contacts must be refitted on the actual model; a baked source plant does not automatically become a valid target plant.

Both retarget tools map measured hit selectors onto destination joints. Aliases stay intact when they still identify the correct destination effector. Explicit joint mappings determine the destination side. An omitted or ambiguous measured effector requires `effector_map`, such as `{{"LowerTorso":"Torso"}}`; target values must be existing joints or aliases. External game-owned selectors remain intact and are listed for integration review. Duplicate hits on one beat apply a selector mapping once, including explicit left/right swaps. Hit times, duplicate VFX cues and pause durations survive.

**356 tests pass** in 31.720 seconds, including nine new tests for edited-source fidelity, R6 adaptation, source reconstruction, object-guide baking, atomic rejection, concrete hit names, explicit mappings and duplicate-hit swaps. The final isolated [wheel](../{wheel}) verifies **80 tools and 85 packaged source/resource files**. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`.

**10 public MCP cases pass** retargeting, solve, export, invalid-input atomicity and reconstruction of the complete source bake. All 20 resulting/reconstructed sessions recover Plan, Program, Bake, rig profiles, active rig, FPS, revision and source hash exactly after a fresh server start.

| Case | Seconds | Source acting layers | Source constraints | Source object tracks | Cues |
| --- | ---: | ---: | ---: | ---: | ---: |
{table}

The existing sourced VFX cast exercises eight acting layers, six constraints and six scene guides. The recovery spans eight seconds, and the long sourced performance spans {cases['long_performance']['seconds']:.3f} seconds. Five cases preserve the supplied performance on the same measured skeleton, with rotations within 0.00001 degrees and world positions within 0.00000001 studs. Five compare direct workflow output with the equivalent destination retarget, including R6/R15 cast adaptation, a profile-name collision and an explicit hand swap. These are fidelity and integration checks, not judgments of choreography or weight.

Adapting the cast to R6 without destination fitting produced **{-initial['minimum_clearance']:.6f} studs of measured floor penetration**. A [separate editable fitted plan](../exports/quality_upgrade/current_retarget/ground_fit_r3/after/plan.json) uses `fit_model_ground(clearance=0.002, smooth_seconds=0.12, subsamples=4)` to clear the sampled floor. All {fitted['samples']:,} oriented-part measurements are at least {fitted['minimum_clearance']:.6f} studs above it. Joint rotations, horizontal travel and cues survive; maximum gameplay-coordinate difference is {ground['maximum_gameplay_travel_error']:.3g} studs. The maximum vertical lift is {ground['fit']['max_lift']:.6f} studs. Peak vertical speed changes from {initial['peak_vertical_speed']:.3f} to {fitted['peak_vertical_speed']:.3f} studs/s, and peak vertical acceleration from {initial['peak_vertical_acceleration']:.3f} to {fitted['peak_vertical_acceleration']:.3f} studs/s². This corrects sampled penetration; it does not establish planted feet, grips or convincing weight. The fitted copy also passes solve, export and exact cold restoration, making **21 restored sessions** in total. Its full original retargeted plan remains under `metadata.surface_fit_source`.

Superseded integration evidence is retained, including the duplicate-hit swap discovery and harness corrections for JSON pause representation, floating-point gameplay coordinates and a helper naming error. Final evidence is `protocol_r3` and `ground_fit_r3`. The complete test suite and package were rerun against the final production code.

No character geometry, new Blender render or Studio preview was created in this checkpoint. Existing sourced mannequin data and measured R6/R15 profiles were used. The [previous spine-fidelity checkpoint](../exports/quality_upgrade/retarget_spine/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md), including its original-skin comparison and videos, is preserved. There is no new continuous visual or native runtime acceptance, and no new independent critic round; the prior three-round limit remains exhausted. The last native Studio test still documents an unreachable runtime execution bridge, and the contact-sampling/body-acceleration tradeoff remains unresolved.

Current implementation hash: `{IMPLEMENTATION_HASH}`. Verification used fresh MCP processes. The already connected tool catalog does not yet advertise `retarget_animation`; restart Animation MCP to load the new tool and code. `reload_library` reloads asset data, not server code.

[Authoring guide](../assets/docs/motion_authoring.md), [public protocol](../exports/quality_upgrade/current_retarget/protocol_r3/report.json), [R6 floor fitting](../exports/quality_upgrade/current_retarget/ground_fit_r3/report.json), [diagnosis](../exports/quality_upgrade/current_retarget/diagnosis.json), [package verification](../exports/quality_upgrade/current_retarget/package_r2/report.json), and [checkpoint](../exports/quality_upgrade/current_retarget/validation.json).
'''
    report.write_text(content,encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/motion_assets.py','server/animation_mcp/retarget.py',
           'assets/docs/motion_authoring.md','assets/docs/client_onboarding.md','docs/AI_WORKFLOWS.md','docs/QUALITY_UPGRADE_REPORT.md',
           'scripts/test_current_retarget.py','scripts/test_motion_retargeting.py',
           'scripts/verify_current_retarget_protocol.py','scripts/fit_retargeted_cast_protocol.py','scripts/record_current_retarget_validation.py',
           'scripts/verify_wheel.py','scripts/verify_sequence_objects_protocol.py','pyproject.toml']
    for name in names:
        dest=snapshots/name;dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        dest=snapshots/'states'/path.relative_to(out);dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write(path.read_bytes())
    patches=[]
    with zipfile.ZipFile(old_package['wheel']) as old_wheel:
        for file,member in [('server/animation_mcp/retarget.py','animation_mcp/retarget.py'),
                            ('server/animation_mcp/motion_assets.py','animation_mcp/motion_assets.py'),
                            ('assets/docs/motion_authoring.md','animation_mcp/bundled/assets/docs/motion_authoring.md'),
                            ('assets/docs/client_onboarding.md','animation_mcp/bundled/assets/docs/client_onboarding.md')]:
            patches.extend(difflib.unified_diff(old_wheel.read(member).decode('utf-8').splitlines(keepends=True),
                (root/file).read_text(encoding='utf-8').splitlines(keepends=True),fromfile='a/'+file,tofile='b/'+file))
    with (out/'production.patch').open('x',encoding='utf-8') as stream:stream.write(''.join(patches))
    files=[p for p in out.rglob('*') if p.is_file() and (p.is_relative_to(snapshots) or 'state' not in p.relative_to(out).parts)
           and p.name not in ('checkpoint_console.txt','validation.json')]
    files += [previous,Path(package['wheel']),Path(read(out/'package/report.json')['wheel'])]
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(files))]
    validation=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,previous_checkpoint=binding(previous),verified_previous_artifacts=len(old['artifacts']),
        previous_turn='progress',tests=356,new_tests=9,tools=80,packaged_files=85,public_protocol_cases=10,
        cold_restored_sessions=21,reconstructed_source_cases=10,source_preservation_cases=5,
        destination_floor_fitting_cases=1,destination_floor_measurements=ground['measurements'],
        capabilities=['retarget_current_edited_performance','explicit_source_object_baking'],
        fixes=['destination_hit_effector_binding','duplicate_hit_selector_mapping_once'],
        native_comparison_runs=0,new_blender_jobs=0,new_independent_critic_rounds=0,
        aaa_accepted=False,independent_visual_acceptance=False,goal_complete=False,
        wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(dict(status=validation['status'],artifacts=len(artifacts),tests=356,public_cases=10,tools=80,aaa_accepted=False),flush=True)


if __name__=='__main__':main()
