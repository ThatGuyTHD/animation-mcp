"""Compare saved native telemetry to the exact exported quaternion curves."""
import argparse,json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.curves import Curve
from animation_mcp.library import RigProfile
from animation_mcp.geometry import world_transforms


def compare(payload,reports):
    result={}
    for item in payload:
        rig=RigProfile.load(item['profile']);animation=item['animation']
        curves={j:Curve([(k['t'],k['q'],'linear',0) for k in keys],rotation=True) for j,keys in animation['keys'].items()}
        rootkeys=animation['keys'][rig.root_joint]
        rootcurve=Curve([(k['t'],k['p'],'linear',0) for k in rootkeys if 'p' in k])
        errors=[];landmark_errors=[]
        # Native lengths use float32 and can be slightly below exported seconds.
        # After natural completion TimePosition can remain at that rounded end
        # while the pose fades to rest. Those samples are not in-clip playback.
        native_end=min(animation['length'],reports[item['label']].get('loaded_length',animation['length']))
        excluded_endpoint_samples=0
        for sample in reports[item['label']]['samples']:
            t=sample['animation_time']
            if not 0<t<native_end-1e-6:
                excluded_endpoint_samples+=1
                continue
            pose={}
            for j in rig.joints:
                basis=rig.joints[j]['basis_quaternion'];q=curves[j].sample(t)
                pose[j]=K.qmul(K.qmul(basis,q),K.qconj(basis))
            root=K.qrot(rig.joints[rig.root_joint]['basis_quaternion'],rootcurve.sample(t))
            positions,rotations=world_transforms(rig,pose,root)
            for j,p in sample['joint_positions'].items():
                errors.append(dict(joint=j,time=t,error=K.vdist(p,positions[j])))
            for name,spec in item.get('landmarks',{}).items():
                point=K.vadd(positions[spec['joint']],K.qrot(rotations[spec['joint']],spec.get('offset',[0,0,0])))
                observed=sample['landmark_positions'][name]
                landmark_errors.append(dict(landmark=name,time=t,error=K.vdist(point,observed)))
        result[item['label']]=dict(samples=len(errors),max_joint_error=max(e['error'] for e in errors),
            excluded_endpoint_samples=excluded_endpoint_samples,
            worst=sorted(errors,key=lambda e:e['error'],reverse=True)[:5],
            scope='Exported local quaternion/root curves evaluated before FK, compared to native Heartbeat telemetry')
        if landmark_errors:
            result[item['label']].update(landmark_samples=len(landmark_errors),
                max_landmark_error=max(e['error'] for e in landmark_errors),
                worst_landmarks=sorted(landmark_errors,key=lambda e:e['error'],reverse=True)[:5])
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--revision',type=int,required=True);args=p.parse_args()
    folder=Path('exports/quality_upgrade/studio')
    result=compare(json.loads((folder/f'native_payload_r{args.revision}.json').read_text()),
                   json.loads((folder/f'native_runtime_r{args.revision}.json').read_text()))
    (folder/f'native_curve_comparison_r{args.revision}.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
