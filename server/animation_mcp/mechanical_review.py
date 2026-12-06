"""Mechanical checks are evidence about motion data, never artistic acceptance."""

from __future__ import annotations
import math
from . import kinematics as K


def rotation_pops(velocities, pauses=(), loop=False, fast=2400., blip=900., onset=.5):
    """Frames where a joint's rotation breaks continuity. velocities[i] is the
    angular velocity (deg/s vector) of the step from frame i to i+1.
    A fast step is a pop only when its velocity arrives within one frame (the
    change from the previous step exceeds `onset` of its speed); an eased strike
    builds up over several frames and stopping dead on a key is a hold, not a pop.
    A blip is a one-frame excursion: out and straight back faster than `blip`
    while the steps around it are slow. Hit pauses compare against the step
    before the freeze, and loops wrap at the seam."""
    resume = {b: a for a, b in pauses}
    speeds = [K.vlen(w) for w in velocities]
    frames = []
    for i, (w, s) in enumerate(zip(velocities, speeds)):
        if s > fast:
            p = resume.get(i, i) - 1
            ref = velocities[p] if p >= 0 else velocities[-1] if loop and len(velocities) > 1 else (0., 0., 0.)
            if K.vdist(w, ref) > onset * s:
                frames.append(i + 1)
                continue
        if s > blip and i + 1 < len(velocities) and speeds[i + 1] > blip:
            reverse = K.vdot(w, velocities[i + 1]) < -.5 * s * speeds[i + 1]
            around = max(speeds[i - 1] if i else 0., speeds[i + 2] if i + 2 < len(speeds) else 0.)
            if reverse and around < onset * min(s, speeds[i + 1]):
                frames.append(i + 1)
    return frames


def seam_velocity_jump(velocities):
    """How far the velocity across a loop seam departs from the local trend.
    velocities[i] is the step from frame i to i+1 and the last frame repeats the
    first, so playback runs ... v[-2], v[-1] | v[0], v[1] ... A knee that
    accelerates steadily changes speed every frame; only a change at the seam
    that breaks the trend of the steps on either side is a hitch."""
    jump = K.vsub(velocities[0], velocities[-1])
    if len(velocities) < 3:
        return K.vlen(jump)
    trend = K.vscale(K.vadd(K.vsub(velocities[-1], velocities[-2]), K.vsub(velocities[1], velocities[0])), .5)
    return K.vlen(K.vsub(jump, trend))


