"""Measure gaze direction against authored targets and native head-ray telemetry."""
import argparse
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.constraints import contact_fade, direction_angle
from animation_mcp.curves import Curve
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.object_tracks import prepare_tracks
from animation_mcp.sessions import IMPLEMENTATION_HASH


def read(path): return json.loads(path.read_text(encoding='utf-8'))


def target(c, objects, tracks, frame, fps, positions, rotations):
    obj = objects[c['target_object']]
    p, q = tracks[c['target_object']].sample(frame, fps)
    if obj.get('parent_joint'):
        parent = obj['parent_joint']; p = K.vadd(positions[parent], K.qrot(rotations[parent], p)); q = K.qmul(rotations[parent], q)
    return K.vadd(p, K.qrot(q, c.get('offset', (0, 0, 0))))


def main(args):
    out=args.output.resolve(); assert not out.exists(); protocol=args.protocol.resolve(); native=args.native.resolve()
    sources=read(protocol/'report.json'); live=read(native/'report.json')
    assert sources['implementation_hash'] == live['implementation_hash'] == IMPLEMENTATION_HASH
    measured=[]
    for row in sources['cases']:
        folder=protocol/row['label'];rig=RigProfile.load(read(folder/'aimed/rig.json'))
        program=read(folder/'aimed/program.json');c=next(c for c in program['constraints'] if c['kind']=='aim')
        tracks=prepare_tracks(program['objects'],loop=program['loop']);variants={}
        for name in ('baseline','aimed'):
            bake=read(folder/name/'bake.json');samples=[]
            for step in range(program['frames']*2-1):
                frame=step/2
                if not c['start']<=frame<=c['end'] or contact_fade(c,frame,program['fps'])<1-1e-8: continue
                a=int(frame);b=min(a+1,bake['frames']-1);u=frame-a
                pose={j:K.qslerp(qs[a],qs[b],u) for j,qs in bake['local_quats'].items()}
                wp,wq=world_transforms(rig,pose,K.vlerp(bake['root_pos'][a],bake['root_pos'][b],u))
                point=target(c,program['objects'],tracks,frame,program['fps'],wp,wq)
                error=direction_angle(K.qrot(wq['Head'],c['aim_axis']),K.vsub(point,wp['Head']))
                samples.append(dict(frame=frame,time=frame/program['fps'],error_deg=error))
            variants[name]=dict(samples=samples,count=len(samples),max_error_deg=max(s['error_deg'] for s in samples),
                mean_error_deg=sum(s['error_deg'] for s in samples)/len(samples))
        assert variants['aimed']['max_error_deg']<.2,variants['aimed']['max_error_deg']
        assert variants['aimed']['mean_error_deg']<variants['baseline']['mean_error_deg']
        measured.append(dict(label=row['label'],variants=variants,scope='Full-strength intervals sampled at frames and half frames; target error is angular, not an artistic quality score.'))
    native_rows=[]
    payload=read(native/'payload.json')
    for item in payload:
        label=item['label'];rig=RigProfile.load(item['profile']);animation=item['animation']
        case=next(c for c in live['cases'] if c['label']==label);receipt=read(Path(case['receipt']))
        program=read(native/label/'program.json');c=next(c for c in program['constraints'] if c['kind']=='aim')
        tracks=prepare_tracks(program['objects'],loop=program['loop'])
        curves={j:Curve([(k['t'],k['q'],'linear',0) for k in keys],rotation=True) for j,keys in animation['keys'].items()}
        rootcurve=Curve([(k['t'],k['p'],'linear',0) for k in animation['keys'][rig.root_joint] if 'p' in k])
        samples=[]
        for sample in receipt['samples']:
            t=sample['animation_time'];f=t*program['fps']
            if not 0<t<min(animation['length'],receipt['loaded_length'])-1e-6: continue
            if contact_fade(c,f,program['fps'])<1-1e-8: continue
            pose={j:K.qmul(K.qmul(rig.joints[j]['basis_quaternion'],curves[j].sample(t)),K.qconj(rig.joints[j]['basis_quaternion'])) for j in rig.joints}
            root=K.qrot(rig.joints[rig.root_joint]['basis_quaternion'],rootcurve.sample(t))
            wp,wq=world_transforms(rig,pose,root)
            point=target(c,program['objects'],tracks,f,program['fps'],wp,wq)
            head=sample['joint_positions']['Head'];ray=K.vsub(sample['landmark_positions']['gaze'],head)
            samples.append(dict(time=t,error_deg=direction_angle(ray,K.vsub(point,head))))
        assert len(samples)>=20
        peak=max(s['error_deg'] for s in samples);assert peak<.2,peak
        native_rows.append(dict(label=label,count=len(samples),max_error_deg=peak,samples=samples,
            scope='Native measured Head pivot and unit forward landmark against the authored attached target using the exported parent transform. In-clip full-strength samples only.'))
    report=dict(status='passed',implementation_hash=IMPLEMENTATION_HASH,sources=measured,native=native_rows)
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf-8') as stream: json.dump(report,stream,indent=2,allow_nan=False)
    print(json.dumps(dict(sources=[dict(label=row['label'],variants={k:{x:v[x] for x in ('count','max_error_deg','mean_error_deg')} for k,v in row['variants'].items()}) for row in measured],
                         native=[{k:row[k] for k in ('label','count','max_error_deg')} for row in native_rows])),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--protocol',type=Path,required=True);parser.add_argument('--native',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
