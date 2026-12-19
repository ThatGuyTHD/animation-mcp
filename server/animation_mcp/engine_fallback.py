"""Pure-python solver engine: FK curve evaluation with extrapolating quaternion
easing (overshoot), analytic two-bone IK with arc target paths, foot locking,
and a stick-figure preview renderer (contact sheet PNG + animated GIF via PIL).

This is the always-available engine; Blender upgrades fidelity but the motion
math here is the reference implementation.
"""

from __future__ import annotations

import math
import os
from typing import Any, Optional

from . import easing as E
from . import kinematics as K
from .library import RigProfile
from .schemas import BakeResult, Program
from .curves import Curve


class FallbackEngine:
    name = "fallback"

    def __init__(self) -> None:
        self.rig: Optional[RigProfile] = None
        self.fps = 60
        self.program: Optional[Program] = None
        self._bake: Optional[BakeResult] = None
        self.polish_offsets: dict[str, list] = {}

    # ------------------------------------------------------------- protocol
    def new_scene(self, rig_profile: dict[str, Any], fps: int) -> None:
        self.rig = RigProfile.load(rig_profile)
        self.fps = fps
        self.program = None
        self._bake = None

    def solve(self, program: Program) -> dict[str, Any]:
        assert self.rig is not None, "call new_scene first"
        self.program = program
        self._bake = None
        return {
            "engine": self.name,
            "frames": program.frames,
            "fk_keys": len(program.fk_keys),
            "ik_tasks": len(program.ik_tasks),
            "locks": len(program.locks),
        }

    def close(self) -> None:
        pass

    def export_fbx(self, path: str) -> Optional[str]:
        return None  # not supported without Blender

    def _retimed_polish(self, rotations, position, layers, locals_f) -> dict:
        """Polish with offset_keeps "pose" retimes: the springs run on the motion as it was before the
        retimes, a retimed channel carries its follow-through along its own time map, and every other joint
        keeps exactly the follow-through it had, so the offset changes that channel and nothing else."""
        from .compiler import _warp
        from .polish import apply_polish

        rig, prog = self.rig, self.program
        F, joints = prog.frames, rig.order
        original, maps = {}, {}
        for name, rec in prog.polish_warps.items():
            rows = [(r[0], tuple(r[1]), r[2], r[3]) + ((tuple(r[4]),) if len(r) > 4 else ()) for r in rec["keys"]]
            original[name] = Curve(rows, rotation=name != "root_position", loop=prog.loop)
            maps[name] = [_warp([tuple(a) for a in anchors]) for anchors in rec["maps"]]
        base, base_root = [], []
        for f in range(F):
            base.append({j: (original[j] if j in original else rotations[j]).sample(f) for j in joints})
            base_root.append((original["root_position"] if "root_position" in original else position).sample(f))
        if prog.routes:
            from .limb_paths import apply_routes
            apply_routes(prog.routes, base)
        for f in range(F):
            for layer in layers:
                base_root[f] = layer.apply(f, base[f], base_root[f])
        roots = None
        if prog.context:
            from .scene_context import world_roots
            roots = world_roots(prog.context, rig, base, base_root)
        before = [dict(pose) for pose in base]
        report = apply_polish(rig, prog, base, base_root, world_root=roots)

        def retimed(j, f):
            x = float(f)
            for w in reversed(maps.get(j, ())):  # the last retime was sampled through the earlier ones
                x = w(x)
            return min(max(x, 0.0), F - 1.0)

        for j in joints:
            deltas = [K.qnorm(K.qmul(K.qconj(before[f][j]), base[f][j])) for f in range(F)]
            if not any(K.q_angle_deg(d, K.IDENTITY) > 1e-6 for d in deltas):
                continue
            if j in maps:
                out = []
                for f in range(F):
                    x = retimed(j, f)
                    i = min(int(x), F - 1)
                    out.append(K.qnorm(K.qslerp(deltas[i], deltas[min(i + 1, F - 1)], x - i)))
                deltas = out
            self.polish_offsets[j] = deltas
            for f in range(F):
                locals_f[f][j] = K.qnorm(K.qmul(locals_f[f][j], deltas[f]))
        report["retimed_channels"] = sorted(j for j in maps if j != "root_position")
        return report

    # ----------------------------------------------------------------- bake
    def bake(self) -> BakeResult:
        if self._bake is not None:
            return self._bake
        assert self.rig is not None and self.program is not None
        rig, prog = self.rig, self.program
        if prog.sheet:
            from .stage.bridge import bake as perform

            self._bake = perform(rig, prog)
            return self._bake
        F = prog.frames
        joints = rig.order

        rot_keys: dict[str, list] = {j: [] for j in joints}
        pos_keys: list = []
        for k in prog.fk_keys:
            if k.quat is not None:
                rot_keys[k.joint].append((k.frame, tuple(k.quat), k.ease, k.overshoot)
                                         + ((tuple(k.tangent),) if k.tangent is not None else ()))
            if k.pos is not None:
                pos_keys.append((k.frame, tuple(k.pos), k.ease, k.overshoot))
        for j in joints:
            rot_keys[j].sort(key=lambda x: x[0])
        pos_keys.sort(key=lambda x: x[0])
        rotations = {j: Curve(rot_keys[j], rotation=True, loop=prog.loop) for j in joints}
        position = Curve(pos_keys, loop=prog.loop)

        # Keep authored offsets separate from the base FK channels. IK uses
        # those original keys to identify holds and release timing, so merely
        # adding a zero layer must not densify/shorten an existing IK release.
        from .layer_blending import LayerSampler
        layers = [LayerSampler(layer, rig) for layer in prog.pose_layers]

        # --- FK pass
        locals_f: list[dict[str, K.Quat]] = []
        root_off: list[K.Vec3] = []
        for f in range(F):
            locals_f.append({j: rotations[j].sample(f) for j in joints})
            root_off.append(position.sample(f))
        if prog.routes:  # hands and feet travel their chosen paths between keys
            from .limb_paths import apply_routes
            apply_routes(prog.routes, locals_f)
        for f in range(F):
            for layer in layers:
                root_off[f] = layer.apply(f, locals_f[f], root_off[f])

        # With a scene context, the game's HumanoidRootPart per frame (pins re-derived from
        # this pose). Polish feels it and world plants stand on its floor; neither moves it.
        roots = None
        if prog.context:
            from .scene_context import world_roots
            roots = world_roots(prog.context, rig, locals_f, root_off)

        # Secondary motion reacts to the finished primary performance; contacts
        # below still pin feet and grips on top of it.
        polish_report = {}
        self.polish_offsets = {}
        if prog.polish and prog.polish_warps:
            polish_report = self._retimed_polish(rotations, position, layers, locals_f)
        elif prog.polish:
            from .polish import apply_polish
            before = [dict(pose) for pose in locals_f]
            polish_report = apply_polish(rig, prog, locals_f, root_off, world_root=roots)
            # What polish added per joint per frame (local, applied after the keys): set_polish(pin=true)
            # freezes these as a layer so later timing edits do not re-run the springs elsewhere.
            for j in joints:
                deltas = [K.qnorm(K.qmul(K.qconj(before[f][j]), locals_f[f][j])) for f in range(F)]
                if any(K.q_angle_deg(d, K.IDENTITY) > 1e-6 for d in deltas):
                    self.polish_offsets[j] = deltas
        plant_reports = []
        if prog.world_plants:
            from .world_feet import plant_world_feet
            plant_reports = plant_world_feet(rig, prog, locals_f, root_off, roots)

        world_rot: list[dict[str, K.Quat]] = [dict() for _ in range(F)]
        world_pos: list[dict[str, K.Vec3]] = [dict() for _ in range(F)]

        def fk_joint(f: int, j: str) -> None:
            par = rig.parent(j)
            lq = locals_f[f][j]
            if par is None:
                world_rot[f][j] = lq
                world_pos[f][j] = K.vadd(rig.pivot(j), root_off[f])
            else:
                world_rot[f][j] = K.qnorm(K.qmul(world_rot[f][par], lq))
                world_pos[f][j] = K.vadd(
                    world_pos[f][par],
                    K.qrot(world_rot[f][par], K.vsub(rig.pivot(j), rig.pivot(par))),
                )

        for f in range(F):
            for j in rig.order:
                fk_joint(f, j)

        def recompute_subtree(f: int, root_j: str) -> None:
            stack = [root_j]
            while stack:
                j = stack.pop(0)
                fk_joint(f, j)
                stack.extend(rig.children.get(j, []))

        diagnostics = []
        if polish_report:
            # Not a contact: kept out of constraint residual checks by its kind.
            diagnostics.append(dict(id="polish", kind="polish", status="applied", source="polish",
                                    max_error=0.0, **polish_report))
        diagnostics.extend(plant_reports)

        def rigid_point(f, chain):
            j = chain["joints"][0]
            return K.vadd(world_pos[f][j], K.qrot(world_rot[f][j], chain["effector_offset"]))

        def aim_rigid(f, chain, target, weight=1.):
            j = chain["joints"][0]
            par = rig.parent(j)
            parent_q = world_rot[f][par] if par else K.IDENTITY
            current_q = world_rot[f][j]
            direction = K.vsub(target, world_pos[f][j])
            swing = K.q_from_to(K.qrot(current_q, chain["effector_offset"]), direction)
            desired = K.qmul(K.qconj(parent_q), K.qmul(swing, current_q))
            locals_f[f][j] = K.qslerp(locals_f[f][j], desired, weight)
            recompute_subtree(f, j)

        def rigid_report(identifier, kind, errors):
            failed = [f for f, e in errors if e > .02]
            diagnostics.append(dict(id=identifier, kind=kind, status="failed" if failed else "passed",
                                    max_error=max((e for _, e in errors), default=0),
                                    max_orientation_error_deg=0, failed_frames=failed[:24],
                                    failed_frames_count=len(failed), unreachable_frames=failed[:24],
                                    unreachable_frames_count=len(failed), tolerance=.02))

        # --- IK tasks. Run again on frames where the foot locks below move the
        # body, so a reaching hand still lands on its target.
        ik_errors: dict[int, dict[int, float]] = {}
        # Local rotations each task blends from, captured the first time it touches a
        # frame, so a re-run after the plants move the body blends the same way.
        ik_base: dict[tuple[int, int, str], K.Quat] = {}

        def solve_ik(only=None):
            for index, task in enumerate(prog.ik_tasks):
                chain = rig.chains[task.chain]
                if len(chain["joints"]) == 1:
                    start = rigid_point(task.start, chain)
                    upper = chain["joints"][0]
                    future = [k[0] for k in rot_keys[upper] if k[0] > task.end and
                              K.q_angle_deg(k[1], rotations[upper].sample(task.end)) > 3]
                    end = min(future, default=F - 1)
                    errors = ik_errors.setdefault(index, {})
                    for f in range(task.start, min(end, F - 1) + 1):
                        if only is not None and f not in only:
                            continue
                        u = min(1., (f - task.start) / max(1, task.end - task.start))
                        target = K.arc_point(start, task.target, task.shape, task.bow, E.get(task.ease, task.overshoot)(u))
                        weight = 1. if f <= task.end else 1. - (f - task.end) / max(1, end - task.end)
                        if not task.keep_orientation:
                            locals_f[f][upper] = ik_base.setdefault((index, f, upper), locals_f[f][upper])
                            aim_rigid(f, chain, target, weight)
                        if f <= task.end:
                            errors[f] = K.vdist(rigid_point(f, chain), target)
                    continue
                upper, lower = chain["joints"]
                effector = chain["effector"]
                l1, l2 = chain["lengths"]
                pole_local = tuple(chain["pole"])
                par = rig.parent(upper)
                rest1 = K.vnorm(K.vsub(rig.pivot(lower), rig.pivot(upper)))
                rest2 = K.vnorm(K.vsub(rig.pivot(effector), rig.pivot(lower)))

                start_pos = world_pos[min(task.start, F - 1)][effector]
                # IK holds the target through any same-pose hold keys after task.end,
                # then blends back to FK only while the next pose actually approaches
                eff_end = F - 1
                blend_start = task.end
                kend = rotations[upper].sample(task.end)
                for kf, q, _, _ in rot_keys[upper]:
                    if kf <= task.end:
                        continue
                    if K.q_angle_deg(q, kend) > 3.0:
                        eff_end = kf
                        break
                    blend_start = kf  # hold key, same pose: keep full IK
                fn = E.get(task.ease, task.overshoot)
                eff_par = rig.parent(effector)
                for f in range(task.start, min(eff_end, F - 1) + 1):
                    if only is not None and f not in only:
                        continue
                    keep_q = world_rot[f][effector] if task.keep_orientation else None
                    tt = min(1.0, (f - task.start) / max(1, task.end - task.start))
                    v = min(1.25, fn(tt)) if f <= task.end else 1.0
                    target = K.arc_point(start_pos, task.target, task.shape, task.bow, v)
                    root_p = world_pos[f][upper]
                    parent_rot = world_rot[f][par] if par else K.IDENTITY
                    pole_w = K.qrot(parent_rot, pole_local)
                    bend_hint = K.qrot(parent_rot, (1.0, 0.0, 0.0))
                    q_up_w, q_lo_w, _ = K.two_bone_ik(
                        root_p,
                        target,
                        l1,
                        l2,
                        pole_w,
                        rest_dir=rest1,
                        bend_hint_world=bend_hint,
                        hinge_sign=float(chain.get("hinge", 0)),
                    )
                    q_lo_w = K.qmul(q_lo_w, K.q_from_to(rest2, rest1))
                    ik_up = K.qnorm(K.qmul(K.qconj(parent_rot), q_up_w))
                    ik_lo = K.qnorm(K.qmul(K.qconj(q_up_w), q_lo_w))
                    if f > blend_start and eff_end > blend_start:
                        w = 1.0 - (f - blend_start) / (eff_end - blend_start)
                        ik_up = K.qslerp(ik_base.setdefault((index, f, upper), locals_f[f][upper]), ik_up, w)
                        ik_lo = K.qslerp(ik_base.setdefault((index, f, lower), locals_f[f][lower]), ik_lo, w)
                    locals_f[f][upper] = ik_up
                    locals_f[f][lower] = ik_lo
                    recompute_subtree(f, upper)
                    if keep_q is not None and eff_par is not None:
                        # hold the effector's pre-IK (FK) world orientation: counter-
                        # rotate its local so the IK'd chain doesn't swing the hand/foot
                        locals_f[f][effector] = K.qnorm(K.qmul(K.qconj(world_rot[f][eff_par]), keep_q))
                        recompute_subtree(f, effector)

        solve_ik()

        # Foot locks and other contacts share the same projection and residual
        # checks. Capture every anchor before any lock edits the performance.
        foot_contacts, root_shifts, compensation_skipped = [], [], []
        original_root = list(root_off)
        original_world_pos,original_world_rot=world_pos,world_rot
        if prog.locks:
            from .foot_contacts import resolve_locks, adjust_root_height, adjust_rigid_root, compensate_articulated_feet
            foot_contacts = resolve_locks(rig, prog, world_pos, world_rot)
            root_shifts = adjust_root_height(rig, prog, foot_contacts, world_pos, world_rot, root_off)
            adjust_rigid_root(rig,prog,foot_contacts,world_pos,root_off,world_rot)
            compensation_skipped = compensate_articulated_feet(rig, root_shifts, world_pos, world_rot, locals_f, root_off)
            moved = {f for f in range(F) if K.vdist(root_off[f], original_root[f]) > 1e-9}
            if moved and prog.ik_tasks:
                for f in moved:
                    recompute_subtree(f, rig.root_joint)
                solve_ik(moved)
        for index, task in enumerate(prog.ik_tasks):
            if index in ik_errors:
                rigid_report("ik_" + task.chain, "rigid_ik", sorted(ik_errors[index].items()))

        if prog.constraints or foot_contacts:
            import copy
            from .constraints import solve_contacts
            contact_program = copy.copy(prog)
            contact_program.constraints = [*foot_contacts, *prog.constraints]
            support_root = list(root_off)
            world_pos, world_rot, contact_diagnostics = solve_contacts(rig, contact_program, locals_f, root_off)
            from .rigid_swing import fit_swing_paths
            diagnostics.extend(fit_swing_paths(rig,prog,foot_contacts,locals_f,root_off,
                original_world_pos,original_world_rot,world_pos,world_rot))
            by_id = {c['id']: c for c in foot_contacts}
            for report in contact_diagnostics:
                c = by_id.get(report['id'])
                if c:
                    report['source'] = 'foot_lock'
                    report['resolved_contact'] = c
                    report['max_root_adjustment'] = max(K.vdist(root_off[f],original_root[f]) for f in range(c['start'], c['end']+1))
                    report['max_support_root_adjustment'] = max(K.vdist(support_root[f],original_root[f]) for f in range(c['start'], c['end']+1))
                    report['max_body_root_adjustment'] = max(K.vdist(root_off[f],support_root[f]) for f in range(c['start'], c['end']+1))
                    from .foot_contacts import correction_motion
                    report['support_root_motion'] = correction_motion(original_root,support_root,prog.fps,c['start'],c['end'],prog.loop)
                    report['root_correction_motion'] = correction_motion(original_root,root_off,prog.fps,c['start'],c['end'],prog.loop)
                    report['root_adjustment_scope'] = 'Total XYZ correction; support and body contributions are also reported separately with their own authored limits'
                    report['max_horizontal_root_adjustment'] = max(math.hypot(root_off[f][0]-original_root[f][0],root_off[f][2]-original_root[f][2]) for f in range(c['start'],c['end']+1))
                    report['swing_compensation_skipped_count'] = len(compensation_skipped)
                    report['swing_compensation_skipped'] = compensation_skipped[:24]
                    # Free-leg fitting can change a contact's fade poses. Full
                    # plants are fixed; transition diagnostics must use final FK.
                    if any(x['root_adjustment']=='pose' for x in foot_contacts):
                        from .constraints import contact_fade
                        eff=rig.chains[c['chain']]['effector']
                        for f in range(c['start'],c['end']+1):
                            report['max_pose_adjustment_deg']=max(report.get('max_pose_adjustment_deg',0.),
                                K.q_angle_deg(world_rot[f][eff],original_world_rot[f][eff]))
                            if contact_fade(c,f,prog.fps)<1-1e-8:
                                point=K.vadd(world_pos[f][eff],K.qrot(world_rot[f][eff],c['effector_offset']))
                                report['max_transition_target_distance']=max(report['max_transition_target_distance'],K.vdist(point,c['offset']))
            diagnostics.extend(contact_diagnostics)

        # --- stepped spans: held drawings on the finished pose (springs, contacts and all), so
        # nothing moves inside a drawing (channels.py)
        if prog.stepped:
            from .channels import apply_steps
            apply_steps(rig, prog.stepped, locals_f, root_off)
            for span in prog.stepped:
                for f in range(span["start"], min(span["end"], F)):
                    for j in rig.order:
                        fk_joint(f, j)

        # --- effector tips (for critique reach/speed metrics)
        landmarks = rig.landmarks()
        tip_pos: dict[str, list[K.Vec3]] = {v: [] for v in landmarks}
        for f in range(F):
            for tname, point in landmarks.items():
                j, lt = point["joint"], point["offset"]
                tip_pos[tname].append(K.vadd(world_pos[f][j], K.qrot(world_rot[f][j], lt)))

        wp: dict[str, list[K.Vec3]] = {j: [world_pos[f][j] for f in range(F)] for j in joints}
        wp.update(tip_pos)
        self._bake = BakeResult(
            fps=self.fps,
            frames=F,
            joints=list(joints),
            local_quats={j: [locals_f[f][j] for f in range(F)] for j in joints},
            root_pos=root_off,
            world_pos=wp,
            engine=self.name,
            diagnostics=diagnostics,
        )
        return self._bake

    # -------------------------------------------------------------- preview
    def preview(
        self, out_dir: str, mode: str = "contact_sheet", every_n: int = 0, size: int = 220
    ) -> dict[str, Any]:
        bake = self.bake()
        prog = self.program
        assert prog is not None
        os.makedirs(out_dir, exist_ok=True)
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            return {"error": "Pillow not installed; preview unavailable on fallback engine"}

        F = bake.frames
        step = every_n or max(1, F // 12)
        frames_to_draw = list(range(0, F, step))
        if (F - 1) not in frames_to_draw:
            frames_to_draw.append(F - 1)

        marker_at: dict[int, list[str]] = {}
        for m in prog.markers:
            marker_at.setdefault(m.frame, []).append(m.name + (f":{m.value}" if m.value else ""))

        def color_for(a: str) -> tuple[int, int, int]:
            if "Right" in a:
                return (255, 120, 90)
            if "Left" in a:
                return (90, 170, 255)
            return (235, 235, 235)

        BONES = [(self.rig.parent(j), j) for j in self.rig.order if self.rig.parent(j)]
        BONES += [(j, j + "Tip") for j in self.rig.order if j + "Tip" in bake.world_pos]
        points = [p for positions in bake.world_pos.values() for p in positions]
        lo = [min(p[i] for p in points) for i in range(3)]
        hi = [max(p[i] for p in points) for i in range(3)]
        floor = self.rig.raw.get('ground_y', 0.)
        lo[1], hi[1] = min(lo[1], floor), max(hi[1], floor)
        center = [(a + b) / 2 for a, b in zip(lo, hi)]

        def draw_panel(
            draw: "ImageDraw.ImageDraw", ox: int, oy: int, w: int, h: int, f: int
        ) -> None:
            s = (
                min(
                    (h - 50) / max(0.1, hi[1] - lo[1]),
                    (w / 2 - 30) / max(0.1, hi[0] - lo[0], hi[2] - lo[2]),
                )
                * 0.9
            )
            half = w // 2
            ground_y = oy + h / 2 - (floor - center[1]) * s

            def front(p: K.Vec3) -> tuple[float, float]:
                return ox + half // 2 + (p[0] - center[0]) * s, oy + h / 2 - (p[1] - center[1]) * s

            def side(p: K.Vec3) -> tuple[float, float]:
                return ox + half + half // 2 + (-p[2] + center[2]) * s, oy + h / 2 - (
                    p[1] - center[1]
                ) * s

            draw.line([(ox, ground_y), (ox + w, ground_y)], fill=(70, 70, 80), width=1)
            draw.line([(ox + half, oy), (ox + half, oy + h)], fill=(45, 45, 55), width=1)
            for proj in (front, side):
                for a, b in BONES:
                    pa = bake.world_pos[a][f]
                    pb = bake.world_pos[b][f]
                    draw.line([proj(pa), proj(pb)], fill=color_for(b), width=3)
                hp = proj(bake.world_pos.get("Head", bake.world_pos[self.rig.root_joint])[f])
                draw.ellipse(
                    [hp[0] - 5, hp[1] - 5, hp[0] + 5, hp[1] + 5], outline=(235, 235, 235), width=2
                )
            label = f"f{f}  t={f / bake.fps:.2f}s"
            draw.text((ox + 5, oy + 3), label, fill=(160, 160, 175))
            mk = marker_at.get(f) or marker_at.get(f - 1) or marker_at.get(f + 1)
            if mk:
                draw.text((ox + 5, oy + 15), " ".join(mk)[:40], fill=(255, 220, 90))

        files: dict[str, Any] = {}
        if mode in ("contact_sheet", "both"):
            cols = 4
            rows = (len(frames_to_draw) + cols - 1) // cols
            pw, ph = size * 2, int(size * 1.25)
            img = Image.new("RGB", (cols * pw, rows * ph), (24, 24, 30))
            d = ImageDraw.Draw(img)
            for i, f in enumerate(frames_to_draw):
                ox, oy = (i % cols) * pw, (i // cols) * ph
                d.rectangle([ox, oy, ox + pw - 1, oy + ph - 1], outline=(50, 50, 62))
                draw_panel(d, ox, oy, pw, ph, f)
            d.text(
                (6, rows * ph - 14),
                f"{prog.name}  {F}f @ {bake.fps}fps  engine={self.name}  front | side",
                fill=(120, 120, 135),
            )
            sheet = os.path.join(out_dir, f"{prog.name}_sheet.png")
            img.save(sheet)
            files["contact_sheet"] = sheet
        if mode in ("gif", "both"):
            from .preview_timing import gif_schedule
            import json

            timing = gif_schedule(F, bake.fps, every_n, prog.loop)
            pw, ph = 480, 300
            imgs = []
            for f in timing['sample_frames']:
                im = Image.new("RGB", (pw, ph), (24, 24, 30))
                d = ImageDraw.Draw(im)
                draw_panel(d, 0, 0, pw, ph, f)
                imgs.append(im)
            gif = os.path.join(out_dir, f"{prog.name}.gif")
            imgs[0].save(
                gif,
                save_all=True,
                append_images=imgs[1:],
                duration=timing['durations_ms'],
                **({'loop': 0} if prog.loop else {}),
            )
            files["gif"] = gif
            timing_file = gif + '.timing.json'
            with open(timing_file, 'w', encoding='utf-8') as stream:
                json.dump(timing, stream, indent=2, allow_nan=False)
            files['gif_timing'] = timing_file
        return files
