"""Measured rest-pose retargeting with explicit topology reduction for R6."""
from __future__ import annotations
import copy
import math
from . import kinematics as K
from .schemas import Plan, Beat
from .geometry import world_transforms, ground_correction
from .timeline import carry_events, preserve_metadata


def _chest_joint(rig):
    """Lowest common ancestor of the declared shoulder chains."""
    left = rig.chains.get('arm_l', {}).get('joints', [])
    right = rig.chains.get('arm_r', {}).get('joints', [])
    if not left or not right:
        return None
    ancestors = set()
    joint = rig.parent(left[0])
    while joint:
        ancestors.add(joint)
        joint = rig.parent(joint)
    joint = rig.parent(right[0])
    while joint:
        if joint in ancestors:
            return joint
        joint = rig.parent(joint)
    return None


def _spine_path(rig, chest):
    path = []
    while chest:
        path.append(chest)
        chest = rig.parent(chest)
    return list(reversed(path))


def _torso_adaptation(source, target, mapping, torso_mode, joint_map):
    source_chest, target_chest = _chest_joint(source), _chest_joint(target)
    source_path = _spine_path(source, source_chest)
    target_path = _spine_path(target, target_chest)
    mode = 'bone'
    if torso_mode == 'bone':
        reason = 'requested_bone_mode'
    elif not source_chest or not target_chest:
        reason = 'missing_shoulder_chains'
    elif joint_map is not None and target_chest in joint_map:
        reason = 'explicit_chest_mapping'
    elif [mapping[j] for j in target_path] == source_path:
        # Fitting the whole root-to-shoulder span onto the last spine joint
        # flattens an already representable bend. Preserve all mapped spine
        # rotations when the destination can express the source articulation.
        reason = 'complete_spine_mapping'
    else:
        mode, reason = 'landmarks', 'reduced_spine_mapping'
    return dict(mode=mode, reason=reason, source_spine=source_path,
                target_spine=target_path, target_chest=target_chest)


def _retarget_events(program, source, target, mapping, effector_map):
    """Keep event times, but bind measured hit effectors to the destination rig."""
    def resolve(rig, selector):
        if selector in rig.joints:
            return selector
        chain = rig.raw['effector_chain'].get(selector)
        return rig.chains[chain]['effector'] if chain else None

    if effector_map is None:
        effector_map = {}
    if (not isinstance(effector_map, dict) or any(not isinstance(k, str) or not isinstance(v, str)
            or resolve(target, v) is None for k, v in effector_map.items())):
        raise ValueError('effector_map maps source hit selectors to existing destination joints or effector aliases')
    adapted, external = {}, []
    for selector in dict.fromkeys(hit['effector'] for hit in program.hits):
        if selector in effector_map:
            adapted[selector] = effector_map[selector]
            continue
        joint = resolve(source, selector)
        if joint is None:
            # A game-owned attachment selector cannot be inferred from a rig.
            adapted[selector] = selector
            external.append(selector)
            continue
        candidates = [j for j, sj in mapping.items() if sj == joint]
        if len(candidates) != 1:
            chains = [c for c in source.chains if source.chains[c]['effector'] == joint and c in target.chains]
            candidates = list(dict.fromkeys(target.chains[c]['effector'] for c in chains))
        if len(candidates) != 1:
            raise ValueError(f'Hit effector {selector!r} has no unique destination; provide effector_map')
        destination = candidates[0]
        adapted[selector] = selector if resolve(target, selector) == destination else destination
    events = copy.copy(program)
    events.hits = [dict(hit, effector=adapted[hit['effector']]) for hit in program.hits]
    events.beat_meta = copy.deepcopy(program.beat_meta)
    # Several Hit markers can share a beat. Rewrite its original tags once:
    # reapplying a left/right swap for each duplicate would swap them back.
    for meta in events.beat_meta.values():
        if meta.get('effector') in adapted:
            meta['effector'] = adapted[meta['effector']]
        meta['tags'] = ['effector:' + adapted.get(tag.split(':', 1)[1], tag.split(':', 1)[1])
                        if tag.startswith('effector:') else tag for tag in meta.get('tags', [])]
    return events, dict(mapping=adapted, external_selectors=external)


