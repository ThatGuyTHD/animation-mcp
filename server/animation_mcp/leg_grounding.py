"""Stand a performed clip on rigid legs.

A motion-capture or generated performance arrives with bent knees: a soft-kneed guard, a lunge, a
crouch. A rigid R6 leg cannot bend, so laying it along the hip-to-foot line of each frame gives legs
flung wide, feet that skate while they are meant to stand, and feet at different heights. This pass
rebuilds the legs and the pelvis placement from what the performance says the feet do:

  - contacts: the frames each foot stands (measured on the source skeleton: low and slow);
  - a standing foot is given one spot on the floor for its whole contact and stays on it: the leg
    aims at the spot, its heading holds while the body turns above it, and the pelvis is placed
    where rigid legs of the right length reach the spots (as near the performed pelvis as that
    allows; mostly a change of height);
  - the stance is drawn for rigid legs: a standing leg's tilt is compressed toward a limit, since a
    human stance copied by angle reads as the splits. A rigid body cannot crouch (a leg has to
    tilt past 40 degrees before the pelvis sinks at all), so a crouch is shown by spreading the
    legs with its depth, not by chasing the performed height;
  - a foot the pelvis walks away from steps to a new spot instead of stretching;
  - a leg in the air keeps the performance (kicks, steps, knockbacks) and is swung clear of the floor.

It works on frames (pose per frame, pelvis position per frame, contact mask per foot), so it can be
re-run after anything that moves the pelvis: a trim, a travel limit, a loop cut.
"""
from __future__ import annotations

import math

from . import kinematics as K
from .geometry import part_bottom

STYLE = dict(
    knee_deg=4.0,           # a standing leg tilted less than this keeps its angle
    plant_limit_deg=12.0,   # ...and beyond it is compressed toward this tilt: the stance. Measured in
                            # the first game build at 28: each leg stood 21-28 degrees out, feet 2.85
                            # studs apart, and the user called it "still super split apart"
    stride_knee_deg=18.0,   # the same pair for the lean along the body's travel while a foot is walked
    stride_limit_deg=32.0,  # over: a stride has to swing the leg from ahead of the hip to behind it
    crouch_from=0.45,       # studs (2-stud leg) the performed pelvis may sink before it counts as a crouch
    crouch_full=1.2,        # ...and the depth that reads as a full crouch
    crouch_limit_deg=28.0,  # how wide a full crouch spreads the legs
    stretch_limit_deg=34.0, # a planted leg the body turns or travels away from past this tilt steps
    step_frames=3,          # frames such a step takes
    step_gap_frames=12,     # a gap this short between two contacts of a foot is travelled as a step
    step_lift=0.12,         # studs the stepping sole rises mid-step
    swing_lift=0.1,         # studs a leg swinging between two contacts clears the floor by, mid-swing
    blend_frames=4,         # frames a leg takes to arrive on, and leave, its spot
    min_gap=1.02,           # studs between two standing soles (a rigid leg is this wide)
    twist_limit_deg=50.0,   # how far a planted leg's heading may stay behind the turning body
    clearance=0.02,         # studs a free leg's lowest corner keeps above the floor
    sink=0.05,              # studs a planted leg's corner may sit in the floor before the body is lifted
    pelvis_smooth_frames=2, # frames either side over which the pelvis's change from the legs is eased
    level_tolerance=0.07,   # studs two standing legs may disagree in height before a spot is moved
    free_limit_deg=70.0,    # a free leg swings at most this far to clear the floor
    reach_limit_deg=50.0,   # past this tilt a planted leg pulls the pelvis along instead of stretching
    nudge=0.45,             # studs the pelvis may move off the performance to even two planted legs out
)
LONG_AXIS = (0.0, -1.0, 0.0)
FORWARD = (0.0, 0.0, -1.0)


# ---------------------------------------------------------------------------------------- contacts
def detect_contacts(heights, speeds, leg_length, fps, *, height_share=0.11, speed_share=0.45, min_frames=3, fill_frames=3):
    """Standing mask for one foot. heights: the foot joint above where it rests on the floor;
    speeds: its horizontal speed (units per second). Thresholds are shares of the leg length, with
    hysteresis: a foot counts as standing once low and slow, and stays so until clearly neither.
    Generated motion skates a little even where it stands, so the speed limit is generous; a foot
    the body leaves behind is caught later, by the stretch limit."""
    h_on, h_off = height_share * leg_length, height_share * 1.6 * leg_length
    v_on, v_off = speed_share * leg_length, speed_share * 1.8 * leg_length
    mask, on = [], False
    for h, v in zip(heights, speeds):
        on = (h < h_off and v < v_off) if on else (h < h_on and v < v_on)
        mask.append(on)
    return clean_mask(mask, min_frames, fill_frames)


def clean_mask(mask, min_frames=3, fill_frames=3):
    """Close gaps of at most fill_frames, then drop contacts shorter than min_frames (not at the ends)."""
    mask = list(mask)
    n = len(mask)
    i = 0
    while i < n:
        if not mask[i]:
            j = i
            while j < n and not mask[j]:
                j += 1
            if 0 < i and j < n and j - i <= fill_frames:
                mask[i:j] = [True] * (j - i)
            i = j
        else:
            i += 1
    for a, b in runs(mask):
        if b - a + 1 < min_frames and not (a == 0 or b == n - 1):
            mask[a:b + 1] = [False] * (b - a + 1)
    return mask


