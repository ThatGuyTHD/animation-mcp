"""Check the authored displacement against the preserved source trajectory."""
import argparse
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.constraints import contact_fade
from animation_mcp.geometry import world_transforms
from animation_mcp.library import RigProfile
from animation_mcp.object_tracks import ObjectTrack
from animation_mcp.schemas import BakeResult
from animation_mcp.sessions import IMPLEMENTATION_HASH
from build_charge_path import controls,elbow_flexion
from verify_sequence_objects_protocol import read,write,binding


def main(args):
    source=args.source.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    selected=source/args.variant
    rig=RigProfile.load(read(source/'baseline/rig.json'))
    before=BakeResult.from_dict(read(source/'baseline/bake.json'))
    after=BakeResult.from_dict(read(selected/'bake.json'))
    plan=read(selected/'plan.json');program=read(selected/'program.json')
    editing=read(args.controls.resolve());assert controls(rig,before)==editing
    guide=plan['objects']['cast_path_guide'];assert guide==editing['objects']['cast_path_guide']
    path=ObjectTrack(guide);constraint=next(c for c in program['constraints'] if c['id']=='cast_path_shape')
    errors=[];outside=[];rotation_errors=[]
    for f in range(before.frames):
        a,aq=world_transforms(rig,{j:qs[f] for j,qs in before.local_quats.items()},before.root_pos[f])
        b,bq=world_transforms(rig,{j:qs[f] for j,qs in after.local_quats.items()},after.root_pos[f])
        fade=contact_fade(constraint,f,before.fps) if constraint['start']<=f<=constraint['end'] else 0
        expected=K.qrot(aq['spine_03'],K.vscale(path.offset.sample(f/before.fps),fade))
        errors.append(K.vdist(K.vsub(b['hand_l'],a['hand_l']),expected))
        rotation_errors.append(K.q_angle_deg(aq['hand_l'],bq['hand_l']))
        if f<=402 or f>=618:outside.append(max(K.vdist(a[j],b[j]) for j in rig.order))
    release_world_error=max(K.vdist(before.world_pos[j][626],after.world_pos[j][626]) for j in before.world_pos)
    checks=dict(displacement=max(errors)<.00003,wrist_orientation=max(rotation_errors)<.00001,
        outside_window=max(outside)<.00003,release_pose=release_world_error<1e-10)
    rows=[dict(frame=f,time=f/before.fps,baseline=elbow_flexion(before,f),authored=elbow_flexion(after,f))
        for f in (402,450,492,528,558,594,618,626,660)]
    write(out/'report.json',dict(status='measured' if all(checks.values()) else 'flagged',checks=checks,implementation_hash=IMPLEMENTATION_HASH,
        source=binding(source/'baseline/plan.json'),final=binding(selected/'plan.json'),
        controls=binding(args.controls.resolve()),default_controls_match=True,samples=before.frames,
        maximum_expected_hand_displacement_error=max(errors),maximum_preserved_hand_orientation_error_deg=max(rotation_errors),
        maximum_outside_offset_window_world_error=max(outside),release_frame=626,release_world_error=release_world_error,
        elbow_flexion_degrees=rows,
        scope='Actual solved displacement follows the sparse chest-relative curve with the declared contact fade. Flexion is measured geometry, not an artistic score. Original release pose and wrist orientation remain within numerical tolerance.'))
    print(json.dumps(dict(status='measured',displacement_error=max(errors),release_world_error=release_world_error)),flush=True)
    assert all(checks.values()),checks


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('source','controls','output'):p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--variant',choices=('selected','authored'),default='selected')
    main(p.parse_args())
