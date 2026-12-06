"""Video reference to key poses (M8).

A video becomes a landmark track (``animmcp-landmarks/1``: named 3D points per frame, from a pose
estimator). Short gaps where the estimator lost a point are bridged, and a tilted camera can be
levelled. Key poses are picked where the motion holds or turns: minima of whole-body speed on a copy
smoothed without lag, placed on the raw motion, a hold keyed where it arrives and held until it leaves.
Each key pose, taken from the raw landmarks, becomes R6 body controls:
  - pelvis turn, lean and tilt from the torso (R6 has one Torso), relative to the subject's facing at
    the first key;
  - arm and leg directions, shoulder to wrist and hip to ankle, in the torso's frame, chosen so each R6
    part's length axis lies along the video's limb (R6 limbs are rigid; their pivots sit off their
    centre lines);
  - a pelvis offset that puts the hips where the video's are across the floor, at the height the rigid
    legs need: the lowest corner of an R6 leg on the floor, or as far above it as the video's lowest
    foot is (a deep crouch stands higher than the video's, since rigid legs cannot bend);
  - the head's turn and nod from the eyes against the ears.
The draft goes to author_poses. A sheet sets each key's video frame beside the R6 pose, seen from the
video's camera and from the side.

Landmark space: metres, right-handed, +Y up, the camera on +Z looking toward -Z (as a Roblox camera
looks along -Z). Joint names are the subject's own left and right. A camera pitched down by p degrees
(camera_pitch) is levelled first; otherwise its view reads as the whole body tilted toward it.
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import statistics
import subprocess
from pathlib import Path
from typing import Any, Optional

from . import kinematics as K

FORMAT = "animmcp-landmarks/1"
NAMES = ("nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder", "right_shoulder",
         "left_elbow", "right_elbow", "left_wrist", "right_wrist", "left_hip", "right_hip", "left_knee",
         "right_knee", "left_ankle", "right_ankle", "left_heel", "right_heel", "left_foot_index",
         "right_foot_index")
REQUIRED = ("left_shoulder", "right_shoulder", "left_wrist", "right_wrist", "left_hip", "right_hip",
            "left_ankle", "right_ankle")
TORSO = ("left_hip", "right_hip", "left_shoulder", "right_shoulder")
VISIBLE = 0.3  # below this visibility a point counts as missing
LIMBS = {"right_hand": ("right_shoulder", "right_wrist"), "left_hand": ("left_shoulder", "left_wrist"),
         "right_foot": ("right_hip", "right_ankle"), "left_foot": ("left_hip", "left_ankle")}
SOLES = ("left_heel", "right_heel", "left_foot_index", "right_foot_index")
SPEED_JOINTS = ("nose", "left_ear", "right_ear", "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
                "left_wrist", "right_wrist", "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle",
                "right_ankle")
ANKLE_TO_SOLE = 0.07  # metres, when a track has no heel or toe points
STILL_FLOOR = 0.02 * len(SPEED_JOINTS)  # m/s summed over the joints: slower than this is still, whatever the noise
SETTLED_JOINT = 0.012  # metres: a joint this close to where a pose holds it has arrived, whatever the jitter
HOLD_MIN = 0.1         # seconds a pose must stay put after it arrives to be a hold rather than a turn
TURNED = 60.0          # degrees: a change of direction this sharp places a turn's key
HEAD_STILL = 8.0       # degrees: a head turning less than this across a hold holds, whatever the jitter
CONTACT = 0.04         # metres: a foot this close to the floor is on it
LIFTED = 0.1           # metres: a foot this far above the floor is clearly up (its rigid leg swings up to show it)
HOVER = 0.002          # studs: the lowest corner of an R6 leg sits this far above the floor
NEAR = 2               # frames: how far a key may look for a point the estimator lost at the key itself
MOVED = 0.15           # studs: a planted foot whose video spot moves less than this has not moved
PLANT_TILT = 15.0      # degrees a planted rigid leg may lean from the video's leg before the foot steps instead
HIPS_STILL = 0.03      # metres: hips that stay this close to where they mostly are are held still (a root-relative track)
SWING_LIMIT = 10.0     # degrees a lifted rigid leg may swing from the video's leg to clear the floor (within 25 of it)
MAX_FPS = 1000.0       # a track faster than this is refused (its smoothing windows would not fit in memory)
LEG_METRES = (0.45, 2.5)  # hip to sole, in a track in metres; outside this the coordinates are another unit
SWITCH = 0.02          # metres: a foot this close to the lower one can bear a held-hips track's weight

Frame = dict[str, tuple[float, float, float, float]]


# ------------------------------------------------------------------ tracks
def read_track(data: dict[str, Any]) -> dict[str, Any]:
    """A validated track: fps, frames as {name: (x, y, z, visibility)}, and its source."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"a landmark track is a JSON object with format '{FORMAT}'")
    fps = data.get("fps")
    if not isinstance(fps, (int, float)) or isinstance(fps, bool) or not math.isfinite(fps) or not 1 <= fps <= MAX_FPS:
        raise ValueError(f"a landmark track's fps is a number of at least 1 and at most {MAX_FPS:g}")
    joints = data.get("joints")
    if not isinstance(joints, list) or not all(isinstance(j, str) for j in joints) or len(set(joints)) != len(joints):
        raise ValueError("joints is a list of distinct names")
    missing = [j for j in REQUIRED if j not in joints]
    if missing:
        raise ValueError(f"the track has no {missing}; it needs {list(REQUIRED)}")
    source = data.get("source")
    if source is not None and not isinstance(source, dict):
        raise ValueError("source is an object (for example {\"video\": \"clip.mp4\"})")
    rows = data.get("frames")
    if not isinstance(rows, list) or len(rows) < 3:
        raise ValueError("a landmark track needs at least 3 frames")
    frames: list[Frame] = []
    for i, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != len(joints):
            raise ValueError(f"frame {i} has {len(row) if isinstance(row, list) else 'no'} points; joints has {len(joints)}")
        frame: Frame = {}
        for name, point in zip(joints, row):
            if point is None:
                continue
            if (not isinstance(point, list) or len(point) not in (3, 4)
                    or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in point)):
                raise ValueError(f"frame {i} {name}: a point is [x, y, z] or [x, y, z, visibility], or null")
            if not all(math.isfinite(v) for v in point):
                raise ValueError(f"frame {i} {name}: coordinates are finite numbers (the file has NaN or Infinity)")
            if any(abs(v) > 1e4 for v in point[:3]):
                raise ValueError(f"frame {i} {name}: coordinates are metres, within 10000 of the origin")
            frame[name] = (float(point[0]), float(point[1]), float(point[2]), float(point[3]) if len(point) == 4 else 1.0)
        frames.append(frame)
    return dict(fps=float(fps), frames=frames, source=source or {}, size=data.get("size"))


def write_track(fps: float, frames: list[Frame], source: Optional[dict[str, Any]] = None,
                size: Optional[list[int]] = None) -> dict[str, Any]:
    joints = [n for n in NAMES if any(n in f for f in frames)]
    joints += sorted({n for f in frames for n in f} - set(joints))
    rows = [[None if n not in f else [round(v, 5) for v in f[n]] for n in joints] for f in frames]
    out = dict(format=FORMAT, fps=fps, joints=joints, frames=rows, source=source or {},
               axes="metres; +X right, +Y up, the camera on +Z looking toward -Z; the subject's own left and right")
    if size:
        out["size"] = list(size)
    return out


def point(frame: Frame, name: str) -> Optional[K.Vec3]:
    v = frame.get(name)
    return None if v is None or v[3] < VISIBLE else (v[0], v[1], v[2])


def midpoint(frame: Frame, a: str, b: str) -> Optional[K.Vec3]:
    pa, pb = point(frame, a), point(frame, b)
    return None if pa is None or pb is None else K.vscale(K.vadd(pa, pb), 0.5)


def level(frames: list[Frame], pitch: float) -> list[Frame]:
    """Undo a camera pitched down by `pitch` degrees: world up, which such a camera sees tilted toward
    itself, becomes +Y again."""
    if not pitch:
        return frames
    q = K.q_axis_angle((1.0, 0.0, 0.0), math.radians(-pitch))
    return [{n: (*K.qrot(q, v[:3]), v[3]) for n, v in f.items()} for f in frames]


