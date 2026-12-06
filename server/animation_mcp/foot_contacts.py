"""Measured planted points, bounded pelvis support and explicit contact evidence.

These controls do not infer a gait or mass distribution. Rigid limbs retain their
length; incompatible plants remain visible failures instead of being stretched.
"""
from __future__ import annotations

import math
from . import kinematics as K
from .constraints import contact_fade


def sole_geometry(rig, chain):
    """Canonical rest-space contact offset and measured part orientation."""
    eff = chain['effector']
    part = rig.raw.get('parts', {}).get(eff)
    if not part:
        return tuple(chain.get('effector_offset', (0, 0, 0))), K.IDENTITY
    rest = part.get('rest_cframe')
    q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    offset = K.vadd(K.vsub(part['center'], rig.pivot(eff)), K.qrot(q, (0, -part['size'][1]/2, 0)))
    return offset, q


def resolve_locks(rig, prog, world_pos, world_rot):
    """Capture all anchors from the same pre-contact performance, in list order."""
    contacts = []
    for i, lock in enumerate(prog.locks):
        if not 0 <= lock.start <= lock.end < prog.frames:
            raise ValueError('Foot lock must lie within the compiled clip')
        chain = rig.chains[lock.chain]
        eff = chain['effector']
        offset, rest_q = sole_geometry(rig, chain)
        if lock.effector_offset is not None:
            offset = tuple(lock.effector_offset)
        rigid = len(chain['joints']) == 1
        if rigid and K.vlen(offset) < 1e-8:
            raise ValueError('Rigid foot lock requires a nonzero measured contact offset')
        # Clamp in seconds before multiplication: a finite long fade can exceed
        # floating-point range when multiplied by FPS, despite its valid span.
        capture = lock.end if lock.fade_in >= (lock.end-lock.start)/prog.fps else (
            lock.start + math.ceil(lock.fade_in * prog.fps - 1e-9))
        q = world_rot[capture][eff]
        vertices = None
        if lock.contact_point == 'support':
            from .rigid_support import support_point
            measured_offset,vertices = support_point(rig,eff,q)
            if lock.effector_offset is None:offset=measured_offset
        anchor = tuple(lock.anchor) if lock.anchor is not None else K.vadd(world_pos[capture][eff], K.qrot(q, offset))
        if lock.ground_y is not None:
            anchor = (anchor[0], lock.ground_y, anchor[2])
        orientation = ('free' if rigid else 'flat') if lock.orientation == 'auto' else lock.orientation
        if orientation == 'flat':
            forward = K.qrot(K.qmul(q, rest_q), (0, 0, -1))
            yaw = math.atan2(-forward[0], -forward[2])
            q = K.qmul(K.q_axis_angle((0, 1, 0), yaw), K.qconj(rest_q))
        contacts.append(dict(id=f'foot_lock_{i}_{lock.chain}', kind='position' if orientation == 'free' else 'grip',
            chain=lock.chain, start=lock.start, end=lock.end, offset=anchor, quaternion=q,
            effector_offset=offset, fade_in=lock.fade_in, fade_out=lock.fade_out,
            tolerance=lock.tolerance, preserve_bend=True, preserve_orientation=True,
            root_adjustment=lock.root_adjustment, max_root_adjustment=lock.max_root_adjustment,
            root_smooth_seconds=lock.root_smooth_seconds,
            swing_clearance=lock.swing_clearance,
            source='foot_lock', anchor_frame=capture, orientation=orientation,
            contact_point=lock.contact_point, support_vertices=vertices))
    return contacts


def _height_interval(hip, target, lengths, rigid):
    """Nearest above/below-target reachable height branch; no limb stretching."""
    d = K.vsub(hip, target)
    horizontal = d[0]*d[0] + d[2]*d[2]
    reach = lengths[0] if rigid else sum(lengths)*.9999
    if horizontal > reach*reach:
        return None  # Vertical root correction cannot repair horizontal reach.
    outer = math.sqrt(max(0., reach*reach-horizontal))
    if rigid:
        y = (outer if d[1] >= 0 else -outer) - d[1]
        return y, y
    inner_reach = abs(lengths[0]-lengths[1])*1.0001 + 1e-6
    inner = math.sqrt(max(0., inner_reach*inner_reach-horizontal))
    if d[1] >= 0:
        return inner-d[1], outer-d[1]
    return -outer-d[1], -inner-d[1]


