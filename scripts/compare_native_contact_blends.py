"""Measure native transition points against the solver's requested contact blend."""
import argparse
import math
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.constraints import contact_fade
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from verify_sequence_objects_protocol import read,write


def compare_blends(protocol,native):
    source=protocol/'grounded_fade';rig=RigProfile.load(read(source/'rig.json'))
    captured=read(source/'after/requested_blend.json');bake=read(source/'after/bake.json')
    assert captured==read(source/'before/requested_blend.json')
    cycle=bake['frames']-1;delta=K.vsub(bake['root_pos'][-1],bake['root_pos'][0]);results={}
    for case in read(native/'report.json')['cases']:
        native_bake=read(native/case['label']/'bake.json')
        # Verify the sequence placement used by this comparison rather than
        # assuming the helper left the source's visual root unchanged.
        for f,p in enumerate(native_bake['root_pos']):
            turn=min(2,f//cycle);phase=f-turn*cycle
            assert K.vdist(p,K.vadd(bake['root_pos'][phase],K.vscale(delta,turn)))<1e-8
        receipt=read(native/case['label']/'receipt.json');contacts={}
        for c in captured['contacts']:
            eff=rig.chains[c['chain']]['effector'];samples=[]
            for sample in receipt['samples']:
                frame=sample['animation_time']*60
                if not 0<frame<native_bake['frames']-1-1e-6:continue
                turn=min(2,int(frame//cycle));phase=frame-turn*cycle
                if not c['start']<phase<c['end'] or not 1e-10<contact_fade(c,phase,60)<1-1e-8:continue
                a=int(phase);b=min(a+1,cycle);u=phase-a
                local={j:K.qslerp(captured['local'][a][j],captured['local'][b][j],u) for j in rig.order}
                root=K.vadd(K.vlerp(captured['root'][a],captured['root'][b],u),K.vscale(delta,turn))
                p,q=world_transforms(rig,local,root)
                expected=K.vadd(p[eff],K.qrot(q[eff],c['effector_offset']))
                actual=sample['landmark_positions'][c['id']]
                samples.append(dict(time=sample['animation_time'],source_frame=phase,repeat=turn,expected=expected,actual=actual,error=K.vdist(expected,actual)))
            assert samples
            contacts[c['id']]=dict(samples=samples,count=len(samples),maximum_error=max(s['error'] for s in samples),
                rms_error=math.sqrt(sum(s['error']**2 for s in samples)/len(samples)))
        results[case['label']]=contacts
    return dict(results=results,source_cycle_frames=cycle,repeats=3,
        scope='Native Heartbeat points during contact fades versus the original solved contact blend, before clearance. Separate captures have different sample times; small floor corrections may legitimately depart from this reference.')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--protocol',required=True,type=Path)
    parser.add_argument('--native',required=True,type=Path);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();result=compare_blends(args.protocol,args.native);write(args.output,result)
    print({label:{name:{k:v for k,v in values.items() if k!='samples'} for name,values in contacts.items()} for label,contacts in result['results'].items()})