def fill_gaps(frames: list[Frame], longest: int) -> tuple[list[Frame], dict[str, list[list[int]]]]:
    """Bridge runs of up to `longest` frames where a point is missing or barely visible: straight lines
    between the frames that see it (held at the clip's ends). Longer runs stay missing. Returns the
    frames and, per joint, the [first, last] frames bridged."""
    out = [dict(f) for f in frames]
    filled: dict[str, list[list[int]]] = {}
    n = len(frames)
    for name in sorted({k for f in frames for k in f} | set(REQUIRED)):
        seen = [point(f, name) is not None for f in frames]
        if all(seen) or not any(seen):
            continue
        i = 0
        while i < n:
            if seen[i]:
                i += 1
                continue
            j = i
            while j + 1 < n and not seen[j + 1]:
                j += 1
            if j - i + 1 <= longest:
                before = i - 1 if i > 0 else None
                after = j + 1 if j + 1 < n else None
                for k in range(i, j + 1):
                    if before is not None and after is not None:
                        u = (k - before) / (after - before)
                        p = K.vlerp(point(frames[before], name), point(frames[after], name), u)
                    else:
                        p = point(frames[before if before is not None else after], name)
                    out[k][name] = (p[0], p[1], p[2], VISIBLE)
                filled.setdefault(name, []).append([i, j])
            i = j + 1
    return out, filled


# ------------------------------------------------------------------ smoothing
def smooth(frames: list[Frame], sigma: float) -> list[Frame]:
    """A centred Gaussian over time (sigma in frames) per joint and axis: no lag, so the frames where
    motion turns stay where they are. Missing or barely visible points neither contribute nor move.
    Smoothing finds the keys; the poses themselves come from the raw landmarks."""
    if sigma <= 0:
        return frames
    reach = min(int(math.ceil(3 * sigma)), len(frames))  # wider than the clip adds nothing
    weights = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-reach, reach + 1)]
    out: list[Frame] = []
    for i, frame in enumerate(frames):
        new: Frame = {}
        for name, value in frame.items():
            if value[3] < VISIBLE:
                new[name] = value
                continue
            acc, total = [0.0, 0.0, 0.0], 0.0
            for k, w in zip(range(-reach, reach + 1), weights):
                j = i + k
                if 0 <= j < len(frames):
                    p = point(frames[j], name)
                    if p is not None:
                        acc = [a + w * c for a, c in zip(acc, p)]
                        total += w
            new[name] = (acc[0] / total, acc[1] / total, acc[2] / total, value[3])
        out.append(new)
    return out


# ------------------------------------------------------------------ the body's frame
def torso_rotation(frame: Frame) -> Optional[K.Quat]:
    """The torso's orientation: up from the hips' midpoint to the shoulders', right from the subject's
    left to right hip and shoulder (averaged), back = right x up (forward is -Z, as a Roblox rig)."""
    hip, shoulder = midpoint(frame, "left_hip", "right_hip"), midpoint(frame, "left_shoulder", "right_shoulder")
    pts = [point(frame, n) for n in TORSO]
    if hip is None or shoulder is None or any(p is None for p in pts):
        return None
    up = K.vnorm(K.vsub(shoulder, hip))
    right = K.vadd(K.vsub(pts[1], pts[0]), K.vsub(pts[3], pts[2]))
    right = K.vsub(right, K.vscale(up, K.vdot(right, up)))
    if K.vlen(right) < 1e-9:
        return None
    x = K.vnorm(right)
    z = K.vcross(x, up)
    return K.quat_from_mat([[x[0], up[0], z[0]], [x[1], up[1], z[1]], [x[2], up[2], z[2]]])


def facing(q: K.Quat) -> float:
    """Degrees the body's forward is turned right of -Z, about +Y."""
    f = K.qrot(q, (0.0, 0.0, -1.0))
    return math.degrees(math.atan2(f[0], -f[2]))


def turn_lean_tilt(q: K.Quat) -> tuple[float, float, float]:
    """Inverse of body_pose.body_rotation: yaw (turn right), then pitch (lean forward), then roll (tilt right)."""
    f = K.qrot(q, (0.0, 0.0, -1.0))
    turn = math.degrees(math.atan2(f[0], -f[2]))
    lean = math.degrees(math.asin(max(-1.0, min(1.0, -f[1]))))
    unturned = K.qmul(K.qmul(K.q_axis_angle((1, 0, 0), math.radians(lean)),
                             K.q_axis_angle((0, 1, 0), math.radians(turn))), q)
    r = K.qrot(unturned, (1.0, 0.0, 0.0))
    tilt = math.degrees(math.atan2(-r[1], r[0]))
    return turn, lean, tilt


def turn_nod(direction: K.Vec3) -> tuple[float, float]:
    """A look direction as a head turn (right) and nod (down), in degrees."""
    f = K.vnorm(direction)
    return math.degrees(math.atan2(f[0], -f[2])), math.degrees(math.asin(max(-1.0, min(1.0, -f[1]))))


def look_direction(frame: Frame) -> Optional[K.Vec3]:
    """Where the head looks: the ears' midpoint to the eyes' (or to the nose), unnormalised, since its
    length says how much jitter turns it."""
    eyes, ears = midpoint(frame, "left_eye", "right_eye"), midpoint(frame, "left_ear", "right_ear")
    nose = point(frame, "nose")
    look = K.vsub(eyes, ears) if eyes and ears else (K.vsub(nose, ears) if nose and ears else None)
    return look if look is not None and K.vlen(look) > 1e-9 else None


def sees(frame: Frame, names) -> bool:
    return all(point(frame, n) is not None for n in names)


def nearest_seen(frames: list[Frame], k: int, names, reach: int = NEAR) -> Optional[int]:
    """The frame nearest k (within reach) that shows every named point, preferring k itself."""
    for d in range(reach + 1):
        for j in (k - d, k + d):
            if 0 <= j < len(frames) and sees(frames[j], names):
                return j
    return None


def check_conventions(frames: list[Frame]) -> list[str]:
    """Refuse a track whose units, axes or sides break the format, which would draft wrong poses that
    every measure here agrees with: metres (an adult's leg about 0.9 from hip to sole), +Y up (the
    shoulders above the hips, unless the hands are on the floor: a handstand) and right-handed with the
    subject's own left and right (the face, the toes and a bent knee then in front of the torso those
    sides make; any of them votes, so a track without a nose is checked too). Returns notes."""
    try:
        legs = leg_length(frames)
    except ValueError:  # no hip and foot in view: the draft says what it cannot see
        legs = None
    if legs is not None and not LEG_METRES[0] <= legs <= LEG_METRES[1]:
        raise ValueError(f"the legs measure {legs:.3g} from hip to sole: the format's coordinates are metres (about "
                         "0.9 for an adult). Centimetres: divide by 100; millimetres: by 1000; inches: multiply by "
                         "0.0254; image coordinates (pixels, or 0 to 1) are not 3D: use the estimator's world "
                         "landmarks")
    upright = inverted = on_hands = ahead = behind = 0

    def vote(along):
        nonlocal ahead, behind
        if abs(along) > 0.02:
            ahead, behind = ahead + (along > 0), behind + (along < 0)

    for f in frames:
        hip = midpoint(f, "left_hip", "right_hip")
        shoulder = midpoint(f, "left_shoulder", "right_shoulder")
        if hip is None or shoulder is None:
            continue
        rise = shoulder[1] - hip[1]
        if abs(rise) > 0.5 * K.vdist(shoulder, hip):  # clearly upright or clearly inverted
            upright, inverted = upright + (rise > 0), inverted + (rise < 0)
            if rise < 0:  # a handstand stands on its hands: the wrists are its lowest points, below the head
                wrists = [p[1] for p in (point(f, "left_wrist"), point(f, "right_wrist")) if p is not None]
                head = point(f, "nose") or midpoint(f, "left_ear", "right_ear") or shoulder
                on_hands += bool(wrists) and min(wrists) < head[1] - 0.05
        q = torso_rotation(f)
        if q is None:
            continue
        forward = K.qrot(q, (0.0, 0.0, -1.0))
        nose = point(f, "nose")
        if nose is not None:
            vote(K.vdot(K.vsub(nose, shoulder), forward))
        for side in ("left", "right"):
            heel, toe = point(f, f"{side}_heel"), point(f, f"{side}_foot_index")
            if heel is not None and toe is not None:
                vote(K.vdot(K.vsub(toe, heel), forward))
            top, knee, ankle = point(f, f"{side}_hip"), point(f, f"{side}_knee"), point(f, f"{side}_ankle")
            if top is not None and knee is not None and ankle is not None and K.vdist(top, ankle) > 1e-6:
                line = K.vnorm(K.vsub(ankle, top))
                out = K.vsub(K.vsub(knee, top), K.vscale(line, K.vdot(K.vsub(knee, top), line)))
                if K.vlen(out) > 0.04:  # a bent knee points forward
                    vote(K.vdot(out, forward))
    if inverted > max(3, 4 * upright) and on_hands < inverted / 2:
        raise ValueError(f"the shoulders are below the hips in {inverted} of {upright + inverted} frames, and the "
                         "head is lower than the hands: the track's +Y points down; the format has +Y up (flip y "
                         "and z to keep it right-handed)")
    if behind > max(3, 4 * ahead):
        raise ValueError(f"the face, toes and knees are behind the torso in {behind} of {ahead + behind} checks: the "
                         "track is mirrored (one axis flipped) or its left and right are swapped; the format is "
                         "right-handed (+X right, +Y up, +Z toward the camera) with the subject's own sides")
    return []


