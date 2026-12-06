"""Convert official Kimodo SOMA77 NPZ motion to Animation MCP joint data.

Run in a separate environment with the official Kimodo package installed. No
weights or text encoder are needed for conversion; the installed skeleton is
used and hashed. This is an adapter, not a reimplementation of the model.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path


def convert(source, output, *, fps, provenance, scale=3., name=None):
    import numpy as np
    from scipy.spatial.transform import Rotation
    from kimodo.skeleton.definitions import SOMASkeleton77

    if type(fps) is not int or not 1 <= fps <= 240 or not np.isfinite(scale) or scale <= 0:
        raise ValueError('Declare the source FPS and a positive unit scale')
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError('Output exists; choose a new revision')
    skeleton = SOMASkeleton77()
    names = skeleton.bone_order_names
    with np.load(source, allow_pickle=False) as archive:
        positions = archive['posed_joints'].astype(np.float64)
        global_rots = archive['global_rot_mats'].astype(np.float64)
        contacts = archive['foot_contacts'].astype(bool) if 'foot_contacts' in archive else None
    if positions.ndim != 3 or positions.shape[1:] != (77, 3) or global_rots.shape != positions.shape[:2] + (3, 3):
        raise ValueError('Only the official 77-joint SOMA output is supported by this adapter')
    if not np.isfinite(positions).all() or not np.isfinite(global_rots).all():
        raise ValueError('Source contains nonfinite motion')
    # SOMA uses +Y up, +Z forward, +X anatomical left. Rotate 180 degrees
    # around Y, preserving handedness, to match Animation MCP.
    bridge = np.diag([-1., 1., -1.])
    rest = np.asarray(skeleton.neutral_joints) @ bridge.T * scale
    floor_shift = -float(rest[:, 1].min())
    rest[:, 1] += floor_shift
    positions = positions @ bridge.T * scale
    rotation_matrices = bridge @ global_rots @ bridge.T
    orth_error = float(np.abs(rotation_matrices @ rotation_matrices.swapaxes(-1, -2) - np.eye(3)).max())
    if orth_error > 1e-4 or np.linalg.det(rotation_matrices).min() < .9999:
        raise ValueError('Source rotation matrices are not proper rotations')
    # Rotation.from_matrix only removes the observed floating-point drift.
    rotations = Rotation.from_matrix(rotation_matrices.reshape(-1, 3, 3)).as_quat().reshape(len(positions), 77, 4)
    parents = skeleton.bone_parents
    local = {}
    joints = {}
    for i, j in enumerate(names):
        p = parents[j]
        q = Rotation.from_quat(rotations[:, i])
        if p is not None:
            q = Rotation.from_quat(rotations[:, skeleton.bone_index[p]]).inv() * q
        local[j] = q.as_quat().tolist()
        joints[j] = dict(parent=p, pivot=rest[i].tolist())
    chains, effectors = {}, {}
    for suffix, side in [('l', 'Left'), ('r', 'Right')]:
        for kind, nameset in [('arm', ('Arm', 'ForeArm', 'Hand')), ('leg', ('Leg', 'Shin', 'Foot'))]:
            a, b, e = [side+n for n in nameset]
            key = kind+'_'+suffix
            chains[key] = dict(joints=[a, b], effector=e, pole=[0, 0, 1 if kind == 'arm' else -1])
            effectors[e] = key
    rig = dict(name='kimodo_soma77', root_joint='Hips', joints=joints, chains=chains,
               effector_chain=effectors, parts={}, anchors={}, ground_y=0, units='studs')
    skeleton_files = [dict(file=p.name, sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                      for p in sorted(Path(skeleton.folder).glob('*')) if p.is_file()]
    provenance = dict(provenance, source_npz=dict(path=str(source), sha256=hashlib.sha256(source.read_bytes()).hexdigest()),
                      adapter=dict(name='convert_kimodo_motion', kimodo_version=importlib.metadata.version('kimodo'),
                                   source_fps=fps, scale=scale, skeleton_files=skeleton_files,
                                   original_rotation_orthogonality_error=orth_error,
                                   rotations='Saved global rotations, converted to canonical parent-relative deformations'))
    payload = dict(schema='animmcp-joint-motion/1', coordinates='right-handed,+Y-up,-Z-forward',
                   name=name or source.stem, rig=rig, fps=fps, loop=False,
                   root_positions=positions[:, skeleton.root_idx].tolist(), local_quaternions=local,
                   world_positions={j:positions[:, i].tolist() for i, j in enumerate(names)},
                   provenance=provenance)
    if contacts is not None:
        if contacts.shape != (len(positions), len(skeleton.foot_joint_names)):
            raise ValueError('Contact columns do not match the measured SOMA77 skeleton')
        payload['contact_observations'] = {j:contacts[:, i].tolist() for i, j in enumerate(skeleton.foot_joint_names)}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, allow_nan=False), encoding='utf-8')
    return dict(path=str(output), sha256=hashlib.sha256(output.read_bytes()).hexdigest(), frames=len(positions),
                duration_seconds=(len(positions)-1)/fps, review='Import fidelity, visual quality and destination contacts pending')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--fps', type=int, required=True)
    parser.add_argument('--provenance', required=True, help='JSON file containing provider/model/prompt/licence evidence')
    parser.add_argument('--scale', type=float, default=3.)
    parser.add_argument('--name')
    args = parser.parse_args()
    options = vars(args)
    options['provenance'] = json.loads(Path(args.provenance).read_text(encoding='utf-8'))
    print(json.dumps(convert(**options)))
