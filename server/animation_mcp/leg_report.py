"""What the legs and the loop seam of a solved clip actually do, as numbers.

A block render at one angle hides most leg faults; these are the ones a player sees: feet that
skate while they stand, feet that hover or sink, rigid legs flung wide, legs passing through each
other, and a loop that jumps where it repeats. Everything is measured on the solved frames, in the
clip's own space (the game moves the root; a foot that stays put here stays put under a still root).
"""
from __future__ import annotations

import math

from . import kinematics as K
from .geometry import part_bottom, world_transforms

ON_FLOOR = 0.08      # studs: a lowest corner this close to the floor is standing on it
SLIDE_SPEED = 0.6    # studs per second a standing foot may creep before it counts as sliding
LONG_AXIS = (0.0, -1.0, 0.0)


def leg_joints(rig):
    """(side, joint that carries the sole, sole centre in that joint's rest frame) per leg."""
    out = []
    for side, chain in (('left', 'leg_l'), ('right', 'leg_r')):
        c = rig.chains.get(chain)
        if not c:
            continue
        joint = c['effector']
        offset = c.get('effector_offset') or rig.leaf_tail(joint) or (0.0, 0.0, 0.0)
        out.append((side, joint, tuple(offset), c['joints'][0]))
    return out


def _runs(flags):
    runs, start = [], None
    for i, on in enumerate(flags):
        if on and start is None:
            start = i
        if not on and start is not None:
            runs.append((start, i - 1)); start = None
    if start is not None:
        runs.append((start, len(flags) - 1))
    return runs


def frame_feet(rig, pose, root, legs=None):
    """Per leg at one frame: sole centre (world), lowest corner height above the floor, the leg's
    angle from vertical in degrees, and its heading on the floor."""
    legs = legs or leg_joints(rig)
    positions, rotations = world_transforms(rig, pose, root)
    floor = rig.raw.get('ground_y', 0) or 0
    out = {}
    for side, joint, offset, hip in legs:
        sole = K.vadd(positions[joint], K.qrot(rotations[joint], offset))
        bottom = part_bottom(rig, joint, positions[joint], rotations[joint]) - floor if rig.raw.get('parts', {}).get(joint) else sole[1] - floor
        hip_pos = positions[hip]
        # tilt of the part's own long axis (a hip pivot can sit to one side of the leg's centre line)
        axis = K.qrot(rotations[joint], LONG_AXIS)
        angle = math.degrees(math.acos(max(-1.0, min(1.0, -axis[1]))))
        out[side] = dict(sole=sole, height=bottom, angle=angle, hip=hip_pos, joint=joint)
    out['_root_rot'] = rotations[rig.root_joint]
    out['_root_pos'] = positions[rig.root_joint]
    return out


STEP_TRAVEL = 0.25   # studs: a declared foot move shorter than this is a pivot or a refit, not a step


def declared_moves(prog):
    """The spans in which the solve itself moves each foot (a step, a stance pivot, a straight leg
    sweeping up into a kick), by side: {'left': [(first, last)], 'right': [...]}. measure() treats a
    foot as not standing through the ones in which it really travels."""
    out = {}
    for step in getattr(prog, 'steps', None) or []:
        control = str(step.get('control', ''))
        frames = step.get('frames') or []
        if control.endswith('_foot') and len(frames) == 2:
            out.setdefault(control.split('_')[0], []).append((int(frames[0]), int(frames[1])))
    return out