def hips_held(frames: list[Frame]) -> bool:
    """Whether a track holds the hips' midpoint still: within HIPS_STILL of its median in every frame, as a
    hip-centred track (MediaPipe's world landmarks), one relative to a pelvis root (which wobbles the hips a
    little as the pelvis turns) or a jittery root-relative one does. A world track of a subject standing in
    place passes too, and rebuilding its travel from the foot it stands on gives it back."""
    hips = [h for h in (midpoint(f, "left_hip", "right_hip") for f in frames) if h is not None]
    if len(hips) < 3:
        return False
    centre = tuple(sorted(h[i] for h in hips)[len(hips) // 2] for i in range(3))
    return max(K.vdist(h, centre) for h in hips) < HIPS_STILL


def _sole(frame: Frame, side: str) -> Optional[K.Vec3]:
    """One foot's sole: its heel and toe's middle at the lower one's height (or the ankle less ANKLE_TO_SOLE)."""
    pts = [p for p in (point(frame, f"{side}_heel"), point(frame, f"{side}_foot_index")) if p is not None]
    if pts:
        x, z = sum(p[0] for p in pts) / len(pts), sum(p[2] for p in pts) / len(pts)
        return (x, min(p[1] for p in pts), z)
    ankle = point(frame, f"{side}_ankle")
    return None if ankle is None else (ankle[0], ankle[1] - ANKLE_TO_SOLE, ankle[2])


def rebuild_travel(frames: list[Frame]) -> list[Frame]:
    """A track that holds its hips still, put back on a floor. The hips stand as high above the floor as
    the lower foot is below them, and travel so that the foot they stand on holds still: of the feet on
    the floor (within SWITCH of the lower), the one whose stillness carries the hips on most as they were
    going, so a foot that lifts or slides hands the weight to the other at once. A jump's height cannot be
    told from such a track."""
    out: list[Frame] = []
    hip_world, before, stance, feet_world, shift = None, None, None, {}, (0.0, 0.0, 0.0)
    for f in frames:
        hip = midpoint(f, "left_hip", "right_hip")
        rel = {side: K.vsub(p, hip) for side, p in ((s, _sole(f, s)) for s in ("left", "right"))
               if p is not None and hip is not None}
        if rel:
            low = min(r[1] for r in rel.values())
            if hip_world is None:  # the first frame: the hips over the origin
                hip_world = (0.0, -low, 0.0)
            else:
                candidates = [side for side, r in rel.items() if r[1] <= low + SWITCH and side in feet_world]
                ahead = hip_world if before is None else K.vsub(K.vscale(hip_world, 2.0), before)  # as they were going
                if candidates:
                    def implied(side):
                        return (feet_world[side][0] - rel[side][0], feet_world[side][2] - rel[side][2])

                    def miss(side):  # how far standing on this foot puts the hips from where they were going
                        x, z = implied(side)
                        return math.hypot(x - ahead[0], z - ahead[2]) - (1e-3 if side == stance else 0.0)
                    stance = min(candidates, key=miss)
                    x, z = implied(stance)
                    before, hip_world = hip_world, (x, -low, z)
                else:
                    before, hip_world = hip_world, (ahead[0], -low, ahead[2])
            feet_world = {side: K.vadd(hip_world, r) for side, r in rel.items()}
            shift = K.vsub(hip_world, hip)
        out.append({n: (v[0] + shift[0], v[1] + shift[1], v[2] + shift[2], v[3]) for n, v in f.items()})
    return out


# ------------------------------------------------------------------ the subject on the floor, at R6 size
def sole_points(frame: Frame) -> list[float]:
    """Heights of the frame's heel and toe points (or ankles less ANKLE_TO_SOLE when it has none)."""
    soles = [p[1] for p in (point(frame, n) for n in SOLES) if p is not None]
    if not soles:
        soles = [p[1] - ANKLE_TO_SOLE for p in (point(frame, n) for n in ("left_ankle", "right_ankle")) if p is not None]
    return soles


def floor_height(frames: list[Frame]) -> float:
    """The floor: the lowest sole points over the clip (2nd percentile, so a stray point cannot sink it)."""
    lows = [min(s) for s in (sole_points(f) for f in frames) if s]
    if not lows:
        raise ValueError("no frame shows a foot")
    lows.sort()
    return lows[int(0.02 * (len(lows) - 1))]


def leg_length(frames: list[Frame]) -> float:
    """Hip to sole with the leg straight: the 90th percentile over frames and sides, or, for a track whose legs
    never straighten (a held deep squat, seiza), nearly the length along the bones (hip to knee to sole), which a
    bent knee does not shorten."""
    lengths, bones = [], []
    for f in frames:
        for side in ("left", "right"):
            hip = point(f, f"{side}_hip")
            knee = point(f, f"{side}_knee")
            heel = point(f, f"{side}_heel")
            ankle = point(f, f"{side}_ankle")
            if hip is None:
                continue
            if heel is not None:
                lengths.append(K.vdist(hip, heel))
            elif ankle is not None:
                lengths.append(K.vdist(hip, ankle) + ANKLE_TO_SOLE)
            if knee is not None and heel is not None:
                bones.append(K.vdist(hip, knee) + K.vdist(knee, heel))
            elif knee is not None and ankle is not None:
                bones.append(K.vdist(hip, knee) + K.vdist(knee, ankle) + ANKLE_TO_SOLE)
    if not lengths:
        raise ValueError("no frame shows a hip and a foot")

    def p90(values):
        values = sorted(values)
        return values[int(0.9 * (len(values) - 1))]

    # a leg near straight measures the same both ways; the bones' sum runs a little long, so it only decides
    # for a leg bent throughout
    return max(p90(lengths), 0.97 * p90(bones)) if bones else p90(lengths)


class Reference:
    """How the subject maps onto an R6 character: the facing at the first key becomes forward (-Z),
    the hips' starting point on the floor becomes the origin, and metres scale by leg length."""

    def __init__(self, frames: list[Frame], first: int, rig):
        from .body_pose import anatomy, limb_length
        from .geometry import world_transforms
        from .scene import hrp_offset

        q = torso_rotation(frames[first])
        hip = midpoint(frames[first], "left_hip", "right_hip")
        if q is None or hip is None:
            raise ValueError(f"frame {first} does not show the torso (both hips and shoulders)")
        self.rig = rig
        self.yaw = facing(q)
        self.q0 = K.q_axis_angle((0.0, 1.0, 0.0), math.radians(self.yaw))  # brings the first facing to -Z
        self.floor = floor_height(frames)
        self.anchor = (hip[0], self.floor, hip[2])
        a = anatomy(rig)
        self.anatomy = a
        legs = [l for l in a.limbs.values() if l.kind == "leg"]
        if not legs or any(not l.rigid for l in a.limbs.values()):
            raise ValueError("video reference maps onto R6 limbs (rigid arms and legs)")
        # rigid limbs: the solver's pivot-to-tip vector and the part's length axis, both at rest
        self.effectors = {k: tuple(rig.chains[l.chain]["effector_offset"]) for k, l in a.limbs.items()}
        self.axes = {k: long_axis(rig, l.joints[0]) for k, l in a.limbs.items()}
        self.reach = {k: limb_length(rig, l) for k, l in a.limbs.items()}  # pivot to tip, as the solver aims
        self.parts = {k: l.joints[0] for k, l in a.limbs.items()}
        # an R6 leg stands its length axis's extent tall (2 studs), not its pivot-to-sole length
        extent = [abs(K.vdot(self.effectors[l.key], self.axes[l.key])) for l in legs]
        self.scale = sum(extent) / len(extent) / leg_length(frames)
        pos, _ = world_transforms(rig, {}, (0.0, 0.0, 0.0))
        self.rest_root = tuple(hrp_offset(rig))
        self.pivots = {k: pos[l.joints[0]] for k, l in a.limbs.items()}
        self.rest_hip = K.vscale(K.vadd(*[pos[l.joints[0]] for l in legs]), 0.5)
        self.camera = K.qrot(self.q0, (0.0, 0.0, 1.0))  # toward the video's camera, in character space

    def place(self, p: K.Vec3) -> K.Vec3:
        """A landmark point in character space: studs, the floor at y = 0, facing -Z at the first key."""
        return K.vscale(K.qrot(self.q0, K.vsub(p, self.anchor)), self.scale)

    def turn(self, v: K.Vec3) -> K.Vec3:
        return K.qrot(self.q0, v)


def foot_spot(frame: Frame, side: str, ref: Reference) -> Optional[K.Vec3]:
    """Where one foot stands, in character space (studs, on the floor), or None when the frame does not
    show it on the floor (its sole more than CONTACT above it)."""
    soles = [q for q in (point(frame, f"{side}_heel"), point(frame, f"{side}_foot_index")) if q is not None]
    ankle = point(frame, f"{side}_ankle")
    if soles:
        low, ground = min(q[1] for q in soles), K.vscale(K.vadd(soles[0], soles[-1]), 0.5)
    elif ankle is not None:
        low, ground = ankle[1] - ANKLE_TO_SOLE, ankle
    else:
        return None
    if low - ref.floor > CONTACT:
        return None
    spot = ref.place(ground)
    return (spot[0], 0.0, spot[2])


# ------------------------------------------------------------------ one key pose as R6 body controls
def long_axis(rig, joint: str) -> K.Vec3:
    """A limb part's length axis at rest (its -Y), in rig space."""
    rest = rig.raw.get("parts", {}).get(joint, {}).get("rest_cframe")
    q = K.quat_from_mat([rest[3:6], rest[6:9], rest[9:12]]) if rest else K.IDENTITY
    return K.qrot(q, (0.0, -1.0, 0.0))


def aim_for_axis(effector: K.Vec3, axis: K.Vec3, wanted: K.Vec3) -> K.Vec3:
    """The direction to give a rigid leg's `direction` control (or its tip target) so that its part's
    length axis, not the pivot-to-tip line the solver aims, lies along `wanted`. R6 pivots sit off the
    limbs' centre lines (18 deg for an arm, 14 deg for a leg), so the two differ; an arm's `direction`
    already lays its block along it (body_pose.block_rotation).

    The solver turns `effector` onto the control's direction by the shortest rotation, which is the
    rotation about an axis perpendicular to `effector`. Every rotation carrying `axis` onto `wanted` is
    a swing followed by a twist about `wanted`; the twists whose rotation axis is perpendicular to
    `effector` are found by bisection, and the smallest rotation among them gives the direction."""
    e, a, w = K.vnorm(effector), K.vnorm(axis), K.vnorm(wanted)
    swing = K.q_from_to(a, w)

    def turned(twist):
        return K.qmul(K.q_axis_angle(w, twist), swing)

    def off(twist):  # the rotation axis's component along the effector (times sin(angle / 2))
        q = turned(twist)
        return q[0] * e[0] + q[1] * e[1] + q[2] * e[2]

    steps = 360
    best = None

    def consider(twist):
        nonlocal best
        q = turned(twist)
        angle = 2 * math.acos(min(1.0, abs(q[3])))
        if best is None or angle < best[0]:
            best = (angle, q)

    grid = [2 * math.pi * i / steps for i in range(steps + 1)]
    values = [off(t) for t in grid]
    for i in range(steps):
        lo, hi, f_lo, f_hi = grid[i], grid[i + 1], values[i], values[i + 1]
        if f_lo == 0.0 or f_lo * f_hi < 0:
            a0, a1, f0 = lo, hi, f_lo
            for _ in range(60):
                mid = (a0 + a1) / 2
                fm = off(mid)
                if (fm < 0) == (f0 < 0) and fm != 0.0:
                    a0, f0 = mid, fm
                else:
                    a1 = mid
            consider((a0 + a1) / 2)
    # A root the curve only touches (no sign change), as for a limb in its rest plane: refine each local
    # minimum of |off| by golden section and keep it when it reaches zero.
    for i in range(steps):
        before, here, after = abs(values[i - 1]) if i else abs(values[-2]), abs(values[i]), abs(values[i + 1])
        if here <= before and here <= after and here < 0.05:
            a0, a1 = grid[i] - 2 * math.pi / steps, grid[i] + 2 * math.pi / steps
            for _ in range(80):
                m0, m1 = a1 - 0.618034 * (a1 - a0), a0 + 0.618034 * (a1 - a0)
                if abs(off(m0)) < abs(off(m1)):
                    a1 = m1
                else:
                    a0 = m0
            if abs(off((a0 + a1) / 2)) < 1e-7:
                consider((a0 + a1) / 2)
    if best is None:  # cannot happen for unit vectors; aim the pivot-to-tip line instead
        return w
    q = best[1]
    if best[0] > math.pi - 1e-3:
        # a half turn (the limb straight along its own axis reversed, as an arm straight overhead): the solver
        # reaches a reversed effector about any axis, so aim a hair short of it, about the one axis that carries
        # the part's axis onto `wanted` and is perpendicular to the effector (the solver's shortest turn)
        n = K.vcross(e, a)
        if K.vlen(n) < 1e-6:  # the pivot on the part's axis line: any half turn about a normal to it will do
            n = (q[0], q[1], q[2])
        q = K.q_axis_angle(K.vnorm(n), math.pi - math.radians(0.2))
    return K.vnorm(K.qrot(q, e))


def limb_directions(frame: Frame, ref: Reference) -> dict[str, K.Vec3]:
    """Each seen limb's shoulder-to-wrist or hip-to-ankle direction, in character space."""
    out = {}
    for key, (a, b) in LIMBS.items():
        pa, pb = point(frame, a), point(frame, b)
        if pa is not None and pb is not None and K.vdist(pa, pb) > 1e-6:
            out[key] = K.vnorm(ref.turn(K.vsub(pb, pa)))
    return out


def _swing_up(corner, direction: K.Vec3, plane: K.Vec3, want: float, limit: float = math.pi / 2) -> K.Vec3:
    """A rigid leg's direction swung up from `direction`, in the vertical plane through `plane` (a
    horizontal direction), until corner(direction) reaches `want`, by `limit` radians at most (never past
    level): the least swing that clears, else the most allowed."""
    u = K.vnorm((plane[0], 0.0, plane[2]))
    start = math.atan2(max(0.0, K.vdot(direction, u)), max(1e-9, -direction[1]))
    top = min(math.pi / 2, start + limit)

    def aim(angle):
        return K.vnorm(K.vadd(K.vscale(u, math.sin(angle)), (0.0, -math.cos(angle), 0.0)))

    lo = start
    for step in range(1, 91):  # a tilted box first dips its corner, so walk up before refining
        hi = min(top, start + math.radians(step))
        if corner(aim(hi)) >= want:
            for _ in range(30):
                mid = 0.5 * (lo + hi)
                if corner(aim(mid)) >= want:
                    hi = mid
                else:
                    lo = mid
            return aim(hi)
        lo = hi
        if hi >= top:
            break
    return aim(top)


def controls(frame: Frame, ref: Reference, head: Optional[Frame] = None,
             feet: Optional[dict[str, Any]] = None, replace: frozenset = frozenset()) -> dict[str, Any]:
    """Body controls for author_poses from one frame's landmarks, the directions they were taken from
    (character space), the limbs the frame does not show, how each foot is set (`feet`), and notes.
    `head`: the frame to read the head's points from, when not `frame` (a smoothed copy: they sit close
    together, so jitter turns the head more than anything else). A foot's control is `at` its R6 leg's
    tip with the leg aimed along the video's (a target in place, so editing the pelvis later leaves it
    where it stands). `feet` carries the feet the video plants from key to key ({foot: {video}}, updated
    in place) and the result says how each foot stands: `planted` on the floor where it stood at the key
    before (unless named in `replace`), `placed` on the floor somewhere new, or `aimed` in the air;
    holding a planted foot on its spot is the plants' job (plant_spans)."""
    from .body_pose import _lowest_corner

    q = torso_rotation(frame)
    hip = midpoint(frame, "left_hip", "right_hip")
    if q is None or hip is None:
        raise ValueError("this frame does not show the torso (both hips and shoulders)")
    torso = K.qmul(ref.q0, q)
    turn, lean, tilt = turn_lean_tilt(torso)
    inverse = K.qconj(torso)
    measured = limb_directions(frame, ref)
    body: dict[str, Any] = {}
    aimed: dict[str, K.Vec3] = {}
    for key in LIMBS:
        if key in measured and key in ref.anatomy.limbs:
            # aim the part's length axis along the limb: the solver lays an arm's block along its
            # direction; a leg's pivot-to-tip aim is turned for it (feet are given as targets below,
            # once the body is placed)
            aimed[key] = aim_for_axis(ref.effectors[key], ref.axes[key], measured[key])
            if ref.anatomy.limbs[key].kind != "leg":
                body[key] = dict(direction=[round(v, 5) for v in K.qrot(inverse, measured[key])])
    # Across the floor the hips go where the video's are. Up and down, the rigid legs decide: aimed along
    # the video's legs, the lowest corner of an R6 leg the video has on the floor rests just above it (so
    # the solver keeps each leg as aimed rather than refitting it to the floor), or, when both feet are in
    # the air, the lowest one rests as far above it as the video's lowest foot is.
    root = K.vsub(ref.place(hip), K.qrot(torso, K.vsub(ref.rest_hip, ref.rest_root)))
    notes = []
    sides = (("right_foot", "right"), ("left_foot", "left"))

    def corner(key, direction):  # the leg's lowest corner, from the root
        pivot = K.qrot(torso, K.vsub(ref.pivots[key], ref.rest_root))
        low = _lowest_corner(ref.rig, ref.parts[key], pivot, K.q_from_to(ref.effectors[key], direction))
        return low if low is not None else pivot[1] + direction[1] * ref.reach[key]

    lows = {key: corner(key, aimed[key]) for key, _ in sides if key in aimed}
    grounded = [key for key, side in sides if key in lows and foot_spot(frame, side, ref) is not None]
    if lows:
        video_low = sole_points(frame)
        above = min(video_low) - ref.floor if video_low else 0.0
        if grounded:
            height = HOVER - min(lows[key] for key in grounded)
        else:
            height = (above * ref.scale if above > CONTACT else 0.0) + HOVER - min(lows.values())
        if height - root[1] > 0.1:
            notes.append(f"the body stands {height - root[1]:.2f} studs higher than the video's hips: rigid R6 "
                         "legs cannot bend")
        root = (root[0], height, root[2])
        # a foot the video clearly lifts that its rigid leg (aimed through a bent knee) would push through the
        # floor swings up by the least angle that clears the floor, SWING_LIMIT at most, so the leg stays the
        # video's (a foot barely off the floor keeps its aim: holding it out is the plants' job)
        for key, side in sides:
            if key not in lows or key in grounded:
                continue
            soles = [q[1] for q in (point(frame, f"{side}_heel"), point(frame, f"{side}_foot_index")) if q is not None]
            ankle = point(frame, f"{side}_ankle")
            sole = min(soles) if soles else (ankle[1] - ANKLE_TO_SOLE if ankle is not None else ref.floor)
            if sole - ref.floor <= LIFTED:
                continue
            want = HOVER - height  # just clear of the floor
            if lows[key] >= want - 1e-4:
                continue
            # up along the leg's own lean (where swinging gains height fastest), else the thigh's, else forward
            knee, hip_point = point(frame, f"{side}_knee"), point(frame, f"{side}_hip")
            thigh = ref.turn(K.vsub(knee, hip_point)) if knee is not None and hip_point is not None else aimed[key]
            plane = aimed[key] if math.hypot(aimed[key][0], aimed[key][2]) > 0.05 * K.vlen(aimed[key]) else \
                (thigh if math.hypot(thigh[0], thigh[2]) > 0.05 * K.vlen(thigh) else K.qrot(torso, (0.0, 0.0, -1.0)))
            swung = _swing_up(lambda d, key=key: corner(key, d), aimed[key], plane, want, math.radians(SWING_LIMIT))
            turned = math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(K.vnorm(swung), K.vnorm(aimed[key]))))))
            aimed[key] = swung
            dip = want - corner(key, swung)
            if dip > 1e-3:
                notes.append(f"the {side} leg dips {dip:.2f} studs under the floor: a rigid R6 leg aimed through the "
                             f"video's bent knee reaches below it, and clearing it would turn the leg more than "
                             f"{SWING_LIMIT:g} deg from the video's")
            else:
                notes.append(f"the {side} leg swings up {turned:.0f} deg to clear the floor: a rigid R6 leg aimed "
                             "through the video's bent knee would reach below it")
    held_feet = {} if feet is None else feet
    set_feet = {}
    for key, side in (("right_foot", "right"), ("left_foot", "left")):
        if key not in aimed:
            continue  # unseen: it keeps its pose from the key before
        tip = K.vadd(root, K.vadd(K.qrot(torso, K.vsub(ref.pivots[key], ref.rest_root)),
                                  K.vscale(aimed[key], ref.reach[key])))
        body[key] = dict(at=[round(v, 4) for v in tip])
        spot = foot_spot(frame, side, ref)
        held = held_feet.get(key)
        if spot is None:
            held_feet.pop(key, None)
            set_feet[key] = "aimed"
        elif held is not None and key not in replace and \
                math.hypot(spot[0] - held["video"][0], spot[2] - held["video"][2]) <= MOVED:
            set_feet[key] = "planted"
        else:
            held_feet[key] = dict(video=spot)
            set_feet[key] = "placed"
    offset = K.vsub(root, ref.rest_root)
    body["pelvis"] = dict(turn=round(turn, 2), lean=round(lean, 2), tilt=round(tilt, 2),
                          offset=[round(v, 4) for v in offset])
    look = look_direction(head if head is not None else frame)
    looked = None
    if look is not None:
        head_turn, nod = turn_nod(K.qrot(inverse, ref.turn(look)))
        body["head"] = dict(turn=round(head_turn, 2), nod=round(nod, 2))
        looked = [round(v, 6) for v in K.vnorm(ref.turn(look))]
    unseen = [k for k in LIMBS if k not in measured]
    return dict(body=body, measured={**{k: [round(c, 6) for c in v] for k, v in measured.items()},
                                     **({"head": looked} if looked else {})},
                unseen=unseen, notes=notes, feet=set_feet)


