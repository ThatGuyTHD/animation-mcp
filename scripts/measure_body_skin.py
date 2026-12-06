"""Compare canonical authored and fitted body/limb motion without a quality score."""
import argparse
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.sessions import IMPLEMENTATION_HASH


def measure(folder):
    variants={name:json.loads((folder/'lying'/name/'bake.json').read_text(encoding='utf-8'))
              for name in ('baseline','guided','fitted')}
    before=variants['baseline'];guided=variants['guided'];fitted=variants['fitted']
    return dict(implementation_hash=IMPLEMENTATION_HASH,frames=fitted['frames'],fps=fitted['fps'],
        source_root_max_change=max(K.vdist(a,b) for a,b in zip(before['root_pos'],fitted['root_pos'])),
        guided_root_max_change=max(K.vdist(a,b) for a,b in zip(guided['root_pos'],fitted['root_pos'])),
        horizontal_root_exact=all(a[0]==b[0] and a[2]==b[2] for a,b in zip(before['root_pos'],fitted['root_pos'])),
        root_exact_before_body=all(a==b for a,b in zip(before['root_pos'][:121],fitted['root_pos'][:121])),
        positions_exact_before_hand=max(K.vdist(before['world_pos'][j][i],fitted['world_pos'][j][i])
            for j in before['world_pos'] for i in range(115)),
        changed_local_rotations={j:max(K.q_angle_deg(a,b) for a,b in zip(before['local_quats'][j],fitted['local_quats'][j]))
            for j in before['local_quats']},
        fitted_diagnostics=[{k:v for k,v in d.items() if k in ('id','kind','status','max_error','max_root_adjustment','full_contact_samples','transition_samples')}
                            for d in fitted['diagnostics']],
        scope='Canonical solved positions and rotations, not Blender rounded root readback or artistic acceptance.')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();result=measure(args.source.resolve())
    with args.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,allow_nan=False)
    print(json.dumps({k:v for k,v in result.items() if k!='changed_local_rotations'}))
