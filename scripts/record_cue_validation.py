"""Bind the completed cue checks to the exact implementation and package."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    root = Path(__file__).resolve().parents[1]
    output = root/'exports/quality_upgrade/cue_runtime'
    native_path = output/'native_r2/report.json'
    protocol_path = output/'protocol_r2/report.json'
    package_path = root/'exports/quality_upgrade/package/report.json'
    native = json.loads(native_path.read_text(encoding='utf-8'))
    protocol = json.loads(protocol_path.read_text(encoding='utf-8'))
    package = json.loads(package_path.read_text(encoding='utf-8'))
    for report in (native, protocol):
        assert report['status'] == 'passed'
        assert report['implementation_hash'] == IMPLEMENTATION_HASH
    assert native['core']['failed'] == 0 and native['core']['passed'] == 31
    assert len(native['tracks']) == 10 and native['fixture_removed']
    assert protocol['native_modules']['fixture_removed']
    for track in native['tracks']:
        assert track['status'] == 'passed' and track['remaining_descendants'] == 0
        assert track['player']['error_count'] == 0 and not track['player']['bound']
        assert track['player']['active_count'] == 0
        assert track['counts']['created_scopes'] == track['counts']['closed_scopes']
        assert track['restored_brightness'] == 0
    source = root/'roblox/CuePlayer.luau'
    normalized = source.read_text(encoding='utf-8')
    assert hashlib.sha256(normalized.encode()).hexdigest() == native['runtime_sha256']
    exported = Path(protocol['cue_export']['runtime_files']['cue_player_luau'])
    assert exported.read_text(encoding='utf-8') == normalized
    wheel = Path(package['wheel'])
    assert package['status'] == 'passed' and package['source_files_compared'] == 71
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == package['sha256']
    log = output/'test_output_final.txt'
    text = log.read_text(encoding='utf-8')
    match = re.search(r'Ran (\d+) tests in ([\d.]+)s\s+OK\s*$', text)
    assert match and int(match[1]) == 97
    files = [native_path, protocol_path, package_path, log, source,
             output/'native_r2/payload.json', output/'native_r2/executed.luau',
             root/'roblox/AnimMCPImporter.rbxmx', root/'docs/QUALITY_UPGRADE_REPORT.md']
    files += [Path(p) for p in protocol['cue_export']['runtime_files'].values()]
    manifest = dict(
        status='passed_for_cue_lifecycle_and_export', aaa_consistency_achieved=False,
        recorded_at=datetime.now(timezone.utc).isoformat(), implementation_hash=IMPLEMENTATION_HASH,
        python_tests=97, generic_luau_cases=28, native_luau_cases=31, native_track_scenarios=10,
        studio=dict(name='Animation MCP Testing Place', place_id=126793210818305,
                    studio_id=native['studio_id'], returned_to_edit=True),
        package=package,
        artifacts={str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        limitations=[
            'Native telemetry and diagnostic effects do not establish VFX art, gameplay camera or AAA acceptance.',
            'Seek rebuilds logical state; arbitrary particle/trail/physics/audio histories cannot be rewound automatically.',
            'Property ownership across players requires one shared CuePlayer ModuleScript.',
            'Direct forward writes to AnimationTrack.TimePosition are indistinguishable from delayed samples; use Seek.',
            'Match timeline and animation exports and preserve the private final-frame marker when publishing.',
            'The independent visual-critic cap remains exhausted; no new acceptance round was run.',
        ],
    )
    path = output/'validation.json'
    path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps({k:manifest[k] for k in ('status','implementation_hash','python_tests','native_luau_cases','native_track_scenarios')},indent=2))
    print(path)


if __name__ == '__main__':
    main()