# ------------------------------------------------------------------ key poses
def _motion(a: Frame, b: Frame) -> dict[str, K.Vec3]:
    """Each main joint's displacement from frame a to frame b, less the hips' travel across the floor.
    A jump's rise and fall counts; drifting or walking across the floor does not, so travel cannot hide
    an extreme of the pose (a head leading a turn, say)."""
    ha, hb = midpoint(a, "left_hip", "right_hip"), midpoint(b, "left_hip", "right_hip")
    drift = (0.0, 0.0, 0.0) if ha is None or hb is None else (hb[0] - ha[0], 0.0, hb[2] - ha[2])
    out = {}
    for name in SPEED_JOINTS:
        pa, pb = point(a, name), point(b, name)
        if pa is not None and pb is not None:
            out[name] = K.vsub(K.vsub(pb, pa), drift)
    return out


def _moved(a: Frame, b: Frame) -> float:
    """How far the pose moved from frame a to frame b: `_motion`'s displacements, summed."""
    return sum(K.vlen(d) for d in _motion(a, b).values())


def turning(frames: list[Frame], f: int, noise: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> float:
    """How sharply the pose's motion changes direction at frame f, in degrees: the angle between its
    motion into f and out of f, every main joint's displacement taken together. Where a slow motion
    stops and a fast one starts, every speed measured at f includes the fast step, so the slowest frame
    falls a frame onto the slow side; the change of direction stays on f. Zero when either step is too
    small to stand clear of the jitter (`noise`, per axis), whose direction would be the jitter's."""
    if f <= 0 or f >= len(frames) - 1:
        return 0.0
    into, out = _motion(frames[f - 1], frames[f]), _motion(frames[f], frames[f + 1])
    names = into.keys() & out.keys()
    dot = sum(K.vdot(into[n], out[n]) for n in names)
    a = math.sqrt(sum(K.vdot(into[n], into[n]) for n in names))
    b = math.sqrt(sum(K.vdot(out[n], out[n]) for n in names))
    clear = 3.0 * math.sqrt(2 * len(names) * sum(x * x for x in noise))  # three jitter-only steps
    if min(a, b) <= max(1e-12, clear):
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, dot / (a * b)))))