def humanoid_mapping(source, target, rigid_leg_strategy='upper_segment', rigid_arm_strategy='endpoint'):
    """A proposal based on declared chains, with no fuzzy bone-name matching."""
    mapping = {j:j for j in target.joints if j in source.joints}
    mapping[target.root_joint]=source.root_joint
    directions = {}
    if 'Head' in target.joints and 'Head' in source.joints:
        mapping['Head'] = 'Head'
    source_chest, target_chest = _chest_joint(source), _chest_joint(target)
    if source_chest and target_chest:
        mapping[target_chest] = source_chest
    for name in ('arm_l','arm_r','leg_l','leg_r'):
        if name not in source.chains or name not in target.chains:
            continue
        s,t=source.chains[name],target.chains[name]
        if len(t['joints'])==1:
            mapping[t['joints'][0]]=s['joints'][0]
            proximal=name.startswith('leg') and rigid_leg_strategy=='upper_segment' and len(s['joints'])==2
            offset=t['effector_offset']
            part=target.raw['parts'].get(t['joints'][0])
            if proximal and part:
                cf=part.get('rest_cframe')
                rest_q=K.quat_from_mat([cf[3:6],cf[6:9],cf[9:12]]) if cf else K.IDENTITY
                offset=K.qrot(rest_q,(0,-1,0))
            strategy='upper_segment' if proximal else 'endpoint'
            if name.startswith('leg') and rigid_leg_strategy in ('stance','grounded') and not proximal:
                strategy=rigid_leg_strategy
            directions[t['joints'][0]]=dict(source_start=s['joints'][0],
                source_end=s['joints'][1] if proximal else s['effector'],
                target_offset=offset,rigid=True,strategy=strategy)
            if name.startswith('arm') and rigid_arm_strategy=='fold' and len(s['joints'])==2:
                directions[t['joints'][0]].update(strategy='fold',source_mid=s['joints'][1])
        elif len(s['joints'])==2:
            ss=s['joints']+[s['effector']]
            tt=t['joints']+[t['effector']]
            for i,(sj,tj) in enumerate(zip(ss,tt)):
                mapping[tj]=sj
                directions[tj]=dict(source_start=sj,source_end=ss[i+1] if i<2 else None,
                    target_offset=K.vsub(target.pivot(tt[i+1]),target.pivot(tj)) if i<2 else target.leaf_tail(tj),
                    rigid=False)
                if i==2 and name.startswith('leg'):
                    # An ankle-to-toe bone slopes down even when the sole is
                    # flat. It is not the shoe's forward orientation. Both rigs
                    # use canonical -Z forward; preserve the foot deformation
                    # relative to that anatomical rest frame instead.
                    directions[tj]['target_offset']=(0,0,-1)
                    directions[tj]['source_rest_direction']=(0,0,-1)
    return mapping,directions


def _folded_arm_direction(shoulder, elbow, hand):
    """Where a rigid arm points for a source arm that can fold. The shoulder-to-hand
    line of a folded arm says little: a boxing guard and a finished punch both put
    the fist ahead of the shoulder, so the straight arm hardly moves between them.
    Follow the upper arm while the elbow is bent (a guard hangs the arm low, a
    wind-up pulls it back) and the hand once the arm has straightened, so reaching
    out reads as a thrust."""
    upper = K.vsub(elbow, shoulder)
    full = K.vsub(hand, shoulder)
    length = K.vlen(upper)+K.vdist(hand, elbow)
    if length < 1e-8 or K.vlen(upper) < 1e-8 or K.vlen(full) < 1e-8:
        return full
    extension = K.vlen(full)/length          # 1 = straight, about 0.5 = folded in half
    u = max(0., min(1., (extension-.62)/(.93-.62)))
    weight = u*u*(3-2*u)
    return K.vlerp(K.vnorm(upper), K.vnorm(full), weight)


MAX_LEG_SWING = math.radians(58)
# A straight leg trades height for angle badly: 0.2 studs lower is already 26
# degrees of splay on a 2-stud leg. Bent-knee stances sit about that much lower,
# so this much of the excess is left to the ground lift, as a share of the leg.
LEG_SWING_SLACK = .17


