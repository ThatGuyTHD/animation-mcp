"""Indexed sparse curves with optional continuous, time-aware spherical splines.

Eased keys preserve deliberate stops and snaps. `spline` uses spherical Bezier
controls in the quaternion tangent space; it does not interpolate Euler angles.
Duplicate held values stop the tangent. Closed cycles use periodic tangents.
"""
from __future__ import annotations

from bisect import bisect_right
import math
from . import easing as E
from . import kinematics as K


def log_rotation(q):
    q = K.qnorm(q)
    if q[3] < 0:
        q = tuple(-v for v in q)
    s = K.vlen(q[:3])
    return K.vscale(q[:3], 2 * math.atan2(s, q[3]) / s) if s > 1e-10 else (0., 0., 0.)


def exp_rotation(v):
    a = K.vlen(v)
    return K.q_axis_angle(v, a) if a > 1e-10 else K.IDENTITY


class Curve:
    def __init__(self, keys, *, rotation=False, loop=False, default=None):
        self.keys = sorted({k[0]: k for k in keys}.values(), key=lambda k: k[0])
        self.times = [k[0] for k in self.keys]
        self.rotation = rotation
        self.default = default if default is not None else (K.IDENTITY if rotation else (0., 0., 0.))
        self.closed = loop and len(self.keys) > 2 and self.distance(self.keys[0][1], self.keys[-1][1]) < 1e-7
        # A key may carry a fixed tangent (a 5th item): a retimed span keeps the slopes it had at its ends.
        self.tangents = [k[4] if len(k) > 4 and k[4] is not None else self.tangent(i) for i, k in enumerate(self.keys)]

    def distance(self, a, b):
        return K.q_angle_deg(a, b) if self.rotation else K.vdist(a, b)

    def delta(self, a, b):
        return log_rotation(K.qmul(K.qconj(a), b)) if self.rotation else K.vsub(b, a)

    def tangent(self, i):
        keys = self.keys
        if len(keys) < 2:
            return (0., 0., 0.)
        t, v = keys[i][:2]
        before = keys[i - 1] if i > 0 else None
        after = keys[i + 1] if i + 1 < len(keys) else None
        if self.closed:
            period = keys[-1][0] - keys[0][0]
            if i == 0:
                before = (keys[-2][0] - period, keys[-2][1])
            elif i == len(keys) - 1:
                after = (keys[1][0] + period, keys[1][1])
        # Open endpoints ease into rest. Repeated holds must stay perfectly still.
        if before is None or after is None or self.distance(before[1], v) < 1e-7 or self.distance(v, after[1]) < 1e-7:
            return (0., 0., 0.)
        dt0, dt1 = t - before[0], after[0] - t
        a = K.vscale(self.delta(v, before[1]), -1 / dt0)
        b = K.vscale(self.delta(v, after[1]), 1 / dt1)
        if self.rotation:
            average = K.vscale(K.vadd(K.vscale(a, dt1), K.vscale(b, dt0)), 1 / (dt0 + dt1))
            # Shape preservation in the key's tangent space: where a component
            # reverses (an extreme, e.g. a fully straightened elbow) the curve
            # stops there instead of overshooting past it, and elsewhere the
            # slope stays within the Fritsch-Carlson monotone bound.
            return tuple(0.0 if x * y <= 0 else max(-3 * min(abs(x), abs(y)), min(3 * min(abs(x), abs(y)), m))
                         for x, y, m in zip(a, b, average))
        # Shape-preserving weighted harmonic slopes prevent root overshoot.
        w1, w2 = 2 * dt1 + dt0, dt1 + 2 * dt0
        return tuple((w1 + w2) / (w1 / x + w2 / y) if x * y > 0 else 0. for x, y in zip(a, b))

    def sample(self, frame):
        if not self.keys:
            return self.default
        if frame <= self.times[0]:
            return self.keys[0][1]
        if frame >= self.times[-1]:
            return self.keys[-1][1]
        i = bisect_right(self.times, frame) - 1
        t0, a = self.keys[i][:2]
        t1, b, ease, overshoot = self.keys[i + 1][:4]
        u, dt = (frame - t0) / (t1 - t0), t1 - t0
        if ease != "spline":
            v = E.get(ease, overshoot)(u)
            if self.rotation:
                return K.qnorm(K.qmul(a, K.q_scale(K.qmul(K.qconj(a), b), v)))
            return K.vlerp(a, b, v)
        m0, m1 = self.tangents[i], self.tangents[i + 1]
        if self.rotation:
            c0 = K.qmul(a, exp_rotation(K.vscale(m0, dt / 3)))
            c1 = K.qmul(b, exp_rotation(K.vscale(m1, -dt / 3)))
            p, q, r = K.qslerp(a, c0, u), K.qslerp(c0, c1, u), K.qslerp(c1, b, u)
            return K.qslerp(K.qslerp(p, q, u), K.qslerp(q, r, u), u)
        return tuple((2*u**3-3*u*u+1)*x + (u**3-2*u*u+u)*dt*s + (-2*u**3+3*u*u)*y + (u**3-u*u)*dt*t
                     for x, y, s, t in zip(a, b, m0, m1))
