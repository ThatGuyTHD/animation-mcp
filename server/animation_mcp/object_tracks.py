"""Indexed target/object curves shared by contacts, retiming and export checks."""
from __future__ import annotations

import math
from . import kinematics as K
from . import easing as E
from .curves import Curve


def validate_position_offsets(keys):
    """Validate sparse displacement keys independently of the base trajectory."""
    if not isinstance(keys, list) or len(keys) > 4096:
        raise ValueError('position_offsets must be a list of at most 4096 keys')
    previous = -1.
    for key in keys:
        if (not isinstance(key, dict) or not {'time', 'offset'} <= set(key)
                or set(key)-{'time', 'offset', 'ease', 'overshoot'}):
            raise ValueError('position_offsets keys need time, offset and optional ease/overshoot')
        time, offset = key['time'], key['offset']
        if type(time) not in (int, float) or not math.isfinite(time) or time < 0 or time <= previous:
            raise ValueError('position_offsets times must be finite, nonnegative and strictly increasing')
        if (not isinstance(offset, (list, tuple)) or len(offset) != 3
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in offset)):
            raise ValueError('position_offsets offset must contain three finite numbers')
        ease, overshoot = key.get('ease', 'spline'), key.get('overshoot', .35)
        if not isinstance(ease, str) or ease not in E.names():
            raise ValueError('position_offsets has an unknown ease')
        if type(overshoot) not in (int, float) or not math.isfinite(overshoot) or not 0 <= overshoot <= 2:
            raise ValueError('position_offsets overshoot must be finite and between 0 and 2')
        previous = time


class ObjectTrack:
    """Prepare an immutable snapshot once for a solve or measurement operation.

    Each key remains a complete transform: omitted position/quaternion components
    retain the established zero/identity defaults. Static transforms apply when
    there are no keys. Easing belongs to the destination key, as in pose curves.
    """
    def __init__(self, obj, *, loop=False):
        keys=obj.get('keys',[])
        self.position=Curve([(k['time'],tuple(k.get('position',(0,0,0))),
            k.get('ease','linear'),k.get('overshoot',.35)) for k in keys],
            loop=loop,default=tuple(obj.get('position',(0,0,0))))
        self.rotation=Curve([(k['time'],K.qnorm(k.get('quaternion',K.IDENTITY)),
            k.get('ease','linear'),k.get('overshoot',.35)) for k in keys],
            rotation=True,loop=loop,default=K.qnorm(obj.get('quaternion',K.IDENTITY)))
        offsets=obj.get('position_offsets',[])
        validate_position_offsets(offsets)
        self.offset=Curve([(k['time'],tuple(k['offset']),k.get('ease','spline'),
            k.get('overshoot',.35)) for k in offsets],loop=loop) if offsets else None

    def sample(self, frame, fps):
        t=frame/fps
        p=self.position.sample(t)
        if self.offset is not None:p=K.vadd(p,self.offset.sample(t))
        return p,self.rotation.sample(t)


def sample_object(obj, frame, fps, *, loop=False):
    """Convenience sampler; repeated consumers should prepare ObjectTrack once."""
    return ObjectTrack(obj,loop=loop).sample(frame,fps)


def prepare_tracks(objects, *, loop=False):
    return {name:ObjectTrack(obj,loop=loop) for name,obj in objects.items()}
