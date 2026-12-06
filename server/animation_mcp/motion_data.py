"""Dependency-free interchange for measured motion from external generators.

The JSON boundary keeps model runtimes (Torch, CUDA, model licences and tokens)
out of the MCP server. Positions use +Y up, -Z forward. Quaternions are canonical
local deformations, in xyzw order, as in the character compiler.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path

from . import kinematics as K
from .geometry import world_transforms
from .library import RigProfile
from .schemas import Beat, MarkerSpec, Plan


def _vector(value, size, label):
    if (not isinstance(value, (list, tuple)) or len(value) != size
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in value)):
        raise ValueError(f'{label} must contain {size} finite numbers')
    return tuple(value)


def load_joint_motion(path, *, expected_sha256=None, position_tolerance=.005):
    """Read a self-describing joint-motion file and verify its measured FK.

    Required fields: rig, fps, root_positions (absolute), local_quaternions
    (joint -> frames), world_positions (joint -> measured frames), provenance.
    Contacts are observations, not automatically imposed foot locks. Cues use
    frame/name/value rows and retain order and multiplicity.
    """
    path = Path(path).resolve()
    if not path.is_file() or path.stat().st_size > 256 * 1024 * 1024:
        raise ValueError('Choose an existing joint-motion JSON file under 256 MiB')
    raw = path.read_bytes()
    checksum = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and checksum != expected_sha256:
        raise ValueError('Joint motion changed; its SHA256 does not match')
    data = json.loads(raw)
    if data.get('schema') != 'animmcp-joint-motion/1':
        raise ValueError('Expected animmcp-joint-motion/1')
    if data.get('coordinates') != 'right-handed,+Y-up,-Z-forward':
        raise ValueError('Convert source coordinates to +Y up, -Z forward first')
    rig = RigProfile.load(data['rig'])
    fps = data.get('fps')
    if type(fps) is not int or not 1 <= fps <= 240:
        raise ValueError('fps must be an integer from 1 to 240; resample explicitly if needed')
    roots = data.get('root_positions', [])
    frames = len(roots)
    if not 2 <= frames <= int(os.environ.get('ANIMMCP_MAX_FRAMES', '18000')):
        raise ValueError('Motion needs 2..ANIMMCP_MAX_FRAMES samples')
    if type(position_tolerance) not in (int, float) or not math.isfinite(position_tolerance) or position_tolerance < 0:
        raise ValueError('position_tolerance must be finite and nonnegative')
    rotations, positions = data.get('local_quaternions', {}), data.get('world_positions', {})
    for label, table in [('local_quaternions', rotations), ('world_positions', positions)]:
        if not isinstance(table, dict) or set(table) != set(rig.joints):
            raise ValueError(f'{label} must cover exactly the measured rig joints')
        if any(not isinstance(v, list) or len(v) != frames for v in table.values()):
            raise ValueError(f'{label} has inconsistent frame counts')
    provenance = data.get('provenance')
    if not isinstance(provenance, dict) or not provenance:
        raise ValueError('Record the source, model or author and licence in provenance')
    plan = Plan(name=data.get('name', path.stem), rig=rig.name, fps=fps,
                loop=data.get('loop', False))
    maximum, worst = 0., None
    for f in range(frames):
        root = K.vsub(_vector(roots[f], 3, f'root frame {f}'), rig.pivot(rig.root_joint))
        pose = {}
        for j in rig.order:
            q = _vector(rotations[j][f], 4, f'{j} quaternion frame {f}')
            if abs(sum(v*v for v in q) - 1) > .001:
                raise ValueError(f'{j} frame {f}: quaternion must be normalized')
            pose[j] = K.qnorm(q)
        predicted, _ = world_transforms(rig, pose, root)
        for j in rig.order:
            measured = _vector(positions[j][f], 3, f'{j} position frame {f}')
            error = K.vdist(measured, predicted[j])
            if error > maximum:
                maximum, worst = error, dict(frame=f, joint=j)
        plan.beats.append(Beat(id=f'f{f}', t=f/fps, dur=0, ease='linear',
                               joint_quaternions=pose, root_offset=root))
    if maximum > position_tolerance:
        raise ValueError(f'Measured motion differs from rotation-only FK by {maximum:.6f} at {worst}; '
                         'check rest pose, axes, bone translations and source version')
    for cue in data.get('cues', []):
        f = cue.get('frame')
        if type(f) is not int or not 0 <= f < frames or not isinstance(cue.get('name'), str):
            raise ValueError('Each cue needs an in-range integer frame and a name')
        plan.markers.append(MarkerSpec(f'f{f}', cue['name'], str(cue.get('value', ''))))
    contacts = data.get('contact_observations', {})
    if not isinstance(contacts, dict):
        raise ValueError('contact_observations must map exact joint names to boolean samples')
    for j, values in contacts.items():
        if j not in rig.joints or not isinstance(values, list) or len(values) != frames or any(type(v) is not bool for v in values):
            raise ValueError(f'Invalid contact observations for {j}')
    fidelity = dict(max_joint_position_error=maximum, worst_sample=worst,
                    position_tolerance=position_tolerance, measured_samples=frames*len(rig.joints))
    plan.metadata = dict(provenance=copy.deepcopy(provenance),
                         source_asset=dict(path=str(path), sha256=checksum),
                         import_fidelity=fidelity,
                         source_contact_observations=dict(rig=rig.name, fps=fps, joints=copy.deepcopy(contacts)),
                         source_duration_seconds=(frames-1)/fps,
                         authorship='External motion; generated or captured as recorded in provenance')
    problems = plan.validate()
    if problems:
        raise ValueError('Invalid imported plan: ' + '; '.join(problems))
    return dict(schema='animmcp-motion-asset/1', rig=rig.raw, plan=plan.to_dict(),
                source_positions=positions, source_mesh_samples={}, fidelity=fidelity)
