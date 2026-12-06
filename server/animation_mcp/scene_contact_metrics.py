"""Explicit landmark-to-object point measurements on solved scene curves."""
from __future__ import annotations

import math

from . import kinematics as K
from .object_tracks import prepare_tracks


class ContactMeasurements:
    """Measure in each target's local frame, including moving joint attachments.

    The caller declares the contact point and measurement window. A tolerance is
    a mechanical distance bound only; this does not infer support or skin contact.
    """
    def __init__(self, rig, points, contacts, objects, *, loop=False):
        if not isinstance(contacts, dict) or not 1 <= len(contacts) <= 64:
            raise ValueError('Provide 1..64 named contacts or omit contacts')
        self.specs = {}
        objects = {} if objects is None else objects
        for name, spec in contacts.items():
            if (not isinstance(name, str) or not name or not isinstance(spec, dict)
                    or set(spec) - {'landmark', 'target_object', 'target_offset', 'tolerance'}
                    or not isinstance(spec.get('landmark'), str) or spec['landmark'] not in points
                    or not isinstance(spec.get('target_object'), str) or spec['target_object'] not in objects):
                raise ValueError('Each contact needs an existing named landmark and target_object, with optional target_offset/tolerance only')
            offset = spec.get('target_offset', [0, 0, 0])
            if (not isinstance(offset, (list, tuple)) or len(offset) != 3
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in offset)):
                raise ValueError('Contact target_offset must be finite XYZ in object-local coordinates')
            if 'tolerance' in spec and (type(spec['tolerance']) not in (int, float)
                    or not math.isfinite(spec['tolerance']) or spec['tolerance'] < 0):
                raise ValueError('Contact tolerance must be a finite nonnegative distance')
            parent = objects[spec['target_object']].get('parent_joint')
            if parent and parent not in rig.joints:
                raise ValueError('Contact target parent_joint must exist on the measured rig')
            self.specs[name] = dict(spec, target_offset=list(offset))
        self.objects = {s['target_object']: objects[s['target_object']] for s in self.specs.values()}
        self.tracks = prepare_tracks(self.objects, loop=loop)
        self.samples = {name: [] for name in self.specs}

    def sample(self, frame, fps, landmarks, positions, rotations):
        targets = {}
        for name, track in self.tracks.items():
            p, q = track.sample(frame, fps)
            parent = self.objects[name].get('parent_joint')
            if parent:
                p = K.vadd(positions[parent], K.qrot(rotations[parent], p))
                q = K.qmul(rotations[parent], q)
            if not all(math.isfinite(v) for v in (*p, *q)):
                raise ValueError('Sampled contact target transforms must remain finite')
            targets[name] = p, K.qconj(K.qnorm(q))
        for name, spec in self.specs.items():
            p, inverse = targets[spec['target_object']]
            local = K.qrot(inverse, K.vsub(landmarks[spec['landmark']], p))
            if not all(math.isfinite(v) for v in local):
                raise ValueError('Relative contact positions must remain finite')
            self.samples[name].append(local)

    def report(self, frames, fps, subsamples, include_samples):
        result = {}; dt = 1 / (fps * subsamples)
        for name, ps in self.samples.items():
            spec = self.specs[name]
            errors = [K.vdist(p, spec['target_offset']) for p in ps]
            speeds = [K.vdist(a, b) / dt for a, b in zip(ps, ps[1:])]
            peak = max(range(len(errors)), key=errors.__getitem__)
            speed_peak = max(range(len(speeds)), key=speeds.__getitem__)
            row = dict(contact=spec, sample_count=len(ps), peak_position_error=errors[peak],
                rms_position_error=math.hypot(*errors) / math.sqrt(len(errors)),
                peak_position_error_time=frames[peak]/fps,
                start_position_error=errors[0], end_position_error=errors[-1],
                peak_relative_speed=speeds[speed_peak],
                rms_relative_speed=math.hypot(*speeds) / math.sqrt(len(speeds)),
                peak_relative_speed_time=(frames[speed_peak]+.5/subsamples)/fps,
                max_relative_displacement_from_start=max(K.vdist(ps[0], p) for p in ps))
            if not all(math.isfinite(v) for v in errors + speeds) or any(
                    isinstance(v, float) and not math.isfinite(v) for v in row.values()):
                raise ValueError('Contact magnitudes exceed the finite measurement range')
            if 'tolerance' in spec:
                row['within_tolerance'] = row['peak_position_error'] <= spec['tolerance']
            if include_samples:
                row['samples'] = [dict(time=f/fps, relative_position=list(p), position_error=e)
                                  for f, p, e in zip(frames, ps, errors)]
            result[name] = row
        return result