def review(bake, prog, plan, rig, thresholds=None):
    th = thresholds or {}
    findings, metrics = [], {}
    applicable = ["finite_samples", "sample_counts", "quaternion_norm", "markers", "constraints"]

    def add(gate, severity, message, frames=None, metric=None, subject=None, check=None):
        findings.append(
            dict(
                gate=gate,
                severity=severity,
                message=message,
                frames=frames or [],
                metric=metric,
                fix=None,
                # what and which test, for stable keys (warning_ledger)
                **({"subject": subject} if subject else {}),
                **({"check": check} if check else {}),
            )
        )

    F = bake.frames
    if F < 1 or bake.fps < 1 or F != prog.frames or bake.fps != prog.fps:
        add("sample_counts", "fail", "Bake and compiled timeline do not agree")
    if set(bake.joints) != set(rig.joints) or len(bake.root_pos) != F:
        add("sample_counts", "fail", "Bake joint or root samples are incomplete")
    for name, channels, width in (
        ("rotation", bake.local_quats, 4),
        ("position", bake.world_pos, 3),
        ("root", {"root": bake.root_pos}, 3),
    ):
        for j, samples in channels.items():
            if len(samples) != F:
                add("sample_counts", "fail", f"{j} {name}: {len(samples)} samples, expected {F}")
            bad = [
                i
                for i, s in enumerate(samples)
                if len(s) != width or any(not math.isfinite(v) for v in s)
            ]
            if bad:
                add("finite_samples", "fail", f"{j} has invalid {name} samples", bad[:12])
            elif width == 4 and any(abs(sum(v * v for v in q) - 1) > 0.001 for q in samples):
                add("quaternion_norm", "fail", f"{j} has non-unit rotations")
    missing = set(rig.joints) - set(bake.local_quats)
    if missing:
        add("sample_counts", "fail", f"Missing rotations for {sorted(missing)}")
    missing_world = set(rig.joints) - set(bake.world_pos)
    if missing_world:
        add("sample_counts", "fail", f"Missing world positions for {sorted(missing_world)}")
    valid = not any(f["severity"] == "fail" for f in findings)
    from .span_tags import frames_with
    snaps = frames_with(prog, "deliberate_snap")  # authored pops are intended
    if valid:
        applicable += ["joint_motion", "declared_limits"]
        speed_max = 0
        from .curves import log_rotation
        angular_velocities = {}
        for j in bake.joints:
            qs = bake.local_quats[j]
            angular_velocities[j] = [K.vscale(log_rotation(K.qmul(K.qconj(a),b)),bake.fps*180/math.pi) for a,b in zip(qs,qs[1:])]
        for j in bake.joints:
            qs = bake.local_quats[j]
            angular = [(i, K.q_angle_deg(qs[i - 1], qs[i]) * bake.fps) for i in range(1, F)]
            speed_max = max(speed_max, max((v for _, v in angular), default=0))
            spikes = rotation_pops(angular_velocities[j], prog.pauses, plan.loop,
                                   th.get("angular_speed_warn_deg_s", 2400), th.get("angular_blip_warn_deg_s", 900),
                                   th.get("angular_onset_ratio", .5))
            spikes = [f for f in spikes if f not in snaps]  # the frame a pop lands on is inside the tag
            if spikes:
                add(
                    "joint_motion",
                    "warn",
                    f"{j} has abrupt rotation; inspect playback for intended snap or a pop",
                    spikes[:12],
                )
            limits = rig.limits.get(j, {})
            bad = []
            for i, q in enumerate(qs):
                e = K.euler_deg_from_q(q)
                if any(
                    ax in limits and not limits[ax][0] - 1e-5 <= e[k] <= limits[ax][1] + 1e-5
                    for k, ax in enumerate(("x", "y", "z"))
                ):
                    bad.append(i)
            if bad:
                add(
                    "declared_limits",
                    "warn",
                    f"{j} exceeds this rig's declared rotation range; pose was preserved",
                    bad[:12],
                )
        metrics["peak_angular_speed_deg_s"] = speed_max
        foot_contacts = [d['resolved_contact'] for d in bake.diagnostics if d.get('source') == 'foot_lock' and 'resolved_contact' in d]
        if prog.constraints or foot_contacts:
            import copy
            from .constraints import interpolated_contact_errors
            applicable.append('interpolated_contacts')
            contact_program = copy.copy(prog)
            contact_program.constraints = [*prog.constraints, *foot_contacts]
            metrics['interpolated_contacts'] = interpolated_contact_errors(rig, contact_program, bake)
            for contact in metrics['interpolated_contacts']:
                aiming = contact.get('kind') == 'aim'
                limit = th.get('interpolated_aim_warn_deg' if aiming else 'interpolated_contact_warn',
                               contact['tolerance'])
                if contact['max_error'] > limit + 1e-8:
                    add('interpolated_contacts', 'warn',
                        f"{contact['id']}: predicted between-key drift {contact['max_error']:.4f} exceeds {limit:.4f} {'degrees' if aiming else 'studs'}; inspect native playback and consider resample_animation for denser contact solving",
                        [contact['time'] * bake.fps], contact['max_error'])
        metrics["root_displacement"] = K.vdist(bake.root_pos[0], bake.root_pos[-1])
        metrics["peak_angular_acceleration_deg_s2"] = max(
            (K.vdist(a,b)*bake.fps for v in angular_velocities.values() for a,b in zip(v,v[1:])), default=0)
        from .context_checks import groundless_frames, lock_world_slide, world_foot_slide, world_ground_clearance, world_view
        world = world_view(prog, rig, bake)  # the game's floor, with a scene context
        groundless = groundless_frames(prog)
        if prog.locks:
            applicable.append("declared_foot_contacts")
            from .foot_contacts import contact_metrics
            contacts = contact_metrics(rig, prog, bake, foot_contacts)
            if len(foot_contacts) != len(prog.locks):
                add('declared_foot_contacts', 'fail', 'Foot-lock evidence is missing; solve this revision again',
                    subject="feet", check="evidence")
            for contact in contacts:
                drift = contact['max_error']
                if drift > th.get('foot_lock_drift', contact['tolerance']):
                    add('declared_foot_contacts', 'fail',
                        f"{contact['chain']} loses its planted point by {drift:.4f} studs (including vertical error)",
                        [contact['start'], contact['end']], drift, subject=contact['chain'], check="drift")
            for lock in foot_contacts:
                span = range(lock['start'], lock['end'] + 1)
                airborne = [f for f in span if f in groundless]
                if airborne:
                    add('declared_foot_contacts', 'warn',
                        f"{lock['chain']} is locked to the clip's floor on {len(airborne)} frames where the body is "
                        f"airborne or held by a partner (span tags); there is no floor under it in the game",
                        [airborne[0], airborne[-1]], float(len(airborne)), subject=lock['chain'], check="airborne")
                if world is not None:
                    slide = lock_world_slide(lock, world)
                    lock['world_slide'] = round(slide, 4)
                    if slide > th.get('world_lock_slide', max(lock.get('tolerance', .02), .05)):
                        add('declared_foot_contacts', 'warn',
                            f"{lock['chain']} holds still in the clip but slides {slide:.2f} studs on the game's floor "
                            f"(frames {lock['start']}-{lock['end']}) because the game moves or turns the root; "
                            "plant it in world space (plant_feet_world)", [lock['start'], lock['end']], slide,
                            subject=lock['chain'], check="world_slide")
            metrics["foot_contacts"]=contacts
        if world is not None:
            applicable.append("world_foot_slide")
            slides = world_foot_slide(prog, rig, bake, world)
            metrics["world_foot_slide"] = slides
            for key, row in slides.items():
                if row['max_speed'] > th.get('world_foot_slide_warn', .6) and row['distance'] > th.get('world_foot_slide_distance', .1):
                    add('world_foot_slide', 'warn',
                        f"{key.replace('_', ' ')} slides {row['distance']:.2f} studs on the game's floor (up to "
                        f"{row['max_speed']:.2f} studs/s) while touching it; plant it (plant_feet_world) or step",
                        [row['frames'][0][0], row['frames'][-1][1]] if row['frames'] else [], row['distance'])
        if world is not None and rig.raw.get("parts"):
            applicable.append("ground_clearance")
            # The game's floor: every part box placed by the root game code drives.
            clearance, lowest_frame = world_ground_clearance(rig, bake, world)
            metrics["minimum_part_clearance"] = clearance
            metrics["ground_reference"] = "game floor (scene context)"
            if clearance < -th.get("ground_penetration_warn", .06):
                add("ground_clearance", "warn", f"Body bounds penetrate the game's floor by {-clearance:.3f} studs",
                    [lowest_frame], clearance, subject="body")
        elif "ground_y" in rig.raw and rig.raw.get("parts"):
            applicable.append("ground_clearance")
            # Full part bounds catch feet, hands and the torso passing through
            # the floor during seated/prone animation; pivot-only tests cannot.
            # Frames tagged airborne or held_by_partner have no floor under them.
            lowest, lowest_frame = float("inf"), 0
            for f in range(F):
                if f in groundless:
                    continue
                world_q={}
                for j in rig.order:
                    par=rig.parent(j)
                    world_q[j]=K.qmul(world_q[par],bake.local_quats[j][f]) if par else bake.local_quats[j][f]
                    part=rig.raw["parts"].get(j)
                    if not part:
                        continue
                    center=K.vadd(bake.world_pos[j][f],K.qrot(world_q[j],K.vsub(part["center"],rig.pivot(j))))
                    rest=part.get("rest_cframe")
                    rest_q=K.quat_from_mat([rest[3:6],rest[6:9],rest[9:12]]) if rest else K.IDENTITY
                    matrix=K.mat_from_quat(K.qmul(world_q[j],rest_q))
                    bottom=center[1]-sum(abs(matrix[1][i])*part["size"][i]/2 for i in range(3))
                    if bottom<lowest:
                        lowest,lowest_frame=bottom,f
            metrics["minimum_part_clearance"]=lowest-rig.raw["ground_y"] if lowest < float("inf") else None
            if groundless:
                metrics["ground_skipped_frames"] = len(groundless)
            if metrics["minimum_part_clearance"] is not None and metrics["minimum_part_clearance"] < -th.get("ground_penetration_warn",.06):
                add("ground_clearance","warn",f"Body bounds penetrate the ground by {-metrics['minimum_part_clearance']:.3f} studs",[lowest_frame],metrics["minimum_part_clearance"],subject="body")
        if plan.loop:
            applicable.append("loop_seam")
            seam = max(
                K.q_angle_deg(bake.local_quats[j][0], bake.local_quats[j][-1]) for j in bake.joints
            )
            metrics["loop_max_joint_error_deg"] = seam
            if F>2:
                velocity_seam,worst_joint=max(((seam_velocity_jump(v),j) for j,v in angular_velocities.items()),default=(0,None))
                metrics["loop_angular_velocity_error_deg_s"]=velocity_seam
                root_seam=seam_velocity_jump([K.vscale(K.vsub(b,a),bake.fps) for a,b in zip(bake.root_pos,bake.root_pos[1:])])
                metrics["loop_root_velocity_error"]=root_seam
                if velocity_seam>th.get("loop_velocity_warn_deg_s",30) or root_seam>th.get("loop_root_velocity_warn",.5):
                    add("loop_velocity","warn",f"Loop seam breaks the motion's velocity trend ({worst_joint} {velocity_seam:.0f} deg/s, root {root_seam:.2f} studs/s); inspect the seam for a hitch",[0,F-1],velocity_seam,subject="pose")
            if seam > th.get("loop_seam_deg", 1) or metrics["root_displacement"] > th.get(
                "loop_root_tolerance", 0.01
            ):
                add(
                    "loop_seam",
                    "warn",
                    "Loop endpoints differ; inspect the intended cycle boundary",
                    [0, F - 1],
                    seam,
                    subject="pose",
                )
    for m in prog.markers:
        if not 0 <= m.frame < F:
            add("markers", "fail", f"Marker {m.name} is outside the clip", subject=m.name, check="outside")
    for d in bake.diagnostics:
        motion=d.get('root_correction_motion')
        if motion:
            if 'contact_root_motion' not in applicable:applicable.append('contact_root_motion')
            metrics.setdefault('contact_root_motion',[]).append(dict(id=d['id'],**motion))
            seam=motion.get('loop_seam')
            if seam and seam['position_error']>th.get('contact_root_seam_tolerance',.01):
                add('contact_root_seam','warn',
                    f"{d['id']}: added body correction differs by {seam['position_error']:.4f} studs at the loop endpoints; inspect the total motion and reconcile support anchors, spans or body placement",
                    [0,seam['last_frame']],seam['position_error'])
            if (motion['peak_speed']>th.get('contact_root_speed_warn',8.) or
                    motion['peak_acceleration']>th.get('contact_root_acceleration_warn',240.)):
                add('contact_root_motion','warn',
                    f"{d['id']}: added body correction reaches {motion['peak_speed']:.2f} studs/s and {motion['peak_acceleration']:.1f} studs/s^2; inspect for a pop and adjust support spans, root_smooth_seconds, fades or authored body placement",
                    sorted({motion['speed_frame'],motion['acceleration_frame']}),motion['peak_speed'])
        if d.get('source')=='rigid_swing' and d.get('max_pose_adjustment_deg',0)>th.get('swing_pose_adjustment_warn_deg',45):
            add('swing_pose_adjustment','warn',f"{d['id']}: free-leg clearance changes the authored orientation by {d['max_pose_adjustment_deg']:.1f} degrees",
                metric=d['max_pose_adjustment_deg'])
        if d.get('resolved_contact',{}).get('contact_point')=='support' and d.get('max_pose_adjustment_deg',0)>th.get('support_pose_adjustment_warn_deg',45):
            add('support_pose_adjustment','warn',f"{d['id']}: support fitting changes the authored foot orientation by {d['max_pose_adjustment_deg']:.1f} degrees; inspect the resulting body performance",
                metric=d['max_pose_adjustment_deg'])
        if d.get('max_support_penetration',0)>d.get('tolerance',.02):
            add('support_clearance','fail',f"{d['id']}: measured support corners penetrate their contact plane by {d['max_support_penetration']:.4f} studs",
                d.get('failed_frames',[]),d['max_support_penetration'])
        if d.get("kind") == "world_plant" and d.get("warnings"):  # steps faster than a foot can follow
            add("constraints", "warn", f"{d['id']}: " + "; ".join(d["warnings"]), None, d.get("max_step_speed"))
        if d.get('status')=='transition_only':
            add('constraints','warn',f"{d['id']}: fade windows leave no full-strength contact frames")
        if d.get("status") == "failed":
            aiming = d.get('kind') == 'aim'
            if d.get("kind") == "world_plant":  # say what failed: slide, height off the floor or twist
                message = f"{d['id']}: " + "; ".join(d.get("failed_because") or ["failed"])
                metric = max(d.get("max_error", 0.0), d.get("max_vertical_error", 0.0))
            elif aiming:
                message = f"{d['id']}: aim misses the target by {d['max_orientation_error_deg']:.2f} degrees"
                metric = d['max_orientation_error_deg']
            else:
                message = f"{d['id']}: error {d['max_error']:.5f}, orientation {d['max_orientation_error_deg']:.2f} degrees"
                metric = d["max_error"]
            add("constraints", "fail", message, d["failed_frames"], metric)
    if plan.export_target != "generic":
        applicable.append("export_target")
        if plan.priority not in (
            "Core",
            "Idle",
            "Movement",
            "Action",
            "Action2",
            "Action3",
            "Action4",
        ):
            add("export_target", "fail", "Unknown Roblox animation priority")
        if plan.export_target == "marketplace_emote" and (F - 1) / bake.fps >= 10:
            add(
                "export_target",
                "fail",
                "Marketplace emotes must be less than 10 seconds; game clips have no imposed 10-second limit here",
            )
    skipped = []
    from .critique import body_tracks

    # Combat checks run for combat intent or any clip with Hit markers, on any rig
    # whose hands and feet can be measured (R6 limbs at the tips of their 2-stud parts).
    measurable = body_tracks(rig, bake.world_pos) is not None and rig.root_joint in bake.world_pos
    if valid and (plan.intent == "combat" or prog.hits) and measurable:
        from .critique import _combat_critique

        combat = _combat_critique(bake, prog, plan, rig, thresholds)
        # These are artistic or rig-specific suggestions. Never block authoring
        # because a performance differs from the old combat cadence/style.
        for fd in combat["findings"]:
            if fd["gate"] not in ("export_rules", "joint_integrity", "loop_seam"):
                fd["severity"] = "warn" if fd["severity"] == "fail" else fd["severity"]
                findings.append(fd)
        metrics.update(combat["stats"])
        applicable.append("combat_suggestions")
    else:
        skipped.append(
            dict(
                check="combat_suggestions",
                reason=("Needs combat intent or Hit markers" if measurable else
                        "Needs two arms and two legs with measured tips"),
            )
        )
    fails = sum(f["severity"] == "fail" for f in findings)
    warns = sum(f["severity"] == "warn" for f in findings)
    polish = next((d for d in bake.diagnostics if d.get("kind") == "polish"), None)
    if polish:
        metrics["polish"] = {k: v for k, v in polish.items() if k not in ("id", "kind", "status", "source", "max_error")}
    return dict(
        engine=bake.engine,
        mechanical_status="failed" if fails else "warning" if warns else "passed",
        visual_review={"status": "not_reviewed"},
        runtime_review={"status": "not_reviewed"},
        quality_score=None,
        shippable=False,
        deprecated_fields=["quality_score", "shippable"],
        fails=fails,
        warns=warns,
        infos=sum(f["severity"] == "info" for f in findings),
        findings=findings,
        applicable_checks=applicable,
        skipped_checks=skipped,
        constraint_metrics=[d for d in bake.diagnostics if d.get("kind") != "polish"],
        available_fixes=sorted({f["fix"]["id"] for f in findings if f.get("fix")}),
        stats={**metrics, "frames": F, "seconds": (F - 1) / bake.fps, "hits": len(prog.hits)},
    )
