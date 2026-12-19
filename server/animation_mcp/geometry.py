"""Shared measured forward kinematics and oriented part bounds."""
from . import kinematics as K


class Pose(dict):
    """Local rotations by joint, with how far each joint has slid in its parent (``slides``): R6 limbs
    made with the stage slide along their sockets. A plain dict of rotations is a pose with none."""

    def __init__(self, rotations=(), slides=None):
        super().__init__(rotations)
        self.slides = slides or {}


def world_transforms(rig, pose, root):
    positions, rotations = {}, {}
    slides = getattr(pose, 'slides', None)
    for j in rig.order:
        par=rig.parent(j)
        rotations[j]=K.qmul(rotations[par],pose.get(j,K.IDENTITY)) if par else pose.get(j,K.IDENTITY)
        if par:
            step=K.vsub(rig.pivot(j),rig.pivot(par))
            if slides and j in slides:step=K.vadd(step,slides[j])
            positions[j]=K.vadd(positions[par],K.qrot(rotations[par],step))
        else:positions[j]=K.vadd(rig.pivot(j),root)
    return positions,rotations


def part_bottom(rig, joint, position, rotation):
    part=rig.raw['parts'][joint]
    center=K.vadd(position,K.qrot(rotation,K.vsub(part['center'],rig.pivot(joint))))
    rest=part.get('rest_cframe')
    rest_q=K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]]) if rest else K.IDENTITY
    matrix=K.mat_from_quat(K.qmul(rotation,rest_q))
    return center[1]-sum(abs(matrix[1][i])*part['size'][i]/2 for i in range(3))


def ground_correction(rig, pose, root, support_joints):
    positions,rotations=world_transforms(rig,pose,root)
    bottom=min(part_bottom(rig,j,positions[j],rotations[j]) for j in support_joints)
    return rig.raw.get('ground_y',0)-bottom


def measure_part_ground(rig, bake, subsamples=2):
    """Measure oriented part bounds along the actual interpolated local curves."""
    import math
    parts=rig.raw.get('parts',{})
    floor=rig.raw.get('ground_y')
    if not parts or any(j not in rig.joints for j in parts):
        raise ValueError('Native ground fitting requires measured bounds on existing joints')
    if type(floor) not in (int,float) or not math.isfinite(floor):
        raise ValueError('Native ground fitting requires a finite ground_y in character coordinates')
    if type(subsamples) is not int or not 1<=subsamples<=8:
        raise ValueError('subsamples must be an integer between 1 and 8')
    if bake.frames<1 or len(bake.root_pos)!=bake.frames or any(len(bake.local_quats.get(j,[]))!=bake.frames for j in rig.order):
        raise ValueError('Native ground measurement requires complete solved pose samples')
    samples=[]
    for index in range((bake.frames-1)*subsamples+1):
        frame=index/subsamples;lo=int(frame);hi=min(lo+1,bake.frames-1);u=frame-lo
        pose=bake.between(lo,hi,u)
        p,q=world_transforms(rig,pose,K.vlerp(bake.root_pos[lo],bake.root_pos[hi],u))
        joint,y=min(((j,part_bottom(rig,j,p[j],q[j])) for j in parts),key=lambda row:row[1])
        samples.append(dict(frame=frame,minimum_y=y,lowest_joint=joint))
    return dict(frames=bake.frames,fps=bake.fps,subsamples=subsamples,ground_y=floor,samples=samples,
        part_count=len(parts),vertex_count=8*len(parts),measurement_kind='oriented_part_bounds',
        scope='Existing native part bounds in character coordinates; MeshPart surfaces and continuous collisions are not measured')
