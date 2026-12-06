"""Bind shared-scene authoring evidence without changing animation acceptance."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from animation_mcp import kinematics as K
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.sessions import IMPLEMENTATION_HASH
from record_surface_support_validation import read, sha, preserve, json_bytes


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/scene_sequence'
    destination=out/'validation.json';assert not destination.exists(), 'Preserve the completed checkpoint'
    assert IMPLEMENTATION_HASH=='eaa4eb1c73c1df1c1d78a9c1e7120347564e69a7f44aae45fe4848b4b5d9bf71'
    previous_path=root/'exports/quality_upgrade/supported_rest/validation.json';previous=read(previous_path)
    assert len(previous['artifacts'])==665
    for a in previous['artifacts']:
        assert sha(root/a['path'])==a['sha256'],a['path']
    artifacts=[p for p in out.rglob('*') if p.is_file() and 'state' not in p.relative_to(out).parts
               and p.name!='validation_console.txt']+[previous_path]
    snapshots={}

    def snapshot(path,relative):
        snapshots[out/'checkpoint_snapshots'/relative]=path.read_bytes()

    package=read(out/'package/report.json');wheel=Path(package['wheel'])
    assert package['status']=='passed' and package['tool_count']==78 and package['source_files_compared']==81
    assert sha(wheel)==package['sha256']=='dc4e4c3c8a8347ff39090709cc29c84829ea0357107765715b611312ae1755f2'
    assert wheel.stat().st_size==package['size_bytes']==312183;artifacts.append(wheel)
    log=(out/'full_suite_r1.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 255 tests',log) and log.strip().endswith('OK')
    new_tests=re.findall(r'def (test_\w+)\(', (root/'scripts/test_sequence_objects.py').read_text(encoding='utf-8'))
    assert len(new_tests)==8 and all(t in log for t in new_tests)
    reproduced=read(out/'reproduction_before.json')
    assert reproduced['implementation_hash']==previous['implementation_hash']
    assert len(reproduced['objects'])==6 and reproduced['errors']['default']['type']=='ValueError'
    assert reproduced['errors']['requested_scene_mode']['type']=='TypeError'
    protocol=read(out/'protocol_r2/report.json');blender=read(out/'blender_r2/report.json')
    for r in (protocol,blender):
        assert r['status']=='passed' and r['implementation_hash']==IMPLEMENTATION_HASH
    assert protocol['tool_count']==78
    cases={c['label']:c for c in protocol['cases']}
    assert set(cases)=={'r6_classic','r15_native','supported_cast','long_performance'}
    for label,c in cases.items():
        folder=out/'protocol_r2'/label/'assembled'
        values={k:read(folder/(k+'.json')) for k in ('rig','plan','program','bake')}
        state_path=out/'protocol_r2/state'/(c['session_id']+'.json');state=read(state_path)
        assert state['implementation_hash']==IMPLEMENTATION_HASH and state['revision']==c['revision']==2
        assert c['restart_restored'] and all(state[k]==values[k] for k in ('plan','program','bake'))
        assert state['source_hash']==c['export']['source_hash']
        snapshot(state_path,label+'_state.json')
        assert values['bake']['frames']==c['frames']
        objects=values['plan']['objects']
        assert objects==values['program']['objects'] and set(objects)==set(c['objects'])
        assert values['plan']['metadata']['object_assembly']['mode']=='match'
        assert all(len(o['keys'])==c['frames'] for o in objects.values())
        assert not values['program']['constraints']
        for p in c['export']['files'].values():
            if Path(p).is_file():artifacts.append(Path(p))
        cues=read(Path(c['export']['files']['cues_json']))
        assert cues['source_hash']==state['source_hash']
        assert [(m['frame'],m['name'],m['value']) for m in cues['cues']]==[
            (m['frame'],m['name'],m['value']) for m in values['program']['markers']]
        if label in ('r6_classic','r15_native'):
            assert c['frames']==37 and c['invalid_edit_preserved'] and c['explicit_choice_preserved']
            assert len(objects)==2 and objects['held']['parent_joint'] in values['rig']['joints']
            assert ObjectTrack(objects['held']).sample(36,60)[0]==(.2,-.4,0.)
            assert list(ObjectTrack(objects['target']).sample(36,60)[0])==c['final_target']
            continue
        source=Path(c['source']['path']);assert sha(source)==c['source']['sha256']
        artifacts.extend(source.parent/(k+'.json') for k in ('rig','plan','program','bake'))
        original=read(source.parent/'bake.json');baseline=read(folder.parent/'baseline/bake.json')
        assert original==baseline and c['source_bake_exact']
        plan=read(folder.parent/'baseline/plan.json');program=read(folder.parent/'baseline/program.json')
        assert len(objects)==(6 if label=='supported_cast' else 2)
        assert c['frames']==(751 if label=='supported_cast' else 1319)
        assert c['fps']==(120 if label=='supported_cast' else 60)
        assert c['seconds']==(c['frames']-1)/c['fps']
        body=values['bake']
        metrics=dict(root_error=max(K.vdist(a,b) for a,b in zip(original['root_pos'],body['root_pos'])),
            world_error=max(K.vdist(a,b) for j in original['world_pos'] for a,b in zip(original['world_pos'][j],body['world_pos'][j])),
            rotation_error_deg=max(K.q_angle_deg(a,b) for j in original['local_quats'] for a,b in zip(original['local_quats'][j],body['local_quats'][j])))
        assert metrics==c['reconstruction'] and metrics['world_error']<1e-12 and metrics['rotation_error_deg']<1e-5
        for name,obj in objects.items():
            a=ObjectTrack(plan['objects'][name],loop=plan['loop']);b=ObjectTrack(obj)
            pairs=[(a.sample(f,c['fps']),b.sample(f,c['fps'])) for f in range(c['frames'])]
            metric=dict(position=max(K.vdist(p[0],q[0]) for p,q in pairs),rotation_deg=max(K.q_angle_deg(p[1],q[1]) for p,q in pairs))
            assert metric==c['object_errors'][name] and metric['position']<1e-8 and metric['rotation_deg']<1e-5
        source_events=[(m['frame'],m['name'],m['value']) for m in program['markers']]
        assert source_events==[(m['frame'],m['name'],m['value']) for m in values['program']['markers']]
        assert len(source_events)==10 and json.loads(json_bytes(source_events))==c['expected_cues']
        asset=c['source_asset']
        assert asset==values['rig']['mesh_source'] and sha(Path(asset['path']))==asset['sha256']=='69591853d817488edaa8fd9bf8fc1d821eaeaf789f8627b3cd23b41c4ed67997'
    first_state_paths=list((out/'protocol_r1/state').glob('*.json'));assert len(first_state_paths)==1
    first_state=read(first_state_paths[0]);assert first_state['fps']==30 and first_state['bake']['frames']==19
    assert read(out/'protocol_r1/harness_failure.json')['status']=='harness_assertion_failed'
    snapshot(first_state_paths[0],'first_helper_state.json')
    assert (out/'helper_revisions/verify_sequence_objects_protocol_r1.py').is_file()
    assert (out/'helper_revisions/verify_scene_sequence_blender_r1.py').is_file()

    job_records=[]
    def verify_job(job_id,expected_status):
        directory=root/'exports/.jobs'/job_id;job=read(directory/'job.json')
        assert job['status']==expected_status and job['exit_code']==(0 if expected_status=='complete' else 1)
        for a in job['artifacts']:
            p=Path(a['path']);assert sha(p)==a['sha256'];artifacts.append(p)
        artifacts.extend([directory/'job.json',directory/'blender.log'])
        job_records.append(dict(job_id=job_id,status=job['status'],artifact_count=len(job['artifacts'])))
        return job
    failed=verify_job('3bf51df81ba24c528984c9ccbea27b04','failed')
    assert '_iter_fcurves' in failed['error'] and 'AttributeError' in failed['error']
    assert {c['label'] for c in blender['cases']}=={'supported_cast','long_performance'}
    samples=0
    for c in blender['cases']:
        verify_job(c['job_id'],'complete');r=read(Path(c['result_file']))
        assert c['result']==r and r['status']=='passed'
        source=cases[c['label']]
        assert r['frames']==source['frames'] and r['fps']==source['fps'] and r['source_asset']==source['source_asset']
        assert Path(r['source']).resolve()==(out/'protocol_r2'/c['label']/'assembled').resolve()
        assert r['source_meshes']==['Mannequin'] and r['max_body_world_error']<.000017312 and r['max_body_rotation_error_deg']<.000496167
        assert set(r['object_errors'])==set(source['objects'])==set(r['scene_objects'])
        for row in r['object_errors'].values():
            assert row['samples']==source['frames'] and row['position']<.000004710 and row['rotation_deg']<.000052325
            samples+=row['samples']
    assert samples==7144
    reopened=read(out/'reopen_report.json');assert reopened['implementation_hash']==IMPLEMENTATION_HASH
    job=verify_job(reopened['job_id'],'complete');r=read(Path(reopened['result_file']))
    assert r==reopened['result'] and r['status']=='passed' and r['frames']==r['keys_per_curve']==1319
    assert r['fps']==60 and r['curves_per_object']==7 and set(r['objects'])=={'release_anchor','focus_target'}
    assert sha(Path(reopened['source_blend']))==reopened['source_sha256']==job['source_hash']
    assert all(p<.000004710 and q<.000052325 for p,q in r['errors'].values())
    catalog=read(out/'catalog_visibility.json')
    assert catalog['catalogOnly'] and catalog['tool_count']==71 and not catalog['has_fit_model_supports'] and not catalog['assemble_mentions_object_mode']
    for relative in ('server/animation_mcp/sequence_authoring.py','server/animation_mcp/sequence_objects.py',
                     'server/animation_mcp/object_tracks.py','assets/docs/motion_authoring.md','docs/QUALITY_UPGRADE_REPORT.md',
                     'scripts/test_sequence_objects.py','scripts/verify_sequence_objects_protocol.py','scripts/verify_scene_sequence_blender.py',
                     'scripts/verify_wheel.py','scripts/verify_joint_motion_protocol.py','scripts/record_scene_sequence_validation.py'):
        snapshot(root/relative,relative)
    for path,data in snapshots.items():
        preserve(path,data);artifacts.append(path)
    artifacts=list(dict.fromkeys(p.resolve() for p in artifacts))
    assert all(p.is_file() and p.is_relative_to(root) for p in artifacts)
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,python_tests=255,new_tests=new_tests,tool_count=78,packaged_files=81,package=package,
        public_mcp_cases=protocol['cases'],blender_integer_object_samples=samples,blender_jobs=job_records,reopened_scene=reopened,
        artifact_scope='Shared Plan/Program object curves and an editable Blender workbench example. No new scene-object runtime in Roblox character exports.',
        artistic_scope='Sources reconstructed without intended acting changes. No new visual review, video viewing, Studio playback or independent critique.',
        selected_animation_unchanged=dict(checkpoint='supported_rest',selected=previous['selection']['selected']),
        independent_critic_round=False,independent_rounds_already_used=3,aaa_accepted=False,release_accepted=False,
        prior_checkpoints=[dict(checkpoint='supported_rest',artifact_hashes_verified=665,manifest_sha256=sha(previous_path))],
        next_quality_work=['Contact-aware joins with shared objects and integration with motion transition selection.',
                           'Scene-object runtime playback and explicit spawning/visibility controls.',
                           'Natural weight transfer, broader sourced boss/combat/VFX acting and actual gameplay evaluation.'],
        catalog_visibility=catalog,artifacts=[dict(path=str(p.relative_to(root)),sha256=sha(p),size=p.stat().st_size) for p in artifacts])
    preserve(destination,json_bytes(record))
    assert read(destination)==json.loads(json_bytes(record))
    assert all(sha(root/a['path'])==a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'],tests=255,artifacts=len(artifacts),previous_artifacts_verified=665,
                         public_mcp_cases=4,blender_integer_object_samples=samples,aaa_accepted=False)),flush=True)


if __name__=='__main__':main()
