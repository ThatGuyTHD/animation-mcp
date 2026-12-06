"""Bind source, tests, public workflow, skin evidence and inspected combat poses."""
from datetime import datetime,timezone
import json
from pathlib import Path

from animation_mcp.sessions import IMPLEMENTATION_HASH,digest
from record_surface_support_validation import read,sha,preserve,json_bytes


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/combat_phrase'
    target=out/'validation.json';assert not target.exists()
    assert IMPLEMENTATION_HASH=='b75a4c14f6a799c9724edbdbfe3d7373be3d6194179ecaaa55f94baafe147ef2'
    previous_path=root/'exports/quality_upgrade/path_offsets/validation.json';previous=read(previous_path)
    assert len(previous['artifacts'])==508
    for row in previous['artifacts']:assert sha(root/row['path'])==row['sha256'],row['path']
    before=read(out/'sources/reproduction_before.json');assert before['previous_turn']=='progress'
    assert before['previous_checkpoint']['sha256']==sha(previous_path)
    artifacts=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
        and p.name!='validation_console.txt']+[previous_path,root/'exports/quality_upgrade/combat_sources_console.txt']
    jobs=[]
    def add_job(identifier,role):
        folder=root/'exports/.jobs'/identifier;job=read(folder/'job.json')
        assert job['status']=='complete' and job['exit_code']==0
        assert job['code_hash']==digest((folder/'author.py').read_text(encoding='utf-8'))
        for row in job['artifacts']:
            path=Path(row['path']);assert sha(path)==row['sha256'];artifacts.append(path)
        artifacts.extend([folder/'job.json',folder/'blender.log']);jobs.append(dict(job_id=identifier,role=role))
        return read(folder/'result.json')
    source=read(out/'sources/report.json');assert source['status']=='imported' and len(source['cases'])==4
    asset=source['source_asset'];assert sha(Path(asset['path']))==asset['sha256']=='69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    for row in source['cases']:
        imported=add_job(row['job_id'],'source_'+row['action'])
        assert imported==read(out/'sources'/row['action']/'motion.json') and imported['rig']['mesh_source']==asset
    baseline=read(out/'baseline/report.json');planar=read(out/'planar/report.json')
    assert abs(baseline['final_guard_height_error']-.21108580008678518)<1e-12 and planar['final_guard_height_error']==0
    assert baseline['frames']==planar['frames']==961 and baseline['cue_count']==planar['cue_count']==18
    assert planar['phase_count']==12 and planar['implementation_hash']==IMPLEMENTATION_HASH
    raw=read(out/'baseline/bake.json');aligned=read(out/'planar/bake.json')
    assert raw['local_quats']==aligned['local_quats']
    assert all(a[0]==b[0] and a[2]==b[2] for a,b in zip(raw['root_pos'],aligned['root_pos']))
    suite=(out/'full_suite.txt').read_text(encoding='utf-8');assert 'Ran 283 tests' in suite and suite.strip().endswith('OK')
    package=read(out/'package/report.json');assert package['status']=='passed'
    assert package['tool_count']==78 and package['source_files_compared']==83
    wheel=Path(package['wheel']);assert sha(wheel)==package['sha256'] and wheel.stat().st_size==package['size_bytes'];artifacts.append(wheel)
    protocol=read(out/'protocol_r2/report.json');assert protocol['status']=='passed' and protocol['implementation_hash']==IMPLEMENTATION_HASH
    assert protocol['tool_count']==78 and len(protocol['cases'])==3
    for case in protocol['cases']:
        label=case['label'];state=read(out/'protocol_r2/state'/(case['session_id']+'.json'))
        assert state['revision']==case['revision'] and case['restart_restored']
        assert state['implementation_hash']==IMPLEMENTATION_HASH
        for key in ('plan','program','bake'):assert state[key]==read(out/'protocol_r2'/label/'selected'/(key+'.json'))
        assert state['bake']['frames']==case['frames'] and state['bake']['fps']==case['fps']
        exported=case['export'];assert exported['source_hash']==state['source_hash']
        for value in exported['files'].values():
            p=Path(value)
            if p.is_file():artifacts.append(p)
        cues=read(Path(exported['files']['cues_json']))
        assert [(c['frame'],c['name'],c['value']) for c in cues['cues']]==[(c['frame'],c['name'],c['value']) for c in state['program']['markers']]
        if label!='combat':
            assert case['invalid_preserved'] and state['bake']['root_pos'][-1][1]==0 and len(cues['cues'])==2
            continue
        assert case['source_assembly_exact'] and case['maximum_fitting_rotation_error_deg']<.00001
        assert case['fit']['samples']==1921 and case['fit']['minimum_clearance']>=.0049
        assert state['bake']==read(out/'protocol_r1/combat/selected/bake.json')
        assert state['program']==read(out/'protocol_r1/combat/selected/program.json')
        assert state['plan']==read(out/'protocol_r1/combat/selected/plan.json')
        assert state['plan']['metadata']['surface_fit_source']==read(out/'planar/plan.json')
        assert state['program']['markers']==read(out/'planar/program.json')['markers'] and len(cues['cues'])==18
    media=read(out/'media/report.json');assert media['status']=='verified_media'
    for label in ('baseline','fitted'):
        report=read(out/('render_'+label)/'report.json');actual=add_job(report['job_id'],'render_'+label)
        assert report['implementation_hash']==IMPLEMENTATION_HASH
        assert {k:v for k,v in actual.items() if k!='ground'}==report['result']
        assert actual['source_asset']==asset and actual['source_meshes']==['Mannequin']
        assert actual['repeat_exact'] and actual['max_world_error']<.000022 and actual['max_rotation_error_deg']<.0003
        assert actual['preview_world_error']<.000022 and actual['video_frames']==481 and actual['source_frames']==961
        assert len(actual['ground']['samples'])==1921
        if label=='fitted':assert actual['minimum_skin_clearance']>=.0049
        for view,video in media['cases'][label]['videos'].items():
            assert video['full_decode_passed'] and sha(Path(video['file']['path']))==video['file']['sha256']
            assert video['file']['path'] in actual['render']['videos']
            assert video['probe']['nb_read_frames']=='481' and video['probe']['avg_frame_rate']=='60/1'
            artifacts.extend(Path(actual['render']['views'][view][f]) for f in media['frames'])
    author=read(out/'author_inspection.json');assert author['implementation_hash']==IMPLEMENTATION_HASH
    assert author['new_independent_rounds']==0
    assert not any(author[key] for key in ('aaa_accepted','continuous_playback_visually_reviewed','native_runtime_acceptance','independent_visual_acceptance'))
    assert set(author['viewed_sheets'])=={str(Path(r['file']['path']).relative_to(out)).replace('\\','/') for r in media['sheets']}
    artifacts.extend(root/path for path in author['additional_viewed_images'])
    snapshots={}
    for label in ('protocol_r1','protocol_r2'):
        for path in (out/label/'state').glob('*.json'):snapshots[out/'checkpoint_snapshots'/label/path.name]=path.read_bytes()
    for relative in ('server/animation_mcp/sequence_authoring.py','assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md',
        'scripts/import_combat_sources.py','scripts/build_combat_phrase.py','scripts/test_planar_alignment.py','scripts/verify_combat_phrase_protocol.py',
        'scripts/render_combat_phrase.py','scripts/inspect_combat_phrase_media.py','scripts/write_combat_phrase_report.py',
        'scripts/record_combat_phrase_validation.py','scripts/verify_wheel.py','scripts/render_aim_workflows.py',
        'scripts/verify_sequence_objects_protocol.py','scripts/verify_joint_motion_protocol.py'):
        snapshots[out/'checkpoint_snapshots'/relative]=(root/relative).read_bytes()
    for path,data in snapshots.items():preserve(path,data);artifacts.append(path)
    bound=[dict(path=p.relative_to(root).as_posix(),sha256=sha(p),size_bytes=p.stat().st_size) for p in sorted(set(p.resolve() for p in artifacts))]
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),implementation_hash=IMPLEMENTATION_HASH,
        previous_checkpoint=dict(path=previous_path.relative_to(root).as_posix(),sha256=sha(previous_path),verified_artifacts=508),
        tests=283,new_tests=6,tools=78,packaged_files=83,wheel=dict(path=wheel.relative_to(root).as_posix(),sha256=sha(wheel),size_bytes=wheel.stat().st_size),
        source_asset=asset,jobs=jobs,seconds=8,phases=12,cues=18,source_guard_height_error_before=baseline['final_guard_height_error'],
        source_guard_height_error_after=0,sampled_skin_clearance=protocol['cases'][-1]['fit']['minimum_clearance'],
        selected_variant='planar_combat_with_measured_skin_floor_fit',previous_cast_and_rest_preserved=True,
        new_independent_critic_rounds=0,aaa_accepted=False,independent_visual_acceptance=False,native_runtime_acceptance=False,
        continuous_visual_playback_acceptance=False,goal_complete=False,artifacts=bound)
    preserve(target,json_bytes(record));print(json.dumps(dict(status=record['status'],artifacts=len(bound),tests=283,aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
