"""Explicit shared-object tracks for character sequence assembly.

World tracks follow each clip's rigid placement. Joint-attached tracks stay local
to the blended character. A scene object must have one consistent identity and
parent in every clip; appearance/disappearance is a separate scene/cue operation.
"""
from __future__ import annotations

import copy

from . import kinematics as K
from .object_tracks import prepare_tracks


MAX_OBJECT_SAMPLES = 2_000_000


class ObjectAssembly:
    def __init__(self, mode):
        if mode not in ('reject', 'match'):
            raise ValueError("object_mode must be 'reject' or 'match'")
        self.mode = mode
        self.templates = None
        self.samples = {}

    def prepare(self, objects, loop):
        if objects and self.mode == 'reject':
            raise ValueError("Object tracks require explicit object_mode='match' with the same named objects in every clip")
        templates = {name: {k: copy.deepcopy(v) for k, v in obj.items()
                            if k not in ('position', 'quaternion', 'keys', 'position_offsets')}
                     for name, obj in objects.items()}
        # An omitted parent and a null/empty parent both denote world space.
        for obj in templates.values():
            if not obj.get('parent_joint'):
                obj.pop('parent_joint', None)
        if self.templates is None:
            self.templates = templates
            self.samples = {name: [] for name in templates}
        elif set(templates) != set(self.templates):
            raise ValueError("object_mode='match' requires the same named objects in every clip; add explicit tracks for the shared scene")
        elif templates != self.templates:
            raise ValueError("Matched objects must keep their parent_joint and non-transform attributes across clips")
        return prepare_tracks(objects, loop=loop)

    def check_budget(self, source_count, output_count):
        if max(source_count, output_count) * len(self.samples) > MAX_OBJECT_SAMPLES:
            raise ValueError('Sequence exceeds the 2000000 object-transform sample budget; split the scene into shots')

    def put(self, at, values, first_root, offset, alignment, aligned, weight):
        for name, (position, rotation) in values.items():
            if not self.templates[name].get('parent_joint'):
                if aligned:
                    position = K.vadd(first_root, K.qrot(alignment, K.vsub(position, first_root)))
                    rotation = K.qmul(alignment, rotation)
                position = K.vadd(position, offset)
            rows = self.samples[name]
            if at < len(rows):
                p, q = rows[at]
                rows[at] = K.vlerp(p, position, weight), K.qslerp(q, rotation, weight)
            else:
                rows.append((position, rotation))

    def objects(self, fps):
        return {name: dict(copy.deepcopy(self.templates[name]), keys=[
                    dict(time=f/fps, position=list(p), quaternion=list(q), ease='linear')
                    for f, (p, q) in enumerate(rows)])
                for name, rows in self.samples.items()}

    def metadata(self):
        return dict(mode=self.mode, objects=list(self.samples),
                    world_tracks='Rigid clip position/heading alignment, then position/quaternion crossfade; root velocity integration does not move external scenery.',
                    attached_tracks='Local transforms crossfade while parent_joint follows the assembled character.',
                    constraints='Source constraints are baked into poses; inspect/refit contacts after assembly. Original plans remain in composition metadata.')