def adjust_root_height(rig, prog, contacts, world_pos, world_rot, root_offsets):
    """Project pelvis height into simultaneous support intervals, within the cap.

    A conflicting set receives the least-squares height compromise. The final
    contact solver still reports its actual failures. Acquisition/release relaxes
    each interval towards the authored height using the same quintic envelope.
    """
    shifts = [0.] * prog.frames
    for f in range(prog.frames):
        if any(c['root_adjustment'] in ('translate','pose') and c['start']<=f<=c['end'] and contact_fade(c,f,prog.fps)>1e-10 for c in contacts):
            continue  # Simultaneous rigid supports use the complete vector fit.
        intervals = []
        caps = []
        for c in contacts:
            if c['root_adjustment'] != 'vertical' or not c['start'] <= f <= c['end']:
                continue
            fade = contact_fade(c, f, prog.fps)
            if fade <= 1e-10:
                continue
            chain = rig.chains[c['chain']]
            rigid = len(chain['joints']) == 1
            target = c['offset']
            if not rigid:
                q = world_rot[f][chain['effector']] if c['kind'] == 'position' else c['quaternion']
                target = K.vsub(target, K.qrot(q, c['effector_offset']))
            lengths = [K.vlen(c['effector_offset'])] if rigid else chain['lengths']
            interval = _height_interval(world_pos[f][chain['joints'][0]], target, lengths, rigid)
            caps.append(c['max_root_adjustment'])
            if interval is not None:
                lo, hi = interval
                intervals.append((lo*fade if lo > 0 else lo, hi*fade if hi < 0 else hi, fade*fade))
        if not intervals:
            continue
        cap = min(caps)
        lo = max(-cap, max(a for a, _, _ in intervals))
        hi = min(cap, min(b for _, b, _ in intervals))
        if lo <= hi:
            shift = max(lo, min(hi, 0.))
        else:
            # Convex one-dimensional distance-to-interval objective; deterministic
            # and order independent even for two incompatible rigid supports.
            a, b = -cap, cap
            for _ in range(48):
                x = (a+b)/2
                slope = sum(w*(x-max(l, min(h, x))) for l, h, w in intervals)
                if slope > 0:
                    b = x
                else:
                    a = x
            shift = (a+b)/2
        shifts[f] = shift
        root_offsets[f] = K.vadd(root_offsets[f], (0, shift, 0))
    return shifts