def _swing_rigid_legs_clear(target, pose, world, root, legs, headings):
    """A rigid leg cannot shorten. Laid along the hip-to-foot line of a bent source
    leg (a crouch, a raised knee) it reaches below the floor, and lifting the
    whole body to clear it turns a crouch into a bow at standing height. Swing
    such a leg further out along its own heading until its sole meets the floor,
    so the pelvis keeps the height the performance gave it: a crouch becomes a
    front-to-back split, a raised knee a raised leg. A leg that is only a little
    too long (an ordinary soft-kneed stance) is left alone, and the swing takes
    off only the excess beyond that, so it grows from zero with the depth of the
    crouch. Returns the largest swing applied, in degrees."""
    largest = 0.
    for joint, axis in legs:
        slack = LEG_SWING_SLACK*K.vlen(axis)
        parent = target.parent(joint)

        def local(q_world):
            return K.qnorm(K.qmul(K.qconj(world[parent]), q_world)) if parent else K.qnorm(q_world)

        def depth(q_world):
            return ground_correction(target, {**pose, joint: local(q_world)}, root, [joint])

        down = K.vnorm(K.qrot(world[joint], axis))
        flat = (down[0], 0., down[2])
        if K.vlen(flat) > .12:
            headings[joint] = K.vnorm(flat)
        if depth(world[joint]) <= slack:
            continue
        heading = headings.get(joint)
        if heading is None:
            # Straight under the hip from the first frame: split along the body's own facing.
            forward = K.qrot(world[parent] if parent else world[joint], (0., 0., -1.))
            side = target.pivot(joint)[0] - target.pivot(target.root_joint)[0]
            heading = K.vnorm((forward[0], 0., forward[2]))
            heading = heading if side >= 0 else K.vscale(heading, -1.)
            headings[joint] = heading
        start = math.acos(max(-1., min(1., -down[1])))

        def swung_to(angle):
            aim = (heading[0]*math.sin(angle), -math.cos(angle), heading[2]*math.sin(angle))
            return K.qnorm(K.qmul(K.q_from_to(down, aim), world[joint]))

        low, high = start, max(start, MAX_LEG_SWING)
        if depth(swung_to(high)) > slack:
            angle = high   # still too long at the limit: the ground lift takes the rest
        else:
            for _ in range(18):
                middle = (low+high)/2
                if depth(swung_to(middle)) > slack:
                    low = middle
                else:
                    high = middle
            angle = high
        world[joint] = swung_to(angle)
        pose[joint] = local(world[joint])
        largest = max(largest, math.degrees(angle-start))
    return largest


def _source_floor(source, frames_world, source_ground):
    """How far the floor under the source motion sits from the floor under its
    rest pose. Exported clips often keep the rest pose at the origin and lift the
    animated root onto a floor elsewhere (SMPL exports: pelvis at 0 at rest, floor
    at world 0 in motion). Copying the root offset then floats the character.

    source_ground: 'rest' trusts the rig's rest floor; 'motion' takes the lowest
    joint the clip reaches as standing where the lowest rest joint stands; a
    number is the floor height in source units; 'auto' uses 'motion' only when
    that differs from rest by more than half a leg, which a grounded clip never
    does and a jump from the ground does not either."""
    rest=float(source.raw.get('ground_y') or 0.)
    rest_lowest=min(source.pivot(j)[1] for j in source.order)
    lowest=min(min(p[1] for p in sp.values()) for sp,_ in frames_world)
    legs=[sum(source.chains[c]['lengths']) for c in ('leg_l','leg_r') if c in source.chains]
    leg=sum(legs)/len(legs) if legs else None
    if isinstance(source_ground,(int,float)) and not isinstance(source_ground,bool):
        if not math.isfinite(source_ground):
            raise ValueError('source_ground must be finite')
        used,shift='given',float(source_ground)-rest
    elif source_ground=='rest':
        used,shift='rest',0.
    elif source_ground=='motion':
        used,shift='motion',lowest-rest_lowest
    elif source_ground=='auto':
        displaced=leg is not None and abs(lowest-rest_lowest)>.5*leg
        used,shift=('motion',lowest-rest_lowest) if displaced else ('rest',0.)
    else:
        raise ValueError("source_ground: 'auto', 'rest', 'motion' or a floor height in source units")
    return dict(mode=source_ground if isinstance(source_ground,str) else 'given',used=used,
                rest_floor=rest,lowest_rest_joint=rest_lowest,lowest_joint=lowest,shift=shift)


