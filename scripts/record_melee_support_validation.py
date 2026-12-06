"""Freeze measured native ground support improvements and their actual scope."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH
from compare_native_payload import compare
from verify_joint_motion_protocol import unpack
from verify_sequence_objects_protocol import read, write, binding


async def main():
    root = Path(__file__).resolve().parents[1]
    out = root / 'exports/quality_upgrade/melee_support'
    native = out / 'native_r2'
    previous = root / 'exports/quality_upgrade/native_studies/validation.json'
    prior = read(previous)
    assert len(prior['artifacts']) == 368
    for row in prior['artifacts']:
        assert binding(root / row['path'])['sha256'] == row['sha256'], row['path']
    report = read(native / 'report.json')
    protocol = read(out / 'protocol_r3/report.json')
    package = read(out / 'package_r2/report.json')
    media = read(out / 'media_final/report.json')
    assert report['status'] == protocol['status'] == package['status'] == 'passed'
    assert report['implementation_hash'] == protocol['implementation_hash'] == IMPLEMENTATION_HASH
    assert len(report['cases']) == 2 and len(protocol['cases']) == 6 and protocol['restart_restored']
    assert package['tool_count'] == 78 and package['source_files_compared'] == 83
    assert binding(Path(package['wheel']))['sha256'] == package['sha256']
    suite = (out / 'full_suite_final.txt').read_text(encoding='utf-8')
    assert 'Ran 305 tests' in suite and suite.rstrip().endswith('OK')
    actual = compare(read(native / 'payload.json'), read(native / 'receipts.json'))
    for row in report['cases']:
        assert actual[row['label']] == row['comparison']
        assert row['comparison']['max_joint_error'] < .003 and row['comparison']['max_landmark_error'] < .003
        assert row['status'] == 'passed' and not row['missing_markers']
        assert row['capture']['full_decode_passed']
        assert binding(Path(row['capture']['path']))['sha256'] == row['capture']['sha256']
        receipt = read(native / row['label'] / 'receipt.json')
        assert receipt['native_ended'] and receipt['revision'] == row['revision']
        assert receipt['source_hash'] == row['source_hash'] and receipt['job_id'] == row['preview']['job_id']

    # Restore the two actual recorded performances through a cold public server.
    params = StdioServerParameters(command=sys.executable, args=['-m', 'animation_mcp.server'], cwd=str(root),
        env={**os.environ, 'ANIMMCP_STATE_DIR': str(native / 'state'), 'ANIMMCP_EXPORT_DIR': str(native / 'exports')})
    restored = []
    async with stdio_client(params) as (recv, send):
        async with ClientSession(recv, send, read_timeout_seconds=timedelta(seconds=120)) as client:
            await client.initialize()
            for row in report['cases']:
                sid = row['session_id']
                before = read(native / 'state' / (sid + '.json'))
                unpack(await client.call_tool('get_plan', dict(session_id=sid)))
                unpack(await client.call_tool('solve_animation', dict(session_id=sid)))
                after = read(native / 'state' / (sid + '.json'))
                assert after['implementation_hash'] == IMPLEMENTATION_HASH
                for key in ('revision', 'source_hash', 'plan', 'program', 'bake', 'rigs'):
                    assert before[key] == after[key], (sid, key)
                restored.append(dict(label=row['label'], session_id=sid, revision=row['revision'], source_hash=row['source_hash']))
                unpack(await client.call_tool('release_session_engine', dict(session_id=sid)))
    write(out / 'restart.json', dict(status='passed', implementation_hash=IMPLEMENTATION_HASH, cases=restored))

    baseline = root / 'exports/quality_upgrade/native_studies/protocol_r6'
    old = read(baseline / 'R6_melee/bake.json')
    new = read(native / 'R6_melee/bake.json')
    old_program = read(baseline / 'R6_melee/program.json')
    new_program = read(native / 'R6_melee/program.json')
    assert read(baseline / 'R6_melee/rig.json') == read(native / 'R6_melee/rig.json')
    assert old['frames'] == new['frames'] == 244 and old['fps'] == new['fps'] == 60
    rotation = max(K.q_angle_deg(a, b) for j in old['joints'] for a, b in zip(old['local_quats'][j], new['local_quats'][j]))
    horizontal = max(abs(a[i] - b[i]) for a, b in zip(old['root_pos'], new['root_pos']) for i in (0, 2))
    assert rotation < .00001 and horizontal < 1e-12
    assert old_program['markers'] == new_program['markers']
    assert old_program['gameplay_root'] == new_program['gameplay_root']
    composed_source = read(native / 'R6_melee/plan.json')['metadata']['composition'][0]['plan']
    fitting = composed_source['metadata']['surface_ground_fit']
    original = composed_source['metadata']['surface_fit_source']
    assert fitting['mode'] == 'support'
    assert fitting['before']['subsamples'] == 4 and original['beats'][0]['id'] == 'guard'
    before_metrics = read(out / 'baseline_subframes.json')
    after_metrics = read(out / 'selected_subframes.json')
    assert before_metrics['minimum_clearance'] < -.04 and after_metrics['minimum_clearance'] > .0019
    assert before_metrics['maximum_lowest_foot_clearance'] > .07
    assert after_metrics['maximum_lowest_foot_clearance'] < .012
    old_native = read(baseline / 'report.json')['cases']
    lift_native = read(out / 'native_r1/report.json')['cases']
    selected_native = report['cases']
    stages = []
    for label, rows in [('baseline', old_native), ('lift_only_rejected_for_hover', lift_native), ('support_selected', selected_native)]:
        row = next(r for r in rows if r['label'] == 'R6_melee')
        stages.append(dict(label=label, floor=row['native_floor'], maximum_curve_error=row['comparison']['max_landmark_error']))
    assert stages[-1]['floor']['minimum_foot_clearance'] > 0
    assert stages[-1]['floor']['maximum_lowest_foot_clearance'] < .011
    rejected = {name: read(out / name / 'report.json') for name in ('probe_r1', 'probe_r2')}
    diagnosis = dict(status='verified_improvement', implementation_hash=IMPLEMENTATION_HASH,
        unchanged=dict(rig_geometry=True, frames=244, fps=60, maximum_local_rotation_change_deg=rotation,
            maximum_horizontal_root_change=horizontal, cues=True, gameplay_root=True, original_named_poses_retained=True),
        changed=dict(maximum_root_lift=fitting['max_lift'], maximum_root_lowering=fitting['max_lowering'],
            before_root_step=before_metrics['maximum_root_step'], after_root_step=after_metrics['maximum_root_step']),
        native_stages=stages, eighth_frame_sampling=dict(before={k: v for k, v in before_metrics.items() if k != 'samples'},
            after={k: v for k, v in after_metrics.items() if k != 'samples'}),
        rejected_probes=rejected,
        limitations=['Independent native captures use different Heartbeat sample times; their extrema are not at identical instants.',
            'Native clearance follows measured foot bottom corners; all-part solver checks use oriented bounds, not MeshPart surfaces.',
            'The support mode keeps the lowest measured part near the floor. It does not fix horizontal sliding or infer mass balance.',
            'The largest root step increases from about 0.02921 to 0.04588 studs per frame. Rotations and the horizontal path are unchanged.',
            'Fixed-foot probes caused large root corrections or infeasible rigid-leg contact; they were not selected.',
            'Lift-only fitting cleared penetration but increased hover; explicit signed support was selected for this grounded melee draft.'])
    write(out / 'diagnosis.json', diagnosis)
    write(out / 'author_inspection.json', dict(implementation_hash=IMPLEMENTATION_HASH,
        viewed_sheets=[row['sheet']['path'] for row in media['cases']], sampled_frames=8,
        comments=['Both final Client sheets show the existing R6/R15 rigs in guard, across-body arm and recovery poses.',
            'No obvious geometry pop appears in these sampled poses. Thin floor clearances are resolved by measured native corners, not sheet pixels.',
            'Four recording timestamps per case cannot establish continuous motion, impact timing, weight transfer or foot sliding.',
            'These are recording timestamps, not synchronized AnimationTrack times. Complete recordings decoded successfully.',
            'VFX cues were delivered; visible effects, an opponent and gameplay hit resolution were not attached to these studies.'],
        continuous_playback_visually_reviewed=False, aaa_accepted=False, independent_visual_acceptance=False,
        new_independent_rounds=0, previous_independent_rounds_exhausted=3))
    cleanup = read(out / 'cleanup.json')
    assert cleanup['mode'] == 'Edit' and cleanup['runtime_preview_clones_remaining'] == 0
    assert cleanup['server_preview_clones_before_stopping_play'] == 0
    previous_cleanup = read(previous.parent / 'cleanup.json')
    assert cleanup['joint_classes'] == previous_cleanup['joint_classes']
    for rig in ('R6', 'R15'):
        assert cleanup['rigs'][rig]['parts'] == previous_cleanup['rigs'][rig]['parts']
        assert max(abs(a-b) for a,b in zip(cleanup['rigs'][rig]['pivot'], previous_cleanup['rigs'][rig]['pivot'])) < 1e-12

    main_report = root / 'docs/QUALITY_UPGRADE_REPORT.md'
    assert main_report.read_bytes() == (previous.parent / 'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    table = '\n'.join(f"| {r['label']} | {r['floor']['minimum_foot_clearance']:.8f} | {r['floor']['maximum_lowest_foot_clearance']:.8f} |" for r in stages)
    main_report.write_text(f'''# Animation MCP quality upgrade

The existing R6 support, editable motion, contact, sequence and VFX workflows now include measured native ground fitting. **Consistent AAA animation across the requested fields is not achieved; the goal remains active.** This checkpoint removes the sampled R6 melee floor intrusion and reduces the largest sampled gap beneath its lowest foot from about 0.0680 to 0.00972 studs during actual native playback. The [previous native fixes](../exports/quality_upgrade/native_studies/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) and earlier downloaded source-animation work are preserved.

`fit_model_ground` now handles measured native part bounds as well as imported skin vertices. It checks oriented part bounds using interpolated local rotations at frames and subframes, applies a vertical root correction, then solves and measures again before committing. Invalid, missing or reordered measurements leave the original plan intact. The output identifies which geometry was measured. No character geometry is created.

The default `mode='lift'` only raises intruding poses using a conservative smoothing envelope. Explicit native-only `mode='support'` also lowers hovering poses when continuous floor contact is intended. It follows measured contact height without the smoothing envelope, preserves rotations and horizontal travel, and does not infer fixed feet, grips or body balance. It should not be applied to an airborne interval. Imported skins continue to use explicit support regions through `fit_model_supports` for that purpose. See the [authoring guide](../assets/docs/motion_authoring.md).

The public R6 melee study applies support mode at 0.002-stud nominal clearance and four samples per frame. It retains the original named poses in `metadata.surface_fit_source`; a composed sequence retains that source in its composition. Edit the source and refit after changing contact poses. The result is a solved pose sequence rather than a live link to those controls. The recorded three-repeat take keeps every original local rotation, horizontal root sample, gameplay root sample and cue exactly. Only vertical root placement changes. Its largest adjacent root step increases from 0.02921 to 0.04588 studs at 60 FPS, so weight and vertical body motion still require visual assessment.

| Actual native R6 playback stage | Lowest sampled foot clearance (studs) | Largest gap below lowest foot (studs) |
| --- | ---: | ---: |
{table}

These independent recordings have different Heartbeat sample times. The initial lift-only candidate cleared penetration but increased hover, so it was not selected for the grounded default. Fixed-foot alternatives produced large root corrections or infeasible rigid-leg contact and were also rejected. The selected take has 77 native in-clip samples; its maximum landmark/curve error is 0.00018810 studs. The unchanged R15 comparison is within 0.00039419 studs. Both pass the existing 0.003-stud curve threshold and deliver all cues through native completion.

An independent solver check at eighth-frame spacing measures the selected R6's minimum all-part clearance as 0.00199843 studs and largest lowest-foot gap as 0.01080498 studs. This is sampled oriented-bound evidence, not a continuous collision guarantee or measurement of actual MeshPart surfaces. Horizontal foot sliding and support mechanics remain unresolved.

Current production hash: `{IMPLEMENTATION_HASH}`. **305 tests pass**, including eight new native ground/support tests. Six fresh public MCP cases cover R6/R15 melee, lying and boss casting, with rejected-edit preservation, exact cue/gameplay retention and cold saved-session restoration. These varied starting studies exercise the API; they do not establish artistic quality in those fields. The two recorded native sessions also restore without changing their plan, program, bake, revision or source binding.

Testing used the existing rigs in **Animation MCP Testing Place**, place ID `126793210818305`. Preview clones were removed and Studio was returned to Edit mode. The original R6/R15 part counts, joint types and placement remain intact. Two complete 60-FPS Client-window recordings decoded successfully; the author inspected four sampled poses from each. Continuous visual acceptance, impact timing, weight, gameplay interactions and VFX appearance remain unverified. No new independent critic round occurred; the three-round cap remains exhausted.

The [updated wheel](../exports/quality_upgrade/dist/melee_support_r2/animation_mcp-0.3.0-py3-none-any.whl) contains 78 public tools and 83 verified source/resource files. The isolated wheel runs the native fitting checks and contains the matching Studio plugin. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Live checks use a fresh server from this checkout; an existing long-running app connection may retain an older tool catalog.

[R6 native recording](../exports/quality_upgrade/melee_support/native_r2/R6_melee/native.mp4), [R15 native recording](../exports/quality_upgrade/melee_support/native_r2/R15_melee/native.mp4), [native results](../exports/quality_upgrade/melee_support/native_r2/report.json), [public protocol](../exports/quality_upgrade/melee_support/protocol_r3/report.json), [before/after diagnosis](../exports/quality_upgrade/melee_support/diagnosis.json), [author inspection scope](../exports/quality_upgrade/melee_support/author_inspection.json), [package check](../exports/quality_upgrade/melee_support/package_r2/report.json), and [verified checkpoint](../exports/quality_upgrade/melee_support/validation.json).

The next quality work should address support correction continuity and horizontal foot planting without freezing rigid-leg acting, followed by longer choreography and visible gameplay/VFX integration. Mechanical test passes remain distinct from AAA visual acceptance.
''', encoding='utf-8')

    snapshots = out / 'checkpoint_snapshots'
    names = ['server/animation_mcp/geometry.py', 'server/animation_mcp/surface_ground.py', 'server/animation_mcp/motion_studies.py',
        'scripts/test_native_ground_fit.py', 'scripts/probe_melee_support.py', 'scripts/verify_native_ground_protocol.py',
        'scripts/verify_native_study_playback.py', 'scripts/inspect_native_studies_media.py', 'scripts/verify_wheel.py',
        'scripts/record_melee_support_validation.py', 'scripts/compare_native_payload.py', 'scripts/verify_joint_motion_protocol.py',
        'scripts/verify_sequence_objects_protocol.py', 'assets/docs/motion_authoring.md', 'docs/QUALITY_UPGRADE_REPORT.md']
    for name in names:
        target = snapshots / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write((root / name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        target = snapshots / 'states' / path.relative_to(out)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(path.read_bytes())
    files = [p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
        and p.name not in ('checkpoint_console.txt', 'validation.json')]
    files += list((snapshots / 'states').rglob('*.json'))
    files += [previous, Path(package['wheel']), Path(read(out / 'package/report.json')['wheel'])]
    artifacts = [dict(path=p.relative_to(root).as_posix(), sha256=binding(p)['sha256'], size_bytes=p.stat().st_size)
        for p in sorted(set(files))]
    validation = dict(status='verified_technical_checkpoint', created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH, previous_checkpoint=binding(previous), verified_previous_artifacts=368,
        tests=305, new_core_tests=8, tools=78, packaged_files=83,
        fixes=['native_oriented_part_ground_fitting', 'explicit_signed_floor_support', 'r6_melee_grounded_default', 'remeasurement_validation'],
        public_protocol_cases=6, native_cases=2, native_client_recordings=2, sampled_client_frames=8,
        new_independent_critic_rounds=0, aaa_accepted=False, independent_visual_acceptance=False, goal_complete=False,
        wheel=binding(Path(package['wheel'])), artifacts=artifacts)
    write(out / 'validation.json', validation)
    print(json.dumps(dict(status=validation['status'], artifacts=len(artifacts), implementation_hash=IMPLEMENTATION_HASH,
        tests=305, aaa_accepted=False)), flush=True)


if __name__ == '__main__':
    asyncio.run(main())