def adjust_rigid_root(rig,prog,contacts,world_pos,root_offsets,world_rot=None):
    from .rigid_support import closest_rigid_translation,pose_rigid_translation,rotation_above_plane,part_vertices,fair_rigid_translations
    fitted={};shifts=[(0.,0.,0.) for _ in range(prog.frames)]
    for f in range(prog.frames):
        active=[c for c in contacts if c['start']<=f<=c['end'] and contact_fade(c,f,prog.fps)>1e-10]
        drivers=[c for c in active if c['root_adjustment'] in ('translate','pose')]
        if not drivers:continue
        if any(len(rig.chains[c['chain']]['joints'])!=1 for c in active):
            raise ValueError('translate/pose root fitting requires all simultaneous foot locks to use rigid chains')
        spheres=[];preferences=[];pose_mode=any(c['root_adjustment']=='pose' for c in drivers)
        for c in active:
            hip=world_pos[f][rig.chains[c['chain']]['joints'][0]]
            center=K.vsub(c['offset'],hip)
            current=K.vlen(center);radius=K.vlen(c['effector_offset'])
            fade=contact_fade(c,f,prog.fps)
            spheres.append((center,current+fade*(radius-current)))
            if pose_mode:
                eff=rig.chains[c['chain']]['effector'];q=world_rot[f][eff]
                if c['support_vertices']:
                    q,_=rotation_above_plane(q,[K.vsub(v,c['effector_offset']) for v in c['support_vertices']],0.)
                preferences.append(K.vscale(K.vsub(center,K.qrot(q,c['effector_offset'])),fade))
        cap=min(c['max_root_adjustment'] for c in drivers)
        if pose_mode:
            preferred=tuple(sum(p[i] for p in preferences)/len(preferences) for i in range(3))
            planted={rig.chains[c['chain']]['effector'] for c in active}
            free=[j for j in rig.raw.get('parts',{}) if j not in planted]
            minimum_y=None
            if free:
                low=min(world_pos[f][j][1]+K.qrot(world_rot[f][j],v)[1] for j in free for v in part_vertices(rig,j))
                minimum_y=rig.raw.get('ground_y',0)-low
            shift=pose_rigid_translation(spheres,cap,preferred,minimum_y)
            fitted[f]=dict(spheres=spheres,cap=cap,minimum_y=minimum_y,
                smooth_seconds=min(c.get('root_smooth_seconds',.08) for c in drivers if c['root_adjustment']=='pose'))
        else:shift=closest_rigid_translation(spheres,cap)
        shifts[f]=shift
    # A faded contact starts/ends at zero correction. Include that fixed sample
    # and one adjacent sample when smoothing, so the first nonzero pose is not
    # incorrectly frozen and its velocity can join the unchanged performance.
    # These entries supply boundary conditions; they never extend root edits.
    for c in contacts:
        if c['root_adjustment']!='pose' or c['root_smooth_seconds']<=0:continue
        boundaries=[]
        if c['fade_in']>0:boundaries.extend((c['start']-1,c['start']))
        if c['fade_out']>0:boundaries.extend((c['end'],c['end']+1))
        for f in boundaries:
            if not 0<=f<prog.frames or f in fitted or K.vlen(shifts[f])>1e-12:continue
            if any(d['root_adjustment'] in ('vertical','translate') and d['start']<=f<=d['end']
                   and contact_fade(d,f,prog.fps)>1e-10 for d in contacts):continue
            fitted[f]=dict(spheres=[],cap=0.,minimum_y=None,
                smooth_seconds=c['root_smooth_seconds'],fixed=True)
    shifts=fair_rigid_translations(fitted,shifts,prog.fps,prog.loop)
    for f,shift in enumerate(shifts):root_offsets[f]=K.vadd(root_offsets[f],shift)


def contact_metrics(rig, prog, bake, contacts):
    """Three-dimensional destination drift, including lost vertical support."""
    from .geometry import world_transforms
    points = {c['id']: [] for c in contacts}
    for f in range(bake.frames):
        active = [c for c in contacts if c['start'] <= f <= c['end'] and contact_fade(c, f, prog.fps) >= 1.-1e-8]
        if not active:
            continue
        wp, wq = world_transforms(rig, {j: bake.local_quats[j][f] for j in rig.order}, bake.root_pos[f])
        for c in active:
            eff = rig.chains[c['chain']]['effector']
            actual = K.vadd(wp[eff], K.qrot(wq[eff], c['effector_offset']))
            points[c['id']].append(K.vsub(actual, c['offset']))
    return [dict(id=c['id'], chain=c['chain'], start=c['start'], end=c['end'], anchor_frame=c['anchor_frame'],
        anchor=list(c['offset']), effector_offset=list(c['effector_offset']), full_strength_frames=len(points[c['id']]),
        max_horizontal_drift=max((math.hypot(p[0], p[2]) for p in points[c['id']]), default=0.),
        max_vertical_drift=max((abs(p[1]) for p in points[c['id']]), default=0.),
        max_error=max((K.vlen(p) for p in points[c['id']]), default=0.), tolerance=c['tolerance']) for c in contacts]