def measure(rig, bake, loop=False, travel=None, moving=None):
    """Leg and seam measurements for a solved clip. Returns a dict; `summary(report)` prints it.
    travel: for an in-place loop, the root movement per cycle that was taken out (x, y, z). Its
    feet treadmill on purpose, so slide is measured on the floor moving under them at that rate.
    moving: declared_moves(prog), the spans in which the solve steps or sweeps a foot. A foot that
    travels STEP_TRAVEL or more in one of them is not standing there, however low it is (a kick's
    wind-up); one that shifts less (a stance pivot) still stands, and the shift counts as its slide."""
    legs = leg_joints(rig)
    if not legs:
        return dict(legs=None, note='rig declares no leg chains')
    fps, frames = bake.fps, bake.frames
    pose = getattr(bake, "pose", None) or (lambda f: {j: row[f] for j, row in bake.local_quats.items()})
    track = [frame_feet(rig, pose(f), bake.root_pos[f], legs) for f in range(frames)]
    report = dict(fps=fps, frames=frames, feet={})
    standing, airborne = {}, {}
    for side, joint, _, _ in legs:
        heights = [t[side]['height'] for t in track]
        angles = [t[side]['angle'] for t in track]
        soles = [t[side]['sole'] for t in track]
        if travel is not None and frames > 1:
            soles = [(p[0] + travel[0] * f / (frames - 1), p[1], p[2] + travel[2] * f / (frames - 1)) for f, p in enumerate(soles)]
        step = [0.0] + [math.hypot(soles[f][0] - soles[f - 1][0], soles[f][2] - soles[f - 1][2]) for f in range(1, frames)]
        busy = set()
        for a, b in (moving or {}).get(side, ()):
            a, b = max(0, a), min(frames - 1, b)
            if sum(step[a + 1:b + 1]) >= STEP_TRAVEL:
                busy.update(range(a, b + 1))
        on = [h <= ON_FLOOR and f not in busy for f, h in enumerate(heights)]
        standing[side] = on
        airborne[side] = [h > ON_FLOOR for h in heights]  # off the floor, as opposed to being moved along it
        # how far a leg leans while its foot stands: a kicking or swinging leg is not a stance
        stood = [(angles[f], f) for f in range(frames) if on[f]]
        slides, worst = [], 0.0
        for a, b in _runs(on):
            path = sum(math.hypot(soles[f + 1][0] - soles[f][0], soles[f + 1][2] - soles[f][2]) for f in range(a, b))
            drift = math.hypot(soles[b][0] - soles[a][0], soles[b][2] - soles[a][2])
            seconds = max(1, b - a) / fps
            if path > 0.05 and path / seconds > SLIDE_SPEED:
                slides.append(dict(frames=[a, b], path=round(path, 2), drift=round(drift, 2)))
            worst = max(worst, path)
        report['feet'][side] = dict(
            joint=joint,
            standing_frames=sum(on), standing_share=round(sum(on) / frames, 2),
            slide_while_standing=round(sum(s['path'] for s in slides), 2), worst_slide=round(worst, 2), slides=slides[:6],
            sink=round(-min(heights), 2) if min(heights) < -0.02 else 0.0,
            highest=round(max(heights), 2),
            angle_max=round(max(angles), 1), angle_mean=round(sum(angles) / frames, 1),
            angle_at_max_frame=angles.index(max(angles)),
            standing_angle_max=round(max(stood)[0], 1) if stood else 0.0,
            standing_angle_at_frame=max(stood)[1] if stood else None,
        )
    if len(legs) == 2:
        (ls, _, _, _), (rs, _, _, _) = legs
        spread, crossed, both_up = [], [], []
        for f, t in enumerate(track):
            inv = K.qconj(t['_root_rot'])
            l = K.qrot(inv, K.vsub(t[ls]['sole'], t['_root_pos']))
            r = K.qrot(inv, K.vsub(t[rs]['sole'], t['_root_pos']))
            spread.append(K.vdist(t[ls]['sole'], t[rs]['sole']))
            # canonical: +X is the character's right; the left sole should stay on the left
            crossed.append(r[0] - l[0] < 0.0)
            both_up.append(airborne[ls][f] and airborne[rs][f])
        report['stance'] = dict(
            spread_max=round(max(spread), 2), spread_mean=round(sum(spread) / frames, 2),
            crossed_frames=sum(crossed), crossed_runs=_runs(crossed)[:4],
            both_feet_up_frames=sum(both_up), both_feet_up_runs=_runs(both_up)[:4],
        )
    report['seam'] = seam(rig, bake) if loop else None
    report['findings'] = findings(report, loop)
    return report


