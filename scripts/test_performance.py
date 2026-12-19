"""Regression tests for the directed pose chart and the Roblox score."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from animation_mcp import kinematics as K
from animation_mcp.library import Library
from animation_mcp.schemas import Plan
from animation_mcp.stage import bridge, edit, score

lib = Library()
rig = lib.rig("r15_native")


def build(poses=None, events=None, hooks=None, style="exact", model=rig, **direction):
    plan = Plan(name="Example", fps=60, rig=model.name)
    plan.sheet = dict(style=style, poses=poses or [
        dict(id="ready", arms="guard", legs="fight_r"),
        {"id": "accent", "in": 12, "stop": 4, "arms": "raised"},
        {"id": "settle", "in": 18, "like": "ready"}],
        hooks=hooks or {}, events=events or [], direction=direction or {"profile": "free"})
    program = bridge.program(plan, lib)
    return program, bridge.bake(model, program)


class PerformanceTest(unittest.TestCase):
    def test_motion_freeze_and_effect_time(self):
        p, b = build(profile="kinetic", style="anime", forces=[dict(at=4, impulse=[35, -160, 40])],
                     events=[dict(name="Echo", at="accent+2", until="settle", hook="Head")])
        out = score.report(rig, p, b)
        self.assertEqual((out["frozen_delta"], out["frozen_degrees"]), (0, 0))
        self.assertEqual([(v.name, v.frame) for v in p.markers], [("Echo", 14), ("Echo.End", 34)])

    def test_arcs_exclude_stops_and_scale_with_seconds(self):
        p, _ = build(arcs=[{"from": "ready", "to": "settle", "gravity": 80}])
        d = bridge.performance(rig, p.sheet)[0].direction
        self.assertAlmostEqual(d.arc(15), 2.5)
        self.assertEqual([d.arc(i) for i in (0, 30)], [0, 0])
        p, _ = build(arcs=[{"from": 0, "to": "settle", "height": 4, "hang": .6}])
        d = bridge.performance(rig, p.sheet)[0].direction
        self.assertTrue(all(abs(d.arc(i)-4) < 1e-8 for i in range(6, 25)))

    def test_mass_response_and_recovery(self):
        def force(m):
            p, _ = build(mass=m, forces=[dict(at=0, impulse=[80, 0, 0], duration=12)])
            return bridge.performance(rig, p.sheet)[0].direction
        a, b = force(40), force(80)
        self.assertGreater(a.accents(2)[0][0], 0)
        self.assertAlmostEqual(a.accents(2)[0][0], 2*b.accents(2)[0][0])
        self.assertEqual(a.accents(12)[0], (0, 0, 0))

    def test_track_survives_hitstop_and_can_override_fk(self):
        p, b = build(tracks=[dict(joint="RightFoot", mode="set", keys=[
            dict(at=0, rotate=[0, 0, 0]), dict(at="accent", rotate=[0, 720, 0], offset=[0, -.3, 0], ease="linear")])])
        self.assertLess(K.q_angle_deg(b.local_quats["RightFoot"][3], K.q_from_euler_deg((0, 180, 0))), .001)
        self.assertAlmostEqual(b.local_pos["RightFoot"][16][1], -.3)
        self.assertEqual(score.report(rig, p, b)["frozen_delta"], 0)

    def test_locks_and_final_hook(self):
        p, b = build(locks=[{"side": "both", "from": 0, "to": "settle"}], profile="grounded",
                     hooks={"palm": dict(joint="RightHand", offset=[0, -.1, 0])},
                     pins=[{"hook": "palm", "from": 0, "to": 1, "limit": 1}])
        out = score.report(rig, p, b, ["ready", 1])
        self.assertLess(out["toe_drift"]["studs"], .002)
        self.assertLess(out["pins"][0]["drift"], 1e-6)
        self.assertEqual(out["pins"][0]["samples"], 2)
        with self.assertRaisesRegex(ValueError, "needs"):
            build(hooks={"palm": {"joint": "RightHand"}},
                  pins=[{"hook": "palm", "floor": True, "from": 0, "to": 10}])

    def test_ease_beats_auto_smoothing(self):
        poses = [{"id": "a"}, {"id": "b", "in": 12, "go": [0, 2]}, {"id": "c", "in": 12, "go": [0, 4]}]
        p, a = build(poses=copy.deepcopy(poses))
        poses[1]["ease"] = "quart_in"
        _, b = build(poses=poses)
        self.assertGreater(abs(a.root_pos[6][2] - b.root_pos[6][2]), .25)

    def test_mirrored_directives(self):
        chart = dict(poses=[], hooks={"Palm": dict(joint="RightHand", offset=[1, 0, 0])},
                     events=[dict(hook="Right Arm"), dict(hook="Palm")],
                     direction=dict(locks=[dict(side="r")], forces=[dict(torque=[1, 2, 3], impulse=[2, 3, 4])],
                                    tracks=[dict(joint="RightFoot", keys=[dict(rotate=[1, 2, 3])])]))
        before = copy.deepcopy(chart)
        edit.mirror(chart)
        self.assertEqual(chart["direction"]["forces"][0]["torque"], [-1, 2, -3])
        self.assertEqual(chart["direction"]["tracks"][0]["keys"][0]["rotate"], [1, -2, -3])
        self.assertEqual(chart["events"][0]["hook"], "Left Arm")
        self.assertEqual(chart["hooks"]["Palm"]["joint"], "LeftHand")
        edit.mirror(chart)
        self.assertEqual(chart, before)

    def test_manifest_files_and_native_markers(self):
        for model in (rig, lib.rig("r6_classic")):
            p, b = build(model=model, events=[dict(name="Beam", id="A", at="accent-1", hook="lamp", frames=4)],
                         hooks={"lamp": dict(joint="Head", offset=[1, 0, 0])})
            m = score.manifest(model, p, b)
            self.assertEqual(len(m["bones"]), len(model.order))
            self.assertEqual(m["events"][0]["finish"], 15)
            self.assertEqual(p.markers[0].value, "A")
            self.assertEqual(m["clock"][12:17], [12]*5)
            with tempfile.TemporaryDirectory() as tmp:
                files = score.write(tmp, "Example", m)
                self.assertTrue(all(Path(path).exists() for path in files.values()))
                self.assertEqual(json.loads(Path(files["performance"]).read_text())["events"], m["events"])

    def test_invalid_inputs_are_rejected(self):
        for opts in [
            dict(mass=0), dict(arcs=[{"from": "ready", "to": "accent", "height": 3, "gravity": 1}]),
            dict(events=[dict(at=0, name="A", hook="lost")]),
            dict(events=[dict(at=1, name="A", until=1)]),
            dict(events=[dict(at=3, name="A", id="id"), dict(at=4, name="B", id="id")]),
            dict(tracks=[dict(joint="Head", keys=[dict(at=12), dict(at=14)])]),
            dict(blend=[dict(at=12, weight=0), dict(at=14, weight=1)]),
            dict(forces=[dict(at=3, impulse=[0, float("nan"), 0])]),
        ]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                build(**opts)


if __name__ == "__main__":
    unittest.main()
