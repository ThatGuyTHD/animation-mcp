"""Validate explicit weighted surface selections without importing Blender."""
from __future__ import annotations

import math


def normalize_regions(regions, pairs):
    if regions is None:
        return None
    if not isinstance(regions, dict) or not 1 <= len(regions) <= 16:
        raise ValueError('regions must contain 1..16 named mesh surface selections')
    result = {}
    for name, spec in regions.items():
        if (not isinstance(name, str) or not name.strip() or not isinstance(spec, dict)
                or set(spec)-{'object', 'vertex_groups', 'min_weight'}
                or not isinstance(spec.get('object'), str) or not spec['object'].strip()):
            raise ValueError('Each region needs an object name and optional vertex_groups/min_weight only')
        row = dict(object=spec['object'])
        if 'vertex_groups' in spec:
            groups = spec['vertex_groups']; weight = spec.get('min_weight', .5)
            if (not isinstance(groups, list) or not 1 <= len(groups) <= 64
                    or any(not isinstance(g, str) or not g.strip() for g in groups)
                    or len(set(groups)) != len(groups)):
                raise ValueError('Region vertex_groups must contain 1..64 distinct existing group names')
            if type(weight) not in (int, float) or not math.isfinite(weight) or not 0 < weight <= 1:
                raise ValueError('Region min_weight must be finite and in (0,1]')
            row.update(vertex_groups=list(groups), min_weight=weight)
        elif 'min_weight' in spec:
            raise ValueError('Region min_weight requires vertex_groups')
        result[name] = row
    if (not isinstance(pairs, list) or not 1 <= len(pairs) <= 64
            or any(not isinstance(p, (list, tuple)) or len(p) != 2
                   or any(not isinstance(n, str) or n not in result for n in p) or p[0] == p[1] for p in pairs)):
        raise ValueError('With regions, pairs must name two distinct declared regions')
    return result
