"""Preserve rejected experiments without changing the verified production build."""
from datetime import datetime,timezone
from pathlib import Path
import json
from animation_mcp.sessions import IMPLEMENTATION_HASH
from verify_sequence_objects_protocol import read,write,binding


def main():
    root=Path(__file__).resolve().parents[1]
    checkpoint=root/'exports/quality_upgrade/contact_interpolation/validation.json';data=read(checkpoint)
    assert data['implementation_hash']==IMPLEMENTATION_HASH
    for item in data['artifacts']:
        p=root/item['path'];assert p.stat().st_size==item['size_bytes'] and binding(p)['sha256']==item['sha256'],p
    experiments=[]
    for kind,rounds in [('contact_shells',range(1,4)),('contact_jerk',range(1,2))]:
        for n in rounds:
            folder=root/'exports/quality_upgrade'/kind/f'probe_r{n}'
            report=read(folder/'report.json');assert len(report['cases'])==7
            experiments.append(dict(kind=kind,round=n,report=binding(folder/'report.json'),
                cases=[dict(label=c['label'],variants={name:dict(peak_speed=v['motion']['peak_speed'],
                    peak_acceleration=v['motion']['peak_acceleration'],full_plant_drift=v['plants'][0]['sampled_full_plant_error'],
                    minimum_clearance=v['floor']['minimum_clearance'],maximum_leg_step_deg=v['floor']['maximum_leg_step_deg'])
                    for name,v in c['variants'].items()}) for c in report['cases']]))
    source=root/'exports/quality_upgrade/contact_jerk/probe_r1/source.py'
    with source.open('xb') as stream:stream.write((root/'scripts/probe_contact_jerk.py').read_bytes())
    output=root/'exports/quality_upgrade/contact_smoothing_followup'
    write(output/'decision.json',dict(status='experiments_rejected_for_production',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,production_checkpoint=binding(checkpoint),verified_checkpoint_artifacts=len(data['artifacts']),
        decision='Retain the verified solver. These alternatives do not consistently reduce root peaks, fractional drift and floor intrusion together.',
        observations=[
            'Bands centered only on full-contact distance can exclude the unchanged fade boundary, causing large spikes. The second formulation contains the existing faded support surface at every sample.',
            'The third band experiment corrects the free cap/height projection to use the original horizontal preference at an active height plane. Earlier prototype projections were not exact in that case.',
            'A narrow corrected band reduces default 60 FPS peak added acceleration only from 268.05 to 264.17 studs/s^2; at 120 FPS fractional drift and floor intrusion increase.',
            'Broader bands improve some long fades but can increase peak leg rotation steps or short-fade root acceleration.',
            'Third-difference smoothing reduces some peaks but raises others and can worsen between-key contact and floor measurements.'],
        experiments=experiments,new_independent_critic_rounds=0,aaa_accepted=False,goal_complete=False))
    paths=[]
    for kind in ('contact_shells','contact_jerk'):
        paths.extend(p for p in (root/'exports/quality_upgrade'/kind).rglob('*') if p.is_file())
        paths.extend((root/'exports/quality_upgrade').glob(kind+'_probe_r*.txt'))
    snapshots=output/'source'
    for name in ('probe_contact_shells.py','probe_contact_jerk.py','record_contact_smoothing_experiments.py'):
        target=snapshots/name;target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as stream:stream.write((root/'scripts'/name).read_bytes())
        paths.append(target)
    paths.append(output/'decision.json')
    artifacts=[dict(path=p.relative_to(root).as_posix(),sha256=binding(p)['sha256'],size_bytes=p.stat().st_size) for p in sorted(set(paths))]
    write(output/'validation.json',dict(status='verified_experiment_archive',production_checkpoint=binding(checkpoint),
        implementation_hash=IMPLEMENTATION_HASH,production_changed=False,artifacts=artifacts,aaa_accepted=False))
    print(json.dumps(dict(status='experiments_rejected_for_production',verified_checkpoint_artifacts=len(data['artifacts']),
        archived_artifacts=len(artifacts),implementation_hash=IMPLEMENTATION_HASH)),flush=True)


if __name__=='__main__':main()
