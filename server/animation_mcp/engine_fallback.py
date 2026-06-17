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


class FallbackEngine:
    name = "fallback"

    def __init__(self) -> None:
        self.rig: Optional[RigProfile] = None
        self.fps = 60
        self.program: Optional[Program] = None
        self._bake: Optional[BakeResult] = None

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
        return {"engine": self.name, "frames": program.frames,
                "fk_keys": len(program.fk_keys), "ik_tasks": len(program.ik_tasks),
                "locks": len(program.locks)}

    def close(self) -> None:
        pass

    def export_fbx(self, path: str) -> Optional[str]:
        return None  # not supported without Blender

    # ----------------------------------------------------------------- bake
    def bake(self) -> BakeResult:
        if self._bake is not None:
            return self._bake
        assert self.rig is not None and self.program is not None
        rig, prog = self.rig, self.program
        F = prog.frames
        joints = rig.order

        rot_keys: dict[str, list] = {j: [] for j in joints}
        pos_keys: list = []
        for k in prog.fk_keys:
            if k.quat is not None:
                rot_keys[k.joint].append((k.frame, tuple(k.quat), k.ease, k.overshoot))
            if k.pos is not None:
                pos_keys.append((k.frame, tuple(k.pos), k.ease, k.overshoot))
        for j in joints:
            rot_keys[j].sort(key=lambda x: x[0])
        pos_keys.sort(key=lambda x: x[0])

        def eval_rot(keys: list, f: int) -> K.Quat:
            if not keys:
                return K.IDENTITY
            if f <= keys[0][0]:
                return keys[0][1]
            if f >= keys[-1][0]:
                return keys[-1][1]
            for i in range(1, len(keys)):
                if keys[i][0] >= f:
                    f0, q0, _, _ = keys[i - 1]
                    f1, q1, ease, osh = keys[i]
                    t = (f - f0) / max(1, f1 - f0)
                    v = E.get(ease, osh)(t)
                    rel = K.qmul(K.qconj(q0), q1)
                    return K.qnorm(K.qmul(q0, K.q_scale(rel, v)))
            return keys[-1][1]

        def eval_pos(f: int) -> K.Vec3:
            if not pos_keys:
                return (0.0, 0.0, 0.0)
            if f <= pos_keys[0][0]:
                return pos_keys[0][1]
            if f >= pos_keys[-1][0]:
                return pos_keys[-1][1]
            for i in range(1, len(pos_keys)):
                if pos_keys[i][0] >= f:
                    f0, p0, _, _ = pos_keys[i - 1]
                    f1, p1, ease, osh = pos_keys[i]
                    t = (f - f0) / max(1, f1 - f0)
                    v = E.get(ease, osh)(t)
                    return (p0[0] + (p1[0] - p0[0]) * v, p0[1] + (p1[1] - p0[1]) * v,
                            p0[2] + (p1[2] - p0[2]) * v)
            return pos_keys[-1][1]

        # --- FK pass
        locals_f: list[dict[str, K.Quat]] = []
        root_off: list[K.Vec3] = []
        for f in range(F):
            locals_f.append({j: eval_rot(rot_keys[j], f) for j in joints})
            root_off.append(eval_pos(f))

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
                world_pos[f][j] = K.vadd(world_pos[f][par],
                                         K.qrot(world_rot[f][par], K.vsub(rig.pivot(j), rig.pivot(par))))

        for f in range(F):
            for j in rig.order:
                fk_joint(f, j)

        def recompute_subtree(f: int, root_j: str) -> None:
            stack = [root_j]
            while stack:
                j = stack.pop(0)
                fk_joint(f, j)
                stack.extend(rig.children.get(j, []))

        # --- IK tasks
        for task in prog.ik_tasks:
            chain = rig.chains[task.chain]
            upper, lower = chain["joints"]
            effector = chain["effector"]
            l1, l2 = chain["lengths"]
            pole_local = tuple(chain["pole"])
            par = rig.parent(upper)

            start_pos = world_pos[min(task.start, F - 1)][effector]
            # IK holds the target through any same-pose hold keys after task.end,
            # then blends back to FK only while the next pose actually approaches
            eff_end = F - 1
            blend_start = task.end
            kend = eval_rot(rot_keys[upper], task.end)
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
                keep_q = world_rot[f][effector] if task.keep_orientation else None
                tt = min(1.0, (f - task.start) / max(1, task.end - task.start))
                v = min(1.25, fn(tt)) if f <= task.end else 1.0
                target = K.arc_point(start_pos, task.target, task.shape, task.bow, v)
                root_p = world_pos[f][upper]
                parent_rot = world_rot[f][par] if par else K.IDENTITY
                pole_w = K.qrot(parent_rot, pole_local)
                bend_hint = K.qrot(parent_rot, (1.0, 0.0, 0.0))
                q_up_w, q_lo_w, _ = K.two_bone_ik(root_p, target, l1, l2, pole_w,
                                                  rest_dir=tuple(chain.get("rest_dir", (0, -1, 0))),
                                                  bend_hint_world=bend_hint,
                                                  hinge_sign=float(chain.get("hinge", 0)))
                ik_up = K.qnorm(K.qmul(K.qconj(parent_rot), q_up_w))
                ik_lo = K.qnorm(K.qmul(K.qconj(q_up_w), q_lo_w))
                if f > blend_start and eff_end > blend_start:
                    w = 1.0 - (f - blend_start) / (eff_end - blend_start)
                    ik_up = K.qslerp(locals_f[f][upper], ik_up, w)
                    ik_lo = K.qslerp(locals_f[f][lower], ik_lo, w)
                locals_f[f][upper] = ik_up
                locals_f[f][lower] = ik_lo
                recompute_subtree(f, upper)
                if keep_q is not None and eff_par is not None:
                    # hold the effector's pre-IK (FK) world orientation: counter-
                    # rotate its local so the IK'd chain doesn't swing the hand/foot
                    locals_f[f][effector] = K.qnorm(K.qmul(K.qconj(world_rot[f][eff_par]), keep_q))
                    recompute_subtree(f, effector)

        # --- foot locks
        for lock in prog.locks:
            chain = rig.chains[lock.chain]
            upper, lower = chain["joints"]
            foot = chain["effector"]
            l1, l2 = chain["lengths"]
            pole_local = tuple(chain["pole"])
            par = rig.parent(upper)
            f0 = min(lock.start, F - 1)
            anchor_pos = world_pos[f0][foot]
            fwd = K.qrot(world_rot[f0][foot], (0.0, 0.0, -1.0))
            yaw = math.atan2(-fwd[0], -fwd[2])
            q_flat = K.q_axis_angle((0, 1, 0), yaw)
            max_r = (l1 + l2) * 0.999
            for f in range(lock.start, min(lock.end, F - 1) + 1):
                root_p = world_pos[f][upper]
                parent_rot = world_rot[f][par] if par else K.IDENTITY
                pole_w = K.qrot(parent_rot, pole_local)
                # if the hip rises out of reach, keep XZ planted and lift the
                # heel vertically (no sideways skate from reach clamping)
                target = anchor_pos
                if K.vdist(root_p, anchor_pos) > max_r:
                    dxz = math.hypot(anchor_pos[0] - root_p[0], anchor_pos[2] - root_p[2])
                    if dxz < max_r * 0.98:
                        target = (anchor_pos[0],
                                  root_p[1] - math.sqrt(max_r * max_r - dxz * dxz),
                                  anchor_pos[2])
                bend_hint = K.qrot(parent_rot, (1.0, 0.0, 0.0))
                q_up_w, q_lo_w, _ = K.two_bone_ik(root_p, target, l1, l2, pole_w,
                                                  bend_hint_world=bend_hint,
                                                  hinge_sign=float(chain.get("hinge", 0)))
                locals_f[f][upper] = K.qnorm(K.qmul(K.qconj(parent_rot), q_up_w))
                locals_f[f][lower] = K.qnorm(K.qmul(K.qconj(q_up_w), q_lo_w))
                locals_f[f][foot] = K.qnorm(K.qmul(K.qconj(q_lo_w), q_flat))
                recompute_subtree(f, upper)

        # --- effector tips (for critique reach/speed metrics)
        tips: dict[str, str] = {"LeftHand": "LeftHandTip", "RightHand": "RightHandTip",
                                "LeftFoot": "LeftFootTip", "RightFoot": "RightFootTip",
                                "Head": "HeadTip"}
        tip_pos: dict[str, list[K.Vec3]] = {v: [] for v in tips.values()}
        for f in range(F):
            for j, tname in tips.items():
                lt = rig.leaf_tail(j) or (0.0, -0.4, 0.0)
                tip_pos[tname].append(K.vadd(world_pos[f][j], K.qrot(world_rot[f][j], lt)))

        wp: dict[str, list[K.Vec3]] = {j: [world_pos[f][j] for f in range(F)] for j in joints}
        wp.update(tip_pos)
        self._bake = BakeResult(
            fps=self.fps, frames=F, joints=list(joints),
            local_quats={j: [locals_f[f][j] for f in range(F)] for j in joints},
            root_pos=root_off, world_pos=wp, engine=self.name)
        return self._bake

    # -------------------------------------------------------------- preview
    def preview(self, out_dir: str, mode: str = "contact_sheet",
                every_n: int = 0, size: int = 220) -> dict[str, Any]:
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

        BONES = [("LowerTorso", "UpperTorso"), ("UpperTorso", "Head"), ("Head", "HeadTip"),
                 ("UpperTorso", "LeftUpperArm"), ("LeftUpperArm", "LeftLowerArm"),
                 ("LeftLowerArm", "LeftHand"), ("LeftHand", "LeftHandTip"),
                 ("UpperTorso", "RightUpperArm"), ("RightUpperArm", "RightLowerArm"),
                 ("RightLowerArm", "RightHand"), ("RightHand", "RightHandTip"),
                 ("LowerTorso", "LeftUpperLeg"), ("LeftUpperLeg", "LeftLowerLeg"),
                 ("LeftLowerLeg", "LeftFoot"), ("LeftFoot", "LeftFootTip"),
                 ("LowerTorso", "RightUpperLeg"), ("RightUpperLeg", "RightLowerLeg"),
                 ("RightLowerLeg", "RightFoot"), ("RightFoot", "RightFootTip")]

        def color_for(a: str) -> tuple[int, int, int]:
            if "Right" in a:
                return (255, 120, 90)
            if "Left" in a:
                return (90, 170, 255)
            return (235, 235, 235)

        def draw_panel(draw: "ImageDraw.ImageDraw", ox: int, oy: int, w: int, h: int, f: int) -> None:
            s = h / 7.5
            half = w // 2
            ground_y = oy + h - int(0.8 * s)

            def front(p: K.Vec3) -> tuple[float, float]:
                return ox + half // 2 + p[0] * s, ground_y - p[1] * s

            def side(p: K.Vec3) -> tuple[float, float]:
                return ox + half + half // 2 + (-p[2]) * s, ground_y - p[1] * s

            draw.line([(ox, ground_y), (ox + w, ground_y)], fill=(70, 70, 80), width=1)
            draw.line([(ox + half, oy), (ox + half, oy + h)], fill=(45, 45, 55), width=1)
            for proj in (front, side):
                for a, b in BONES:
                    pa = bake.world_pos[a][f]
                    pb = bake.world_pos[b][f]
                    draw.line([proj(pa), proj(pb)], fill=color_for(b), width=3)
                hp = proj(bake.world_pos["Head"][f])
                draw.ellipse([hp[0] - 5, hp[1] - 5, hp[0] + 5, hp[1] + 5], outline=(235, 235, 235), width=2)
            label = f"f{f}  t={f/bake.fps:.2f}s"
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
            d.text((6, rows * ph - 14),
                   f"{prog.name}  {F}f @ {bake.fps}fps  engine={self.name}  front | side",
                   fill=(120, 120, 135))
            sheet = os.path.join(out_dir, f"{prog.name}_sheet.png")
            img.save(sheet)
            files["contact_sheet"] = sheet
        if mode in ("gif", "both"):
            pw, ph = 480, 300
            imgs = []
            for f in range(0, F, max(1, every_n or 1)):
                im = Image.new("RGB", (pw, ph), (24, 24, 30))
                d = ImageDraw.Draw(im)
                draw_panel(d, 0, 0, pw, ph, f)
                imgs.append(im)
            gif = os.path.join(out_dir, f"{prog.name}.gif")
            imgs[0].save(gif, save_all=True, append_images=imgs[1:],
                         duration=int(1000 / bake.fps * max(1, every_n or 1)), loop=0)
            files["gif"] = gif
        return files