def speed(frames: list[Frame], fps: float) -> list[float]:
    """Whole-body speed per frame: central differences of `_moved`, in metres per second summed over
    the main joints."""
    n = len(frames)
    out = []
    for i in range(n):
        a, b = max(0, i - 1), min(n - 1, i + 1)
        out.append(_moved(frames[a], frames[b]) * fps / (b - a) if b > a else 0.0)
    return out


def steps(frames: list[Frame], fps: float) -> list[float]:
    """Whole-body speed between consecutive frames: steps[i] runs from frame i to frame i + 1."""
    return [_moved(frames[i], frames[i + 1]) * fps for i in range(len(frames) - 1)]


def jitter(frames: list[Frame]) -> tuple[float, float, float]:
    """The landmarks' jitter per axis, in metres: the median absolute third difference over the main
    joints and frames, as a standard deviation (white noise's third difference spreads sqrt(20) times
    as wide). Smooth motion barely has one at video rates; a second difference would count a fast
    clean swing as millimetres of jitter."""
    d3: tuple[list[float], list[float], list[float]] = ([], [], [])
    for i in range(1, len(frames) - 2):
        for name in SPEED_JOINTS:
            pts = [point(frames[j], name) for j in range(i - 1, i + 3)]
            if all(p is not None for p in pts):
                a, b, c, d = pts
                for k in range(3):
                    d3[k].append(abs(d[k] - 3 * c[k] + 3 * b[k] - a[k]))
    return tuple(statistics.median(d) / 0.6745 / math.sqrt(20) if d else 0.0 for d in d3)


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[int(q * (len(ordered) - 1))] if ordered else 0.0