def correction_motion(original,adjusted,fps,start,end,loop=False):
    """Measure added body motion, including available acquisition/release edges."""
    lo=max(0,start-1);hi=min(len(original)-1,end+1)
    differences=[K.vsub(adjusted[f],original[f]) for f in range(lo,hi+1)]
    velocities=[(lo+i+1,K.vscale(K.vsub(b,a),fps)) for i,(a,b) in enumerate(zip(differences,differences[1:]))]
    speed=max(((f,K.vlen(v)) for f,v in velocities),key=lambda row:row[1],default=(lo,0.))
    acceleration=max(((g,K.vdist(a,b)*fps) for (_,a),(g,b) in zip(velocities,velocities[1:])),
        key=lambda row:row[1],default=(lo,0.))
    seam=None
    if loop and len(original)>1 and (lo==0 or hi==len(original)-1):
        delta=lambda f:K.vsub(adjusted[f],original[f])
        incoming=K.vscale(K.vsub(delta(-1),delta(-2)),fps)
        outgoing=K.vscale(K.vsub(delta(1),delta(0)),fps)
        error=K.vdist(incoming,outgoing)
        speed=max((speed,(len(original)-1,K.vlen(incoming)),(1,K.vlen(outgoing))),key=lambda row:row[1])
        seam=dict(position_error=K.vdist(delta(-1),delta(0)),velocity_error=error,
                  equivalent_acceleration=error*fps,frame=0,last_frame=len(original)-1)
        if seam['equivalent_acceleration']>acceleration[1]:acceleration=(0,seam['equivalent_acceleration'])
    result=dict(peak_speed=speed[1],speed_frame=speed[0],peak_acceleration=acceleration[1],acceleration_frame=acceleration[0],
        peak_step=speed[1]/fps,start=lo,end=hi,
        scope='Added root correction relative to the pre-contact action, including adjacent available boundary samples; studs, studs/s and studs/s^2')
    if seam is not None:
        result['loop_seam']=seam
        result['scope']+='; loop seam acceleration compares the last and first interval velocities, with endpoint displacement reported separately (no extra frame at the duplicate endpoint)'
    return result


def compensate_articulated_feet(rig, shifts, original_pos, original_rot, local, root_offsets):
    """Keep the authored swing path when the pelvis moves down for support.

    Without this counter-motion, lowering the pelvis can push the *other* foot
    through the floor even though the declared planted point passes. A rigid R6
    leg has no knee to absorb the height change and is deliberately left rigid.
    """
    from .geometry import world_transforms
    from .constraints import pose_bend_pole
    skipped, previous_poles = [], {}
    for f, shift in enumerate(shifts):
        if shift >= -1e-10:
            continue
        wp, wq = world_transforms(rig, local[f], root_offsets[f])
        for name in ('leg_l', 'leg_r'):
            chain = rig.chains.get(name)
            if not chain or len(chain['joints']) != 2:
                continue
            upper, lower = chain['joints']
            eff = chain['effector']
            target = original_pos[f][eff]
            l1, l2 = chain['lengths']
            reach = K.vdist(wp[upper], target)
            if reach > l1+l2+1e-8 or reach < abs(l1-l2)-1e-8:
                skipped.append(dict(frame=f, chain=name, reason='Authored swing position is outside adjusted hip reach'))
                continue
            parent = rig.parent(upper)
            parent_q = wq[parent] if parent else K.IDENTITY
            previous = previous_poles.get(name)
            pole, local_pole = pose_bend_pole(rig, chain, original_pos[f], original_rot[f],
                previous[1] if previous and previous[0] == f-1 else None)
            previous_poles[name] = (f, local_pole)
            rest1 = K.vnorm(K.vsub(rig.pivot(lower), rig.pivot(upper)))
            rest2 = K.vnorm(K.vsub(rig.pivot(eff), rig.pivot(lower)))
            qu, ql, _ = K.two_bone_ik(wp[upper], target, l1, l2, pole, rest_dir=rest1,
                bend_hint_world=K.qrot(original_rot[f][upper], (1,0,0)))
            ql = K.qmul(ql, K.q_from_to(rest2, rest1))
            qu = K.qmul(K.q_from_to(K.qrot(original_rot[f][upper], rest1), K.qrot(qu, rest1)), original_rot[f][upper])
            ql = K.qmul(K.q_from_to(K.qrot(original_rot[f][lower], rest2), K.qrot(ql, rest2)), original_rot[f][lower])
            local[f][upper] = K.qnorm(K.qmul(K.qconj(parent_q), qu))
            local[f][lower] = K.qnorm(K.qmul(K.qconj(qu), ql))
            local[f][eff] = K.qnorm(K.qmul(K.qconj(ql), original_rot[f][eff]))
            wp, wq = world_transforms(rig, local[f], root_offsets[f])
    return skipped
