"""Asset library: rig profiles, poses, fragments, styles, timing profiles,
motion grammar, references, bad examples. Also pose composition (base pose +
weighted fragments + exaggeration + joint-limit clamping) and L/R mirroring.

All composition happens in euler space (predictable, author-friendly) and is
converted to quaternions once at the end.
"""
from __future__ import annotations

import copy
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from . import kinematics as K

ASSETS_ENV = "ANIMMCP_ASSETS"


def default_assets_dir() -> str:
    if os.environ.get(ASSETS_ENV):
        return os.environ[ASSETS_ENV]
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(here, "..", "..", "assets"))


# ------------------------------------------------------------------ rig
@dataclass
class RigProfile:
    name: str
    raw: dict[str, Any]
    joints: dict[str, dict[str, Any]] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)        # topological
    children: dict[str, list[str]] = field(default_factory=dict)

    @staticmethod
    def load(raw: dict[str, Any]) -> "RigProfile":
        p = RigProfile(name=raw["name"], raw=raw, joints=raw["joints"])
        kids: dict[str, list[str]] = {j: [] for j in p.joints}
        roots = []
        for j, info in p.joints.items():
            par = info.get("parent")
            if par is None:
                roots.append(j)
            else:
                kids[par].append(j)
        order: list[str] = []
        stack = list(roots)
        while stack:
            j = stack.pop(0)
            order.append(j)
            stack = kids[j] + stack
        p.order = order
        p.children = kids
        return p

    def pivot(self, joint: str) -> K.Vec3:
        return tuple(self.joints[joint]["pivot"])  # type: ignore

    def parent(self, joint: str) -> Optional[str]:
        return self.joints[joint].get("parent")

    @property
    def root_joint(self) -> str:
        return self.raw["root_joint"]

    @property
    def chains(self) -> dict[str, Any]:
        return self.raw["chains"]

    @property
    def anchors(self) -> dict[str, list[float]]:
        return self.raw["anchors"]

    @property
    def limits(self) -> dict[str, Any]:
        return self.raw.get("limits_deg", {})

    def anchor(self, name: str) -> K.Vec3:
        if name not in self.anchors:
            raise KeyError(f"unknown anchor '{name}'. Available: {sorted(self.anchors)}")
        return tuple(self.anchors[name])  # type: ignore

    def chain_for_effector(self, effector: str) -> str:
        m = self.raw["effector_chain"]
        if effector not in m:
            raise KeyError(f"unknown effector '{effector}'. Available: {sorted(m)}")
        return m[effector]

    def leaf_tail(self, joint: str) -> Optional[K.Vec3]:
        lt = self.joints[joint].get("leaf_tail")
        return tuple(lt) if lt else None


# ---------------------------------------------------------------- mirroring
_LR = [("Left", "Right"), ("left", "right"), ("_l", "_r")]


def _swap_lr_name(name: str) -> str:
    if "Left" in name:
        return name.replace("Left", "Right")
    if "Right" in name:
        return name.replace("Right", "Left")
    return name


def mirror_pose_data(data: dict[str, Any]) -> dict[str, Any]:
    """Mirror a pose/fragment across the YZ plane: swap L/R joints,
    negate Y and Z euler components, negate root_offset X."""
    out = dict(data)
    joints = {}
    for j, e in data.get("joints", {}).items():
        joints[_swap_lr_name(j)] = [e[0], -e[1], -e[2]]
    out["joints"] = joints
    if "root_offset" in data:
        ro = data["root_offset"]
        out["root_offset"] = [-ro[0], ro[1], ro[2]]
    if "desc" in data:
        out["desc"] = "(mirrored) " + data["desc"]
    return out


def _mirror_key(name: str) -> Optional[str]:
    if name.endswith("_l"):
        return name[:-2] + "_r"
    if name.endswith("_r"):
        return name[:-2] + "_l"
    for a, b in (("_l_", "_r_"), ("_r_", "_l_")):
        if a in name:
            return name.replace(a, b, 1)
    return None