def source_contacts(source, frames_world, floor, fps):
    """Which frames each source foot stands, from its ankle: low (near where it rests on the floor)
    and slow. {side: [bool per frame]}; a side without a leg chain is left out."""
    from .leg_grounding import clean_mask, detect_contacts
    out={}
    lowest_rest=min(source.pivot(j)[1] for j in source.order)
    for side,chain in (('left','leg_l'),('right','leg_r')):
        c=source.chains.get(chain)
        if not c:
            continue
        length=sum(c['lengths']) or 1.
        ground=floor['lowest_joint'] if floor['used']=='motion' else lowest_rest
        # the ankle, and the ball of the foot where the skeleton has one: a foot pivoting on its
        # ball lifts and swings the heel while it still stands
        joints=[c['effector']]+[j for j in source.order if source.parent(j)==c['effector']][:1]
        mask=None
        for joint in joints:
            rest=source.pivot(joint)[1]-lowest_rest
            heights=[sp[joint][1]-ground-rest for sp,_ in frames_world]
            speeds=[0.]+[math.hypot(frames_world[f][0][joint][0]-frames_world[f-1][0][joint][0],
                                    frames_world[f][0][joint][2]-frames_world[f-1][0][joint][2])*fps
                         for f in range(1,len(frames_world))]
            if len(speeds)>1:
                speeds[0]=speeds[1]
            one=detect_contacts(heights,speeds,length,fps,min_frames=1,fill_frames=0)
            mask=one if mask is None else [a or b for a,b in zip(mask,one)]
        out[side]=clean_mask(mask)
    return out


