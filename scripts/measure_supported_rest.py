"""Compare supported-rest geometry without inferring animation quality."""
import argparse
import json
import math
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def measure(folder):
    base = read(folder / 'lying/baseline/bake.json')
    final = read(folder / 'lying/fitted/bake.json')
    before = read(folder / 'baseline_regions.json'); after = read(folder / 'fitted_regions.json')
    root_changes = [K.vdist(a, b) for a, b in zip(base['root_pos'], final['root_pos'])]
    position_changes = [max(K.vdist(base['world_pos'][j][f], final['world_pos'][j][f]) for j in base['world_pos'])
                        for f in range(base['frames'])]
    skin = {}
    for name, region in after['regions'].items():
        samples = [s for s in region['samples'] if s['frame'] >= 150]
        vertices = sorted({(s['witness']['mesh'], s['witness']['vertex']) for s in samples})
        anchor = samples[0]['witness']['position']
        drift = max(math.hypot(s['witness']['position'][0]-anchor[0], s['witness']['position'][2]-anchor[2]) for s in samples)
        skin[name] = dict(source_final=before['regions'][name]['samples'][-1]['minimum_distance'],
                          fitted_final=region['samples'][-1]['minimum_distance'],
                          minimum_after_frame_150=min(s['minimum_distance'] for s in samples),
                          maximum_after_frame_150=max(s['minimum_distance'] for s in samples),
                          witness_vertices=vertices, same_vertex_drift_after_frame_150=drift if len(vertices) == 1 else None)
    return dict(implementation_hash=IMPLEMENTATION_HASH, frames=base['frames'], fps=base['fps'],
                maximum_root_change=max(root_changes), horizontal_root_exact=all(a[0] == b[0] and a[2] == b[2]
                    for a, b in zip(base['root_pos'], final['root_pos'])),
                first_changed_root_frame=next((i for i, v in enumerate(root_changes) if v > 1e-10), None),
                first_changed_world_position_frame=next((i for i, v in enumerate(position_changes) if v > 1e-10), None),
                maximum_position_change_through_frame_120=max(position_changes[:121]),
                final_joint_heights={j: dict(source=base['world_pos'][j][-1][1], fitted=final['world_pos'][j][-1][1])
                    for j in ('Head', 'calf_l', 'calf_r', 'foot_l', 'foot_r')},
                skin_regions=skin,
                diagnostic_status={d['id']: d['status'] for d in final['diagnostics']},
                scope='Canonical transforms and measured original skin. Drift is reported only when every sample has the same original witness vertex. No artistic, balance or gameplay acceptance.')


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True); args = p.parse_args()
    data = measure(args.source.resolve())
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
    print(json.dumps(data), flush=True)
