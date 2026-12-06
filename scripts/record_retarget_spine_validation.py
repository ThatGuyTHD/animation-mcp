"""Freeze the verified full-spine retarget correction and its evidence limits."""
from datetime import datetime, timezone
import difflib
from pathlib import Path
import zipfile

from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read, write, binding


def main():
    root=Path(__file__).resolve().parents[1]; out=root/'exports/quality_upgrade/retarget_spine'
    previous=root/'exports/quality_upgrade/contact_interpolation/validation.json'
    old=read(previous)
    for row in old['artifacts']:
        path=root/row['path']
        assert path.stat().st_size==row['size_bytes'] and binding(path)['sha256']==row['sha256'],path
    report=root/'docs/QUALITY_UPGRADE_REPORT.md'
    assert report.read_bytes()==(previous.parent/'checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md').read_bytes()
    assert not (out/'validation.json').exists()
    before=read(out/'before/report.json'); after=read(out/'after/report.json')
    protocol=read(out/'protocol_r3/report.json'); package=read(out/'package/report.json')
    skin=read(out/'skin_r1/report.json'); original=read(out/'source_skin_r1/report.json')
    assert before['implementation_hash']==old['implementation_hash']
    assert all(r['implementation_hash']==IMPLEMENTATION_HASH for r in (after,protocol,skin,original))
    assert all(r['status']=='passed' for r in (protocol,package,skin,original))
    assert len(protocol['cases'])==17 and protocol['restart_restored']
    assert sum(c['same_rig'] for c in protocol['cases'])==13
    assert all(c['invalid_map_atomic'] for c in protocol['cases'])
    longest=next(c for c in protocol['cases'] if c['label']=='r15_native_boss_cast')
    assert longest['seconds']==48 and longest['cues']==14
    assert protocol['tools']==package['tool_count']==79 and package['source_files_compared']==85
    suite=(out/'full_suite_r1.txt').read_text(encoding='utf-8')
    assert 'Ran 347 tests' in suite and suite.rstrip().endswith('OK')
    assert binding(Path(package['wheel']))['sha256']==package['sha256']
    assert skin['cases']['after']['vertex_samples']==760594
    assert skin['cases']['after']['maximum_vertex_error']==0
    assert original['cases']['after']['maximum_vertex_error']<.000013
    assert original['cases']['before']['maximum_vertex_error']>.4
    videos=read(out/'skin_r1/video_verification.json')
    assert len(videos['videos'])==2 and all(v['decoded'] and v['stream']['nb_read_frames']=='89' for v in videos['videos'])
    for folder in ('skin_r1','source_skin_r1'):
        terminal=read(out/folder/'terminal.json')
        assert terminal['status']=='complete' and terminal['exit_code']==0
        for item in terminal['artifacts']:
            path=Path(item['path']);assert path.stat().st_size==item['bytes'] and binding(path)['sha256']==item['sha256']
    asset=skin['source_asset'];assert binding(Path(asset['path']))['sha256']==asset['sha256']
    old_cases={r['label']:r for r in before['cases']}
    changed=[]
    for row in after['cases']:
        original_row=old_cases[row['label']]
        assert row['frames']==original_row['frames'] and row['fps']==original_row['fps']
        assert row['comparison']['rotation_error_deg']<1e-5 and row['comparison']['world_position_error']<1e-8
        changed.append(dict(label=row['label'],before=original_row['comparison'],after=row['comparison']))
    write(out/'diagnosis.json',dict(implementation_hash=IMPLEMENTATION_HASH,comparison=changed,
        fix='Preserve mapped world bone rotations when the complete root-to-chest chain is representable; fit the torso only for different spine mappings.',
        source_asset=asset,source_skin_comparison=original['cases'],
        limits='Reduced skeletons still approximate omitted articulation. Source fidelity does not improve the source acting, establish contacts or prove AAA quality.',
        aaa_accepted=False,goal_complete=False))
    render_root=Path(read(out/'skin_r1/terminal.json')['output_directory'])
    write(out/'author_inspection.json',dict(kind='isolated_static_frames',independent_critic_rounds=0,
        inspected=[str(render_root/'before/playback/three_quarter/frame_000028.png'),
                   str(render_root/'after/playback/three_quarter/frame_000028.png'),
                   str(render_root/'after/playback/three_quarter/frame_000072.png')],
        observations='The sourced mannequin is present. The matched roll phase visibly changes the upper-body and palm placement; the later inspected frame is upright. These stills do not verify continuous timing, physical support or artistic acceptance.',
        continuous_visual_acceptance=False,native_playback=False))
    before_video=(render_root/'before/playback/three_quarter.mp4').relative_to(root).as_posix()
    after_video=(render_root/'after/playback/three_quarter.mp4').relative_to(root).as_posix()
    editable=(render_root/'after.blend').relative_to(root).as_posix()
    table='\n'.join('| '+c['label']+' | '+f"{c['before']['rotation_error_deg']:.4f}"+' | '+
                    f"{c['after']['rotation_error_deg']:.7f}"+' |' for c in changed if c['label'] not in ('r6_classic','r15_blocky','r15_native'))
    content=f'''# Animation MCP quality upgrade

Retargeting now preserves the source spine motion whenever the destination has a complete mapping of its root-to-chest joints. Previously, the default torso fit could flatten a bend even when retargeting a performance onto the exact same skeleton. The measured R15 reproduction changed joints by up to 14.45 degrees and 0.426 studs; the sourced mannequin's roll lost up to 41.82 degrees. These errors are now reduced to numerical precision. **Consistent AAA quality across the requested animation fields remains unproven; the goal stays active.**

The AI can continue using `retarget_motion_asset` with its default settings. `metadata.retarget.torso_adaptation` explains whether the operation preserved the complete spine or fitted a different spine mapping. Explicit chest mappings and `torso_mode="bone"` remain authoritative. R6 retains its six real joints and its existing approximation of omitted spine, elbow and knee articulation. Four sourced punch/roll adaptations to R6 and measured R15 keep exactly the same serialized pose keys as the previous implementation. Different proportions and reduced articulation still require contact and deformation review.

Measured same-skeleton retargeting of complete authored clips:

| Source action | Previous maximum joint rotation error (degrees) | Current error (degrees) |
| --- | ---: | ---: |
{table}

All seven use the existing Quaternius Universal Animation Library mannequin. No character geometry was created. The source GLB hash was checked again. For the roll, all 8,546 skinned vertices were compared across all 89 frames: **760,594 vertex samples per version**. Maximum deviation from the original GLB falls from **0.413328 studs to 0.000012772 studs**. The latter equals the unretargeted source replay's import error; the corrected and unretargeted replays match exactly in Blender. This verifies fidelity to the authored source, not new acting quality or physical contact accuracy.

The complete [previous roll](../{before_video}), [corrected roll](../{after_video}) and [editable corrected scene](../{editable}) are saved. Both MP4s decode as 89 consecutive frames at 60 FPS, 512 by 512 pixels. Their encoded duration is 1.483333 seconds; the first-to-last pose interval is 1.466667 seconds. Three isolated rendered frames were inspected to confirm the actual skin and visible pose changes. **No continuous artistic acceptance or new independent visual critic round is claimed.** The prior three-round critic limit remains exhausted.

**347 tests pass** in 32.537 seconds, including six new regressions covering whole-spine fidelity on R6/R15, renamed destination joints, tilted measured rest poses, explicit mapping controls and reduced R6 fitting. Walking, melee, sitting, lying down and boss-cast studies are included. **17 public MCP cases pass** retarget, solve, export, invalid-map atomicity and exact cold restoration of Plan, Program, Bake, FPS, revision and source hash. Thirteen preserve the supplied source performance; four verify compatibility of reduced adaptations. The broad cases include a 48-second measured R15 boss cast with all 14 cues preserved.

Two protocol harness runs initially compared Python tuples with JSON arrays. Their saved failures are retained; normalized serialized comparisons pass in `protocol_r3`. No production change was needed for those harness errors.

The isolated [wheel](../exports/quality_upgrade/dist/retarget_spine/animation_mcp-0.3.0-py3-none-any.whl) verifies **79 tools and 85 packaged source/resource files**. It is {package['size_bytes']:,} bytes, SHA-256 `{package['sha256']}`. Current implementation hash: `{IMPLEMENTATION_HASH}`. Verification used fresh server processes; already connected Animation MCP processes may retain earlier code and tool descriptions until restarted.

No Studio playback was started in this checkpoint. The [last native check](../exports/quality_upgrade/contact_interpolation/native_connection.json) encountered unreachable Client/Server execution bridges and restored Animation MCP Testing Place to Edit mode. The existing [contact-resampling tradeoff](../exports/quality_upgrade/contact_interpolation/checkpoint_snapshots/docs/QUALITY_UPGRADE_REPORT.md) also remains unresolved: denser contact sampling can reduce drift while increasing body acceleration. Neither this fidelity fix nor the saved videos establish consistent AAA choreography, reactions, weight or runtime integration.

[Source comparison](../exports/quality_upgrade/retarget_spine/diagnosis.json), [public protocol](../exports/quality_upgrade/retarget_spine/protocol_r3/report.json), [original-skin check](../exports/quality_upgrade/retarget_spine/source_skin_r1/report.json), [package verification](../exports/quality_upgrade/retarget_spine/package/report.json), and [checkpoint](../exports/quality_upgrade/retarget_spine/validation.json).
'''
    report.write_text(content,encoding='utf-8')
    snapshots=out/'checkpoint_snapshots'
    names=['server/animation_mcp/retarget.py','server/animation_mcp/motion_assets.py',
           'assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md',
           'scripts/test_motion_retargeting.py','scripts/probe_retarget_spine.py',
           'scripts/verify_retarget_spine_protocol.py','scripts/verify_retarget_spine_skin.py',
           'scripts/verify_retarget_spine_source.py','scripts/record_retarget_spine_validation.py',
           'scripts/verify_wheel.py','scripts/verify_sequence_objects_protocol.py','pyproject.toml']
    for name in names:
        dest=snapshots/name;dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write((root/name).read_bytes())
    for path in list(out.rglob('state/*.json')):
        dest=snapshots/'states'/path.relative_to(out);dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as stream:stream.write(path.read_bytes())
    old_package=read(previous.parent/'package/report.json');patches=[]
    with zipfile.ZipFile(old_package['wheel']) as wheel:
        for file,member in [('server/animation_mcp/retarget.py','animation_mcp/retarget.py'),
                            ('server/animation_mcp/motion_assets.py','animation_mcp/motion_assets.py'),
                            ('assets/docs/motion_authoring.md','animation_mcp/bundled/assets/docs/motion_authoring.md')]:
            patches.extend(difflib.unified_diff(wheel.read(member).decode('utf-8').splitlines(keepends=True),
                (root/file).read_text(encoding='utf-8').splitlines(keepends=True),fromfile='a/'+file,tofile='b/'+file))
    with (out/'production.patch').open('x',encoding='utf-8') as stream:stream.write(''.join(patches))
    files=[p for p in out.rglob('*') if p.is_file() and (p.is_relative_to(snapshots) or 'state' not in p.relative_to(out).parts)
           and p.name not in ('checkpoint_console.txt','validation.json')]
    files += [previous,Path(package['wheel'])]
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size)
               for p in sorted(set(files))]
    validation=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,previous_checkpoint=binding(previous),verified_previous_artifacts=len(old['artifacts']),
        previous_turn='progress',tests=347,new_tests=6,tools=79,packaged_files=85,public_protocol_cases=17,
        preserved_source_cases=13,reduced_compatibility_cases=4,source_skin_vertex_samples=760594,
        original_skin_maximum_error=original['cases']['after']['maximum_vertex_error'],completed_blender_jobs=2,
        complete_offline_videos=2,native_comparison_runs=0,new_independent_critic_rounds=0,
        aaa_accepted=False,independent_visual_acceptance=False,goal_complete=False,
        fixes=['preserve_complete_spine_articulation_during_retargeting'],
        wheel=binding(Path(package['wheel'])),artifacts=artifacts)
    write(out/'validation.json',validation)
    print(dict(status=validation['status'],artifacts=len(artifacts),tests=347,public_cases=17,
               original_skin_error=validation['original_skin_maximum_error'],aaa_accepted=False),flush=True)


if __name__=='__main__':main()
