"""Asset library: rig profiles, poses, fragments, styles, timing profiles,
motion grammar, references, bad examples. Also pose composition (base pose +
weighted fragments + optional exaggeration) and L/R mirroring.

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
from .schemas import NotFound

ASSETS_ENV = "ANIMMCP_ASSETS"


def default_assets_dir() -> str:
    if os.environ.get(ASSETS_ENV):
        return os.environ[ASSETS_ENV]
    from .paths import resource_dir

    return str(resource_dir("assets"))


# ------------------------------------------------------------------ rig
@dataclass
class RigProfile:
    name: str
    raw: dict[str, Any]
    joints: dict[str, dict[str, Any]] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)  # topological
    children: dict[str, list[str]] = field(default_factory=dict)
    _anchors: Optional[dict[str, list[float]]] = field(default=None, repr=False, compare=False)

    @staticmethod
    def load(raw: dict[str, Any]) -> "RigProfile":
        from .rigging import validate_rig

        raw = validate_rig(raw)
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
        """Authored anchors, completed by targets measured from this rig's own
        landmarks (body_pose.derived_anchors). Authored entries always win."""
        if self._anchors is None:
            from .body_pose import derived_anchors

            merged = dict(self.raw["anchors"])
            for name, point in derived_anchors(self).items():
                merged.setdefault(name, point)
            self._anchors = merged
        return self._anchors

    @property
    def measured_anchors(self) -> list[str]:
        """Anchor names this profile does not author, measured from its landmarks."""
        return [name for name in self.anchors if name not in self.raw["anchors"]]

    @property
    def limits(self) -> dict[str, Any]:
        return self.raw.get("limits_deg", {})

    def anchor(self, name: str) -> K.Vec3:
        if name not in self.anchors:
            raise NotFound(f"unknown anchor '{name}'. Available: {sorted(self.anchors)}")
        return tuple(self.anchors[name])  # type: ignore

    def chain_for_effector(self, effector: str) -> str:
        m = self.raw["effector_chain"]
        if effector not in m:
            raise NotFound(f"unknown effector '{effector}'. Available: {sorted(m)}")
        return m[effector]

    def leaf_tail(self, joint: str) -> Optional[K.Vec3]:
        lt = self.joints[joint].get("leaf_tail")
        return tuple(lt) if lt else None

    def landmarks(self) -> dict[str, dict]:
        """Measured local points, including tips on rigid R6 limbs and custom rigs."""
        points = {j + "Tip": {"joint": j, "offset": self.leaf_tail(j)}
                  for j in self.order if self.leaf_tail(j)}
        points.update(self.raw.get("landmarks", {}))
        return points


# ---------------------------------------------------------------- mirroring
_LR = [("Left", "Right"), ("left", "right"), ("_l", "_r")]


def _swap_lr_name(name: str) -> str:
    if "Left" in name:
        return name.replace("Left", "Right")
    if "Right" in name:
        return name.replace("Right", "Left")
    return name


_MIRROR_POINTS = ("at", "direction", "offset", "look_at", "via", "pole")


def _mirror_control(control: Any) -> Any:
    if not isinstance(control, dict):
        return control
    out = dict(control)
    for k in _MIRROR_POINTS:
        if isinstance(out.get(k), (list, tuple)) and len(out[k]) == 3:
            out[k] = [-out[k][0], out[k][1], out[k][2]]
    for k in ("turn", "tilt"):
        if isinstance(out.get(k), (int, float)) and not isinstance(out[k], bool):
            out[k] = -out[k]
    for k in ("elbow", "knee"):  # presets are already side-relative; vectors are not
        if isinstance(out.get(k), (list, tuple)) and len(out[k]) == 3:
            out[k] = [-out[k][0], out[k][1], out[k][2]]
    return out


def mirror_body(body: dict[str, Any]) -> dict[str, Any]:
    """Mirror body controls across the character's centre plane: swap the left and
    right hands and feet, negate X of every point and direction, negate turns and tilts."""
    out = {}
    for key, control in body.items():
        if key.startswith("right_"):
            key = "left_" + key[6:]
        elif key.startswith("left_"):
            key = "right_" + key[5:]
        out[key] = _mirror_control(control)
    return out


def mirror_pose_data(data: dict[str, Any]) -> dict[str, Any]:
    """Mirror a pose/fragment across the YZ plane: swap L/R joints,
    negate Y and Z euler components, negate root_offset X; body controls mirror too."""
    out = dict(data)
    if isinstance(data.get("body"), dict):
        out["body"] = mirror_body(data["body"])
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
        self.bad_examples: list[dict[str, Any]] = self._load_list_dir(
            "bad_examples", "bad_examples"
        )
        gpath = os.path.join(self.assets_dir, "grammar", "motion_grammar.json")
        with open(gpath, "r", encoding="utf-8") as f:
            self.grammar: dict[str, Any] = json.load(f)
        self._rigs: dict[str, RigProfile] = {}

    def rig(self, name: str) -> RigProfile:
        if name not in self._rigs:
            path = os.path.join(self.assets_dir, "rigs", f"{name}.json")
            if not os.path.isfile(path):
                avail = [
                    f[:-5]
                    for f in os.listdir(os.path.join(self.assets_dir, "rigs"))
                    if f.endswith(".json")
                ]
                raise NotFound(f"unknown rig '{name}'. Available: {avail}")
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
        raise NotFound(
            f"unknown pose '{name}'. Closest available: {self._closest(name, self.poses)}"
        )

    def pose_body(self, name: Optional[str]) -> dict[str, Any]:
        """Body controls a library pose is written in ({} for joint-angle poses)."""
        if not name:
            return {}
        return self.pose(name).get("body") or {}

    def r6_alternatives(self, name: str) -> list[str]:
        """R6 poses standing in for an R15 library pose (mirrored names included)."""
        out = []
        for pname, p in sorted(self.poses.items()):
            for replaced in p.get("replaces", []):
                if replaced == name:
                    out.append(pname)
                elif _mirror_key(replaced) == name and _mirror_key(pname):
                    out.append(_mirror_key(pname))
        return out

    def check_pose_for_rig(self, name: str, rig: RigProfile) -> dict[str, Any]:
        """The pose, if this rig can show it. A joint-angle pose built on joints the rig
        lacks (an R15 pose on R6) fails, naming the R6 pose that stands in for it."""
        p = self.pose(name)
        missing = sorted(set(p.get("joints", {})) - set(rig.joints))
        if missing:
            rigid = any(len(c["joints"]) == 1 for c in rig.chains.values())
            alternatives = self.r6_alternatives(name) if rigid else []
            hint = (f" Use '{alternatives[0]}' instead: {self.pose(alternatives[0]).get('desc', '')}"
                    if alternatives else
                    " Write it with body controls (see list_pose_library for poses built for this rig).")
            kind = "R6 (straight, one-part limbs)" if rigid else f"'{rig.name}'"
            raise NotFound(f"pose '{name}' is built for joints this rig does not have ({', '.join(missing[:4])}"
                           f"{'...' if len(missing) > 4 else ''}); this rig is {kind}.{hint}")
        return p

    def fragment(self, name: str) -> dict[str, Any]:
        if name in self.fragments:
            return copy.deepcopy(self.fragments[name])
        mk = _mirror_key(name)
        if mk and mk in self.fragments:
            return mirror_pose_data(self.fragments[mk])
        raise NotFound(
            f"unknown fragment '{name}'. Closest available: {self._closest(name, self.fragments)}"
        )

    @staticmethod
    def _closest(name: str, pool: dict[str, Any], n: int = 6) -> list[str]:
        toks = set(name.lower().replace("_", " ").split())
        scored = sorted(pool, key=lambda p: -len(toks & set(p.lower().replace("_", " ").split())))
        return scored[:n]

    def style(
        self, spec_base: Optional[str], overrides: Optional[dict[str, float]] = None
    ) -> dict[str, Any]:
        if spec_base is None:
            return dict(overrides or {})
        base = dict(self.styles.get(spec_base or "anime_shonen", {}))
        if not base:
            raise NotFound(f"unknown style '{spec_base}'. Available: {sorted(self.styles)}")
        base.pop("desc", None)
        for k, v in (overrides or {}).items():
            base[k] = v
        return base

    def timing_profile(self, name: Optional[str]) -> dict[str, Any]:
        if name is None:
            return {}
        prof = self.timing.get(name or "snappy_m1")
        if not prof:
            raise NotFound(f"unknown timing profile '{name}'. Available: {sorted(self.timing)}")
        return copy.deepcopy(prof)

    def strike(self, name: str) -> dict[str, Any]:
        s = self.grammar["strikes"].get(name)
        if s is None:
            raise NotFound(f"unknown strike '{name}'. Available: {sorted(self.grammar['strikes'])}")
        return copy.deepcopy(s)

    def template(self, name: str) -> dict[str, Any]:
        t = self.grammar["templates"].get(name)
        if t is None:
            raise NotFound(
                f"unknown template '{name}'. Available: {sorted(self.grammar['templates'])}"
            )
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
    def compose_pose(
        self,
        rig: RigProfile,
        pose_name: Optional[str],
        fragments: Optional[list[dict[str, Any]]] = None,
        exaggeration: float = 0.0,
        exaggerate: bool = True,
    ) -> tuple[dict[str, K.Quat], K.Vec3]:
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

        # Limits are reported by mechanical review. Silent clamping changes the
        # authored silhouette and hides the cause of unreachable contacts.

        quats = {j: K.q_from_euler_deg(e) for j, e in eulers.items()}
        return quats, (root_off[0], root_off[1], root_off[2])

    # ---------- learned assets (save good results back into the library)
    def _learned_path(self, sub: str, fname: str) -> str:
        d = os.path.join(self.assets_dir, sub)
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, fname)

    def save_pose(
        self,
        name: str,
        joints_euler: dict[str, list[float]],
        root_offset: list[float],
        tags: list[str],
        desc: str,
    ) -> str:
        path = self._learned_path("poses", "learned_poses.json")
        data = {"format": "animmcp-poses/1", "poses": {}}
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        data["poses"][name] = {
            "tags": tags,
            "desc": desc,
            "joints": joints_euler,
            "root_offset": root_offset,
            "saved_at": time.strftime("%Y-%m-%d"),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        self._reload_keeping_rigs()
        return path

    def _reload_keeping_rigs(self) -> None:
        # Measured, imported and retargeted session rigs are not asset files;
        # re-reading the library must not forget them.
        rigs = dict(self._rigs)
        self.reload()
        self._rigs.update(rigs)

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
        self._reload_keeping_rigs()
        return path

    # ---------- listing for tools
    def list_poses(
        self, tags: Optional[list[str]] = None, search: str = "", rig: Optional[RigProfile] = None
    ) -> list[dict[str, Any]]:
        out = []
        toks = set(search.lower().split()) if search else set()
        for name, p in sorted(self.poses.items()):
            if rig is not None and set(p.get("joints", {})) - set(rig.joints):
                continue  # built on joints this rig does not have
            ptags = set(p.get("tags", []))
            if tags and not (set(tags) & ptags):
                continue
            if toks and not (
                toks
                & (set(name.lower().split("_")) | ptags | set(p.get("desc", "").lower().split()))
            ):
                continue
            row = {"name": name, "tags": sorted(ptags), "desc": p.get("desc", "")}
            if p.get("body"):
                row["body"] = sorted(p["body"])  # body controls: solved for any rig's limbs
                if p.get("replaces"):
                    row["replaces"] = p["replaces"]
            else:
                row["joints"] = sorted(p.get("joints", {}).keys())
            out.append(row)
        return out

    def list_fragments(self, tags: Optional[list[str]] = None) -> list[dict[str, Any]]:
        out = []
        for name, fdata in sorted(self.fragments.items()):
            ftags = set(fdata.get("tags", []))
            if tags and not (set(tags) & ftags):
                continue
            out.append(
                {
                    "name": name,
                    "tags": sorted(ftags),
                    "desc": fdata.get("desc", ""),
                    "mask": sorted(fdata.get("joints", {}).keys()),
                }
            )
        return out
