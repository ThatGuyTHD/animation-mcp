"""Separate native landmark transport from baked and reduced-curve contact error."""
import argparse
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.curves import Curve
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile


def diagnose(state,animation,receipt):
    rig=RigProfile.load(state['rigs'][state['rig_name']]);bake=state['bake']
    curves={j:Curve([(k['t'],k['q'],'linear',0) for k in keys],rotation=True) for j,keys in animation['keys'].items()}
    rootcurve=Curve([(k['t'],k['p'],'linear',0) for k in animation['keys'][rig.root_joint] if 'p' in k])
    rows=[]
    for sample in receipt['samples']:
        t=sample['animation_time']
        if not 0<t<min(receipt['loaded_length'],animation['length'])-1e-6:continue
        pose={j:K.qmul(K.qmul(rig.joints[j]['basis_quaternion'],curves[j].sample(t)),K.qconj(rig.joints[j]['basis_quaternion'])) for j in rig.order}
        root=K.qrot(rig.joints[rig.root_joint]['basis_quaternion'],rootcurve.sample(t))
        ep,eq=world_transforms(rig,pose,root)
        frame=t*60;lo=int(frame);hi=min(lo+1,bake['frames']-1);u=frame-lo
        bp,bq=world_transforms(rig,{j:K.qslerp(bake['local_quats'][j][lo],bake['local_quats'][j][hi],u) for j in rig.order},K.vlerp(bake['root_pos'][lo],bake['root_pos'][hi],u))
        for c in state['program']['constraints']:
            if not c.get('target_joint') or not c.get('chain') or c['start']/60+c.get('fade_in',0)>t:continue
            eff=rig.chains[c['chain']]['effector'];target=c['target_joint'];offset=c.get('effector_offset',[0,0,0])
            exported=K.vadd(ep[eff],K.qrot(eq[eff],offset));desired=K.vadd(ep[target],K.qrot(eq[target],c.get('offset',[0,0,0])))
            baked=K.vadd(bp[eff],K.qrot(bq[eff],offset));baked_target=K.vadd(bp[target],K.qrot(bq[target],c.get('offset',[0,0,0])))
            observed=sample['landmark_positions']['contact_'+c['id']];observed_target=sample['landmark_positions']['target_'+c['id']]
            rows.append(dict(id=c['id'],time=t,native_contact_error=K.vdist(observed,observed_target),
                native_to_export=K.vdist(observed,exported),native_target_to_export=K.vdist(observed_target,desired),
                reduced_curve_contact_error=K.vdist(exported,desired),baked_contact_error=K.vdist(baked,baked_target)))
    return dict(rows=rows,maxima={key:max(row[key] for row in rows) for key in ('native_contact_error','native_to_export','native_target_to_export','reduced_curve_contact_error','baked_contact_error')})


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('state','animation','receipt','output'):p.add_argument('--'+name,type=Path,required=True)
    args=p.parse_args();report=diagnose(*[json.loads(getattr(args,name).read_text(encoding='utf-8')) for name in ('state','animation','receipt')])
    args.output.write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report['maxima'],indent=2))
