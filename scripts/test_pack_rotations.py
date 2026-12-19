"""Game packs are built offline by Lune running roblox/AnimationIO.luau. Every pose it writes must be the
rotation the tool exported, including a key that is exactly a half turn (a spin passing through 180).
"""
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "server"))

from animation_mcp import kinematics as K  # noqa: E402

LUNE = shutil.which("lune") or (str(Path.home() / ".aftman" / "bin" / "lune.exe")
                                if (Path.home() / ".aftman" / "bin" / "lune.exe").is_file() else None)

HARNESS = """
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")
local process = require("@lune/process")
local environment = setmetatable({ Instance = roblox.Instance, CFrame = roblox.CFrame, Enum = roblox.Enum,
    Vector3 = roblox.Vector3, game = { GetService = function() return {} end } }, { __index = _G })
local IO = luau.load(fs.readFile(process.args[1]), { debugName = "AnimationIO", environment = environment })()
local sequence = IO.buildSequence(serde.decode("json", fs.readFile(process.args[2])))
-- read back what the saved model holds: saving rounds each number of a rotation
local saved = roblox.deserializeModel(roblox.serializeModel({ sequence }))
local out = {}
for _, frame in saved[1]:GetChildren() do
    for _, pose in frame:GetDescendants() do
        if pose.ClassName == "Pose" and pose.Weight == 1 then
            table.insert(out, { t = frame.Time, joint = pose.Name, cf = { pose.CFrame:GetComponents() } })
        end
    end
end
print(serde.encode("json", out))
"""


def turn(axis, degrees):
    length = math.sqrt(sum(a * a for a in axis))
    half = math.radians(degrees) / 2
    return [a / length * math.sin(half) for a in axis] + [math.cos(half)]


# a spin through exactly 180 degrees about a tilted axis, as a torso does in a kick (w is exactly 0 there)
TILTED = (-0.055763152, 0.079076889, 0.995307649)
SPIN = [turn(TILTED, d) for d in (150.0, 176.8)] + [[*[c / math.sqrt(sum(v * v for v in TILTED)) for c in TILTED], 0.0]] \
    + [turn(TILTED, d) for d in (-175.7, -150.0)]


def keys(rotations, step, offset=0.0):
    return [dict(t=offset + i * step, q=q, p=[0.1 * i, 0.0, -0.05 * i]) for i, q in enumerate(rotations)]


@unittest.skipUnless(LUNE, "Lune is not installed")
class PackRotations(unittest.TestCase):
    def build(self, data):
        with tempfile.TemporaryDirectory() as folder:
            harness, source = Path(folder) / "harness.luau", Path(folder) / "anim.json"
            harness.write_text(HARNESS, encoding="utf-8")
            source.write_text(json.dumps(data), encoding="utf-8")
            run = subprocess.run([LUNE, "run", str(harness), str(REPO / "roblox" / "AnimationIO.luau"), str(source)],
                                 capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        return json.loads(run.stdout.strip().splitlines()[-1])

    def spin(self):
        # the second joint's keys fall between the first's, so poses are interpolated as well as copied
        data = dict(format="animmcp-keyframes/1", name="spin", loop=False, priority="Action",
                    hierarchy={}, pose_container="HumanoidRootPart", joints=["Torso", "Head"],
                    keys={"Torso": keys(SPIN, 0.1), "Head": keys(SPIN[::-1], 0.1, offset=0.05)}, markers=[])
        poses = self.build(data)
        self.assertGreater(len(poses), 18)
        return data, poses

    def test_no_saved_pose_is_an_exact_half_turn(self):
        """Roblox plays a rounded half turn as no turn at all: the matrix is symmetric, so which way it
        turns is lost. A pose needs 1 + trace (4 w squared) clear of the rounding."""
        _, poses = self.spin()
        closest = min(1 + p["cf"][3] + p["cf"][7] + p["cf"][11] for p in poses)
        self.assertGreater(closest, 3e-5)

    def test_every_pose_is_the_exported_rotation_and_position(self):
        data, poses = self.spin()
        worst = (0.0, None)
        for pose in poses:
            row = data["keys"][pose["joint"]]
            t = min(max(pose["t"], row[0]["t"]), row[-1]["t"])
            i = next((i for i in range(len(row) - 1) if row[i + 1]["t"] >= t - 1e-9), len(row) - 2)
            lo, hi = row[i], row[i + 1]
            u = (t - lo["t"]) / (hi["t"] - lo["t"])
            want = K.mat_from_quat(K.qslerp(tuple(lo["q"]), tuple(hi["q"]), u))
            got = pose["cf"][3:]
            error = max(abs(want[r][c] - got[3 * r + c]) for r in range(3) for c in range(3))
            where = (pose["joint"], round(pose["t"], 4))
            worst = max(worst, (error, where))
            for axis in range(3):
                self.assertAlmostEqual(pose["cf"][axis], lo["p"][axis] + (hi["p"][axis] - lo["p"][axis]) * u, 4, where)
        # 0.46 degrees is as far as a pose is moved off a half turn: 0.008 in a matrix entry at most
        self.assertLess(worst[0], 9e-3, f"largest rotation matrix error at {worst[1]}")


if __name__ == "__main__":
    unittest.main()
