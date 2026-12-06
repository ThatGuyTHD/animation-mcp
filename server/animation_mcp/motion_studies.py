"""Editable motion studies for testing authoring across animation disciplines.

These are starting performances, not a quality certification or a replacement
for original AI choreography. Every returned pose can be edited or assembled.
"""
from __future__ import annotations
import math
from . import kinematics as K
from .schemas import Plan, Beat, MarkerSpec, FootLock

KINDS = ("walk", "run", "idle", "melee", "sit", "lie_down", "boss_cast", "vfx_charge", "weight_shift")


def build_study(kind, rig, name=None, fps=60, intensity=1., tempo=1.):
    if kind not in KINDS:
        raise ValueError(f"Choose a study from {KINDS}; author_poses supports arbitrary motion")
    if not math.isfinite(intensity) or not .1 <= intensity <= 2 or not math.isfinite(tempo) or not .1 <= tempo <= 4:
        raise ValueError("intensity 0.1..2; tempo 0.1..4")
    chains = rig.chains
    if not all(c in chains for c in ("arm_l", "arm_r", "leg_l", "leg_r")) or "Head" not in rig.joints:
        raise ValueError("Humanoid studies need arm_l/r, leg_l/r and Head; use author_poses for other rigs")
    rigid = len(chains["leg_l"]["joints"]) == 1
    pelvis = rig.root_joint
    chest = "UpperTorso" if "UpperTorso" in rig.joints else pelvis
    plan = Plan(name=name or f"{rig.name}_{kind}", rig=rig.name, fps=fps,
                priority="Movement" if kind in ("walk", "run") else "Idle" if kind in ("idle","weight_shift") else "Action",
                loop=kind in ("walk", "run", "idle", "weight_shift"))

    def pose(time, *, hips=(0,0,0), torso=(0,0,0), head=(0,0,0),
             arms=((0,0,-4),(0,0,4)), elbows=(0,0), legs=((0,0,0),(0,0,0)), knees=(0,0),
             feet=(0,0), root=(0,0,0), ease="spline", label=None):
        joints={j:[0.,0.,0.] for j in rig.joints}
        joints[pelvis]=list(hips)
        joints[chest]=[joints[chest][i]+torso[i] for i in range(3)]
        joints["Head"]=list(head)
        for side, arm, elbow, leg, knee, foot in zip(("l","r"),arms,elbows,legs,knees,feet):
            a, l=chains["arm_"+side],chains["leg_"+side]
            joints[a["joints"][0]]=list(arm)
            joints[l["joints"][0]]=list(leg)
            if len(a["joints"])==2:
                joints[a["joints"][1]]=[elbow,0,0]
            if len(l["joints"])==2:
                joints[l["joints"][1]]=[knee,0,0]
                joints[l["effector"]]=[foot,0,0]
        # Deliberate intensity controls change pose amplitudes, never rig scale.
        joints={j:[v*intensity for v in e] for j,e in joints.items()}
        beat=Beat(id=label or f"pose_{len(plan.beats)}",t=time/tempo,dur=0,joints=joints,
                  root_offset=list(root),ease=ease)
        plan.beats.append(beat)
        return beat.id

    if kind in ("walk","run"):
        run=kind=="run"
        cycle=.62 if run else 1.05
        cycle=round(cycle*fps)/fps
        count=round(cycle*fps)
        for i in range(count+1):
            phase=i/count*2*math.pi
            s=math.sin(phase)
            stride=32 if run else 22
            phases=((i/count+.25)%1,(i/count+.75)%1)
            angles=[]
            for phase01 in phases:
                # Loaded stance progresses steadily; free swing uses a distinct
                # trajectory with a brief push-off and a soft landing.
                stance=.5 if rigid else .6
                if phase01<stance:
                    angle=stride*(1-2*phase01/stance)
                else:
                    u=(phase01-stance)/(1-stance)
                    smooth=u*u*(3-2*u)
                    angle=stride*(-1+2*smooth)
                angles.append(angle)
            knees=tuple(-math.sin(math.pi*max(0,(p-.6)/.4))*(85 if run else 58) if p>=.6 else -5 for p in phases)
            pose(i/count*cycle,hips=(2 if run else 0,2*s,1.2*s),torso=(5 if run else 2,-4*s,-1.2*s),
                 head=(-3,1.5*s,0),arms=((-angles[0]*.75,0,-6),(-angles[1]*.75,0,6)),
                 elbows=(65 if run else 14+4*math.sin(phase-.3),65 if run else 14-4*math.sin(phase-.3)),
                 legs=((angles[0],0,-1.5),(angles[1],0,1.5)),knees=knees,
                 feet=(-angles[0]-knees[0],-angles[1]-knees[1]),root=(.045*s,0,0),ease="linear")
            b=plan.beats[-1]
            if rigid:
                torso_q=K.q_from_euler_deg(b.joints[pelvis])
                for chain,angle in zip((chains['leg_l'],chains['leg_r']),angles):
                    j=chain['joints'][0]
                    q=K.qmul(K.qconj(torso_q),K.q_from_euler_deg([angle,0,0]))
                    del b.joints[j]
                    b.joint_quaternions[j]=list(q)
            from .geometry import ground_correction
            qs={j:K.q_from_euler_deg(e) for j,e in b.joints.items()}
            qs.update(b.joint_quaternions)
            support=[chains['leg_'+side]['effector'] for side in ('l','r')]
            b.root_offset[1]+=ground_correction(rig,qs,b.root_offset,support)
        plan.markers=[MarkerSpec(f"pose_{round(count*.25)}","Footstep","right"),MarkerSpec(f"pose_{round(count*.75)}","Footstep","left")]
        plan.metadata["locomotion"]={"mode":"in_place", "cycle_seconds":cycle/tempo,
                                     "requires_gameplay_speed_matching":True}
    elif kind=='weight_shift':
        from .geometry import ground_correction
        if not rig.raw.get('parts'):
            raise ValueError('Weight-shift study requires measured part bounds; inspect the target rig first')
        count=max(2,round(3*fps/tempo))
        base_height=None
        for f in range(count+1):
            s=math.sin(2*math.pi*f/count)
            root_q=K.q_from_euler_deg([6*s*intensity,3*s*intensity,2*s*intensity])
            qs={j:K.IDENTITY for j in rig.order};qs[pelvis]=root_q
            for side,sign in (('l',-1),('r',1)):
                chain=chains['leg_'+side];leg=chain['joints'][0]
                upper_world=K.q_from_euler_deg([0 if rigid else 15,0,sign*8])
                qs[leg]=K.qmul(K.qconj(root_q),upper_world)
                if len(chain['joints'])==2:
                    qs[chain['joints'][1]]=K.q_from_euler_deg([-30,0,0])
                    qs[chain['effector']]=K.qconj(K.qmul(upper_world,qs[chain['joints'][1]]))
                qs[chains['arm_'+side]['joints'][0]]=K.q_from_euler_deg([25+5*s*intensity,0,sign*15])
            if base_height is None:base_height=ground_correction(rig,qs,(0,0,0),list(rig.raw['parts']))
            plan.beats.append(Beat(id=f'pose_{f}',t=f/fps,dur=0,ease='linear',joint_quaternions=qs,root_offset=[0,base_height,0]))
        cap=min(sum(chains[c]['lengths']) for c in ('leg_l','leg_r'))*.3
        plan.foot_locks=[FootLock(side,'pose_0',f'pose_{count}',ground_y=rig.raw.get('ground_y',0),
            contact_point='support' if rigid else 'sole',root_adjustment='translate' if rigid else 'vertical',
            max_root_adjustment=cap) for side in ('left','right')]
        plan.metadata['support_intent']='Small braced weight shifts with planted measured feet; inspect mass balance and the final model'
    elif kind=="idle":
        for i in range(17):
            s=math.sin(i/16*2*math.pi)
            pose(i/16*3.4,torso=(.7*s,0,.3*s),head=(-.4*s,.7*s,0),arms=((1+s*.4,0,-5),(1+s*.4,0,5)),elbows=(6,6))
    elif kind=="melee":
        pose(0,arms=((25,0,-18),(30,-5,16)),elbows=(65,70),label="guard")
        pose(.30,hips=(0,-10,0),torso=(6,-14,-3),head=(-5,16,0),arms=((40,0,-15),(3,-25,22)),elbows=(70,95),root=(.05,0,.08),label="anticipation")
        pose(.40,hips=(0,-4,0),torso=(7,-8,-3),head=(-5,15,0),arms=((38,0,-15),(22,-20,18)),elbows=(70,70),root=(.03,0,.04),label="drive")
        pose(.46,hips=(0,4,0),torso=(8,6,3),head=(-6,4,0),arms=((34,0,-14),(52,-12,10)),elbows=(75,35),root=(0,0,-.06),ease="linear",label="accelerate")
        pose(.52,hips=(0,10,0),torso=(8,14,5),head=(-8,-12,0),arms=((32,0,-12),(86,-5,5)),elbows=(75,5),root=(-.02,0,-.12),ease="linear",label="contact")
        pose(.565,hips=(0,12,0),torso=(10,17,6),head=(-10,-15,0),arms=((33,0,-12),(91,-5,4)),elbows=(75,7),root=(-.03,0,-.13),ease="cubic_out",label="compression")
        pose(.69,hips=(0,14,0),torso=(9,18,5),head=(-9,-20,0),arms=((35,0,-14),(94,-3,10)),elbows=(70,15),root=(-.02,0,-.12),ease="spline",label="follow_through")
        pose(.9,hips=(0,5,0),torso=(4,-8,-3),head=(0,3,0),arms=((25,0,-16),(40,-8,16)),elbows=(70,70),root=(0,-.05,-.05),label="recover")
        pose(1.35,arms=((25,0,-18),(30,-5,16)),elbows=(65,70),label="settle")
        plan.markers=[MarkerSpec("contact","Hit","1"),MarkerSpec("contact","VFX","impact"),MarkerSpec("anticipation","VFX","trail_start"),MarkerSpec("follow_through","VFX","trail_stop")]
        plan.metadata['environment']={'attack':'straight right punch','target':'chest height','target_position':[1,3.4,-1.8]}
        # Establish a staggered base. Counter the pelvis's yaw instead of
        # rotating both feet with the torso as a single rigid block.
        for b in plan.beats:
            root_q=K.q_from_euler_deg(b.joints[pelvis])
            for side,pitch,yaw in (('l',10,-5),('r',-12,12)):
                j=chains['leg_'+side]['joints'][0]
                desired=K.q_from_euler_deg([pitch,yaw,0])
                b.joints.pop(j,None)
                b.joint_quaternions[j]=list(K.qmul(K.qconj(root_q),desired))
            from .geometry import ground_correction
            qs={j:K.q_from_euler_deg(e) for j,e in b.joints.items()}
            qs.update(b.joint_quaternions)
            b.root_offset[1]+=ground_correction(rig,qs,b.root_offset,[chains['leg_l']['effector'],chains['leg_r']['effector']])
    elif kind=="sit":
        pose(0,label="stand")
        pose(.65,hips=(8,0,0),torso=(15,0,0),head=(-15,0,0),arms=((15,0,-10),(15,0,10)),legs=((25,0,0),(25,0,0)),knees=(-45,-45),root=(0,-.25,.12),label="lower")
        pose(1.45,torso=(4,0,0),head=(-4,0,0),arms=((10,0,-8),(10,0,8)),elbows=(25,25),legs=((90,0,0),(90,0,0)),knees=(-90,-90),root=(0,-.8 if rigid else -.65,.1),label="seated")
        pose(3.1,torso=(4,0,0),head=(-3,7,0),arms=((10,0,-8),(10,0,8)),elbows=(25,25),legs=((90,0,0),(90,0,0)),knees=(-90,-90),root=(0,-.8 if rigid else -.65,.1),label="seated_hold")
        plan.markers=[MarkerSpec("seated","Contact","seat")]
        plan.metadata["environment"]={"seat_required":True,"seat_height_note":"Fit the chair to the measured pelvis; R6 legs remain rigid"}
    elif kind=="lie_down":
        pose(0,label="stand")
        pose(.8,hips=(22,0,0),torso=(12,0,0),head=(-20,0,0),arms=((35,0,-15),(35,0,15)),legs=((40,0,0),(55,0,0)),knees=(-80,-100),root=(0,-.6,-.15),label="lower")
        pose(1.6,hips=(48,0,0),head=(-20,0,0),arms=((48,0,-15),(48,0,15)),legs=((35,0,0),(35,0,0)),knees=(-100,-100),root=(0,-1.35,-.5),label="support")
        # Root pivot is at the center of R6 torso; R15 root sits near its hips.
        floor=rig.raw.get("ground_y",0)
        # Sits back onto the hands, then lies back: face up, arms overhead.
        supine_y=floor+.56-rig.pivot(pelvis)[1]
        pose(2.6,hips=(90,0,0),head=(-8,0,0),arms=((155,0,-14),(155,0,14)),elbows=(12,12),root=(0,supine_y,-.6),label="supine")
        pose(4.2,hips=(90,0,0),head=(-8,12,0),arms=((155,0,-14),(155,0,14)),elbows=(12,12),root=(0,supine_y,-.6),label="supine_hold")
        plan.markers=[MarkerSpec("support","Contact","hands"),MarkerSpec("supine","Contact","ground")]
    elif kind in ("boss_cast","vfx_charge"):
        long=kind=="boss_cast"
        stretch=3 if long else 1
        pose(0,label="idle")
        pose(.75,hips=(8,0,0),torso=(12,0,0),head=(-10,0,0),arms=((25,0,-25),(25,0,25)),elbows=(55,55),legs=((12,0,-10),(12,0,10)),knees=(-18,-18),root=(0,-.14,0),label="gather")
        pose(1.6*stretch,hips=(-5,0,0),torso=(-8,0,0),head=(-12,0,0),arms=((55,-10,-60),(55,10,60)),elbows=(30,30),legs=((0,0,-12),(0,0,12)),root=(0,.15,0),label="charge")
        pose(2.6*stretch,hips=(-8,0,0),torso=(-12,0,0),head=(-14,0,0),arms=((155,-15,-18),(155,15,18)),elbows=(18,18),legs=((-8,0,-9),(-8,0,9)),root=(0,.5,0),label="apex")
        pose(2.6*stretch+.24,hips=(22,0,0),torso=(30,0,0),head=(-12,0,0),arms=((83,0,-10),(83,0,10)),elbows=(10,10),legs=((20,0,-8),(20,0,8)),knees=(-35,-35),root=(0,-.24,-.3),ease="expo_in",label="release")
        pose(2.6*stretch+.5,hips=(18,0,0),torso=(24,0,0),head=(-8,0,0),arms=((65,0,-30),(65,0,30)),elbows=(15,15),legs=((15,0,-8),(15,0,8)),knees=(-25,-25),root=(0,-.18,-.35),ease="cubic_out",label="recoil")
        pose(4.2*stretch,torso=(5,0,0),head=(0,0,0),arms=((10,0,-25),(10,0,25)),root=(0,0,-.2),label="recover")
        pose(6.4*stretch,label="settle")
        plan.markers=[MarkerSpec("gather","VFX","charge_start"),MarkerSpec("apex","VFX","charge_peak"),MarkerSpec("release","VFX","burst"),MarkerSpec("release","CameraShake","0.8"),MarkerSpec("release","Hit","1"),MarkerSpec("recover","VFX","decay"),MarkerSpec("settle","VFX","cleanup")]
    plan.metadata["study"]={"kind":kind,"intensity":intensity,"tempo":tempo,"rig_type":"R6" if rigid else "R15","quality_status":"unreviewed_starting_performance"}
    return plan