def seam(rig, bake):
    """How far the last frame is from the first, in pose and in motion (a loop plays frame 0
    straight after the last frame's interval)."""
    end = bake.frames - 1
    if end < 3:
        return None
    pose_gap = {j: K.q_angle_deg(bake.local_quats[j][0], bake.local_quats[j][end]) for j in bake.joints}
    root_gap = K.vdist(bake.root_pos[0], bake.root_pos[end])
    # speed either side of the seam, degrees per frame: (end-1 -> end) against (0 -> 1)
    vel_gap = {}
    for j in bake.joints:
        q = bake.local_quats[j]
        before = K.qmul(K.qconj(q[end - 1]), q[end])
        after = K.qmul(K.qconj(q[0]), q[1])
        vel_gap[j] = K.q_angle_deg(before, after)
    root_before = K.vsub(bake.root_pos[end], bake.root_pos[end - 1])
    root_after = K.vsub(bake.root_pos[1], bake.root_pos[0])
    worst = max(pose_gap, key=pose_gap.get)
    worst_v = max(vel_gap, key=vel_gap.get)
    # how that joint's speed changes from frame to frame elsewhere in the clip: a foot strike or a
    # snap is as sharp as this anywhere, and is not a seam fault
    q = bake.local_quats[worst_v]
    inside = sorted(K.q_angle_deg(K.qmul(K.qconj(q[f - 1]), q[f]), K.qmul(K.qconj(q[f]), q[f + 1])) for f in range(1, end))
    usual = inside[int(0.9 * (len(inside) - 1))] if inside else 0.0
    return dict(pose_gap_deg=round(pose_gap[worst], 2), pose_gap_joint=worst, root_gap=round(root_gap, 3),
                velocity_gap_deg_per_frame=round(vel_gap[worst_v], 2), velocity_gap_joint=worst_v,
                usual_speed_change_deg_per_frame=round(usual, 2),
                root_velocity_gap=round(K.vdist(root_before, root_after) * bake.fps, 2))


def findings(report, loop=False, max_angle=35.0):
    out = []
    for side, foot in (report.get('feet') or {}).items():
        if foot['slide_while_standing'] > 0.25:
            out.append(f"{side} foot slides {foot['slide_while_standing']} studs while standing")
        if foot['sink'] > 0.1:
            out.append(f"{side} foot sinks {foot['sink']} studs into the floor")
        if foot.get('standing_angle_max', foot['angle_max']) > max_angle:
            out.append(f"{side} leg stands {foot.get('standing_angle_max', foot['angle_max'])} deg from vertical at "
                       f"f{foot.get('standing_angle_at_frame', foot['angle_at_max_frame'])} (rigid legs read as splayed past about {max_angle:g})")
    stance = report.get('stance')
    if stance:
        if stance['crossed_frames']:
            out.append(f"feet cross for {stance['crossed_frames']} frames")
    seam_ = report.get('seam')
    if loop and seam_:
        if seam_['pose_gap_deg'] > 1.5 or seam_['root_gap'] > 0.02:
            out.append(f"loop seam jumps {seam_['pose_gap_deg']} deg at {seam_['pose_gap_joint']} and {seam_['root_gap']} studs at the root")
        if seam_['velocity_gap_deg_per_frame'] > max(2.0, 2.0 * seam_.get('usual_speed_change_deg_per_frame', 0.0)):
            out.append(f"loop seam changes speed by {seam_['velocity_gap_deg_per_frame']} deg/frame at {seam_['velocity_gap_joint']}")
    return out


def summary(report, name=''):
    """A few dense lines an agent can read at a glance."""
    if not report.get('feet'):
        return f"{name}: no legs measured"
    lines = [f"{name} {report['frames']}f@{report['fps']}"]
    for side, foot in report['feet'].items():
        lines.append(f"  {side:5} stands {int(foot['standing_share'] * 100)}%  slide {foot['slide_while_standing']} (worst run {foot['worst_slide']})  "
                     f"sink {foot['sink']}  max off floor {foot['highest']}  leg angle mean {foot['angle_mean']} max {foot['angle_max']}@f{foot['angle_at_max_frame']}"
                     + (f" (standing max {foot['standing_angle_max']}@f{foot['standing_angle_at_frame']})"
                        if foot.get('standing_angle_at_frame') is not None and foot['standing_angle_max'] != foot['angle_max'] else ""))
    stance = report.get('stance')
    if stance:
        lines.append(f"  stance spread mean {stance['spread_mean']} max {stance['spread_max']}  crossed {stance['crossed_frames']}f  both feet up {stance['both_feet_up_frames']}f")
    if report.get('seam'):
        s = report['seam']
        lines.append(f"  seam pose gap {s['pose_gap_deg']} deg ({s['pose_gap_joint']})  root gap {s['root_gap']}  speed change {s['velocity_gap_deg_per_frame']} deg/f at {s['velocity_gap_joint']} (elsewhere in the clip up to {s.get('usual_speed_change_deg_per_frame', 0)})")
    for f in report.get('findings', []):
        lines.append(f"  ! {f}")
    return '\n'.join(lines)
