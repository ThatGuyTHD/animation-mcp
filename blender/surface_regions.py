"""Measure existing evaluated skin regions; creates no geometry or animation."""
import math
import bpy


def measure_surface_regions(regions, subsamples=2):
    import bpy_ops
    state = bpy_ops.G; program = state['program']; scene = bpy.context.scene
    if type(subsamples) is not int or not 1 <= subsamples <= 4:
        raise ValueError('subsamples must be 1..4')
    if not isinstance(regions, dict) or not 1 <= len(regions) <= 8:
        raise ValueError('Supply 1..8 named regions')
    names = state.get('source_meshes') or []
    if not names:
        raise ValueError('Surface regions require an existing imported skin')
    objects = [bpy.data.objects[name] for name in names]
    membership = {}; sample_frames = set(); result = {}
    for label, spec in regions.items():
        start, end = spec['start_frame'], spec['end_frame']
        if not 0 <= start <= end < program.frames:
            raise ValueError('Region interval is outside the solved animation')
        frames = {round(start * subsamples) + k for k in range(round((end - start) * subsamples) + 1)}
        sample_frames.update(frames)
        counts = {}; membership[label] = {}
        for obj in objects:
            indices = {group.index for group in obj.vertex_groups if group.name in spec['joints']}
            ids = [v.index for v in obj.data.vertices
                   if sum(g.weight for g in v.groups if g.group in indices) >= spec['min_weight']]
            membership[label][obj.name] = ids; counts[obj.name] = len(ids)
        if not sum(counts.values()):
            raise ValueError(f'{label}: no original vertices meet the selected-joint weight threshold')
        result[label] = dict(eligible_vertices=sum(counts.values()), mesh_vertex_counts=counts,
            joints=spec['joints'], min_weight=spec['min_weight'], plane_point=spec['plane_point'],
            plane_normal=spec['plane_normal'], samples=[])
        if 'track_vertex' in spec:
            tracked = spec['track_vertex']
            if tracked['mesh'] not in membership[label] or tracked['vertex'] not in membership[label][tracked['mesh']]:
                raise ValueError(f'{label}: tracked vertex must be an original member of the selected skin region')
            obj = bpy.data.objects[tracked['mesh']]
            vertex = obj.data.vertices[tracked['vertex']]
            weights = {obj.vertex_groups[g.group].name: g.weight for g in vertex.groups}
            result[label]['tracked_vertex'] = dict(mesh=obj.name, vertex=vertex.index, weights=weights)
    if len(sample_frames) * sum(len(obj.data.vertices) for obj in objects) > 40000000:
        raise ValueError('Skin region measurement exceeds 40000000 evaluated vertex timestamps; shorten the window')
    previous = scene.frame_current, scene.frame_subframe
    try:
        for k in sorted(sample_frames):
            frame = k / subsamples; scene.frame_set(math.floor(frame), subframe=frame % 1)
            deps = bpy.context.evaluated_depsgraph_get()
            active = {name: spec for name, spec in regions.items() if spec['start_frame'] <= frame <= spec['end_frame']}
            best = {name: (float('inf'), None) for name in active}
            tracked_points = {}
            for obj in objects:
                evaluated = obj.evaluated_get(deps); mesh = evaluated.to_mesh()
                try:
                    if len(mesh.vertices) != len(obj.data.vertices):
                        raise ValueError('Skin topology changed; original vertex identities are not valid for this modifier stack')
                    for label, spec in active.items():
                        tracked = spec.get('track_vertex')
                        if tracked and tracked['mesh'] == obj.name:
                            point = evaluated.matrix_world @ mesh.vertices[tracked['vertex']].co
                            tracked_points[label] = list(bpy_ops.from_bl_v(point))
                        normal = bpy_ops.to_bl_v(spec['plane_normal']); origin = bpy_ops.to_bl_v(spec['plane_point'])
                        for index in membership[label][obj.name]:
                            p = evaluated.matrix_world @ mesh.vertices[index].co
                            distance = (p - origin).dot(normal)
                            if distance < best[label][0]:
                                weights = {obj.vertex_groups[g.group].name: g.weight for g in obj.data.vertices[index].groups}
                                best[label] = (distance, dict(mesh=obj.name, vertex=index,
                                    position=list(bpy_ops.from_bl_v(p)), weights=weights))
                finally:
                    evaluated.to_mesh_clear()
            for label, (distance, witness) in best.items():
                if not math.isfinite(distance):
                    raise ValueError('Skin region has no finite evaluated vertices')
                sample = dict(frame=frame, minimum_distance=distance, witness=witness)
                if label in tracked_points:
                    sample['tracked_point'] = tracked_points[label]
                result[label]['samples'].append(sample)
        for row in result.values():
            row['minimum_distance'] = min(s['minimum_distance'] for s in row['samples'])
            row['maximum_distance'] = max(s['minimum_distance'] for s in row['samples'])
            row['sample_count'] = len(row['samples'])
            if 'tracked_vertex' in row:
                first = row['samples'][0]['tracked_point']
                tangential_drift = []
                for sample in row['samples']:
                    offset = [p-a for p,a in zip(sample['tracked_point'], first)]
                    along = sum(d*n for d,n in zip(offset, row['plane_normal']))
                    tangential_drift.append(math.sqrt(sum((d-along*n)**2 for d,n in zip(offset, row['plane_normal']))))
                row['tracked_start_position'] = first
                row['maximum_tangent_drift'] = max(tangential_drift)
                row['maximum_point_displacement'] = max(math.dist(s['tracked_point'], first) for s in row['samples'])
        return dict(frames=program.frames, fps=program.fps, subsamples=subsamples, regions=result,
            source_asset=state['rig']['mesh_source'],
            scope='Original weighted vertex membership, evaluated skin at specified timestamps and signed plane distances. No complete collision hull, continuous collision, physical balance or artistic acceptance.')
    finally:
        scene.frame_set(previous[0], subframe=previous[1])
