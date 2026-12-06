"""Evaluate sparse additive or replacement channels over the current pose."""
from . import kinematics as K
from .curves import Curve


class LayerSampler:
    def __init__(self, layer, rig=None):
        rotations = {}; positions = []
        for key in layer['fk_keys']:
            if key.get('quat') is not None:
                rotations.setdefault(key['joint'], []).append(
                    (key['frame'], key['quat'], key['ease'], key['overshoot']))
            if key.get('pos') is not None:
                positions.append((key['frame'], key['pos'], key['ease'], key['overshoot']))
        self.rotations = {j: Curve(keys, rotation=True) for j, keys in rotations.items()}
        self.position = Curve(positions) if positions else None
        self.mode = layer.get('mode', 'additive')
        self.rotation_space = layer.get('rotation_space', 'local')
        if self.rotation_space not in ('local', 'world'):
            raise ValueError('Layer rotation_space must be local or world')
        if self.rotation_space == 'world' and rig is None:
            raise ValueError('World-space pose layers require the measured rig')
        if self.rotation_space == 'world' and set(self.rotations) - set(rig.joints):
            raise ValueError('World-space layer joints must belong to the measured rig')
        self.rig = rig
        self.weight = layer.get('weight', 1.)
        self.envelope = Curve(layer.get('weight_keys', []), default=(1., 0., 0.))

    def apply(self, frame, pose, root):
        weight = self.weight * self.envelope.sample(frame)[0]
        if weight <= 0:
            return root
        if self.rotation_space == 'world' and self.rotations:
            # Parent-first evaluation makes authored world replacements independent
            # of key/dictionary order. Unnamed descendants inherit their parent's
            # result without changing their own local channels.
            world = {}
            for joint in self.rig.order:
                parent = self.rig.parent(joint)
                parent_q = world[parent] if parent else K.IDENTITY
                current = K.qnorm(K.qmul(parent_q, pose[joint]))
                curve = self.rotations.get(joint)
                if curve is not None:
                    target = curve.sample(frame)
                    if self.mode == 'override':
                        desired = target if weight >= 1 else K.qslerp(current, target, weight)
                        pose[joint] = K.qnorm(K.qmul(K.qconj(parent_q), desired))
                    elif any(target[i] != 0 for i in range(3)):
                        # Exact identity offsets must not perturb source channels.
                        delta = target if weight >= 1 else K.q_scale(target, weight)
                        desired = K.qmul(delta, current)
                        pose[joint] = K.qnorm(K.qmul(K.qconj(parent_q), desired))
                    current = K.qnorm(K.qmul(parent_q, pose[joint]))
                world[joint] = current
        else:
            for joint, curve in self.rotations.items():
                target = curve.sample(frame)
                if self.mode == 'override':
                    pose[joint] = target if weight >= 1 else K.qslerp(pose[joint], target, weight)
                else:
                    delta = target if weight >= 1 else K.q_scale(target, weight)
                    pose[joint] = K.qmul(pose[joint], delta)
        if self.position is not None:
            target = self.position.sample(frame)
            if self.mode == 'override':
                root = target if weight >= 1 else K.vlerp(root, target, weight)
            else:
                root = K.vadd(root, target if weight >= 1 else K.vscale(target, weight))
        return root