def runs(mask):
    out, start = [], None
    for i, on in enumerate(mask):
        if on and start is None:
            start = i
        if not on and start is not None:
            out.append((start, i - 1)); start = None
    if start is not None:
        out.append((start, len(mask) - 1))
    return out


def mask_text(mask):
    return ''.join('1' if m else '0' for m in mask)


def mask_from(text, frames):
    mask = [c == '1' for c in text][:frames]
    return mask + [mask[-1] if mask else False] * (frames - len(mask))


# ---------------------------------------------------------------------------------------- helpers
def _smooth(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def _yaw(v):
    return math.atan2(v[0], -v[2])


def _wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def _tilt(q):
    axis = K.qrot(q, LONG_AXIS)
    return math.acos(max(-1.0, min(1.0, -axis[1]))), axis


def _with_tilt(q, angle, heading):
    """q turned so its long axis leans `angle` from straight down toward `heading` (unit, flat)."""
    _, axis = _tilt(q)
    aim = (heading[0] * math.sin(angle), -math.cos(angle), heading[2] * math.sin(angle))
    return K.qnorm(K.qmul(K.q_from_to(axis, aim), q))


def soften(angle, knee, limit):
    """Tilt kept below the knee, compressed toward the limit beyond it (radians)."""
    if angle <= knee or limit <= knee:
        return min(angle, max(knee, limit))
    span = limit - knee
    return knee + span * (1 - math.exp(-(angle - knee) / span))


def _solve3(a, b):
    """Solve the 3x3 system a x = b."""
    (a00, a01, a02), (a10, a11, a12), (a20, a21, a22) = a
    det = a00 * (a11 * a22 - a12 * a21) - a01 * (a10 * a22 - a12 * a20) + a02 * (a10 * a21 - a11 * a20)
    if abs(det) < 1e-12:
        return (0.0, 0.0, 0.0)
    x = (b[0] * (a11 * a22 - a12 * a21) - a01 * (b[1] * a22 - a12 * b[2]) + a02 * (b[1] * a21 - a11 * b[2])) / det
    y = (a00 * (b[1] * a22 - a12 * b[2]) - b[0] * (a10 * a22 - a12 * a20) + a02 * (a10 * b[2] - b[1] * a20)) / det
    z = (a00 * (a11 * b[2] - b[1] * a21) - a01 * (a10 * b[2] - b[1] * a20) + b[0] * (a10 * a21 - a11 * a20)) / det
    return (x, y, z)


class _Leg:
    """One rigid leg: where it hangs from the pelvis and where its sole is."""

    def __init__(self, rig, side, chain):
        self.side = side
        self.joint = chain['joints'][0]
        self.sole = tuple(chain['effector_offset'])            # sole centre from the hip pivot, rest frame
        self.reach = K.vlen(self.sole)
        self.hang = K.vsub(rig.pivot(self.joint), rig.pivot(rig.root_joint))  # hip pivot from the pelvis pivot
        self.rig = rig
        self.out = (1.0, 0.0, 0.0) if self.hang[0] >= 0 else (-1.0, 0.0, 0.0)  # outward, in the body's frame

    def bottom(self, hip, q):
        return part_bottom(self.rig, self.joint, hip, q)

    def sole_at(self, hip, q):
        return K.vadd(hip, K.qrot(q, self.sole))

    def lift(self, q):
        """How far the sole centre sits above the leg's lowest corner at this rotation."""
        origin = (0.0, 0.0, 0.0)
        return self.sole_at(origin, q)[1] - self.bottom(origin, q)


def rigid_legs(rig):
    legs = []
    for side, name in (('left', 'leg_l'), ('right', 'leg_r')):
        chain = rig.chains.get(name)
        if not chain or len(chain['joints']) != 1 or not rig.raw.get('parts', {}).get(chain['joints'][0]):
            return []
        if rig.parent(chain['joints'][0]) != rig.root_joint:
            return []
        legs.append(_Leg(rig, side, chain))
    return legs


def _clear(leg, hip, q, level, limit, torso_q, going=None):
    """A free leg swung further out until its lowest corner is above `level`: along the way its
    foot is travelling (a stepping leg swings through like a pendulum, it does not kick out
    sideways), else along its own lean, else outward."""
    if leg.bottom(hip, q) >= level:
        return q
    angle, axis = _tilt(q)
    flat = (axis[0], 0.0, axis[2])
    if going is not None:
        # keep the leg on the side of vertical it already leans to along the travel line
        along = flat[0] * going[0] + flat[2] * going[2]
        heading = going if along >= -0.02 else (-going[0], 0.0, -going[2])
    elif K.vlen(flat) > 0.05:
        heading = K.vnorm(flat)
    else:
        side_out = K.qrot(torso_q, leg.out)
        heading = K.vnorm((side_out[0], 0.0, side_out[2]))
    low, high = angle, max(angle, limit)
    if leg.bottom(hip, _with_tilt(q, high, heading)) < level:
        return _with_tilt(q, high, heading)
    for _ in range(16):
        middle = (low + high) / 2
        if leg.bottom(hip, _with_tilt(q, middle, heading)) < level:
            low = middle
        else:
            high = middle
    return _with_tilt(q, high, heading)


# ---------------------------------------------------------------------------------------- the pass
def ground(rig, poses, roots, contacts, fps=0, style=None, spots=None):
    """Rebuild rigid legs and pelvis placement for a per-frame clip.

    poses: list of {joint: local quaternion}; roots: list of pelvis offsets (root joint translation);
    contacts: {'left': [bool per frame], 'right': [...]}; spots: optional {side: [{frame: f,
    at: [x, z]}]} puts the contact that covers frame f on that spot. Returns (poses, roots, report);
    inputs are not modified. A rig without two measured rigid legs under its root joint is
    returned unchanged."""
    s = dict(STYLE); s.update(style or {})
    legs = rigid_legs(rig)
    n = len(poses)
    if not legs or n == 0:
        return poses, roots, dict(grounded=False, reason='needs two measured rigid legs under the root joint')
    floor = float(rig.raw.get('ground_y', 0) or 0)
    root_joint = rig.root_joint
    pivot = rig.pivot(root_joint)
    scale = legs[0].reach / math.hypot(0.5, 2.0)          # style distances are written for a 2-stud leg
    knee, limit = math.radians(s['knee_deg']), math.radians(s['plant_limit_deg'])
    crouch_limit = math.radians(s['crouch_limit_deg'])
    blend = max(1, int(s['blend_frames']))
    step_frames = max(1, int(s['step_frames']))
    step_gap = max(step_frames, int(s['step_gap_frames']))
    step_lift = s['step_lift'] * scale
    s_sink = s['sink'] * scale
    swing_lift = s['swing_lift'] * scale

    torso = [K.qnorm(tuple(poses[f].get(root_joint, K.IDENTITY))) for f in range(n)]
    pelvis = [K.vadd(pivot, tuple(roots[f])) for f in range(n)]
    hang = {leg.side: [K.qrot(torso[f], leg.hang) for f in range(n)] for leg in legs}
    masks = {}
    for leg in legs:
        mask = [bool(v) for v in (contacts.get(leg.side) or [])][:n]
        masks[leg.side] = mask + [False] * (n - len(mask))

    # how much each frame is "on the floor" for a leg: 1 inside a contact, easing out around it
    near = {}
    for leg in legs:
        reach_frames = blend * 2
        w = [0.0] * n
        for a, b in runs(masks[leg.side]):
            for f in range(max(0, a - reach_frames), min(n, b + reach_frames + 1)):
                d = 0 if a <= f <= b else (a - f if f < a else f - b)
                w[f] = max(w[f], _smooth(1 - d / (reach_frames + 1)))
        near[leg.side] = w

    # how deep the performance crouches (a soft-kneed stance is not a crouch)
    stand = pivot[1]
    allowance, full = s['crouch_from'] * scale, s['crouch_full'] * scale
    crouch = [_smooth((stand - pelvis[f][1] - allowance) / max(1e-6, full - allowance)) for f in range(n)]

    # How far the pelvis travels over each contact, and which way. A foot the body walks over has
    # to swing from ahead of the hip to behind it: that tilt, along the travel, is the stride and
    # is kept. Everything else a standing leg leans (sideways, or any way when the body stays put)
    # is the stance, and is drawn narrow.
    stride = {}
    for leg in legs:
        row = [((0.0, 0.0, 0.0), 0.0)] * n
        spans = runs(masks[leg.side])
        for i, (a, b) in enumerate(spans):
            dx, dz = pelvis[b][0] - pelvis[a][0], pelvis[b][2] - pelvis[a][2]
            far_gone = math.hypot(dx, dz)
            walking = _smooth((far_gone - 0.4 * scale) / (0.8 * scale))
            way = (dx / far_gone, 0.0, dz / far_gone) if far_gone > 1e-6 else (0.0, 0.0, 0.0)
            lo = 0 if i == 0 else (spans[i - 1][1] + a) // 2 + 1
            hi = n - 1 if i == len(spans) - 1 else (b + spans[i + 1][0]) // 2
            for f in range(lo, hi + 1):
                row[f] = (way, walking)
        stride[leg.side] = row
    stride_knee, stride_limit = math.radians(s['stride_knee_deg']), math.radians(s['stride_limit_deg'])

    # the legs the rigid body aims for: a standing leg's tilt is compressed; a crouch spreads it
    shaped = {}
    for leg in legs:
        out = []
        last_heading = None
        for f in range(n):
            world = K.qnorm(K.qmul(torso[f], tuple(poses[f].get(leg.joint, K.IDENTITY))))
            angle, axis = _tilt(world)
            flat = (axis[0], 0.0, axis[2])
            if K.vlen(flat) > 0.05:
                last_heading = K.vnorm(flat)
            heading = last_heading
            if heading is None:
                side_out = K.qrot(torso[f], leg.out)
                heading = K.vnorm((side_out[0], 0.0, side_out[2]))
            w = near[leg.side][f]
            if w > 0:
                way, walking = stride[leg.side][f]
                # the lean as a flat vector (its length is the sine of the tilt), split along and across the travel
                along = flat[0] * way[0] + flat[2] * way[2]
                across = (flat[0] - along * way[0], 0.0, flat[2] - along * way[2])
                along_angle = math.asin(max(-1.0, min(1.0, along)))
                kept_along = math.copysign(soften(abs(along_angle), knee + (stride_knee - knee) * walking,
                                                  limit + (stride_limit - limit) * walking), along_angle)
                across_size = K.vlen(across)
                across_angle = soften(math.asin(min(1.0, across_size)), knee, limit)
                lean = (way[0] * math.sin(kept_along), 0.0, way[2] * math.sin(kept_along))
                if across_size > 1e-9:
                    lean = K.vadd(lean, K.vscale(across, math.sin(across_angle) / across_size))
                size = min(1.0, K.vlen(lean))
                target, aim_to = math.asin(size), (K.vnorm(lean) if size > 1e-6 else heading)
                if crouch_limit * crouch[f] > target:
                    target, aim_to = crouch_limit * crouch[f], heading
                world = K.qslerp(world, _with_tilt(world, target, aim_to), w)
            out.append(world)
        shaped[leg.side] = out

    def under_legs(leg, f, pelvis_at):
        """Where the sole stands if the leg keeps its shaped pose under this pelvis (x, z)."""
        sole = leg.sole_at(K.vadd(pelvis_at, hang[leg.side][f]), shaped[leg.side][f])
        return (sole[0], sole[2])

    def median_spot(points):
        xs = sorted(p[0] for p in points); zs = sorted(p[1] for p in points)
        return [xs[len(xs) // 2], zs[len(zs) // 2]]

    def heading_over(leg, a, b):
        yaws = [_yaw(K.qrot(shaped[leg.side][f], FORWARD)) for f in range(a, b + 1)]
        base = yaws[len(yaws) // 2]
        return base + sum(_wrap(y - base) for y in yaws) / len(yaws)

    # one spot on the floor per contact, where the performance stands the foot
    plants = {leg.side: [] for leg in legs}
    for leg in legs:
        fixed = {int(item['frame']): item['at'] for item in (spots or {}).get(leg.side, [])}
        for a, b in runs(masks[leg.side]):
            at = median_spot([under_legs(leg, f, pelvis[f]) for f in range(a, b + 1)])
            pinned = False
            for f, given in fixed.items():
                if a <= f <= b:
                    at, pinned = [float(given[0]), float(given[1])], True
            plants[leg.side].append(dict(frames=(a, b), at=at, heading=heading_over(leg, a, b), split=False, pinned=pinned))

    far = legs[0].reach * math.sin(math.radians(s['reach_limit_deg']))
    nudge = s['nudge'] * scale
    twist_limit = math.radians(s['twist_limit_deg'])
    stretch = math.radians(s['stretch_limit_deg'])
    gap = s['min_gap'] * scale

    def separate(plants):
        if len(legs) != 2:
            return
        for p in plants[legs[0].side]:
            for q in plants[legs[1].side]:
                if p['frames'][1] < q['frames'][0] or q['frames'][1] < p['frames'][0]:
                    continue
                dx, dz = q['at'][0] - p['at'][0], q['at'][1] - p['at'][1]
                dist = math.hypot(dx, dz)
                if dist >= gap:
                    continue
                if dist < 1e-4:
                    f = max(p['frames'][0], q['frames'][0])
                    side = K.qrot(torso[f], legs[1].out)
                    dx, dz, dist = side[0], side[2], math.hypot(side[0], side[2]) or 1.0
                push = (gap - dist) / 2
                if not p['pinned']:
                    p['at'][0] -= dx / dist * push; p['at'][1] -= dz / dist * push
                if not q['pinned']:
                    q['at'][0] += dx / dist * push; q['at'][1] += dz / dist * push

    def holds(plants):
        """How strongly each frame holds each plant: 1 inside, easing over `blend` frames either
        side, the ease shortened where two contacts of one foot sit close together."""
        hold = {leg.side: [(0.0, None)] * n for leg in legs}
        for leg in legs:
            items = plants[leg.side]
            for i, plant in enumerate(items):
                a, b = plant['frames']
                before = (a - items[i - 1]['frames'][1] - 1) if i else None
                after = (items[i + 1]['frames'][0] - b - 1) if i + 1 < len(items) else None
                lead = blend if before is None else max(0, min(blend, before // 2))
                tail = blend if after is None else max(0, min(blend, after - after // 2))
                for f in range(max(0, a - lead), min(n, b + tail + 1)):
                    if a <= f <= b:
                        w = 1.0
                    elif f < a:
                        w = _smooth(1 - (a - f) / (lead + 1))
                    else:
                        w = _smooth(1 - (f - b) / (tail + 1))
                    if w > hold[leg.side][f][0]:
                        hold[leg.side][f] = (w, plant)
            # a short gap between two plants is a step: the foot travels from one spot to the next,
            # lifted a little, instead of falling back to the performed leg and flicking out
            for i in range(len(items) - 1):
                last, nxt = items[i], items[i + 1]
                a, b = last['frames'][1], nxt['frames'][0]
                gap_frames = b - a - 1
                if not 0 < gap_frames <= step_gap:
                    continue
                turn = _wrap(nxt['heading'] - last['heading'])
                for f in range(a + 1, b):
                    u = _smooth((f - a) / (gap_frames + 1))
                    hold[leg.side][f] = (1.0, dict(
                        at=[last['at'][0] + (nxt['at'][0] - last['at'][0]) * u, last['at'][1] + (nxt['at'][1] - last['at'][1]) * u],
                        heading=last['heading'] + turn * u,
                        swing=step_lift * math.sin(math.pi * (f - a) / (gap_frames + 1)), frames=(a + 1, b - 1)))
        return hold

    def aim(leg, f, hip, plant, lift):
        """A planted leg's world rotation from this hip: sole centre over its spot, heading held."""
        target = (plant['at'][0], floor + lift, plant['at'][1])
        base = shaped[leg.side][f]
        line = K.vsub(target, hip)
        aimed = K.qnorm(K.qmul(K.q_from_to(K.qrot(base, leg.sole), line), base))
        axis = K.vnorm(line)
        body_yaw = _yaw(K.qrot(torso[f], FORWARD))
        goal = body_yaw + max(-twist_limit, min(twist_limit, _wrap(plant['heading'] - body_yaw)))
        for _ in range(4):
            forward = K.qrot(aimed, FORWARD)
            if math.hypot(forward[0], forward[2]) < 0.2:
                break
            error = _wrap(goal - _yaw(forward))
            if abs(error) < 1e-3:
                break
            # turning about the leg's own line keeps the sole on its spot; which way round the
            # line raises the yaw depends on where it points, so test one direction
            trial = K.qnorm(K.qmul(K.q_axis_angle(axis, error), aimed))
            if abs(_wrap(goal - _yaw(K.qrot(trial, FORWARD)))) > abs(error):
                trial = K.qnorm(K.qmul(K.q_axis_angle(axis, -error), aimed))
            aimed = trial
        return aimed

    def stand(leg, f, xz, plant, lift):
        """With the pelvis over xz, the pelvis height that puts this leg's sole centre over its
        spot, `lift` above the floor: (height, leg rotation, how fast the height rises as the
        pelvis moves toward the spot (x, z), pelvis xz actually used)."""
        h = hang[leg.side][f]
        dx, dz = plant['at'][0] - (xz[0] + h[0]), plant['at'][1] - (xz[1] + h[2])
        d = math.hypot(dx, dz)
        if d > far:
            # further than a rigid leg reaches at any useful tilt: the pelvis comes with the foot
            pull_in = (d - far) / d
            xz = (xz[0] + dx * pull_in, xz[1] + dz * pull_in)
            dx, dz, d = dx * (1 - pull_in), dz * (1 - pull_in), far
        drop = math.sqrt(max(1e-9, leg.reach * leg.reach - d * d))
        hip = (xz[0] + h[0], floor + lift + drop, xz[1] + h[2])
        return floor + lift + drop - h[1], aim(leg, f, hip, plant, lift), (dx / drop, dz / drop), xz

    def airtime(plants):
        """0..1 through each gap between a leg's contacts (0 at both ends, 1 in the middle)."""
        out = {}
        for leg in legs:
            row = [0.0] * n
            edges = [(-1, -1)] + [pl['frames'] for pl in plants[leg.side]] + [(n, n)]
            for (_, a), (b, _) in zip(edges, edges[1:]):
                gap_frames = b - a - 1
                for f in range(a + 1, b):
                    if a < 0 or b >= n:      # before the first or after the last contact: one-sided
                        row[f] = _smooth(min(1.0, (f - a if a >= 0 else b - f) / (blend + 1)))
                    else:
                        row[f] = math.sin(math.pi * (f - a) / (gap_frames + 1))
            out[leg.side] = row
        return out

    # which way each performed foot is travelling over the floor (None while it is nearly still)
    going = {}
    for leg in legs:
        row = []
        for f in range(n):
            a, b = under_legs(leg, max(0, f - 1), pelvis[max(0, f - 1)]), under_legs(leg, min(n - 1, f + 1), pelvis[min(n - 1, f + 1)])
            dx, dz = b[0] - a[0], b[1] - a[1]
            size = math.hypot(dx, dz)
            row.append((dx / size, 0.0, dz / size) if size > 0.02 * scale else None)
        going[leg.side] = row

    def solve_at(f, held):
        """The pelvis and both legs at one frame: (pelvis, {side: world rotation}, body lift).
        The pelvis keeps the performance's place over the floor; its height is what the planted
        rigid legs give. Two planted legs agree on one height only where the pelvis is, so it is
        nudged (at most `nudge` studs) along the line that evens them out, and they share what is
        left: one sole a little low, one a little high.
        A tilted leg rests on an edge or a corner, its sole centre off the floor. Both soles are
        stood the same height up (the mean of what the shaped legs need): solving each leg's own
        corner onto the floor instead has two answers, and the search runs off to the lopsided one."""
        want = pelvis[f]
        active = sorted(((held[leg.side][0], leg, held[leg.side][1]) for leg in legs if held[leg.side][0] > 0),
                        key=lambda item: -item[0])
        solved = {}
        p = want
        stepping = [item for item in active if item[2].get('swing')]
        active = [item for item in active if not item[2].get('swing')] or active[:1]
        stepping = [item for item in stepping if item not in active]
        if active:
            lift = sum(leg.lift(shaped[leg.side][f]) for _, leg, _ in active) / len(active)
            w1, leg1, plant1 = active[0]
            y1, q1, _, xz = stand(leg1, f, (want[0], want[2]), plant1, lift)
            solved[leg1.side] = q1
            height = y1
            if len(active) > 1:
                w2, leg2, plant2 = active[1]
                share = w2 / w1
                both = xz
                for _ in range(6):
                    ya, _, ga, both = stand(leg1, f, both, plant1, lift)
                    yb, _, gb, both = stand(leg2, f, both, plant2, lift)
                    gx, gz = ga[0] - gb[0], ga[1] - gb[1]
                    size = gx * gx + gz * gz
                    if abs(ya - yb) < 1e-4 or size < 1e-9:
                        break
                    move = -(ya - yb) / size
                    tx, tz = both[0] + gx * move - xz[0], both[1] + gz * move - xz[1]
                    far_off = math.hypot(tx, tz)
                    if far_off > nudge:
                        tx, tz = tx * nudge / far_off, tz * nudge / far_off
                    moved = (xz[0] + tx, xz[1] + tz)
                    if math.hypot(moved[0] - both[0], moved[1] - both[1]) < 1e-5:
                        break
                    both = moved
                xz = (xz[0] + (both[0] - xz[0]) * share, xz[1] + (both[1] - xz[1]) * share)
                y1, q1, _, xz = stand(leg1, f, xz, plant1, lift)
                yb, qb, _, _ = stand(leg2, f, xz, plant2, lift)
                height = y1 + ((y1 + yb) / 2 - y1) * share
                solved[leg1.side] = q1
                solved[leg2.side] = qb
            # leaving the floor, the performed height counts again
            p = (xz[0], want[1] + (height - want[1]) * w1, xz[1])
            # re-aim from the pelvis actually used: each sole over its spot, as near the floor as
            # the shared height allows
            def reaim():
                for w, leg, plant in active:
                    hip = K.vadd(p, hang[leg.side][f])
                    d = math.hypot(plant['at'][0] - hip[0], plant['at'][1] - hip[2])
                    reach_down = math.sqrt(max(1e-9, leg.reach * leg.reach - min(d, far) ** 2))
                    solved[leg.side] = aim(leg, f, hip, plant, hip[1] - reach_down - floor)

            reaim()
            # The legs now stand on whatever edge or corner their solved rotation gives, a little
            # above or below the floor. Move the pelvis (height only) by the mean of those errors
            # so they are shared: one corner slightly in the floor, the other slightly off it.
            if w1 >= 1.0:
                errors = [floor - leg.bottom(K.vadd(p, hang[leg.side][f]), solved[leg.side]) for w, leg, plant in active if w >= 1.0]
                p = (p[0], p[1] + sum(errors) / len(errors), p[2])
                reaim()
            for w, leg, plant in stepping:
                hip = K.vadd(p, hang[leg.side][f])
                solved[leg.side] = aim(leg, f, hip, plant, leg.lift(shaped[leg.side][f]) + plant['swing'])
        final = {}
        for leg in legs:
            w = held[leg.side][0]
            free = shaped[leg.side][f]
            hip = K.vadd(p, hang[leg.side][f])
            if w < 1.0:
                # a leg between two contacts is stepping: it clears the floor by a visible margin
                # mid-swing, so a low performed step does not read as a foot dragged along the floor
                level = floor + (s['clearance'] + swing_lift * air[leg.side][f]) * (1 - w)
                free = _clear(leg, hip, free, level, math.radians(s['free_limit_deg']), torso[f], going[leg.side][f])
            final[leg.side] = K.qslerp(free, solved[leg.side], w) if w > 0 else free
        # nothing below the floor: whatever is left lifts the body
        # (a planted leg's corner may sit up to `sink` into the floor: see above)
        low = min(leg.bottom(K.vadd(p, hang[leg.side][f]), final[leg.side]) + s['sink'] * scale * held[leg.side][0]
                  for leg in legs) - floor
        lifted = 0.0
        if low < -1e-4:
            p = (p[0], p[1] - low, p[2]); lifted = -low
        return p, final, lifted

    def solve_frame(f, hold):
        return solve_at(f, {leg.side: hold[leg.side][f] for leg in legs})

    def legs_for(f, held, p):
        """Both legs under a given pelvis: planted legs aimed at their spots, a stepping leg at its
        travelling spot, a free leg as performed and clear of the floor. (pelvis, rotations, lift)"""
        final = {}
        for leg in legs:
            w, plant = held[leg.side]
            hip = K.vadd(p, hang[leg.side][f])
            free = shaped[leg.side][f]
            planted = None
            if w > 0:
                if plant.get('swing'):
                    planted = aim(leg, f, hip, plant, leg.lift(free) + plant['swing'])
                else:
                    d = math.hypot(plant['at'][0] - hip[0], plant['at'][1] - hip[2])
                    reach_down = math.sqrt(max(1e-9, leg.reach * leg.reach - min(d, far) ** 2))
                    planted = aim(leg, f, hip, plant, hip[1] - reach_down - floor)
            if w < 1.0:
                level = floor + (s['clearance'] + swing_lift * air[leg.side][f]) * (1 - w)
                free = _clear(leg, hip, free, level, math.radians(s['free_limit_deg']), torso[f], going[leg.side][f])
            final[leg.side] = K.qslerp(free, planted, w) if w > 0 else free
        low = min(leg.bottom(K.vadd(p, hang[leg.side][f]), final[leg.side]) + s['sink'] * scale * held[leg.side][0]
                  for leg in legs) - floor
        lifted = 0.0
        if low < -1e-4:
            p = (p[0], p[1] - low, p[2]); lifted = -low
        return p, final, lifted

    def level(plants):
        """Two rigid legs both stand only if what each reaches down matches the height of its hip.
        A pelvis that tilts (one hip lower), or a stance with one leg more upright, leaves one
        foot in the air and the other in the floor; the per-frame nudge can only move the pelvis
        a little. So where two contacts overlap, one spot is moved along its leg's own line until
        both lowest corners agree at the middle of the overlap: first the leg that is left in the
        air is brought in under its hip, and if that is not enough the other is stood further out."""
        if len(legs) != 2:
            return
        a_leg, b_leg = legs
        tolerance = s['level_tolerance'] * scale   # a smaller difference is shared between the two feet
        for pa in plants[a_leg.side]:
            for pb in plants[b_leg.side]:
                first, last = max(pa['frames'][0], pb['frames'][0]), min(pa['frames'][1], pb['frames'][1])
                if last < first:
                    continue
                f = (first + last) // 2

                def gap(plant_a, plant_b):
                    """How much higher leg a's lowest corner ends up than leg b's."""
                    at, final, _ = solve_at(f, {a_leg.side: (1.0, plant_a), b_leg.side: (1.0, plant_b)})
                    return (a_leg.bottom(K.vadd(at, hang[a_leg.side][f]), final[a_leg.side])
                            - b_leg.bottom(K.vadd(at, hang[b_leg.side][f]), final[b_leg.side]))

                def line(leg, plant):
                    hip = K.vadd(pelvis[f], hang[leg.side][f])
                    dx, dz = plant['at'][0] - hip[0], plant['at'][1] - hip[2]
                    d = math.hypot(dx, dz)
                    if d < 0.05:
                        side = K.qrot(torso[f], leg.out)
                        return side[0], side[2], 0.0
                    return dx / d, dz / d, d

                start = gap(pa, pb)
                if abs(start) < tolerance:
                    continue
                # (leg, its plant, the other's plant, sign of the push that helps): the low leg out, then the high leg in
                low_is_a = start > 0     # a higher means b reaches too far down
                # bring the leg that is off the floor in first (a narrower stance); only then widen the other
                tries = [(a_leg, pa, -1.0), (b_leg, pb, 1.0)] if low_is_a else [(b_leg, pb, -1.0), (a_leg, pa, 1.0)]
                best = (abs(start), None, None)
                done = False
                for leg, plant, sign in tries:
                    if plant['pinned']:
                        continue
                    ux, uz, d = line(leg, plant)
                    # a leg may be brought in a long way, but stood out only a little: a wide
                    # stance is the look this pass exists to avoid
                    room = min(far - d, 0.35 * scale) if sign > 0 else min(max(0.0, d - 0.1), 1.2 * scale)
                    if room <= 0.02:
                        continue
                    base = list(plant['at'])
                    for i in range(1, 13):
                        push = sign * room * i / 12
                        trial = dict(plant, at=[base[0] + ux * push, base[1] + uz * push])
                        value = abs(gap(trial, pb) if leg is a_leg else gap(pa, trial))
                        if value < best[0] - 0.02 * scale:
                            best = (value, plant, trial['at'])
                        if value < tolerance:     # the smallest move that is good enough
                            done = True
                            break
                    if best[1] is not None:
                        best[1]['at'] = best[2]
                        best = (best[0], None, None)
                    if done:
                        break

    # A planted foot the body turns or travels away from must step: solve, find the first frame a
    # planted leg is stretched past the limit (or the two plants drag the pelvis off the
    # performance), end that plant there and start a new one where the performance then stands
    # the leg, and solve again.

    def restand(leg, a, b):
        window = range(a, min(b, a + 10) + 1)
        return median_spot([under_legs(leg, f, pelvis[f]) for f in window])

    for _ in range(12):
        separate(plants)
        level(plants)
        hold = holds(plants)
        air = airtime(plants)
        frames = [solve_frame(f, hold) for f in range(n)]
        tilt = {leg.side: [_tilt(frames[f][1][leg.side])[0] for f in range(n)] for leg in legs}
        changed = False
        for leg in legs:
            items = []
            for plant in plants[leg.side]:
                a, b = plant['frames']

                over = next((f for f in range(a, b + 1) if tilt[leg.side][f] > stretch), None)
                if over is None or plant['pinned'] or changed:
                    items.append(plant)
                    continue
                # the feet take turns: wait until the other foot has landed from its own step
                for other in legs:
                    if other is leg:
                        continue
                    theirs = plants[other.side]
                    for one, two in zip(theirs, theirs[1:]):
                        start, end = one['frames'][1] + 1, two['frames'][0] - 1
                        if end - start + 1 <= step_gap and start - step_frames <= over <= end + 1:
                            over = end + 2
                if over > b - 1:
                    items.append(plant)
                    continue
                if over - a < 2:
                    # wrong from its first frame: stand it where the performance has the leg now
                    if plant.get('restood'):
                        items.append(plant)
                        continue
                    changed = True
                    items.append(dict(plant, at=restand(leg, a, b), restood=True))
                    continue
                changed = True
                again = over + step_frames
                items.append(dict(plant, frames=(a, over - 1), split=True))
                if b - again + 1 >= 2:
                    items.append(dict(frames=(again, b), at=restand(leg, again, b), heading=heading_over(leg, again, b),
                                      split=True, pinned=False))
            plants[leg.side] = items
        if not changed:
            break

    # One eased pelvis track. A plant that starts or ends changes where the legs put the pelvis from
    # one frame to the next (a pop of half a stud when a snap squeezes a step into two frames), so
    # what the legs added to the performed pelvis is smoothed over a few frames and the legs are
    # aimed again from the result: they still stand on their spots, the pelvis no longer jumps.
    width = int(s['pelvis_smooth_frames'])
    if width > 0 and n > 2:
        added = [K.vsub(frames[f][0], pelvis[f]) for f in range(n)]
        eased = []
        for f in range(n):
            total, weight = (0.0, 0.0, 0.0), 0.0
            for k in range(-width, width + 1):
                g = min(n - 1, max(0, f + k))
                w = width + 1 - abs(k)
                total = K.vadd(total, K.vscale(added[g], w)); weight += w
            eased.append(K.vscale(total, 1 / weight))
        frames = [legs_for(f, {leg.side: hold[leg.side][f] for leg in legs}, K.vadd(pelvis[f], eased[f])) for f in range(n)]

    out_poses, out_roots = [], []
    miss_max = {leg.side: 0.0 for leg in legs}
    max_tilt = {leg.side: 0.0 for leg in legs}
    pelvis_shift, pelvis_lift, unreached = 0.0, 0.0, 0
    for f in range(n):
        p, final, lifted = frames[f]
        pelvis_lift = max(pelvis_lift, lifted)
        pose = dict(poses[f])
        for leg in legs:
            pose[leg.joint] = K.qnorm(K.qmul(K.qconj(torso[f]), final[leg.side]))
            max_tilt[leg.side] = max(max_tilt[leg.side], _tilt(final[leg.side])[0])
            w, plant = hold[leg.side][f]
            if w >= 1.0 and not plant.get('swing'):
                hip = K.vadd(p, hang[leg.side][f])
                sole = leg.sole_at(hip, final[leg.side])
                miss_max[leg.side] = max(miss_max[leg.side], math.hypot(sole[0] - plant['at'][0], sole[2] - plant['at'][1]))
                if abs(leg.bottom(hip, final[leg.side]) - floor) > 0.05:
                    unreached += 1
        pelvis_shift = max(pelvis_shift, math.hypot(p[0] - pelvis[f][0], p[2] - pelvis[f][2]))
        out_poses.append(pose)
        out_roots.append(list(K.vsub(p, pivot)))
    report = dict(
        grounded=True,
        plants={side: [dict(frames=list(pl['frames']), at=[round(v, 3) for v in pl['at']],
                            heading_deg=round(math.degrees(pl['heading']), 1), **({'stepped': True} if pl['split'] else {}))
                       for pl in plants[side]] for side in plants},
        max_tilt_deg={side: round(math.degrees(v), 1) for side, v in max_tilt.items()},
        max_plant_miss={side: round(v, 3) for side, v in miss_max.items()},
        max_pelvis_shift=round(pelvis_shift, 3), max_body_lift=round(pelvis_lift, 3),
        plant_frames_off_floor=unreached, deepest_crouch=round(max(crouch), 2),
    )
    return out_poses, out_roots, report


# ---------------------------------------------------------------------------------------- the performance
# What the legs and pelvis did before grounding, kept on the plan (metadata['performance']) so the
# pass can run again after the clip is cut, slowed, limited in travel or made to loop. Operations
# that renumber frames call remap_performance with the source frame of every new frame.
def pack_performance(poses, roots, contacts, leg_joints, style=None):
    n = len(poses)
    return dict(
        schema='animmcp-performance/1', frames=n,
        contacts={side: mask_text(list(mask)[:n]) for side, mask in contacts.items()},
        legs={j: [[round(v, 5) for v in poses[f][j]] for f in range(n)] for j in leg_joints},
        pelvis=[[round(v, 4) for v in roots[f]] for f in range(n)],
        style=dict(style or {}),
    )


def unpack_performance(performance):
    n = performance['frames']
    return dict(frames=n, contacts={side: mask_from(text, n) for side, text in performance['contacts'].items()},
                legs={j: [tuple(q) for q in rows] for j, rows in performance['legs'].items()},
                pelvis=[tuple(p) for p in performance['pelvis']], style=dict(performance.get('style') or {}))


def remap_performance(performance, sources):
    """The performance resampled onto new frames: sources[k] is the (fractional) old frame new frame k shows."""
    old = unpack_performance(performance)
    last = old['frames'] - 1

    def at(rows, x, rotation):
        x = max(0.0, min(float(last), x))
        lo = int(math.floor(x)); hi = min(last, lo + 1); u = x - lo
        return K.qslerp(rows[lo], rows[hi], u) if rotation else K.vlerp(rows[lo], rows[hi], u)

    return dict(
        schema=performance.get('schema', 'animmcp-performance/1'), frames=len(sources),
        contacts={side: mask_text([mask[max(0, min(last, int(round(x))))] for x in sources]) for side, mask in old['contacts'].items()},
        legs={j: [[round(v, 5) for v in at(rows, x, True)] for x in sources] for j, rows in old['legs'].items()},
        pelvis=[[round(v, 4) for v in at(old['pelvis'], x, False)] for x in sources],
        style=old['style'],
    )


def reground(rig, poses, performance, style=None, contacts=None, spots=None, travel=None):
    """Ground again from the kept performance. poses: the clip's current per-frame poses (arms,
    head and torso are taken from them; legs and pelvis come from the performance). contacts
    overrides the kept masks per side; travel limits how far the pelvis may go horizontally from
    its first frame, in studs (0 = in place). Returns (poses, roots, report, performance)."""
    data = unpack_performance(performance)
    n = data['frames']
    if len(poses) != n:
        raise ValueError(f'The kept performance has {n} frames and the clip {len(poses)}; it was not carried through an edit')
    for side, mask in (contacts or {}).items():
        if side not in data['contacts']:
            raise ValueError(f'contacts: sides are {sorted(data["contacts"])}')
        data['contacts'][side] = list(mask)
    pelvis = [list(p) for p in data['pelvis']]
    if travel is not None:
        x0, z0 = pelvis[0][0], pelvis[0][2]
        furthest = max(math.hypot(p[0] - x0, p[2] - z0) for p in pelvis)
        scale = min(1.0, travel / furthest) if furthest > 1e-6 else 1.0
        pelvis = [[x0 + (p[0] - x0) * scale, p[1], z0 + (p[2] - z0) * scale] for p in pelvis]
    merged = dict(data['style']); merged.update(style or {})
    performed = [dict(poses[f], **{j: rows[f] for j, rows in data['legs'].items()}) for f in range(n)]
    out_poses, out_roots, report = ground(rig, performed, pelvis, data['contacts'], 0, merged, spots)
    kept = pack_performance(performed, pelvis, data['contacts'], list(data['legs']), merged)
    return out_poses, out_roots, report, kept
