"""Reconstruct native part bounds from simultaneous center/landmark telemetry."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
from animation_mcp import kinematics as K


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--revision',type=int,required=True)
    args=parser.parse_args();folder=Path('exports/quality_upgrade/studio')
    payload_path=folder/f'native_payload_r{args.revision}.json';runtime_path=folder/f'native_runtime_r{args.revision}.json'
    payload=json.loads(payload_path.read_text(encoding='utf-8'));runtime=json.loads(runtime_path.read_text(encoding='utf-8'))
    rows={}
    for item in payload:
        if item['label']!='R6':continue
        measured=runtime[item['label']];profile=item['profile'];parts={}
        for joint in ('Left Leg','Right Leg'):
            candidates=[(name,spec['local_offset']) for name,spec in item['observed_landmarks'].items() if spec['joint']==joint]
            triples=list(itertools.combinations(candidates,3))
            chosen=max(triples,key=lambda t:abs(K.vdot(t[0][1],K.vcross(t[1][1],t[2][1]))))
            (na,a),(nb,b),(nc,c)=chosen;det=K.vdot(a,K.vcross(b,c))
            assert abs(det)>1e-5,'Need three independent local offsets for native bounds'
            def weights(point):
                return (K.vdot(point,K.vcross(b,c))/det,K.vdot(a,K.vcross(point,c))/det,K.vdot(a,K.vcross(b,point))/det)
            basis=[weights(v) for v in ((1,0,0),(0,1,0),(0,0,1))]
            minimum=(float('inf'),None);gram_error=0.;landmark_error=0.;samples=0
            for sample in measured['samples']:
                time=sample['animation_time']
                if not 0<time<measured['loaded_length']:continue
                center=sample['positions'][joint]
                vectors=[K.vsub(sample['landmark_positions'][name],center) for name in (na,nb,nc)]
                axes=[tuple(sum(w[k]*vectors[k][i] for k in range(3)) for i in range(3)) for w in basis]
                gram_error=max(gram_error,max(abs(K.vdot(x,y)-(1 if i==j else 0)) for i,x in enumerate(axes) for j,y in enumerate(axes)))
                def point(offset):return K.vadd(center,tuple(sum(offset[k]*axes[k][i] for k in range(3)) for i in range(3)))
                landmark_error=max(landmark_error,max(K.vdist(point(offset),sample['landmark_positions'][name]) for name,offset in candidates))
                size=profile['parts'][joint]['size']
                low=min(point([sign[i]*size[i]/2 for i in range(3)])[1]-profile['ground_y']
                        for sign in itertools.product((-1,1),repeat=3))
                if low<minimum[0]:minimum=(low,time)
                samples+=1
            assert samples>30 and gram_error<.0001 and landmark_error<.0001
            parts[joint]={'samples':samples,'minimum_clearance':minimum[0],'worst_time':minimum[1],
                'max_basis_orthonormal_error':gram_error,'max_landmark_reconstruction_error':landmark_error,
                'basis_landmarks':[na,nb,nc]}
        rows[item['label']]=parts
    report={'status':'measured','parts':rows,'payload_sha256':hashlib.sha256(payload_path.read_bytes()).hexdigest(),
        'runtime_sha256':hashlib.sha256(runtime_path.read_bytes()).hexdigest(),
        'method':'Each native part center and three independent simultaneous native landmarks reconstruct its rigid frame. Measured box corners are derived from that frame and the part size; orthonormality and all redundant landmarks are checked.',
        'scope':'Sampled native part bounds, excluding initialization/end samples. This is not continuous collision detection or visual/gameplay acceptance.'}
    (folder/f'native_bounds_r{args.revision}.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