def register(mcp, registry, S, session_tool, export_root):
    @session_tool()
    def create_motion_study(kind: str, name: str = "", intensity: float = 1., tempo: float = 1.) -> dict:
        """Start an editable R6/R15 study: walk, run, idle, melee, sit, lie_down,
        boss_cast, vfx_charge or weight_shift. Controls: intensity 0.1..2, tempo 0.1..4.
        This is a starting performance, not production-quality acceptance.
        R6 melee receives measured part-bound floor support; its editable source
        poses remain in metadata.surface_fit_source. Refit after changing them.
        Use author_poses for anything original, edit_pose to refine, assemble_sequence
        for long choreography, and scene tracks for actual VFX/props. Locomotion
        is in-place and requires movement-speed matching in the game."""
        from .compiler import compile_plan
        plan=build_study(kind,S.lib.rig(S.rig_name),name or None,S.fps,intensity,tempo)
        prog=compile_plan(plan,S.lib)
        rig=S.lib.rig(S.rig_name)
        if kind=='melee' and len(rig.chains['leg_l']['joints'])==1 and rig.raw.get('parts') and not rig.raw.get('mesh_source'):
            from .engine_fallback import FallbackEngine
            from .surface_ground import fit_surface_ground
            engine=FallbackEngine();engine.new_scene(rig.raw,prog.fps);engine.solve(prog)
            plan=fit_surface_ground(plan,prog,engine.bake(),rig,S.lib,clearance=.002,smooth_seconds=0,subsamples=4,mode='support')
        S.plan=plan
        S.mark_dirty()
        return dict(plan=plan.to_dict(),frames=prog.frames,next="solve_animation, critique_motion, render_preview; refine visible and runtime issues")
