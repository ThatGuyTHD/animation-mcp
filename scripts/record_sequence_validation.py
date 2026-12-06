"""Bind sequence changes to source, MCP, native, original-skin and package evidence."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/sequence_alignment'
    destination=out/'validation.json';assert not destination.exists(),'Preserve existing checkpoints'
    def read(path):return json.loads(path.read_text(encoding='utf-8'))
    def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
    protocol=read(out/'protocol_r2/report.json');native=read(out/'native_r2/report.json')
    rendered=read(out/'render_r1/report.json');package=read(out/'package/report.json')
    for record in (protocol,native,rendered):
        assert record['status']=='passed' and record['implementation_hash']==IMPLEMENTATION_HASH
    assert package['status']=='passed' and package['tool_count']==72 and package['source_files_compared']==73
    assert sha(Path(package['wheel']))==package['sha256']
    test_log=(out/'full_suite.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 132 tests',test_log) and test_log.strip().endswith('OK')
    assert sha(Path(protocol['source_asset']['path']))==protocol['source_asset']['sha256']
    for action in protocol['source_actions']:assert sha(Path(action['path']))==action['sha256']
    for row in protocol['cases']:assert row['invalid_edit_preserved'] and row['restart_restored']
    long=protocol['long_performance'];assert long['preserve']['markers']==long['matched']['markers']
    assert long['matched']['frames']==1319 and sum(m['value']=='release' for m in long['matched']['markers'])==2
    for row in native['cases']:assert not row['missing_markers']
    assert max(row['max_landmark_error'] for row in native['comparison'].values())<.000085
    sheets=read(out/'self_inspection/sheets.json');assert len(sheets['sheets'])==7
    for sheet in sheets['sheets']:assert sha(Path(sheet['path']))==sheet['sha256']
    inspection=dict(kind='primary_agent_selected_consecutive_frame_self_inspection',independent_critic_round=False,
        independent_rounds_already_used=3,aaa_accepted=False,view='three_quarter',
        matched_windows=[[0,79],[220,279],[1240,1318]],baseline_windows=[[220,279]],
        inspected_frame_instances=279,full_video_frames=1319,
        observations=['The baseline rotates the whole body abruptly during the six-frame walk/charge overlap.',
            'Heading matching removes that large turn and retains the source limb performance.',
            'The walk-to-stop join still lacks a deliberate braking step and contact fitting.',
            'The long charge uses a repeated hold and the release has weak visible force.',
            'The fixed view obscures some hand motion once the character faces along its travel direction.'],
        limitations=['Selected consecutive offline windows only; the complete video was encoded and decoded, not fully observed in real time.',
            'No new independent score, final gameplay camera, scene VFX, audio or post-crossfade support acceptance.',
            'Root facing is a measured pose reference and does not infer the intended acting direction.'])
    (out/'self_inspection/receipt.json').write_text(json.dumps(inspection,indent=2),encoding='utf-8')
    video_rows=[]
    for label,case in rendered['cases'].items():
        result=case['result'];assert result['max_world_error']<.000018 and result['source_meshes']==['Mannequin']
        frames=result['rendered_frames'];assert all(b-a==1 for a,b in zip(frames,frames[1:]))
        for video in result['render']['videos']:
            p=Path(video)
            probe=subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-count_frames',
                '-show_entries','stream=nb_read_frames,r_frame_rate,width,height,duration','-of','json',str(p)],
                capture_output=True,text=True,check=True,timeout=60)
            stream=json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames'])==len(frames) and stream['r_frame_rate']=='60/1'
            decoded=subprocess.run(['ffmpeg','-v','error','-i',str(p),'-f','null','-'],
                capture_output=True,text=True,check=True,timeout=60)
            assert not decoded.stderr.strip(),decoded.stderr
            video_rows.append(dict(label=label,path=str(p),sha256=sha(p),stream=stream,complete_decode=True,
                first_animation_frame=frames[0],last_animation_frame=frames[-1]))
    (out/'video_integrity.json').write_text(json.dumps(dict(videos=video_rows,
        scope='Frame count, sample rate, dimensions, hashes and decode integrity only; not visual acceptance'),indent=2),encoding='utf-8')
    snapshots=out/'checkpoint_snapshots';snapshots.mkdir(exist_ok=False)
    for source in (root/'docs/QUALITY_UPGRADE_REPORT.md',root/'assets/docs/motion_authoring.md'):
        (snapshots/source.name).write_bytes(source.read_bytes())
    artifacts=[out/p for p in ['full_suite.txt','targeted_tests_r1.txt','before_tests.txt','join_metrics.json',
        'protocol_r2/report.json','native_r2/report.json','native_r2/payload.json','render_r1/report.json',
        'self_inspection/sheets.json','self_inspection/receipt.json','video_integrity.json','package/report.json',
        'checkpoint_snapshots/QUALITY_UPGRADE_REPORT.md','checkpoint_snapshots/motion_authoring.md']]
    for label in ('preserve','matched'):
        artifacts.extend(out/'protocol_r2'/label/p for p in ('rig.json','plan.json','program.json','bake.json'))
    for case in rendered['cases'].values():artifacts.append(Path(case['blend']))
    artifacts.extend(Path(row['path']) for row in sheets['sheets'])
    artifacts.extend(Path(row['path']) for row in video_rows)
    for case in native['cases']:
        artifacts.extend([Path(case['receipt']),Path(case['export']['files']['anim_json']),Path(case['export']['files']['cues_json'])])
    artifacts.append(Path(package['wheel']))
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,python_tests=132,tool_count=72,packaged_source_files=73,
        package=package,public_mcp=dict(cases=len(protocol['cases']),restart_restored=True,invalid_edit_isolation=True),
        source_asset=protocol['source_asset'],long_sequence=dict(frames=1319,seconds=long['matched']['seconds'],
            source_actions=[a['action'] for a in protocol['source_actions']],repeated_hold=True,visual_accepted=False),
        join_comparison=read(out/'join_metrics.json'),native=native['comparison'],
        blender_parity={label:case['result']['max_world_error'] for label,case in rendered['cases'].items()},
        studio_cleanup=dict(studio_id='8628ee46-f98d-43dc-8f24-93ec91b58894',place_id=126793210818305,
            state='Edit',remaining_preview_clones=0,lab_owner='Animation MCP quality validation',
            verification='Studio MCP readbacks after both native previews and after returning to Edit'),
        visual=inspection,artifacts=[dict(path=str(p.relative_to(root)),sha256=sha(p),size=p.stat().st_size) for p in artifacts])
    destination.write_text(json.dumps(record,indent=2),encoding='utf-8')
    assert all(sha(root/a['path'])==a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'],implementation_hash=IMPLEMENTATION_HASH,artifacts=len(artifacts),
        tests=132,video_frames={r['label']:r['stream']['nb_read_frames'] for r in video_rows},package_hash=package['sha256'])),flush=True)


if __name__=='__main__':main()
