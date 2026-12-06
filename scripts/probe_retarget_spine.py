"""Compare same-skeleton retargeting against the measured source performance."""
import argparse
from pathlib import Path

from animation_mcp.library import Library, RigProfile
from animation_mcp.motion_assets import imported_result
from animation_mcp.retarget import retarget
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH
from test_motion_retargeting import solve, reproduction, comparison
from verify_sequence_objects_protocol import read, write, binding


def main(args):
    root = Path(__file__).resolve().parents[1]
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    previous = root/'exports/quality_upgrade/contact_interpolation/validation.json'
    record = read(previous)
    for row in record['artifacts']:
        path = root/row['path']
        assert path.stat().st_size == row['size_bytes'] and binding(path)['sha256'] == row['sha256'], path
    (out/'source_retarget.py').write_bytes((root/'server/animation_mcp/retarget.py').read_bytes())
    lib = Library(); cases = []
    for name in ('r6_classic', 'r15_blocky', 'r15_native'):
        rig = lib.rig(name); cases.append((name, rig, reproduction(rig), None))
    rows = read(root/'exports/quality_upgrade/sourced/r2/report.json')
    actions = {'Walk_Loop','Punch_Cross','Roll','Sitting_Enter','Sitting_Exit','Death01','Spell_Simple_Shoot'}
    for row in rows:
        if row['rig'] == 'quaternius_mannequin' and row['action'] in actions:
            data = imported_result(row['import_job_id']); rig = RigProfile.load(data['rig'])
            assert binding(Path(rig.raw['mesh_source']['path']))['sha256'] == rig.raw['mesh_source']['sha256']
            cases.append((row['action'], rig, Plan.from_dict(data['plan']), row['import_job_id']))
    measured = []
    for label, rig, plan, job in cases:
        program, before = solve(plan, rig, lib)
        result = retarget(plan, before, rig, rig, root_scale=1, program=program)
        _, after = solve(result, rig, lib)
        values = comparison(rig, before, rig, after)
        row = dict(label=label, rig=rig.name, frames=before.frames, fps=before.fps,
                   comparison=values, import_job_id=job, adaptation=result.metadata['retarget'])
        measured.append(row)
        write(out/label/'result.json', row)
        print(dict(label=label, **values), flush=True)
    write(out/'report.json', dict(implementation_hash=IMPLEMENTATION_HASH,
          previous_checkpoint=binding(previous), verified_artifacts=len(record['artifacts']), cases=measured,
          scope='Numerical source fidelity across complete poses and authored clips; no artistic or native playback acceptance'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path, required=True)
    main(parser.parse_args())