def retarget(plan, bake, source, target, *, joint_map=None, root_scale=None,
             ground_mode='none', name=None, torso_mode='landmarks', rigid_leg_strategy='upper_segment',
             program=None, effector_map=None, source_ground='rest', rigid_arm_strategy='endpoint',
             leg_style=None, torso_twist=1.):
    if plan.objects:
        raise ValueError('Retarget character motion separately from scene objects; object coordinates need explicit adaptation')
    if program is None:
        from .compiler import compile_plan
        from .library import Library
        library = Library()
        library._rigs[source.name] = source
        program = compile_plan(plan, library)
    if (plan.rig != source.name or program.rig != source.name
            or program.fps != bake.fps or program.frames != bake.frames):
        raise ValueError('Retarget source plan, program, rig and baked timing must match')
    if ground_mode not in ('none','prevent_penetration'):
        raise ValueError('ground_mode must be none or prevent_penetration')
    if torso_mode not in ('landmarks','bone') or rigid_leg_strategy not in ('upper_segment','endpoint','stance','grounded'):
        raise ValueError('torso_mode: landmarks or bone; rigid_leg_strategy: upper_segment, endpoint, stance or grounded')
    if rigid_arm_strategy not in ('endpoint','fold'):
        raise ValueError('rigid_arm_strategy: endpoint or fold')
    mapping,directions=humanoid_mapping(source,target,rigid_leg_strategy,rigid_arm_strategy)
    if joint_map is not None:
        if not isinstance(joint_map,dict):
            raise ValueError('joint_map maps exact target joint names to source joint names')
        mapping.update(joint_map)
        # Explicit mapping changes invalidate automatic geometric alignment for those joints.
        for j,s in joint_map.items():
            if j in directions and directions[j]['source_start'] != s:
                directions.pop(j)
    missing=set(target.joints)-set(mapping)
    if missing or set(mapping)-set(target.joints) or set(mapping.values())-set(source.joints):
        raise ValueError(f'Retarget map must cover every target joint with existing source joints; unmapped: {sorted(missing)}')
    torso_adaptation = _torso_adaptation(source, target, mapping, torso_mode, joint_map)
    event_program, effector_adaptation = _retarget_events(program, source, target, mapping, effector_map)
    if root_scale is None:
        ratios=[sum(target.chains[c]['lengths'])/sum(source.chains[c]['lengths']) for c in ('leg_l','leg_r')
                if c in target.chains and c in source.chains]
        if not ratios:
            raise ValueError('Provide root_scale for rigs without measured leg chains')
        root_scale=sum(ratios)/len(ratios)
    if not isinstance(root_scale,(int,float)) or not math.isfinite(root_scale) or root_scale<=0:
        raise ValueError('root_scale must be positive and finite')
    result=Plan(name=name or plan.name+'_'+target.name,rig=target.name,fps=bake.fps,loop=plan.loop,
                priority=plan.priority,intent=plan.intent,export_target=plan.export_target)
    source_root=source.root_joint
    correction_max=0.
    frames_world=[world_transforms(source,{j:bake.local_quats[j][f] for j in source.order},bake.root_pos[f])
                  for f in range(bake.frames)]
    floor=_source_floor(source,frames_world,source_ground)
    stance_legs=[(j,d['target_offset']) for j,d in directions.items() if d.get('strategy')=='stance']
    if stance_legs and not target.raw.get('parts'):
        raise ValueError("rigid_leg_strategy='stance' needs measured target part bounds")
    stance_headings={};swung=0.
    hips=[source.chains[c]['joints'][0] for c in ('leg_l','leg_r') if c in source.chains]
    hips=hips if len(hips)==2 else None
    if not isinstance(torso_twist,(int,float)) or not 0<=torso_twist<=1:
        raise ValueError('torso_twist is a share from 0 (the torso turns with the hips) to 1 (with the shoulders)')
    grounded=rigid_leg_strategy=='grounded' and any(d.get('strategy')=='grounded' for d in directions.values())
    for f in range(bake.frames):
        sp,sq=frames_world[f]
        trunk_joint=torso_adaptation['target_chest']
        trunk_rotation=None
        if torso_adaptation['mode']=='landmarks':
            left,right=(source.chains[c]['joints'][0] for c in ('arm_l','arm_r'))
            shoulder_center=K.vscale(K.vadd(sp[left],sp[right]),.5)
            up=K.vsub(shoulder_center,sp[source_root])
            across=K.vsub(sp[right],sp[left])
            if torso_twist<1. and hips:
                # A rigid torso is the pelvis too. Following the shoulders' full twist swings the
                # hips with it (R6 hips sit a stud out, so a boxer's 70 degree shoulder turn
                # drags both feet off their spots); take only a share of the twist the spine adds.
                hip_line=K.vsub(sp[hips[1]],sp[hips[0]])
                if K.vlen(hip_line)>1e-6 and K.vlen(across)>1e-6:
                    across=K.vlerp(K.vscale(K.vnorm(hip_line),K.vlen(across)),across,torso_twist)
            if K.vlen(up)>1e-6 and K.vlen(K.vcross(up,across))>1e-6:
                # A multi-bone curved spine cannot be collapsed by copying only
                # its last bone's rotation. Fit the entire visible torso span.
                trunk_rotation=K.quat_from_dir_and_hint((0,1,0),up,(1,0,0),across)
                if torso_twist<1. and hips:
                    # ...and its hip line is the pelvis line. Rigid legs both reach the floor only
                    # from hips that are nearly level (a 12 degree roll puts one hip 0.4 studs
                    # lower, and the leg under it has to swing out 45 degrees). So the hip line
                    # comes first and keeps a little of its tilt; the spine gives the forward lean.
                    # (Legs standing close under the body cannot make up any difference at all: a
                    # rigid leg only gets shorter once it leans past 28 degrees.)
                    level=(across[0],across[1]*.15,across[2])
                    trunk_rotation=K.quat_from_dir_and_hint((1,0,0),level,(0,1,0),up)
        target_world={}
        pose={}
        for j in target.order:
            sj=mapping[j]
            desired=sq[sj]
            if j==trunk_joint and trunk_rotation is not None:
                desired=trunk_rotation
            d=directions.get(j)
            if d and d['target_offset'] and K.vlen(d['target_offset'])>1e-8:
                if d['source_end'] and d['source_end']!=sj:
                    rest_dir=K.vsub(source.pivot(d['source_end']),source.pivot(sj))
                    current_dir=K.vsub(sp[d['source_end']],sp[sj])
                    if d.get('source_mid'):
                        current_dir=_folded_arm_direction(sp[sj],sp[d['source_mid']],sp[d['source_end']])
                else:
                    rest_dir=d.get('source_rest_direction') or source.leaf_tail(sj)
                    current_dir=K.qrot(sq[sj],rest_dir) if rest_dir else None
                if rest_dir and current_dir and K.vlen(current_dir)>1e-8:
                    # Keep source twist; align different rest poses (T-pose vs arms-down).
                    desired=K.qmul(desired,K.q_from_to(d['target_offset'],rest_dir))
                    # Collapsed R6 limbs follow the shoulder-to-hand / hip-to-foot
                    # direction. They cannot preserve an elbow or knee bend.
                    if d['rigid']:
                        desired=K.qmul(K.q_from_to(K.qrot(desired,d['target_offset']),current_dir),desired)
            parent=target.parent(j)
            pose[j]=K.qnorm(K.qmul(K.qconj(target_world[parent]),desired)) if parent else K.qnorm(desired)
            target_world[j]=desired
        source_offset=K.vsub(sp[source_root],source.pivot(source_root))
        source_offset=(source_offset[0],source_offset[1]-floor['shift'],source_offset[2])
        root=list(K.vscale(source_offset,root_scale))
        if stance_legs:
            swung=max(swung,_swing_rigid_legs_clear(target,pose,target_world,root,stance_legs,stance_headings))
        if ground_mode=='prevent_penetration' and not grounded:
            if not target.raw['parts']:
                raise ValueError('Ground correction needs measured target part bounds; inspect the native rig')
            lift=max(0.,ground_correction(target,pose,root,list(target.raw['parts'])))
            correction_max=max(correction_max,lift)
            root[1]+=lift
        result.beats.append(Beat(id=f'f{f}',t=f/bake.fps,dur=0,ease='linear',joint_quaternions=pose,root_offset=root))
    grounding=None;performance=None
    if grounded:
        from . import leg_grounding
        contacts=source_contacts(source,frames_world,floor,bake.fps)
        frames=[b for b in result.beats]
        performed=dict(poses=[dict(b.joint_quaternions) for b in frames],roots=[list(b.root_offset) for b in frames])
        poses,roots,grounding=leg_grounding.ground(target,performed['poses'],performed['roots'],contacts,bake.fps,leg_style)
        if grounding.get('grounded'):
            for beat,pose,root in zip(frames,poses,roots):
                beat.joint_quaternions=pose;beat.root_offset=list(root)
            legs=[leg.joint for leg in leg_grounding.rigid_legs(target)]
            performance=leg_grounding.pack_performance(performed['poses'],performed['roots'],contacts,legs,leg_style)
    carry_events(result, event_program)
    result.gameplay_root_keys = [dict(time=f/program.fps, position=list(K.vscale(p, root_scale)))
                                for f, p in program.gameplay_root]
    result.metadata=preserve_metadata(plan,retarget=dict(source_rig=source.name,joint_map=mapping,direction_alignment=directions,
                                      root_scale=root_scale,ground_mode=ground_mode,max_ground_lift=correction_max,
                                      source_ground=floor,max_leg_swing_deg=round(swung,2),leg_grounding=grounding,

                                      rigid_arm_strategy=rigid_arm_strategy,
                                      torso_mode=torso_mode,torso_adaptation=torso_adaptation,
                                      rigid_leg_strategy=rigid_leg_strategy,effector_adaptation=effector_adaptation),
                         source_plan=plan.to_dict(),provenance=copy.deepcopy(plan.metadata.get('provenance',{})),
                         **({'performance':performance} if performance else {}),
                         contact_review='Recheck support, grips, collisions and timing on the actual destination model',
                         topology_limit=('Rigid R6 limbs approximate bent source limbs; no elbow/knee or finger articulation is invented'
                            if any(len(c['joints'])==1 for c in target.chains.values()) else
                            'Target proportions and omitted joints change contact placement; fit hands, feet and props on the destination'))
    return result