# ------------------------------------------------------------------ library
class Library:
    def __init__(self, assets_dir: Optional[str] = None):
        self.assets_dir = assets_dir or default_assets_dir()
        self.reload()

    # ---------- loading
    def _load_dir(self, sub: str, key: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        d = os.path.join(self.assets_dir, sub)
        if not os.path.isdir(d):
            return out
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                with open(os.path.join(d, fn), "r", encoding="utf-8") as f:
                    data = json.load(f)
                out.update(data.get(key, {}))
        return out

    def _load_list_dir(self, sub: str, key: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        d = os.path.join(self.assets_dir, sub)
        if not os.path.isdir(d):
            return out
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                with open(os.path.join(d, fn), "r", encoding="utf-8") as f:
                    data = json.load(f)
                out.extend(data.get(key, []))
        return out

    def reload(self) -> None:
        self.poses: dict[str, Any] = self._load_dir("poses", "poses")
        self.fragments: dict[str, Any] = self._load_dir("fragments", "fragments")
        self.styles: dict[str, Any] = self._load_dir("styles", "styles")
        self.timing: dict[str, Any] = self._load_dir("timing", "profiles")
        self.references: list[dict[str, Any]] = self._load_list_dir("references", "references")
        self.bad_examples: list[dict[str, Any]] = self._load_list_dir("bad_examples", "bad_examples")
        gpath = os.path.join(self.assets_dir, "grammar", "motion_grammar.json")
        with open(gpath, "r", encoding="utf-8") as f:
            self.grammar: dict[str, Any] = json.load(f)
        self._rigs: dict[str, RigProfile] = {}

    def rig(self, name: str) -> RigProfile:
        if name not in self._rigs:
            path = os.path.join(self.assets_dir, "rigs", f"{name}.json")
            if not os.path.isfile(path):
                avail = [f[:-5] for f in os.listdir(os.path.join(self.assets_dir, "rigs")) if f.endswith(".json")]
                raise KeyError(f"unknown rig '{name}'. Available: {avail}")
            with open(path, "r", encoding="utf-8") as f:
                self._rigs[name] = RigProfile.load(json.load(f))
        return self._rigs[name]

    # ---------- lookups (with mirroring)
    # Lookups deep-copy so callers can never mutate the cached library data
    # (the mirrored path already returns a fresh dict; the direct path must match).
    def pose(self, name: str) -> dict[str, Any]:
        if name in self.poses:
            return copy.deepcopy(self.poses[name])
        mk = _mirror_key(name)
        if mk and mk in self.poses:
            return mirror_pose_data(self.poses[mk])
        raise KeyError(f"unknown pose '{name}'. Closest available: {self._closest(name, self.poses)}")

    def fragment(self, name: str) -> dict[str, Any]:
        if name in self.fragments:
            return copy.deepcopy(self.fragments[name])
        mk = _mirror_key(name)
        if mk and mk in self.fragments:
            return mirror_pose_data(self.fragments[mk])
        raise KeyError(f"unknown fragment '{name}'. Closest available: {self._closest(name, self.fragments)}")

    @staticmethod
    def _closest(name: str, pool: dict[str, Any], n: int = 6) -> list[str]:
        toks = set(name.lower().replace("_", " ").split())
        scored = sorted(pool, key=lambda p: -len(toks & set(p.lower().replace("_", " ").split())))
        return scored[:n]

    def style(self, spec_base: Optional[str], overrides: Optional[dict[str, float]] = None) -> dict[str, Any]:
        base = dict(self.styles.get(spec_base or "anime_shonen", {}))
        if not base:
            raise KeyError(f"unknown style '{spec_base}'. Available: {sorted(self.styles)}")
        base.pop("desc", None)
        for k, v in (overrides or {}).items():
            base[k] = v
        return base

    def timing_profile(self, name: Optional[str]) -> dict[str, Any]:
        prof = self.timing.get(name or "snappy_m1")
        if not prof:
            raise KeyError(f"unknown timing profile '{name}'. Available: {sorted(self.timing)}")
        return copy.deepcopy(prof)

    def strike(self, name: str) -> dict[str, Any]:
        s = self.grammar["strikes"].get(name)
        if s is None:
            raise KeyError(f"unknown strike '{name}'. Available: {sorted(self.grammar['strikes'])}")
        return copy.deepcopy(s)

    def action(self, name: str) -> dict[str, Any]:
        """General action catalog entry (emotes, gestures, interactions,
        reactions) used by kind=sequence templates."""
        a = self.grammar.get("actions", {}).get(name)
        if a is None:
            raise KeyError(f"unknown action '{name}'. "
                           f"Available: {sorted(self.grammar.get('actions', {}))}")
        return copy.deepcopy(a)

    def template(self, name: str) -> dict[str, Any]:
        t = self.grammar["templates"].get(name)
        if t is None:
            raise KeyError(f"unknown template '{name}'. Available: {sorted(self.grammar['templates'])}")
        return copy.deepcopy(t)

    def search_references(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        toks = set(query.lower().replace(",", " ").split())
        def score(r: dict[str, Any]) -> int:
            hay = set(r["name"].lower().split("_")) | {t.lower() for t in r.get("tags", [])}
            for obs in r.get("observations", []):
                hay |= set(obs.lower().split())
            return len(toks & hay)
        ranked = sorted(self.references, key=score, reverse=True)
        return [r for r in ranked if score(r) > 0][:limit] or ranked[:limit]

    # ---------- pose composition
    def compose_pose(self, rig: RigProfile, pose_name: Optional[str],
                     fragments: Optional[list[dict[str, Any]]] = None,
                     exaggeration: float = 0.0,
                     exaggerate: bool = True) -> tuple[dict[str, K.Quat], K.Vec3]:
        """base pose + weighted fragments -> per-joint quats + root offset."""
        eulers: dict[str, list[float]] = {}
        root_off = [0.0, 0.0, 0.0]
        if pose_name:
            p = self.pose(pose_name)
            for j, e in p.get("joints", {}).items():
                eulers[j] = list(e)
            if p.get("root_offset"):
                root_off = list(p["root_offset"])
        for fr in fragments or []:
            fd = self.fragment(fr["name"] if isinstance(fr, dict) else fr.name)
            w = float(fr.get("weight", 1.0) if isinstance(fr, dict) else fr.weight)
            for j, e in fd.get("joints", {}).items():
                base = eulers.get(j, [0.0, 0.0, 0.0])
                eulers[j] = [base[i] + (e[i] - base[i]) * w for i in range(3)]
            if fd.get("root_offset"):
                ro = fd["root_offset"]
                root_off = [root_off[i] + (ro[i] - root_off[i]) * w for i in range(3)]

        if exaggerate and exaggeration > 0:
            for ch in rig.raw.get("exaggeration_channels", []):
                s = 1.0 + exaggeration * (ch.get("max_scale", 1.4) - 1.0)
                axes = [{"x": 0, "y": 1, "z": 2}[a] for a in ch["axes"]]
                if ch["joint"] == "root_offset":
                    for i in axes:
                        root_off[i] *= s
                elif ch["joint"] in eulers:
                    for i in axes:
                        eulers[ch["joint"]][i] *= s

        # clamp to joint limits
        for j, lim in rig.limits.items():
            if j in eulers:
                for i, ax in enumerate(("x", "y", "z")):
                    if ax in lim:
                        lo, hi = lim[ax]
                        eulers[j][i] = max(lo, min(hi, eulers[j][i]))

        quats = {j: K.q_from_euler_deg(e) for j, e in eulers.items()}
        return quats, (root_off[0], root_off[1], root_off[2])

    # ---------- learned assets (save good results back into the library)
    def _learned_path(self, sub: str, fname: str) -> str:
        d = os.path.join(self.assets_dir, sub)
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, fname)

    def save_pose(self, name: str, joints_euler: dict[str, list[float]],
                  root_offset: list[float], tags: list[str], desc: str) -> str:
        path = self._learned_path("poses", "learned_poses.json")
        data = {"format": "animmcp-poses/1", "poses": {}}
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        data["poses"][name] = {"tags": tags, "desc": desc, "joints": joints_euler,
                               "root_offset": root_offset, "saved_at": time.strftime("%Y-%m-%d")}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        self.reload()
        return path

    def save_reference(self, entry: dict[str, Any]) -> str:
        path = self._learned_path("references", "learned_references.json")
        data = {"format": "animmcp-references/1", "references": []}
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        data["references"] = [r for r in data["references"] if r.get("name") != entry.get("name")]
        data["references"].append(entry)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        self.reload()
        return path

    # ---------- listing for tools
    def list_poses(self, tags: Optional[list[str]] = None, search: str = "") -> list[dict[str, Any]]:
        out = []
        toks = set(search.lower().split()) if search else set()
        for name, p in sorted(self.poses.items()):
            ptags = set(p.get("tags", []))
            if tags and not (set(tags) & ptags):
                continue
            if toks and not (toks & (set(name.lower().split("_")) | ptags | set(p.get("desc", "").lower().split()))):
                continue
            out.append({"name": name, "tags": sorted(ptags), "desc": p.get("desc", ""),
                        "joints": sorted(p.get("joints", {}).keys())})
        return out

    def list_fragments(self, tags: Optional[list[str]] = None) -> list[dict[str, Any]]:
        out = []
        for name, fdata in sorted(self.fragments.items()):
            ftags = set(fdata.get("tags", []))
            if tags and not (set(tags) & ftags):
                continue
            out.append({"name": name, "tags": sorted(ftags), "desc": fdata.get("desc", ""),
                        "mask": sorted(fdata.get("joints", {}).keys())})
        return out
