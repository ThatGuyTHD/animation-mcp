"""Freeze full-strength contact windows and bounded adjacent transitions."""
from datetime import datetime,timezone
import difflib
from pathlib import Path
import re
import zipfile

from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read,write,binding


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/contact_windows'
    previous=root/'exports/quality_upgrade/ground_lift_smoothing/validation.json';old=read(previous)
    for item in old['artifacts']:
        p=root/item['path'];assert p.stat().st_size==item['size_bytes'] and binding(p)['sha256']==item['sha256'],p
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    assert not (out/'validation.json').exists()
    protocol=read(out/'protocol_r1/report.json');package=read(out/'package_r1/report.json');overflow=read(out/'capture_overflow.json')
    assert protocol['status']==package['status']=='passed' and protocol['implementation_hash']==IMPLEMENTATION_HASH
    assert len(protocol['cases'])==7 and protocol['restart_restored']
    assert protocol['tools']==package['tool_count']==80 and package['source_files_compared']==85
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    assert overflow['status']=='reproduced_and_fixed' and overflow['before']['error_type']=='OverflowError'
    assert overflow['capture_frame']==30 and overflow['full_strength_frames']==0
    suite=(out/'full_suite_r1.txt').read_text(encoding='utf-8');tests=re.search(r'Ran (\d+) tests in ([\d.]+)s',suite)
    assert tests and int(tests[1])==368 and suite.rstrip().endswith('OK')
    cases={c['label']:c for c in protocol['cases']}
    assert all(c['invalid_mutations_atomic'] and c['timing_cues_and_upper_body_preserved'] for c in cases.values())
    assert sum(c['full_window_and_anchor_preserved'] for c in cases.values())==6
    for label in ('r6_classic_30_second_support','r15_native_30_second_support'):
        assert cases[label]['seconds']==30 and cases[label]['frames']==901 and cases[label]['locks']==2
        for window in cases[label]['changed']['resolved_windows']:
            assert (window['full_strength_start_frame'],window['full_strength_end_frame'])==(30,870)
    assert cases['finite_long_fade']['changed']['resolved_windows'][0]['full_strength_start_frame'] is None
    # The final public run reproduces the exploratory numeric comparison using
    # the actual named-window API, with the same captured anchors and plant times.
    probe=read(out/'probe_r1/report.json');probe_cases={c['label']:c for c in probe['cases']}
    for label,fps,variant in [('r6_grounded_60',60,'outside_0.2'),('r6_grounded_120',120,'outside_0.3')]:
        measured=cases[label]['comparison'];expected=probe_cases[f'grounded_fade_{fps}']['variants']
        assert abs(measured['before']['motion']['peak_acceleration']-expected['before']['motion']['peak_acceleration'])<1e-8
        assert abs(measured['after']['motion']['peak_acceleration']-expected[variant]['motion']['peak_acceleration'])<1e-8
    comparison=cases['r6_grounded_60']['comparison'];a,b=comparison['before'],comparison['after']
    reduction=100*(1-b['motion']['peak_acceleration']/a['motion']['peak_acceleration'])
    write(out/'diagnosis.json',dict(implementation_hash=IMPLEMENTATION_HASH,
        feature='Optional fade_placement=outside makes the named beat span full-strength, with whole-frame acquisition/release in adjacent available motion.',
        default='Existing inside placement is retained. Outside fades reject insufficient room; they do not wrap a loop, grow a clip or change clocks/cues.',
        reporting='lock_feet returns transition/full-strength frame windows, resolved durations and FPS. A span with no full-strength interval reports null boundaries.',
        fixed_overflow=overflow,
        quantitative_example=dict(label='r6_grounded_60',acceleration_reduction_percent=reduction,comparison=comparison),
        discarded_hypothesis='Sequence world-object placement intentionally does not follow additional character root velocity; existing documentation/tests confirm that contract.',
        scope='Controls make it easier to preserve authored contact timing. Transition quality still requires pose, reach, floor, interpolation and playback review.',
        aaa_accepted=False,goal_complete=False))
    table=[]
    for label in ('r6_grounded_60','r6_grounded_120','r15_timing'):
        c=cases[label]['comparison'];x,y=c['before'],c['after']
        table.append(f"| {label} | {x['motion']['peak_acceleration']:.3f} → {y['motion']['peak_acceleration']:.3f} | {max(p['sampled_full_plant_error'] for p in x['plants']):.6f} → {max(p['sampled_full_plant_error'] for p in y['plants']):.6f} | {x['floor']['minimum_clearance']:.6f} → {y['floor']['minimum_clearance']:.6f} |")
    wheel=Path(package['wheel']).relative_to(root).as_posix()
    content=f'''# Animation MCP quality upgrade

The AI can now lengthen foot acquisition/release without shrinking or moving the intended **full-strength contact window**. `lock_feet` accepts `fade_placement="outside"` per span: the `from_beat` start through `to_beat` end stays at full strength, and fades use earlier/later frames. The existing default, `fade_placement="inside"`, is retained. A related finite-value overflow in anchor capture is fixed. **Consistent AAA animation across the requested fields remains unproven; the goal stays active.**

For example, at 30 FPS a contact intended from frame 25 through 50 can use `from_beat="f25"`, `to_beat="f50"`, `fade_placement="outside"`, `fade_in=0.2`, `fade_out=0.1`, alongside the rig's chosen support/orientation/root controls. Acquisition runs from frame 19 to 25 and release from 50 to 53. Changing only the fade durations keeps the full-strength interval and capture pose unchanged. Explicit anchors and measured sole offsets remain available when the environment contact must stay fixed while editing the acting.

Outside fades round outward to whole frames. Their resolved durations keep the full-strength boundaries exact, including fractional-second requests and hit pauses. They must fit inside the existing clip: insufficient room rejects atomically, without clipping a fade, wrapping a loop or adding animation time. `lock_feet` now returns `resolved_windows` containing transition bounds, full-strength bounds, actual fade durations and FPS. Existing inside fades that never reach full strength report null full-strength bounds.

In the measured 60 FPS R6 example, extending the transitions while retaining the same contact window and anchor reduces peak added root acceleration by **{reduction:.1f}%** ({a['motion']['peak_acceleration']:.3f} to {b['motion']['peak_acceleration']:.3f} studs/s²). It is an explicit authoring choice, not an automatic quality rule. The experiments also found cases where longer transitions worsened a measurement. In particular, the 60 FPS example has slightly more between-key plant drift, and small floor intrusions remain.

| Case | Peak added root acceleration (studs/s²), before → after | Sampled full-strength point error (studs), before → after | Minimum part clearance (studs), before → after |
| --- | ---: | ---: | ---: |
{chr(10).join(table)}

Negative clearance means measured intrusion. These comparisons use eight subframes per interval and keep anchor coordinates, sole offsets and full-strength sample times identical. Upper-body acting, cue order, duplicate events, hit bindings, pauses and gameplay travel are retained. Partial-contact leg/root poses can change, and reachable point constraints do not establish full sole contact, balance or artistic quality. The [R6 example remains editable](../exports/quality_upgrade/contact_windows/protocol_r1/r6_grounded_60/after/plan.json), with its [before/after measurements](../exports/quality_upgrade/contact_windows/protocol_r1/r6_grounded_60/comparison.json).

**368 tests pass** in {tests[2]} seconds, including seven new tests for equivalent inside/outside spans, stable windows/anchors across fade changes, outward quantization, invalid ranges, legacy/zero-fade behavior, pause/resampling clocks and finite long fades. The overflow reproduction loads the preserved prior wheel's anchor-capture function: a finite fade of `1e308` seconds raised `OverflowError` during baking. Capture now clamps against the span in seconds before multiplying by FPS, and the same input correctly captures the end with no full-strength frames. The public tool also computes its window report before committing an edit.

**Seven fresh public MCP cases pass** lock replacement, solve, export, invalid-input atomicity and exact cold restoration. Six preserve the same full-strength window and anchor; the seventh exercises the extreme finite fade. The cases include R6/R15 timing, fractional requests with hit pauses, and **30-second support sequences on both rigs** (901 frames and two contact controls each). Those long sequences are support/transport tests, not accepted boss choreography. The complete plans and bakes recover exactly after a fresh server start.

The final isolated [wheel](../{wheel}) verifies **80 tools and 85 packaged source/resource files**. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Current implementation hash: `{IMPLEMENTATION_HASH}`.

The [previous smoothing checkpoint](../exports/quality_upgrade/ground_lift_smoothing/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) is preserved and all {len(old['artifacts'])} of its artifacts were reverified. It records the guarded floor-lift filter, its 54-case comparison and the 88% acceleration reduction on the R6 cast. Earlier checkpoints preserve edited-performance R6/R15 retargeting, destination hit-selector fixes, source reconstruction, original-skin comparisons and long sequence work. This checkpoint does not change the floor-lift algorithm or the intentional rule that external scenery is not dragged by character velocity blending.

No character geometry, new Blender render, Studio preview or independent visual-critic round was created. Existing measured rig profiles were used. The three-round critic cap remains exhausted. Continuous visual and native runtime acceptance is still unverified; the last Studio runtime execution-bridge failure was not retried here. Contact transitions still show acceleration, between-key drift and floor tradeoffs, so this is progress toward the original goal, not AAA acceptance.

Restart Animation MCP to load the updated contact controls. Validation used fresh MCP processes; the connected server responded to a read-only session smoke test but its loaded tool descriptions do not expose the new option yet. `reload_library` reloads asset data, not Python code.

[Authoring guide](../assets/docs/motion_authoring.md), [public protocol](../exports/quality_upgrade/contact_windows/protocol_r1/report.json), [exploratory comparisons](../exports/quality_upgrade/contact_windows/probe_r1/report.json), [overflow reproduction](../exports/quality_upgrade/contact_windows/capture_overflow.json), [diagnosis](../exports/quality_upgrade/contact_windows/diagnosis.json), [package verification](../exports/quality_upgrade/contact_windows/package_r1/report.json), and [checkpoint](../exports/quality_upgrade/contact_windows/validation.json).
'''
    report.write_text(content,encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/schemas.py','server/animation_mcp/compiler.py','server/animation_mcp/server.py','server/animation_mcp/foot_contacts.py',
        'server/animation_mcp/motion_resampling.py','assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md',
        'scripts/test_contact_windows.py','scripts/probe_external_contact_fades.py','scripts/verify_contact_windows_protocol.py',
        'scripts/record_contact_windows_validation.py','scripts/verify_wheel.py','scripts/probe_contact_root_edges.py',
        'scripts/probe_melee_support.py','scripts/verify_sequence_objects_protocol.py','pyproject.toml']
    for name in names:
        dest=snapshots/name;dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write((root/name).read_bytes())
    for p in list(out.rglob('state/*.json')):
        dest=snapshots/'states'/p.relative_to(out);dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write(p.read_bytes())
    old_package=read(previous.parent/'package_r1/report.json');patch=[]
    with zipfile.ZipFile(old_package['wheel']) as baseline:
        for file,member in [(f'server/animation_mcp/{name}.py',f'animation_mcp/{name}.py') for name in ('schemas','compiler','server','foot_contacts')]+[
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
        previous_turn='progress',tests=368,new_tests=7,tools=80,packaged_files=85,public_protocol_cases=7,cold_restored_sessions=7,
        preserved_contact_window_cases=6,long_support_cases=2,long_support_seconds=30,
        r6_60fps_added_acceleration_reduction_percent=reduction,
        capabilities=['outside_foot_contact_fades','resolved_contact_window_reporting'],
        fixes=['finite_long_fade_anchor_capture_overflow'],new_blender_jobs=0,new_native_previews=0,new_independent_critic_rounds=0,
        independent_visual_acceptance=False,aaa_accepted=False,goal_complete=False,wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(dict(status=validation['status'],artifacts=len(artifacts),tests=368,public_cases=7,aaa_accepted=False),flush=True)


if __name__=='__main__':main()
