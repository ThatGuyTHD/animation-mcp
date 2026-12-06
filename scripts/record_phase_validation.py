"""Record phase-search evidence without promoting a regressed source candidate."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/phase_selection'
    destination=out/'validation.json';assert not destination.exists(),'Preserve existing checkpoints'
    def read(path):return json.loads(path.read_text(encoding='utf-8'))
    def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
    def write(path,value):
        assert not path.exists(),f'Preserve existing evidence: {path}'
        path.write_text(json.dumps(value,indent=2),encoding='utf-8')
    protocol=read(out/'protocol_r1/report.json');rendered=read(out/'render_r1/report.json')
    package=read(out/'package/report.json');measurements=read(out/'join_measurements.json')
    for r in (protocol,rendered):assert r['status']=='passed' and r['implementation_hash']==IMPLEMENTATION_HASH
    assert package['status']=='passed' and package['tool_count']==74 and package['source_files_compared']==75
    assert sha(Path(package['wheel']))==package['sha256']
    log=(out/'full_suite_r2.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 152 tests',log) and log.strip().endswith('OK')
    asset=protocol['source_asset'];assert sha(Path(asset['path']))==asset['sha256']
    for case in protocol['cases']:
        assert case['read_only_search'] and case['invalid_edit_preserved'] and case['restart_restored']
        receipt=read(Path(case['native_receipt']))
        assert receipt['status']=='complete' and receipt['native_ended'] and not receipt['missing_markers']
        assert receipt['source_binding']=='built_from_current_revision'
        assert len([m for m in receipt['markers'] if m['value']=='pulse'])==2
        assert not any(m['value']=='omitted' for m in receipt['markers'])
        assert protocol['native_comparison'][case['label']]['max_landmark_error']<.000095
    assert protocol['search']['pairs_evaluated']==81
    best=protocol['search']['candidates'][0];baseline=protocol['baseline_search']['candidates'][0]
    assert best['outgoing_end_frame']==88 and best['cost']<baseline['cost']
    assert best['position_rms']>baseline['position_rms'] and best['velocity_rms']<baseline['velocity_rms']
    for label,frames,samples in (('baseline',357,713),('matched',285,569)):
        row=protocol['variants'][label];fit=row['fit']
        assert row['frames']==frames and fit['samples']==samples and fit['mesh_vertices']==8546
        assert .004999<fit['minimum_clearance']<.005001
    measured_base=measurements['cases']['baseline'];measured_match=measurements['cases']['matched']
    assert measured_base['overlap']==[154,160] and measured_match['overlap']==[82,88]
    assert measured_match['max_lift']>measured_base['max_lift']
    assert measured_match['feet']['ball_r']['max_acceleration']>measured_base['feet']['ball_r']['max_acceleration']
    previous_bake=root/'exports/quality_upgrade/motion_retiming/selected_fit_r2/velocity/bake.json'
    preferred_bake=out/'protocol_r1/baseline/bake.json'
    assert read(preferred_bake)==read(previous_bake)
    selection=dict(preferred_variant='baseline',candidate_variant='matched',candidate_status='not_promoted',
        preferred_plan=str(out/'protocol_r1/baseline/plan.json'),
        candidate_plan=str(out/'protocol_r1/matched/plan.json'),
        previous_preferred_bake=str(previous_bake),baseline_bake_equals_previous=True,
        previous_bake_sha256=sha(previous_bake),current_bake_sha256=sha(preferred_bake),
        reasons=['The phase candidate lowers the source-pose comparison cost but increases right toe speed and acceleration after actual blending.',
                 'It requires more measured root lift to clear the source skin from the floor.',
                 'The inspected stop and cast do not establish an artistic improvement.'],
        aaa_accepted=False,independent_critic_round=False)
    write(out/'selection.json',selection)
    sheets=read(out/'self_inspection/sheets.json');assert sheets['frame_instances']==200 and len(sheets['sheets'])==5
    for sheet in sheets['sheets']:assert sha(Path(sheet['path']))==sheet['sha256']
    inspection=dict(kind='primary_agent_selected_consecutive_offline_frame_self_inspection',
        independent_critic_round=False,independent_rounds_already_used=3,aaa_accepted=False,
        view='three_quarter',frame_instances=200,
        baseline_windows=[[144,203]],candidate_windows=[[0,39],[72,131],[245,284]],
        candidate_full_video_frames=285,
        observations=['Both joins quickly retract the advancing foot into a standing pose without a deliberate braking step.',
                      'The source-phase candidate does not establish a visual improvement over the preserved baseline.',
                      'The cast still has weak visible body motion; its charge and release remain similar to the baseline.',
                      'The camera angle hides some hand motion, and clearances are established by measurements rather than inferred from the images.'],
        limitations=['Only the listed consecutive windows were inspected, not full real-time playback.',
                     'The comparison offsets 72 frames to align overlap endpoints; pre-join walking phases differ.',
                     'No new independent score, continuous collision, final gameplay camera, effects, audio or artistic acceptance.'])
    write(out/'self_inspection/receipt.json',inspection)
    video_rows=[]
    for label,case in rendered['cases'].items():
        result=case['result'];assert result['max_world_error']<.000017 and result['source_meshes']==['Mannequin']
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
        scope='Frame count, sample rate, dimensions, hashes and decode integrity only; not artistic acceptance'))
    snapshots=out/'checkpoint_snapshots';snapshots.mkdir(exist_ok=False)
    for source in (root/'docs/QUALITY_UPGRADE_REPORT.md',root/'assets/docs/motion_authoring.md'):
        (snapshots/source.name).write_bytes(source.read_bytes())
    artifacts=[out/name for name in ('full_suite_r2.txt','targeted_r2.txt','protocol_r1/report.json',
        'render_r1/report.json','package/report.json','join_measurements.json','selection.json',
        'self_inspection/sheets.json','self_inspection/receipt.json','video_integrity.json',
        'checkpoint_snapshots/QUALITY_UPGRADE_REPORT.md','checkpoint_snapshots/motion_authoring.md')]
    for label in ('baseline','matched'):
        artifacts.extend(out/'protocol_r1'/label/name for name in ('rig.json','plan.json','program.json','bake.json',
            'unfitted_plan.json','unfitted_program.json','unfitted_bake.json'))
    for case in protocol['cases']:
        artifacts.extend((Path(case['native_receipt']),Path(case['export']['files']['anim_json']),Path(case['export']['files']['cues_json'])))
    artifacts.extend(Path(case['blend']) for case in rendered['cases'].values())
    artifacts.extend(Path(sheet['path']) for sheet in sheets['sheets'])
    artifacts.extend(Path(row['path']) for row in video_rows)
    artifacts.extend((Path(package['wheel']),previous_bake))
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,python_tests=152,tool_count=74,packaged_source_files=75,
        package=package,public_mcp=dict(cases=2,read_only_search=True,invalid_edit_isolation=True,restart_restored=True),
        source_asset=asset,source_search=dict(best=best,baseline=baseline,pairs_evaluated=81),
        native=protocol['native_comparison'],selection=selection,post_blend_measurements=measurements,
        actual_skin_fitting={label:row['fit'] for label,row in protocol['variants'].items()},
        blender_parity={label:case['result']['max_world_error'] for label,case in rendered['cases'].items()},
        studio_cleanup=dict(studio_id='8628ee46-f98d-43dc-8f24-93ec91b58894',place_id=126793210818305,
            state='Edit',remaining_preview_clones=0,
            verification='Studio MCP Server readback counted zero preview clones after both native tests; stopping Play was followed by an Edit-state readback.'),
        visual=inspection,
        next_quality_constraint='Assess actual blended foot paths and support geometry when selecting phases; a closer source pose cannot create a missing braking step.',
        artifacts=[dict(path=str(p.relative_to(root)),sha256=sha(p),size=p.stat().st_size) for p in artifacts])
    write(destination,record)
    assert all(sha(root/a['path'])==a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'],implementation_hash=IMPLEMENTATION_HASH,tests=152,
        artifacts=len(artifacts),preferred=selection['preferred_variant'],package_hash=package['sha256'],
        video_frames={r['label']:r['stream']['nb_read_frames'] for r in video_rows})),flush=True)


if __name__=='__main__':main()
