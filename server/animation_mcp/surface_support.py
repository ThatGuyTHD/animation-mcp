"""Measured skin-region support through bounded edits of external contact guides."""
from __future__ import annotations

import copy
import math

from . import kinematics as K
from .compiler import compile_plan
from .constraints import contact_fade
from .engine_blender import BlenderEngine
from .object_tracks import prepare_tracks
from .schemas import Plan


def number(value, label, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{label} must be finite and within {low}..{high}')
    return float(value)


def vector(value, label):
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError(f'{label} must contain three finite numbers')
    return tuple(number(x, label, -1e6, 1e6) for x in value)


def vertex_spec(raw, label='track_vertex'):
    if not isinstance(raw, dict) or not isinstance(raw.get('mesh'), str) or not raw['mesh'].strip():
        raise ValueError(f'{label} needs an original mesh name and vertex index')
    index = raw.get('vertex')
    if type(index) is not int or not 0 <= index <= 10000000:
        raise ValueError(f'{label}.vertex must be a nonnegative integer within 10000000')
    return dict(mesh=raw['mesh'], vertex=index)


def regions_for_rig(regions, rig):
    if not isinstance(regions, dict) or not 1 <= len(regions) <= 8:
        raise ValueError('Supply 1..8 named skin regions')
    result = {}
    for name, raw in regions.items():
        if not isinstance(name, str) or not name or not isinstance(raw, dict):
            raise ValueError('Use nonempty region names and region objects')
        joints = raw.get('joints')
        if (not isinstance(joints, list) or not 1 <= len(joints) <= 64 or
                any(not isinstance(j, str) or j not in rig.joints for j in joints) or len(set(joints)) != len(joints)):
            raise ValueError(f'{name}: select 1..64 unique measured joints')
        weight = number(raw.get('min_weight', .5), 'min_weight', 1e-6, 1)
        normal = vector(raw.get('plane_normal', [0, 1, 0]), 'plane_normal')
        if K.vlen(normal) < 1e-8:
            raise ValueError('plane_normal must be nonzero')
        result[name] = dict(joints=list(joints), min_weight=weight,
            plane_point=vector(raw.get('plane_point', [0, rig.raw.get('ground_y', 0), 0]), 'plane_point'),
            plane_normal=K.vnorm(normal))
        if 'track_vertex' in raw:
            result[name]['track_vertex'] = vertex_spec(raw['track_vertex'])
    return result


def sample_budget(program, rig, regions, subsamples):
    if type(subsamples) is not int or not 1 <= subsamples <= 4:
        raise ValueError('subsamples must be an integer in 1..4')
    if program.frames * len(rig.joints) > 300000:
        raise ValueError('Surface fitting/inspection allows 300000 solved joint frames; split the performance into shots')
    count = sum(round((r['end_frame'] - r['start_frame']) * subsamples) + 1 for r in regions.values())
    if count > 20000:
        raise ValueError('Surface inspection allows 20000 region timestamps per measurement')


def support_specs(supports, program, rig):
    regions = regions_for_rig(supports, rig)
    by_id = {c.get('id'): c for c in program.constraints}
    targets = set()
    result = {}
    for name, region in regions.items():
        raw = supports[name]
        c = by_id.get(raw.get('constraint_id'))
        if c is None or c.get('kind', 'grip') not in ('grip', 'position', 'root_position') or c.get('weight', 1) != 1:
            raise ValueError(f'{name}: choose a grip, position or root_position constraint with weight 1')
        target = c.get('target_object')
        if not target or program.objects[target].get('parent_joint') or target in targets:
            raise ValueError(f'{name}: each fitted constraint needs its own external target object')
        if sum(other.get('target_object') == target or other.get('pole_object') == target for other in program.constraints) != 1:
            raise ValueError(f'{name}: target is shared with another constraint or pole')
        targets.add(target)
        start = max(0, math.ceil(c['start'] + c.get('fade_in', 0) * program.fps - 1e-8))
        end = min(program.frames - 1, math.floor(c['end'] - c.get('fade_out', 0) * program.fps + 1e-8))
        if start > end or any(contact_fade(c, f, program.fps) < 1 - 1e-8 for f in (start, end)):
            raise ValueError(f'{name}: constraint needs a full-strength interval')
        mode = raw.get('mode', 'contact')
        if mode not in ('contact', 'clearance'):
            raise ValueError('Support mode must be contact or clearance')
        result[name] = dict(region, constraint_id=c['id'], target_object=target,
            start_frame=start, end_frame=end, active_start=max(0, c['start']), active_end=min(program.frames - 1, c['end']),
            clearance=number(raw.get('clearance', .005), 'clearance', 0, 1), mode=mode)
        if c.get('kind') == 'root_position':
            axes = c.get('position_axes', ['x', 'y', 'z'])
            if any(abs(value) > 1e-8 and axis not in axes for axis, value in zip(('x', 'y', 'z'), region['plane_normal'])):
                raise ValueError(f'{name}: root_position position_axes must include every plane-normal axis')
            if 'tangent_anchor' in raw and set(axes) != {'x', 'y', 'z'}:
                raise ValueError(f'{name}: a body tangent_anchor needs all three root_position axes')
            result[name].update(constraint_kind='root_position', position_axes=list(axes))
        if 'tangent_anchor' in raw:
            anchor = raw['tangent_anchor']
            tracked = vertex_spec(anchor, 'tangent_anchor')
            if 'track_vertex' in region and region['track_vertex'] != tracked:
                raise ValueError(f'{name}: track_vertex and tangent_anchor must identify the same original vertex')
            result[name]['track_vertex'] = tracked
            result[name]['anchor_position'] = (vector(anchor['position'], 'tangent_anchor.position')
                if 'position' in anchor else None)
    return result


def tangent(value, normal):
    return K.vsub(value, K.vscale(normal, K.vdot(value, normal)))


def resolve_anchors(specs, measurement):
    """Capture unspecified anchors once, from the initial full-strength skin pose."""
    for name, spec in specs.items():
        if 'anchor_position' in spec and spec['anchor_position'] is None:
            samples = measurement['regions'][name]['samples']
            if not samples or samples[0]['frame'] != spec['start_frame']:
                raise ValueError('Cannot capture a skin anchor without its first full-strength sample')
            spec['anchor_position'] = vector(samples[0].get('tracked_point'), 'measured anchor point')


def support_errors(measurement, specs):
    result = {}
    for name, spec in specs.items():
        row = measurement['regions'][name]
        samples = row['samples']
        expected = [spec['start_frame'] + k / measurement['subsamples']
                    for k in range((spec['end_frame'] - spec['start_frame']) * measurement['subsamples'] + 1)]
        if [s['frame'] for s in samples] != expected:
            raise ValueError('Need complete ordered skin-region samples for each support interval')
        errors = []; anchor_errors = []
        for sample in samples:
            distance = number(sample['minimum_distance'], 'measured surface distance', -1e6, 1e6)
            delta = spec['clearance'] - distance
            errors.append(abs(delta) if spec['mode'] == 'contact' else max(0, delta))
            if 'anchor_position' in spec:
                point = vector(sample.get('tracked_point'), 'measured anchor point')
                anchor_errors.append(K.vlen(tangent(K.vsub(spec['anchor_position'], point), spec['plane_normal'])))
        plane_error = max(errors)
        if anchor_errors:
            errors = [max(a, b) for a, b in zip(errors, anchor_errors)]
        worst = max(range(len(errors)), key=errors.__getitem__)
        result[name] = dict(max_error=errors[worst], worst_frame=samples[worst]['frame'],
            minimum_distance=min(s['minimum_distance'] for s in samples),
            maximum_distance=max(s['minimum_distance'] for s in samples),
            samples=len(samples), eligible_vertices=row['eligible_vertices'], mode=spec['mode'])
        if anchor_errors:
            result[name].update(max_plane_error=plane_error, max_tangent_error=max(anchor_errors),
                anchor_position=list(spec['anchor_position']), tracked_vertex=spec['track_vertex'])
    return result


def corrected_objects(program, original_objects, specs, measurement, max_adjustment):
    """Fit plane distance and optional tangent anchor within one total vector cap."""
    current = prepare_tracks(program.objects, loop=program.loop)
    original = prepare_tracks(original_objects, loop=program.loop)
    objects = copy.deepcopy(program.objects)
    maximum = 0.
    for name, spec in specs.items():
        increments = {}
        between = []
        tangent_increments = {}; tangent_between = []
        for sample in measurement['regions'][name]['samples']:
            delta = spec['clearance'] - sample['minimum_distance']
            if spec['mode'] == 'clearance':
                delta = max(0, delta)
            a, b = math.floor(sample['frame']), math.ceil(sample['frame'])
            if a == b:
                increments[a] = delta
            else:
                between.append((a, b, sample['frame'] - a, delta))
            if 'anchor_position' in spec:
                correction = tangent(K.vsub(spec['anchor_position'], sample['tracked_point']), spec['plane_normal'])
                if a == b:
                    tangent_increments[a] = correction
                else:
                    tangent_between.append((a, b, sample['frame'] - a, correction))
        # Start from each actual frame's correction. A subframe supplies an
        # inequality on interpolated adjacent corrections, not the same maximum
        # displacement on both frames. The latter smears a height slope and can
        # leave a persistent gap even after many measurement iterations.
        for a, b, u, delta in between:
            missing = delta - ((1-u)*increments[a] + u*increments[b])
            if missing > 0:
                denominator = (1-u)**2 + u*u
                increments[a] += missing*(1-u)/denominator
                increments[b] += missing*u/denominator
        # A fixed skin point is an equality along the plane, unlike the one-sided
        # clearance condition. Include subframe drift without moving the anchor
        # or mistaking the currently lowest vertex for a persistent contact point.
        for a, b, u, delta in tangent_between:
            interpolated = K.vlerp(tangent_increments[a], tangent_increments[b], u)
            missing = K.vsub(delta, interpolated)
            denominator = (1-u)**2 + u*u
            tangent_increments[a] = K.vadd(tangent_increments[a], K.vscale(missing, (1-u)/denominator))
            tangent_increments[b] = K.vadd(tangent_increments[b], K.vscale(missing, u/denominator))
        target = spec['target_object']; normal = spec['plane_normal']; keys = []
        for f in range(program.frames):
            first, q = original[target].sample(f, program.fps)
            p, _ = current[target].sample(f, program.fps)
            if spec['active_start'] <= f <= spec['active_end']:
                # Carry the nearest full-contact correction into acquisition/release.
                # The existing contact fade blends that endpoint edit with the source pose.
                nearest = min(spec['end_frame'], max(spec['start_frame'], f))
                old_point, _ = current[target].sample(nearest, program.fps)
                base_point, _ = original[target].sample(nearest, program.fps)
                amount = K.vdot(K.vsub(old_point, base_point), normal) + increments[nearest]
                if tangent_increments:
                    slide = K.vadd(tangent(K.vsub(old_point, base_point), normal), tangent_increments[nearest])
                    shift = K.vadd(K.vscale(normal, amount), slide)
                    length = K.vlen(shift)
                    if length > max_adjustment:
                        shift = K.vscale(shift, max_adjustment/length)
                    maximum = max(maximum, K.vlen(shift))
                    p = K.vadd(first, shift)
                else:
                    amount = max(-max_adjustment, min(max_adjustment, amount))
                    maximum = max(maximum, abs(amount))
                    p = K.vadd(first, K.vscale(normal, amount))
            keys.append(dict(time=f/program.fps, position=list(p), quaternion=list(q), ease='linear'))
        original_start, _ = original[target].sample(0, program.fps)
        original_end, _ = original[target].sample(program.frames - 1, program.fps)
        if (program.loop and K.vdist(original_start, original_end) < 1e-7
                and K.vdist(keys[0]['position'], keys[-1]['position']) > 1e-7):
            raise ValueError('Support edit would open a closed loop; fit compatible contacts on both sides of the seam')
        objects[target]['keys'] = keys
        # Fitted keys represent the complete displaced path. The original
        # sparse controls remain in surface_support_source for later editing.
        objects[target].pop('position_offsets',None)
    return objects, maximum


def root_fit_movement(specs, before, after, max_adjustment, *, measurement_tolerance=1e-7):
    """Permit body fitting only in its declared intervals, axes and total bound."""
    if len(before) != len(after):
        raise ValueError('Support fit changed the root timeline; original plan remains unchanged')
    changes = [K.vsub(b, a) for a, b in zip(before, after)]
    maximum = max((K.vlen(delta) for delta in changes), default=0.)
    bodies = [s for s in specs.values() if s.get('constraint_kind') == 'root_position']
    if not bodies:
        if maximum > measurement_tolerance:
            raise ValueError('Coupled constraints move the root during the support fit; original plan remains unchanged')
    else:
        if maximum > max_adjustment + measurement_tolerance:
            raise ValueError('Body support fit exceeds the total root displacement bound; original plan remains unchanged')
        for frame, delta in enumerate(changes):
            axes = {axis for s in bodies if s['active_start'] <= frame <= s['active_end'] for axis in s['position_axes']}
            if any(abs(value) > measurement_tolerance and axis not in axes for axis, value in zip(('x', 'y', 'z'), delta)):
                raise ValueError('Body support fit moves the root outside its declared axes or intervals; original plan remains unchanged')
    return dict(policy='bounded_body_placement' if bodies else 'preserve_root', maximum_displacement=maximum,
        max_adjustment=max_adjustment if bodies else 0., measurement_tolerance=measurement_tolerance,
        body_constraints=[dict(id=s['constraint_id'], position_axes=s['position_axes'],
            active_start=s['active_start'], active_end=s['active_end']) for s in bodies])


def check_ground_fit(before, after, frames, fps, subsamples, tolerance):
    """Compare complete matching floor samples and identify an actionable failure.

    A truncated or reordered measurement must never turn a failed fit into a
    successful one through zip truncation or comparisons with NaN.
    """
    expected = [k / subsamples for k in range((frames - 1) * subsamples + 1)]
    for label, measurement in (('source', before), ('fitted', after)):
        samples = measurement.get('samples')
        if (not isinstance(samples, list) or any(not isinstance(s, dict) for s in samples)
                or [s.get('frame') for s in samples] != expected):
            raise ValueError(f'Need complete ordered {label} floor samples for all frames/subframes; original plan remains unchanged')
        for key, value in (('frames', frames), ('fps', fps), ('subsamples', subsamples)):
            if key in measurement and measurement[key] != value:
                raise ValueError(f'{label} floor measurement has mismatched {key}; original plan remains unchanged')
        number(measurement.get('ground_y'), f'{label} ground_y', -1e6, 1e6)
        for sample in samples:
            number(sample.get('minimum_y'), f'{label} minimum_y at frame {sample["frame"]}', -1e6, 1e6)
    if before['ground_y'] != after['ground_y']:
        raise ValueError('Floor measurements use different ground planes; original plan remains unchanged')
    plane = after['ground_y']
    regressions = [(min(b['minimum_y'], plane) - a['minimum_y'], a, b)
                   for a, b in zip(after['samples'], before['samples'])
                   if a['minimum_y'] < min(b['minimum_y'], plane) - tolerance]
    if regressions:
        extra, current, previous = max(regressions, key=lambda row: row[0])
        point = current.get('lowest_point', {})
        witness = (f', mesh {point["mesh"]!r} vertex {point["vertex"]}'
                   if isinstance(point, dict) and 'mesh' in point and 'vertex' in point else '')
        raise ValueError('Support edit introduces additional floor penetration '
            f'at frame {current["frame"]:g} ({current["frame"] / fps:.6f}s){witness}: '
            f'clearance {current["minimum_y"] - plane:.6f} studs, '
            f'source {previous["minimum_y"] - plane:.6f}, additional penetration {extra:.6f} '
            f'exceeds tolerance {tolerance:.6f}; original plan remains unchanged')


def fit_supports(plan, program, rig, lib, supports, *, max_adjustment=.15, tolerance=.002, iterations=6, subsamples=2):
    if not rig.raw.get('mesh_source'):
        raise ValueError('Surface support needs an imported existing skin; native part rigs use measured contact controls')
    max_adjustment = number(max_adjustment, 'max_adjustment', 1e-6, 2)
    tolerance = number(tolerance, 'tolerance', 1e-5, .05)
    if type(iterations) is not int or not 1 <= iterations <= 12:
        raise ValueError('iterations must be an integer in 1..12')
    specs = support_specs(supports, program, rig)
    sample_budget(program, rig, specs, subsamples)
    candidate = Plan.from_dict(plan.to_dict())
    engine = BlenderEngine()
    history = []; maximum = 0.
    try:
        engine.new_scene(rig.raw, program.fps)
        engine.solve(program)
        source_bake = engine.bake()
        source_root = source_bake.root_pos
        passed_ids = {d['id'] for d in source_bake.diagnostics if d.get('id') is not None and d['status'] == 'passed'}
        ground_before = engine.call('measure_surface_ground', subsamples=subsamples)
        for attempt in range(iterations + 1):
            measured = engine.call('measure_surface_regions', regions=specs, subsamples=subsamples)
            resolve_anchors(specs, measured)
            errors = support_errors(measured, specs)
            history.append(dict(iteration=attempt, regions=errors))
            if all(row['max_error'] <= tolerance for row in errors.values()):
                solved = engine.bake()
                diagnostics = solved.diagnostics
                selected = [d for d in diagnostics if d.get('id') in {s['constraint_id'] for s in specs.values()}]
                if len(selected) != len(specs) or any(d['status'] != 'passed' for d in selected):
                    detail = ', '.join(f'{d.get("id")}: residual {d.get("max_error", 0):.6f} studs, '
                        f'unreachable frames {d.get("unreachable_frames", [])[:6]}, '
                        f'failed frames {d.get("failed_frames", [])[:6]}' for d in selected if d['status'] != 'passed')
                    raise ValueError(f'Surface target is not reachable with the authored body/limb pose ({detail}); '
                        'adjust body placement or the contact pose, then refit. Original plan remains unchanged')
                current_status = {d.get('id'): d['status'] for d in diagnostics}
                broken = sorted(str(id) for id in passed_ids if current_status.get(id) != 'passed')
                if broken:
                    raise ValueError(f'Support edit breaks previously passing constraints: {", ".join(broken)}; original plan remains unchanged')
                # Blender's bake rounds positions to 1e-5 studs. Its float32
                # transforms can cross adjacent rounding bins even when a free
                # canonical root coordinate is unchanged. Keep that measurement
                # precision separate from the authored displacement limit.
                root_movement = root_fit_movement(specs, source_root, solved.root_pos, max_adjustment,
                    measurement_tolerance=2e-5)
                after = engine.call('measure_surface_ground', subsamples=subsamples)
                check_ground_fit(ground_before, after, program.frames, program.fps, subsamples, tolerance)
                # Old geometry measurements are available in the saved source; they no longer describe this edited skin.
                candidate.metadata.pop('surface_ground_fit', None)
                candidate.metadata['surface_support_source'] = plan.to_dict()
                candidate.metadata['surface_support_fit'] = dict(supports=copy.deepcopy(supports), resolved=specs,
                    iterations=attempt, max_adjustment=max_adjustment, maximum_applied_adjustment=maximum,
                    tolerance=tolerance, subsamples=subsamples, history=history, after=measured,
                    ground_before=ground_before, ground_after=after, diagnostics=selected, root_movement=root_movement,
                    scope='Evaluated skin-region vertices at recorded frames/subframes. Only full-strength support windows are fitted; fades, self-collision, balance and gameplay still need review.')
                candidate.metadata['contact_review'] = 'Surface guides were fitted against measured skin; inspect acquisition/release, whole-body weight transfer and final gameplay.'
                return candidate
            if attempt == iterations:
                break
            objects, maximum = corrected_objects(program, plan.objects, specs, measured, max_adjustment)
            candidate.objects = objects
            program = compile_plan(candidate, lib)
            engine.solve(program)
        detail = ', '.join(f'{name}={row["max_error"]:.6f} at frame {row["worst_frame"]}' for name, row in errors.items())
        raise ValueError(f'Surface fit did not converge within {iterations} iterations / {max_adjustment} studs ({detail}); original plan remains unchanged')
    finally:
        engine.close()


def register(mcp, registry, S, session_tool):
    @session_tool()
    def inspect_model_regions(regions: dict, start_time: float=0., end_time: float | None=None,
                              subsamples: int=2, include_samples: bool=False) -> dict:
        """Measure weighted regions of the actual imported skin against explicit planes.
        regions: {sole:{joints:['foot_l','ball_l'],min_weight:.5,
        plane_point:[0,0,0],plane_normal:[0,1,0]}}. A vertex belongs when its total
        selected-joint weight meets min_weight. Returns signed minimum distances
        and original mesh/vertex witnesses, not joint-pivot approximations.
        Defaults to the rig ground plane. start/end round to animation frames.
        Optional track_vertex:{mesh:'Mannequin',vertex:251} follows that original
        member vertex and reports its world positions and tangential drift,
        independently of which vertex is currently lowest in the region.
        Read-only; requires an imported mesh_source and Blender. Region membership
        is not a complete collision hull or a support/balance acceptance test."""
        plan = S.require_plan(); program, _ = S.ensure_solved(); rig = S.lib.rig(plan.rig)
        if not rig.raw.get('mesh_source'):
            raise ValueError('Choose an imported existing skin; native part rigs use measured part bounds')
        selected = regions_for_rig(regions, rig)
        duration = (program.frames - 1) / program.fps
        start = round(number(start_time, 'start_time', 0, duration) * program.fps)
        end = round(number(duration if end_time is None else end_time, 'end_time', 0, duration) * program.fps)
        if start > end:
            raise ValueError('Region measurement interval is reversed')
        for row in selected.values():
            row.update(start_frame=start, end_frame=end)
        sample_budget(program, rig, selected, subsamples)
        engine = BlenderEngine()
        try:
            engine.new_scene(rig.raw, program.fps); engine.solve(program)
            result = engine.call('measure_surface_regions', regions=selected, subsamples=subsamples)
            if not include_samples:
                for row in result['regions'].values():
                    row.pop('samples')
            return result
        finally:
            engine.close()

    @session_tool()
    def fit_model_supports(supports: dict, max_adjustment: float=.15, tolerance: float=.002,
                           iterations: int=6, subsamples: int=2) -> dict:
        """Fit external limb or body guides using the actual imported skin.
        supports: {left:{constraint_id:'left_heel',joints:['foot_l','ball_l'],
        min_weight:.5,plane_point:[0,0,0],plane_normal:[0,1,0],clearance:.005,
        mode:'contact'}}. 'contact' brings the region onto the plane; 'clearance'
        only removes penetration, retaining swing height. Uses each grip/position/root_position
        constraint's full-strength window; weight must be 1 and target objects
        unique and external. Without an anchor, moves only along plane normals.
        Optional tangent_anchor:{mesh:'Mannequin',vertex:251,position:[x,y,z]}
        also holds that original skin vertex along the plane. Omit position to
        capture its first full-strength position once. The normal component of
        position is ignored; the region plane controls clearance. The original
        vertex must belong to the selected region. Total guide displacement,
        including normal and tangential components, stays within max_adjustment.
        A root_position support can translate the body within the same total
        max_adjustment bound, its active interval and position_axes. The axes must
        include the plane normal; a body tangent_anchor needs all XYZ axes. A
        limb-only fit retains root motion. Previously passing contacts must still
        pass, and additional floor penetration rejects the edit.
        Fits then remeasures before
        committing; failure leaves the plan unchanged. Keeps source, cues, timing,
        authored poses, gameplay root, orientations and edited guide keys available. Requires
        Blender and mesh_source. It does not establish balance, self-collision,
        acquisition/release quality or artistic acceptance."""
        plan = S.require_plan(); program, _ = S.ensure_solved(); rig = S.lib.rig(plan.rig)
        candidate = fit_supports(plan, program, rig, S.lib, supports,
            max_adjustment=max_adjustment, tolerance=tolerance, iterations=iterations, subsamples=subsamples)
        S.plan = candidate; S.mark_dirty()
        report = candidate.metadata['surface_support_fit']
        return dict(iterations=report['iterations'], maximum_applied_adjustment=report['maximum_applied_adjustment'],
            root_movement=report['root_movement'],
            regions=report['history'][-1]['regions'],
            minimum_ground_clearance=min(s['minimum_y'] - report['ground_after']['ground_y'] for s in report['ground_after']['samples']),
            scope=report['scope'], next='Inspect skin contact transitions and body weight transfer in playback')
