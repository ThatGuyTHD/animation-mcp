"""Freeze verified blend-measurement evidence and the explicitly inspected selection."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/blended_transitions'
    destination=out/'validation.json';assert not destination.exists(),'Preserve existing checkpoints'
    def read(path):return json.loads(path.read_text(encoding='utf-8'))
    def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
    def write(path,value):
        assert not path.exists(),f'Preserve existing evidence: {path}'
        path.write_text(json.dumps(value,indent=2),encoding='utf-8')
    protocol=read(out/'protocol_r1/report.json');rendered=read(out/'render_r1/report.json')
    package=read(out/'package/report.json');selection=read(out/'selection.json')
    sheets=read(out/'self_inspection_r2/sheets.json');inspection=read(out/'self_inspection_r2/receipt.json')
    for row in (protocol,rendered):assert row['status']=='passed' and row['implementation_hash']==IMPLEMENTATION_HASH
    assert package['status']=='passed' and package['tool_count']==76 and package['source_files_compared']==76
    assert sha(Path(package['wheel']))==package['sha256']
    log=(out/'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 162 tests',log) and log.strip().endswith('OK')
    asset=protocol['source_asset'];assert sha(Path(asset['path']))==asset['sha256']
    for case in protocol['cases']:
        assert case['read_only_checks'] and case['invalid_edit_preserved'] and case['restart_restored']
        assert case['evaluation']['evaluated_count']==2 and not case['evaluation']['all_evaluated']
        receipt=read(Path(case['native_receipt']))
        assert receipt['status']=='complete' and receipt['native_ended'] and not receipt['missing_markers']
        assert receipt['source_binding']=='built_from_current_revision'
        assert len([m for m in receipt['markers'] if m['value']=='pulse'])==2
        assert protocol['native_comparison'][case['label']]['max_landmark_error']<.003
    assert protocol['evaluation']['all_evaluated'] and protocol['evaluation']['evaluated_count']==3
    for label,frames in (('baseline',357),('medium',351),('long',345)):
        variant=protocol['variants'][label];fit=variant['fit']
        assert variant['frames']==frames and fit['samples']==frames*2-1 and fit['mesh_vertices']==8546
        assert .004999<fit['minimum_clearance']<.005001
    previous=root/'exports/quality_upgrade/phase_selection/protocol_r1/baseline/bake.json'
    assert read(previous)==read(out/'protocol_r1/baseline/bake.json')
    assert selection['preferred_variant'] in protocol['variants'] and not selection['aaa_accepted']
    assert not inspection['independent_critic_round'] and not inspection['aaa_accepted']
    assert inspection['frame_instances']==sheets['frame_instances']
    for sheet in sheets['sheets']:assert sha(Path(sheet['path']))==sheet['sha256']
    # The first six sheets were inspected from the initial assembly. The expanded
    # packet contains byte-identical copies plus the selected candidate's tail.
    first=read(out/'self_inspection/sheets.json')
    assert [s['sha256'] for s in first['sheets']]==[s['sha256'] for s in sheets['sheets'][:6]]
    video_rows=[]
    for label,case in rendered['cases'].items():
        result=case['result'];assert result['max_world_error']<.0001 and result['source_meshes']==['Mannequin']
        frames=result['rendered_frames'];assert all(b-a==1 for a,b in zip(frames,frames[1:]))
        for video in result['render']['videos']:
            path=Path(video)
            probe=subprocess.run(['ffprobe','-v','error','-select_streams','v:0','-count_frames',
                '-show_entries','stream=nb_read_frames,r_frame_rate,width,height,duration','-of','json',str(path)],
                capture_output=True,text=True,check=True,timeout=60)
            stream=json.loads(probe.stdout)['streams'][0]
            assert int(stream['nb_read_frames'])==len(frames) and stream['r_frame_rate']=='60/1'
            decoded=subprocess.run(['ffmpeg','-v','error','-i',str(path),'-f','null','-'],
                capture_output=True,text=True,check=True,timeout=60)
            assert not decoded.stderr.strip(),decoded.stderr
            video_rows.append(dict(label=label,path=str(path),sha256=sha(path),stream=stream,complete_decode=True,
                first_animation_frame=frames[0],last_animation_frame=frames[-1]))
    write(out/'video_integrity.json',dict(videos=video_rows,
        scope='Frame count, frame rate, dimensions, hashes and decode integrity only; not visual acceptance'))
    snapshots=out/'checkpoint_snapshots';snapshots.mkdir(exist_ok=False)
    for source in (root/'docs/QUALITY_UPGRADE_REPORT.md',root/'assets/docs/motion_authoring.md'):
        (snapshots/source.name).write_bytes(source.read_bytes())
    artifacts=[out/name for name in ('full_suite_r1.txt','targeted_r1.txt','protocol_r1/report.json',
        'render_r1/report.json','package/report.json','source_probe.json','selection.json',
        'self_inspection/sheets.json','self_inspection_r2/sheets.json','self_inspection_r2/receipt.json','video_integrity.json',
        'checkpoint_snapshots/QUALITY_UPGRADE_REPORT.md','checkpoint_snapshots/motion_authoring.md')]
    for label in protocol['variants']:
        artifacts.extend(out/'protocol_r1'/label/name for name in ('rig.json','plan.json','program.json','bake.json',
            'unfitted_plan.json','unfitted_program.json','unfitted_bake.json'))
    for case in protocol['cases']:
        artifacts.extend((Path(case['native_receipt']),Path(case['export']['files']['anim_json']),Path(case['export']['files']['cues_json'])))
    artifacts.extend(Path(case['blend']) for case in rendered['cases'].values())
    artifacts.extend(Path(sheet['path']) for sheet in sheets['sheets'])
    artifacts.extend(Path(row['path']) for row in video_rows)
    artifacts.extend((Path(package['wheel']),previous))
    artifacts.extend(root/'scripts'/name for name in ('verify_blended_transitions_protocol.py','test_motion_metrics.py',
        'render_sequence_alignment.py','assemble_blend_inspection.py','record_blended_validation.py'))
    prior=[]
    for name in ('phase_selection','motion_retiming','sequence_alignment'):
        old=read(root/'exports/quality_upgrade'/name/'validation.json')
        assert all(sha(root/a['path'])==a['sha256'] for a in old['artifacts']),name
        prior.append(dict(checkpoint=name,artifact_hashes_verified=len(old['artifacts'])))
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,python_tests=162,tool_count=76,packaged_source_files=76,
        package=package,public_mcp=dict(cases=2,read_only_metrics=True,partial_invalid_rows=True,restart_restored=True),
        source_asset=asset,native=protocol['native_comparison'],selection=selection,
        evaluations=protocol['evaluation'],after_fitting={label:dict(fit=r['fit'],metrics=r['fitted_metrics']) for label,r in protocol['variants'].items()},
        blender_parity={label:c['result']['max_world_error'] for label,c in rendered['cases'].items()},
        studio_cleanup=dict(studio_id='8628ee46-f98d-43dc-8f24-93ec91b58894',place_id=126793210818305,
            state='Edit',remaining_preview_clones=0,
            verification='Studio MCP Server readback counted zero preview clones after both native tests; stopping Play was followed by an Edit-state readback.'),
        visual=inspection,prior_checkpoints=prior,
        next_quality_constraint='Use explicit support and authored stopping/body-action context; lower sampled point acceleration alone does not establish convincing weight transfer or action quality.',
        artifacts=[dict(path=str(p.relative_to(root)),sha256=sha(p),size=p.stat().st_size) for p in artifacts])
    write(destination,record)
    assert all(sha(root/a['path'])==a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'],implementation_hash=IMPLEMENTATION_HASH,tests=162,
        artifacts=len(artifacts),preferred=selection['preferred_variant'],package_hash=package['sha256'],
        videos=len(video_rows),prior_checkpoints=prior)),flush=True)


if __name__=='__main__':main()