def stillness(noise: tuple[float, float, float], fps: float, sigma: float, n: int = 400) -> dict[str, float]:
    """What a body standing still looks like under a clip's jitter (simulated with a fixed seed, so it
    is repeatable): the 99th percentile of its speed between frames once smoothed as the clip is
    (`step`, m/s summed over the joints); three standard deviations of its smoothed speed (`wiggle`,
    how deep a dip the jitter alone makes); and the 99th percentile of how far its joints stray from
    the held pose, squared in units of the jitter and summed (`stray`)."""
    rng = random.Random(8)
    frames = [{name: (rng.gauss(0.0, noise[0]), rng.gauss(0.0, noise[1]), rng.gauss(0.0, noise[2]), 1.0)
               for name in SPEED_JOINTS} for _ in range(n)]
    unit = [{name: (rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0)) for name in SPEED_JOINTS}
            for _ in range(n)]
    smoothed = smooth(frames, sigma)
    return dict(step=_quantile(steps(smoothed, fps), 0.99), wiggle=3 * statistics.pstdev(speed(smoothed, fps)),
                stray=_quantile([sum(K.vdot(f[name], f[name]) for name in SPEED_JOINTS) for f in unit], 0.99))


def _gain(sigma: float) -> float:
    """How much of a white jitter survives `smooth` with this sigma (its spread in a frame's value)."""
    if sigma <= 0:
        return 1.0
    reach = int(math.ceil(3 * sigma))
    w = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-reach, reach + 1)]
    return math.sqrt(sum(x * x for x in w)) / sum(w)


def _head_jitter(look: K.Vec3, noise: tuple[float, float, float]) -> float:
    """Radians the jitter turns a look direction, per axis across its line of sight, before smoothing:
    the jitter across the line over the eyes' distance from the ears."""
    u = K.vnorm(look)
    across = math.sqrt(sum(noise[k] ** 2 * (1 - u[k] ** 2) for k in range(3)) / 2)
    return across / K.vlen(look)


def _mean(vectors: list[K.Vec3]) -> K.Vec3:
    total = (0.0, 0.0, 0.0)
    for v in vectors:
        total = K.vadd(total, v)
    return K.vscale(total, 1.0 / len(vectors))


def _angle(a: K.Vec3, b: K.Vec3) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, K.vdot(K.vnorm(a), K.vnorm(b))))))


def _runs(flags: list[bool]) -> list[tuple[int, int]]:
    out, i = [], 0
    while i < len(flags):
        if flags[i]:
            j = i
            while j + 1 < len(flags) and flags[j + 1]:
                j += 1
            out.append((i, j))
            i = j + 1
        else:
            i += 1
    return out


def average(frames: list[Frame], first: int, last: int) -> Frame:
    """Frames first..last averaged point by point (each point over the frames that show it)."""
    out: Frame = {}
    for name in {n for f in frames[first:last + 1] for n in f}:
        seen = [f[name] for f in frames[first:last + 1] if point(f, name) is not None]
        if seen:
            out[name] = tuple(sum(v[k] for v in seen) / len(seen) for k in range(4))
    return out


def _held_pose(frames: list[Frame], first: int, last: int) -> dict[str, K.Vec3]:
    """Each main joint's average position over frames first..last."""
    pose = {}
    for name in SPEED_JOINTS:
        pts = [p for p in (point(frames[i], name) for i in range(first, last + 1)) if p is not None]
        if pts:
            pose[name] = tuple(sum(p[k] for p in pts) / len(pts) for k in range(3))
    return pose


def _in_pose(frame: Frame, pose: dict[str, K.Vec3], scale: tuple[float, float, float], limit: float) -> bool:
    """Whether a frame shows the held pose: every main joint within SETTLED_JOINT of it, or the joints'
    distances from it, squared in units of the jitter (`scale` per axis) and summed, within `limit`
    (what jitter alone gives). The sum hears a few joints settling together better than any one does."""
    total, near = 0.0, True
    for name, held in pose.items():
        p = point(frame, name)
        if p is None:
            continue
        d = K.vsub(p, held)
        near = near and K.vlen(d) <= SETTLED_JOINT
        total += sum((d[k] / scale[k]) ** 2 for k in range(3))
    return near or total <= limit


