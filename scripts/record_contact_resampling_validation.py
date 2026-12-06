"""Freeze contact-density results and the unresolved native integration limit."""
from datetime import datetime,timezone
import json
from pathlib import Path
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read,write,binding


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/contact_interpolation'
    previous=root/'exports/quality_upgrade/contact_root_edges/validation.json';old=read(previous)
    for item in old['artifacts']:
        p=root/item['path'];assert p.stat().st_size==item['size_bytes'] and binding(p)['sha256']==item['sha256'],p
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    assert not (out/'validation.json').exists()
    protocol=read(out/'protocol_r1/report.json');package=read(out/'package/report.json')
    assert protocol['status']==package['status']=='passed' and protocol['implementation_hash']==IMPLEMENTATION_HASH
    assert protocol['tools']==package['tool_count']==79 and package['source_files_compared']==85
    assert len(protocol['cases'])==10 and protocol['restart_restored']
    suite=(out/'full_suite_r1.txt').read_text(encoding='utf-8')
    assert 'Ran 341 tests' in suite and suite.rstrip().endswith('OK')
    cases={c['label']:c for c in protocol['cases']}
    selected=cases['grounded_fade_30_to_120']['comparison'];mid=cases['grounded_fade_30_to_60']['comparison']
    assert selected['before']['plants'][0]['sampled_full_plant_error']>.007
    assert selected['after']['plants'][0]['sampled_full_plant_error']<.0007
    assert mid['after']['plants'][0]['sampled_full_plant_error']<.002
    assert selected['after']['motion']['peak_acceleration']>selected['before']['motion']['peak_acceleration']
    before_review=read(out/'protocol_r1/grounded_fade_30_to_120/before_review.json')
    after_review=read(out/'protocol_r1/grounded_fade_30_to_120/after_review.json')
    assert any(f['gate']=='interpolated_contacts' for f in before_review['findings'])
    assert any(f['gate']=='contact_root_motion' for f in after_review['findings'])
    wide=[c for c in protocol['cases'] if not c['contact_case']]
    assert len(wide)==6 and cases['r15_native_boss_cast']['comparison']['duration']==48
    assert cases['r15_native_boss_cast']['comparison']['markers']==14
    assert all(c['timing_preserved'] and c['invalid_rate_atomic'] for c in protocol['cases'])
    cleanup=read(out/'cleanup.json');old_cleanup=read(previous.parent/'cleanup.json')
    assert cleanup['mode']=='Edit' and cleanup['runtime_preview_clones_remaining']==0
    assert cleanup['joint_classes']==old_cleanup['joint_classes']
    for name,rig in cleanup['rigs'].items():
        assert (rig['parts'],rig['motors'])==(old_cleanup['rigs'][name]['parts'],old_cleanup['rigs'][name]['motors'])
        assert max(abs(a-b) for a,b in zip(rig['pivot'],old_cleanup['rigs'][name]['pivot']))<1e-12
    native=read(out/'native_connection.json')
    assert native['edit_mode_recovered'] and native['native_animation_jobs_created']==0
    assert not list((out/'native_r1').rglob('pending.json'))
    assert 'Target is not reachable' in (out/'native_r1.txt').read_text(encoding='utf-8')
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    write(out/'diagnosis.json',dict(implementation_hash=IMPLEMENTATION_HASH,
        matched_contact_cases={k:v['comparison'] for k,v in cases.items() if v['contact_case']},
        tradeoff='Denser solves reduce fractional plant drift but increase peak root acceleration in the selected short-fade action. This is not an overall motion-quality pass.',
        rejected_experiment=dict(file='soft_fades_r1/report.json',reason='Relaxing partial rigid support improves some cases but worsens default short-fade acceleration at 60 and 120 FPS; not applied to production.'),
        native_connection=native,goal_complete=False,aaa_accepted=False))
    content=f'''# Animation MCP quality upgrade

The AI can now use `resample_animation(fps=...)` to solve contacts more densely while preserving the existing timeline. A review bug is also fixed: between-key drift is checked against the contact's declared tolerance, without the previous 0.05-stud minimum and three-times-tolerance allowance. **Consistent AAA animation across the requested fields is still unproven; the goal remains active.** The [previous root-boundary and Windows-save checkpoint](../exports/quality_upgrade/contact_root_edges/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) is preserved.

The new operation accepts a higher integer multiple of the current FPS, up to 240. It samples the acting before contact corrections, then leaves foot locks and other constraints editable on the denser grid. Captured foot anchors and measured sole offsets stay fixed. Duration, frame-count hit pauses, duplicate cues, hit effectors, gameplay travel and object clocks retain their original times in seconds. The original semantic plan is kept in `metadata.resampling_source`. This avoids shortening pauses by changing only `fps` or applying a contact fade twice to already-corrected poses. The [authoring guide](../assets/docs/motion_authoring.md) explains the operation and limits.

Matched results on the same measured R6 source, with the same captured plant:

| Solve rate | Maximum sampled full-plant drift (studs) | Peak added root acceleration (studs/s²) |
| --- | ---: | ---: |
| Source 30 FPS | 0.00728953 | 235.83 |
| Resampled 60 FPS | 0.00197478 | 300.55 |
| Resampled 120 FPS | 0.00065562 | 548.48 |

The plant declares a 0.002-stud tolerance. Resampling reduces its fractional drift, but body correction becomes sharper and retains an explicit warning. **These results do not establish an overall quality improvement in the performance.** Baked full-strength contacts remain accurate to numerical precision. The ground-fitted case still has small fractional floor intrusion; raw source poses outside support still penetrate the floor. The R15 fade also retains roughly 0.00464 studs of floor intrusion. Relaxing partial rigid contacts was tested and rejected because it worsened short-fade acceleration at 60 and 120 FPS.

Mechanical contact reports now include the count of checked fractions and `status="not_sampled"` when none reaches full strength. A zero error with no samples is not evidence of a verified plant. Explicit warning-threshold overrides remain available. Denser sampling does not invent acting detail in already-baked motion without live constraints, and fitted body poses or foot orientation capture can change; review both contact accuracy and motion continuity.

**341 tests pass** in 31.060 seconds, including five new tests for clock preservation on R6/R15, editable contacts applied once, captured anchors, strict fractional tolerance, empty sample coverage and invalid-rate/resource rejection. **10 public MCP cases pass** through edits, export and cold restoration of Plan, Program, Bake, FPS, revision and source hash. Six broad sequences preserve every original source pose and root sample: R6/R15 walking, R6 melee and lying down, R15 sitting, and a 48-second R15 boss cast with 14 markers. Those preservation checks do not certify the acting.

Current native playback is **unverified**. In Animation MCP Testing Place, Studio reported Play mode while its Client and Server execution bridges returned `Target is not reachable (createExecuteLuauBridge_loadCodeAsync, ...)`. The public start/stop control also retained `Start play hasn't finished yet`. The testing window was stopped and started once through its UI; both runtime execution bridges remained unreachable. The native verifier failed before dispatching an animation job. Studio was restored to Edit mode, and the existing R6/R15 geometry, joint classes and pivots were checked against the previous checkpoint with no preview clones remaining. Other Studio places were not edited.

A separate public CaptureService probe started successfully but ended after a viewport resize at 0.392 seconds; Roblox denied ordinary script access to its recording path. No permission was bypassed. Window screenshots still show stale/tiled pixels, so they are not used to judge animation. No new independent visual critic round occurred; the prior three-round cap remains exhausted. There is no continuous visual acceptance for this checkpoint.

Current production hash: `{IMPLEMENTATION_HASH}`. The [isolated wheel](../exports/quality_upgrade/dist/contact_interpolation/animation_mcp-0.3.0-py3-none-any.whl) verifies **79 tools and 85 packaged source/resource files**, including the new operation and packaged contact regression. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Verification used fresh server processes; already connected Animation MCP processes may retain the older catalog until restarted.

Next work is reducing the remaining body-motion/contact tradeoff and obtaining trustworthy full native playback, then evaluating convincing choreography and reactions across the requested range. The requested AAA consistency has not been established.

[Matched diagnosis](../exports/quality_upgrade/contact_interpolation/diagnosis.json), [public protocol](../exports/quality_upgrade/contact_interpolation/protocol_r1/report.json), [native limitation](../exports/quality_upgrade/contact_interpolation/native_connection.json), [package verification](../exports/quality_upgrade/contact_interpolation/package/report.json), and [checkpoint](../exports/quality_upgrade/contact_interpolation/validation.json).
'''
    report.write_text(content,encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/constraints.py','server/animation_mcp/mechanical_review.py',
        'server/animation_mcp/server.py','server/animation_mcp/motion_resampling.py',
        'assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md','scripts/test_motion_resampling.py',
        'scripts/probe_contact_soft_fades.py','scripts/verify_contact_resampling_protocol.py',
        'scripts/verify_native_contact_resampling.py','scripts/verify_wheel.py',
        'scripts/record_contact_resampling_validation.py','scripts/probe_contact_root_edges.py',
        'scripts/probe_melee_support.py','scripts/verify_sequence_objects_protocol.py','scripts/compare_native_payload.py']
    for name in names:
        dest=snapshots/name;dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        dest=snapshots/'states'/path.relative_to(out);dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write(path.read_bytes())
    files=[p for p in out.rglob('*') if p.is_file() and (p.is_relative_to(snapshots) or 'state' not in p.relative_to(out).parts)
        and p.name not in ('checkpoint_console.txt','validation.json')]
    files += [previous,Path(package['wheel'])]
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(files))]
    validation=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,previous_checkpoint=binding(previous),verified_previous_artifacts=len(old['artifacts']),
        previous_turn='progress',tests=341,new_tests=5,tools=79,packaged_files=85,public_protocol_cases=10,
        wide_preserved_sequences=6,fixes=['declared_fractional_contact_tolerance','explicit_interpolation_sample_coverage'],
        capabilities=['timing_preserving_live_contact_resampling'],native_comparison_runs=0,
        native_connection_status=native['status'],usable_continuous_visual_recordings=0,new_independent_critic_rounds=0,
        aaa_accepted=False,independent_visual_acceptance=False,goal_complete=False,
        wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(json.dumps(dict(status=validation['status'],artifacts=len(artifacts),tests=341,
        fractional_plant_error=selected['after']['plants'][0]['sampled_full_plant_error'],
        added_root_acceleration=selected['after']['motion']['peak_acceleration'],native_verified=False,aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