def pick_keys(frames: list[Frame], fps: float, *, smoothing: float = 0.05, min_gap: float = 0.12,
              prominence: float = 0.3, hold_speed: float = 0.1) -> dict[str, Any]:
    """Key poses where the motion holds or turns, on raw (unsmoothed) frames.

    Motion is measured on a copy smoothed without lag (`smoothing`, seconds) and compared with what a
    still body looks like under the clip's own jitter (`stillness`), never below an absolute floor.
    - A hold is a run of still frames. Its arrival and departure are placed on the raw frames: the first
      and last frames that show the held pose, as far as the jitter can tell (`_in_pose`). It is keyed
      at its arrival and holds to its departure (`holds`). A stop shorter than HOLD_MIN seconds, or a
      slow motion that strays from its average pose, is not a hold.
    - A turn is a local minimum of speed that dips at least `prominence` below the lower of its
      neighbouring peaks (within a second), and deeper than the jitter alone dips it. It goes to the
      frame within a few where the raw motion turns most sharply (`turning`, at least TURNED degrees),
      or else to the one of least motion on a copy smoothed a third as much (smoothing drags a fast-in,
      slow-out extreme toward its slow side). That lighter copy finds turns of its own too, such as a
      head that stops leading just as the body starts, which heavier smoothing blurs into one motion;
      its jitter is weighed the same way. A hold's head must hold too: a head still turning beyond its
      jitter is a pose still moving.
    - Keys are at least `min_gap` seconds apart (holds first, then the deepest turns). The first frame is
      a key; a hold arriving within `min_gap` of it folds into it when frame 0 already shows the held
      pose. The last frame is a key unless a hold lasts to it: the hold then ends the clip. A still clip
      is one key, holding to the end."""
    n = len(frames)
    sigma = smoothing * fps
    smoothed = smooth(frames, sigma)
    v, s = speed(smoothed, fps), steps(smoothed, fps)
    fine = speed(smooth(frames, sigma / 3), fps)
    noise = jitter(frames)
    bend = [turning(frames, f, noise) for f in range(n)]  # raw: even light smoothing slides a fast-in, slow-out turn
    looks = [look_direction(f) for f in smoothed]
    gain = _gain(sigma)
    still, still_fine = stillness(noise, fps, sigma), stillness(noise, fps, sigma / 3)
    peak = _quantile(v, 0.9)
    still_at = max(STILL_FLOOR, hold_speed * peak, 1.2 * still["step"])
    scale = tuple(max(1e-3, x) for x in noise)
    blur = int(math.ceil(sigma))           # how far smoothing spreads a hold's edges
    snap = max(1, round(0.07 * fps))       # how far a key may move onto the raw motion
    gap = max(1, int(round(min_gap * fps)))
    shortest = max(2, round(HOLD_MIN * fps))
    holds: dict[int, int] = {}             # arrival -> departure
    shapes: dict[int, tuple[dict[str, K.Vec3], float]] = {}  # arrival -> (held pose, its stray limit)
    held = [False] * n
    candidates: list[tuple[int, float, str]] = []
    for i, k in _runs([x < still_at for x in s]):  # a still clip is one run: its first frame holds to the end
        lo, hi = i + blur, k + 1 - blur    # the run's core, clear of the smoothing's spread
        if lo > hi:
            lo = hi = (i + k + 1) // 2
        pose = _held_pose(frames, lo, hi)
        limit = 1.15 * still["stray"] * (1 + 1 / (hi - lo + 1))  # the held pose is an average too
        a, d = lo, hi
        while a - 1 >= max(0, i - blur - snap) and _in_pose(frames[a - 1], pose, scale, limit):
            a -= 1
        while d + 1 <= min(n - 1, k + 1 + blur + snap) and _in_pose(frames[d + 1], pose, scale, limit):
            d += 1
        if d - a < shortest or not all(_in_pose(frames[x], pose, scale, limit) for x in range(a, d + 1)):
            continue  # too brief to hold, or slow motion rather than a pose held: the turns below find it
        core = [looks[x] for x in range(lo, hi + 1) if looks[x] is not None]
        if core:  # the head holds too: a head still turning is a pose still moving
            held_look = _mean(core)
            # 3.03 spreads: the 99th percentile of a jitter that turns the look two ways at once (Rayleigh)
            reach_deg = max(HEAD_STILL, math.degrees(1.15 * 3.03 * gain * _head_jitter(held_look, noise)
                                                     * math.sqrt(1 + 1 / len(core))))
            if any(looks[x] is not None and _angle(looks[x], held_look) > reach_deg for x in range(a, d + 1)):
                continue
        holds[a] = d
        shapes[a] = (pose, limit)
        held[a:d + 1] = [True] * (d + 1 - a)
        if a > 0:
            candidates.append((a, 2.0, "hold"))
    for track, wiggle, weight in ((v, still["wiggle"], 1.0), (fine, still_fine["wiggle"], 0.9)):
        for i in range(1, n - 1):
            if held[i] or not (track[i] <= track[i - 1] and track[i] < track[i + 1]):
                continue
            # the neighbouring peaks within a second; the clip's end frames have one-sided, noisier speeds
            lower = min(max(track[max(1, i - int(fps)):i + 1]), max(track[i:min(n - 1, i + int(fps) + 1)]))
            dip = lower - track[i]
            if dip <= max(wiggle, 0.5 * STILL_FLOOR) or dip / lower < prominence:
                continue
            near = [x for x in range(max(1, i - snap), min(n - 2, i + snap) + 1) if not held[x]] or [i]
            sharpest = max(near, key=lambda x: (bend[x], -abs(x - i)))
            at = sharpest if bend[sharpest] >= TURNED else min(near, key=lambda x: (fine[x], abs(x - i)))
            candidates.append((at, weight * dip / lower, "turn"))
    keys = {0: "start", n - 1: "end"}
    taken = {0, n - 1} | ({holds[0]} if 0 in holds else set())  # a hold's end is a moment already marked
    for frame, _, kind in sorted(candidates, key=lambda c: (-c[1], c[0])):
        if all(abs(frame - k) >= gap for k in taken):
            keys[frame] = kind
            taken |= {frame, holds[frame]} if kind == "hold" else {frame}
    for a, d in sorted(holds.items()):  # a hold arriving too close to the start holds the first pose ...
        if a not in keys and a < gap and not any(0 < k <= d for k in keys) and \
                (a == 0 or _in_pose(frames[0], shapes[a][0], scale, shapes[a][1])):  # ... if it is the first pose
            holds[0] = max(holds.get(0, 0), d)
    last = n - 1
    for a in sorted(holds):  # a hold still held at the last frames ends the clip: no raw last key after it
        if a in keys and a < last and holds[a] >= last - snap and not any(a < k < last for k in keys):
            holds[a] = last
            del keys[last]
            break
    order = sorted(keys)
    return dict(keys=order, kinds=[keys[k] for k in order], holds={k: d for k, d in holds.items() if k in keys},
                speed=v, peak=peak, still_at=still_at, jitter=noise)


def key_times(picked: dict[str, Any]) -> list[int]:
    """The frames an animator would mark: every key, and where each hold ends (a hold to the clip's end
    ends at its last frame)."""
    return sorted(set(picked["keys"]) | set(picked["holds"].values()))


def poses_for(frames: list[Frame], fps: float, keys: list[int], ref: Reference, offset: int = 0,
              kinds: Optional[list[str]] = None, holds: Optional[dict[int, int]] = None,
              heads: Optional[list[Frame]] = None, out_fps: Optional[float] = None,
              replace: frozenset = frozenset()) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """author_poses keys from the landmarks at each key frame, timed from the first key and named by
    video frame (`offset` is the first frame of `frames` in the video). A hold (`holds`: key frame ->
    departure frame) keeps its pose until it departs, ending at least one output frame (`out_fps`)
    before the next key, and takes its landmarks averaged over the hold. A key within one output frame
    of the key before is skipped. The head reads `heads` (a smoothed copy) when given. A key whose frame
    does not show the torso takes the nearest frame that does (within NEAR frames), or is skipped; a
    limb the estimator lost there is taken from a frame within NEAR that shows it, or keeps its pose from
    the key before. Feet on the floor are placed, and stay planted while the video's stay put (see
    `controls`; `replace`: {(video frame, foot)} placed anew instead). Returns the poses and, per key,
    what was measured (and the key frame's own raw directions), what not, and how each foot was set."""
    poses, rows = [], []
    step = max(1, math.ceil(fps / out_fps - 1e-9)) if out_fps else 1  # track frames in one output frame
    feet: dict[str, Any] = {}
    last_time = None
    for i, k in enumerate(keys):
        at = nearest_seen(frames, k, TORSO)
        row = dict(frame=k + offset, kind=(kinds or [None] * len(keys))[i])
        if at is None:
            row["skipped"] = (f"video frames {max(0, k - NEAR) + offset}..{min(len(frames) - 1, k + NEAR) + offset} "
                              "do not show the torso (both hips and shoulders)")
            rows.append(row)
            continue
        time = (k - keys[0]) / fps
        if out_fps and last_time is not None and round(time * out_fps) <= round(last_time * out_fps):
            row["skipped"] = f"within one {out_fps:g} fps frame of the key before"
            rows.append(row)
            continue
        if at != k:
            row["landmarks_from"] = at + offset
        later = [x for x in keys if x > k]
        until = (holds or {}).get(k)
        end = None if until is None else (min(until, later[0] - step) if later else until)
        source, face = frames[at], heads[at] if heads else None
        if end is not None and end > at:
            held = average(frames, at, end)
            if sees(held, TORSO):
                source, face = held, average(heads, at, end) if heads else None
                row["landmarks_averaged"] = [at + offset, end + offset]
        c = controls(source, ref, face, feet, frozenset(foot for frame, foot in replace if frame == k + offset))
        row["raw"] = {k2: [round(x, 6) for x in v] for k2, v in limb_directions(frames[at], ref).items()}
        for limb in list(c["unseen"]):
            near = nearest_seen(frames, at, LIMBS[limb])
            if near is None:
                continue
            torso = K.qmul(ref.q0, torso_rotation(source))
            d = limb_directions(frames[near], ref)[limb]
            # an arm's direction lays its block along the limb; a leg's aims its pivot-to-tip line
            aim = d if ref.anatomy.limbs[limb].kind != "leg" else aim_for_axis(ref.effectors[limb], ref.axes[limb], d)
            c["body"][limb] = dict(direction=[round(x, 5) for x in K.qrot(K.qconj(torso), aim)])
            c["measured"][limb] = [round(x, 6) for x in d]
            c["unseen"].remove(limb)
            row.setdefault("borrowed", {})[limb] = near + offset
        pose = dict(time=round(time, 4), id=f"key_{k + offset}", body=c["body"], note=f"video frame {k + offset}")
        if end is not None and end > k:
            pose["hold"] = round((end - k) / fps, 4)
            row["hold_until"] = end + offset
        poses.append(pose)
        last_time = time
        row.update(time=pose["time"], id=pose["id"], measured=c["measured"], unseen=c["unseen"], notes=c["notes"],
                   feet=c["feet"], spots={key: feet[key]["video"] for key, how in c["feet"].items() if how != "aimed"})
        rows.append(row)
    return poses, rows


def plant_spans(rows: list[dict[str, Any]], frames: list[Frame], ref: Reference, offset: int = 0
                ) -> list[dict[str, Any]]:
    """Per foot, how long it stays where a key placed it, to hold the rigid leg there between keys: from
    that key, through the keys that keep it planted, until the video's foot leaves its spot (a take-off
    between keys) or the next key arrives. [{foot, from_beat, frames: [first, last]}] in track frames
    (of `frames`, whose first is video frame `offset`), two frames or longer."""
    kept = [r for r in rows if "skipped" not in r]
    spans = []
    for key, foot in (("right_foot", "right"), ("left_foot", "left")):
        i = 0
        while i < len(kept):
            if kept[i]["feet"].get(key) != "placed":
                i += 1
                continue
            spot = kept[i]["spots"][key]
            j = i
            while j + 1 < len(kept) and kept[j + 1]["feet"].get(key) == "planted":
                j += 1
            last = max(kept[j]["frame"], kept[j].get("hold_until", kept[j]["frame"])) - offset
            stop = kept[j + 1]["frame"] - offset - 1 if j + 1 < len(kept) else last  # the clip ends at its last key
            while last + 1 <= stop:
                there = foot_spot(frames[last + 1], foot, ref)
                if there is None or math.hypot(there[0] - spot[0], there[2] - spot[2]) > MOVED:
                    break
                last += 1
            first = kept[i]["frame"] - offset
            if last > first:
                spans.append(dict(foot=foot, from_beat=kept[i]["id"], frames=[first, last]))
            i = j + 1
    return spans


# ------------------------------------------------------------------ the sheet: video frame | R6 pose, front and side
BONES = (("left_shoulder", "right_shoulder"), ("left_hip", "right_hip"), ("left_shoulder", "left_hip"),
         ("right_shoulder", "right_hip"), ("left_shoulder", "left_elbow"), ("left_elbow", "left_wrist"),
         ("right_shoulder", "right_elbow"), ("right_elbow", "right_wrist"), ("left_hip", "left_knee"),
         ("left_knee", "left_ankle"), ("right_hip", "right_knee"), ("right_knee", "right_ankle"),
         ("left_ankle", "left_heel"), ("left_heel", "left_foot_index"), ("left_ankle", "left_foot_index"),
         ("right_ankle", "right_heel"), ("right_heel", "right_foot_index"), ("right_ankle", "right_foot_index"),
         ("left_ear", "left_eye"), ("left_eye", "nose"), ("right_ear", "right_eye"), ("right_eye", "nose"))
PANEL = 300               # sheet panels are PANEL pixels tall
R6_CAMERA = (11.0, 40.0)  # studs from the torso, vertical FOV: the whole R6 body in about 70% of the height


def figure(frames: list[Frame], keys: list[int], size: tuple[int, int],
           toward: K.Vec3 = (0.0, 0.0, 1.0)) -> dict[int, Any]:
    """Each key's landmarks seen from `toward` (a level direction from the subject to the viewer, in
    landmark space; the video's camera by default), one scale for every key, drawn as a stick figure:
    the subject's right side blue, left side orange."""
    from PIL import Image, ImageDraw

    right = K.vnorm(K.vcross((0.0, 1.0, 0.0), toward))

    def flat(p):
        return (K.vdot(p, right), p[1])
    pts = [flat(p) for k in keys for p in (point(frames[k], n) for n in NAMES) if p is not None]
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    w, h = size
    s = 0.8 * min(w / max(1e-6, x1 - x0), h / max(1e-6, y1 - y0))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2

    def px(p):
        q = flat(p)
        return (w / 2 + (q[0] - cx) * s, h / 2 - (q[1] - cy) * s)
    out = {}
    for k in keys:
        img = Image.new("RGB", size, (22, 24, 30))
        draw = ImageDraw.Draw(img)
        for a, b in BONES:
            pa, pb = point(frames[k], a), point(frames[k], b)
            if pa is None or pb is None:
                continue
            side = a.split("_")[0] if a.startswith(("left", "right")) else b.split("_")[0]
            color = (92, 152, 238) if side == "right" else (238, 138, 92)
            draw.line([px(pa), px(pb)], fill=color, width=3)
        out[k] = img
    return out


def r6_actor(rig, bake, frame: int):
    """The baked R6 pose at a frame as a posed actor in rig space (the floor at y = 0)."""
    from .game_context import CF
    from .geometry import world_transforms
    from .scene import ActorPose, hrp_offset

    local = {j: bake.local_quats[j][frame] for j in bake.joints}
    pos, rot = world_transforms(rig, local, bake.root_pos[frame])
    offset = tuple(hrp_offset(rig))
    return ActorPose(actor="reference", rig=rig, root=CF(offset, ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))),
                     pos=pos, rot=rot, clip="video_reference", clip_time=frame / bake.fps, frame=float(frame),
                     hrp_offset=offset)


def render_r6(actor, ref: Reference, size: tuple[int, int], toward: Optional[K.Vec3] = None):
    """The R6 pose seen from `toward` (character space; the video's camera by default), looking at the
    torso, as render_shot draws it."""
    from .game_context import CF
    from .raycast import PinholeCamera
    from .shot_render import render_frame

    centre = actor.part_frame("Torso").p
    distance, fov = R6_CAMERA
    eye = K.vadd(centre, K.vscale(K.vnorm(toward or ref.camera), distance))
    camera = PinholeCamera(CF.look_at(eye, centre), fov, size[0], size[1])
    image, _, _ = render_frame({"reference": actor}, camera, floor_y=0.0, contacts=[], held=False, label_lines=[],
                               checks=False, annotate=False)
    return image


def sheet(rows: list[tuple[list[Any], list[str]]], path: Path) -> Path:
    """Rows of (images, text lines) into one PNG, the images side by side at PANEL height."""
    from PIL import Image, ImageDraw

    rows = [([_fit(i) for i in images], text) for images, text in rows]
    width = max(sum(i.width for i in images) + 4 * (len(images) + 1) for images, _ in rows)
    line = 15
    heights = [PANEL + 10 + line * len(text) for _, text in rows]
    out = Image.new("RGB", (width, sum(heights) + 4 * len(rows)), (12, 12, 16))
    draw = ImageDraw.Draw(out)
    y = 0
    for (images, text), h in zip(rows, heights):
        for i, t in enumerate(text):
            draw.text((6, y + 4 + i * line), t, fill=(236, 238, 242) if i == 0 else (160, 165, 176))
        top, x = y + 8 + line * len(text), 4
        for img in images:
            out.paste(img, (x, top))
            x += img.width + 4
        y += h + 4
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(path)
    return path


def _fit(image):
    if image.height == PANEL:
        return image
    return image.resize((max(1, round(image.width * PANEL / image.height)), PANEL))


# ------------------------------------------------------------------ video
def _tool(name: str) -> str:
    env = os.environ.get(f"ANIMMCP_{name.upper()}")
    if env:
        return env
    found = shutil.which(name)
    if found:
        return found
    for folder in (r"C:\ProgramData\chocolatey\bin", r"C:\ffmpeg\bin"):
        path = Path(folder) / f"{name}.exe"
        if path.is_file():
            return str(path)
    raise ValueError(f"{name} is not installed (set ANIMMCP_{name.upper()} to its path)")


def probe(video: str) -> dict[str, Any]:
    """fps, frame count, size and duration of a video's first video stream (ffprobe)."""
    out = subprocess.run([_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_frames",
                          "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames,duration",
                          "-of", "json", video], capture_output=True, text=True, timeout=300)
    if out.returncode != 0:
        raise ValueError(f"ffprobe could not read {video}: {out.stderr.strip()[-300:]}")
    streams = json.loads(out.stdout).get("streams") or []
    if not streams:
        raise ValueError(f"{video} has no video stream")
    s = streams[0]
    num, den = (float(x) for x in s["r_frame_rate"].split("/"))
    fps = num / den if den else num
    frames = int(s.get("nb_read_frames") or 0)
    return dict(fps=fps, frames=frames, size=[int(s["width"]), int(s["height"])],
                duration=float(s.get("duration") or (frames / fps if fps else 0.0)))


def extract_frames(video: str, folder: Path) -> list[Path]:
    """Every frame of the video as numbered PNGs (frame 0 is the first), one per decoded frame."""
    folder.mkdir(parents=True, exist_ok=True)
    out = subprocess.run([_tool("ffmpeg"), "-v", "error", "-y", "-i", video, "-fps_mode", "passthrough",
                          "-start_number", "0", str(folder / "frame_%05d.png")], capture_output=True, text=True,
                         timeout=900)
    if out.returncode != 0:
        raise ValueError(f"ffmpeg could not extract frames: {out.stderr.strip()[-300:]}")
    return sorted(folder.glob("frame_*.png"))
